"""开机自启动（v3.38）：写 HKCU\\...\\Run，并把「为什么没自启」的几种情况都堵掉。

v3.37 及以前的实现只有 8 行，实际的坑有四个，全都表现为「勾了但开机没启动」：

1. **路径没加引号**（打包版）。`sys.executable` 直接当命令行写进去，安装目录
   一旦带空格（`D:\\我的 软件\\VivoPodsCC`），Windows 按空格切分就找不到程序，
   静默失败。现在统一写成 `"C:\\...\\VivoPodsCC.exe" --autostart`。
2. **只写值、不回读**。槽函数里的异常被 Qt 吞掉（`console=False` 时 stderr
   还指向 devnull），用户只看到勾选框亮了。现在写完整条命令后立刻回读比对，
   不一致就返回失败，托盘弹出提示并把勾选撤回。
3. **旧路径残留**。移动 / 重装目录后注册表里还是旧 exe 的路径，值存在 →
   菜单显示「已勾选」，但那个 exe 已经不在了，永远不会启动。`state()` 会把
   这种值判成 `"moved"`，程序启动时自动改写（`repair()`）。
4. **被任务管理器「启动」页禁用**。Windows 会在
   `...\\Explorer\\StartupApproved\\Run` 下写一条二进制值（首字节 0x02/0x03
   表示已禁用）；只重写 Run 键不会解除，必须在启用时把那条一起删掉。

另外补了 `--autostart`：开机拉起时静默进托盘，不抢焦点弹面板（开机那一刻
蓝牙服务常常还没就绪，弹出来也是一片「未发现设备」）。

本模块只在 `IS_WINDOWS` 下真正干活，其它平台一律返回「关」，方便在 Linux
上跑回归；`reg=` 参数用于注入一个假的 winreg，测试不需要真的动注册表。
"""

from __future__ import annotations

import os
import sys

IS_WINDOWS = sys.platform == "win32"

#: Run 键下这一条的名字（「任务管理器 → 启动」里显示的就是它）
VALUE_NAME = "VivoPodsCC"
RUN_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
#: Windows 记录「启动项是否被用户禁用」的地方
APPROVED_SUBKEY = (r"Software\Microsoft\Windows\CurrentVersion"
                   r"\Explorer\StartupApproved\Run")
#: 开机自启时追加的参数：静默进托盘
AUTOSTART_FLAG = "--autostart"

#: state() 的四种结果
STATE_OFF = "off"          # 注册表里没有
STATE_OK = "ok"            # 有，且指向当前 exe
STATE_MOVED = "moved"      # 有，但指向别处（换目录 / 重装后残留）
STATE_BLOCKED = "blocked"  # 有，但被「启动」页 / 安全软件禁用


# --------------------------------------------------------------------------- #
# winreg 接入（可注入，便于测试）
# --------------------------------------------------------------------------- #
def _regmod(reg=None):
    if reg is not None:
        return reg
    if not IS_WINDOWS:
        return None
    import winreg
    return winreg


def supported(reg=None) -> bool:
    return _regmod(reg) is not None


# --------------------------------------------------------------------------- #
# 期望写入的命令行
# --------------------------------------------------------------------------- #
def _pythonw(exe: str) -> str:
    """源码运行时把 python.exe 换成 pythonw.exe，避免开机弹黑框。"""
    base = os.path.basename(exe).lower()
    if base == "python.exe":
        cand = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(cand):
            return cand
    return exe


def expected_command() -> str:
    """当前程序应该注册的自启动命令行（一定带引号 + --autostart）。"""
    if getattr(sys, "frozen", False):
        exe = os.path.abspath(sys.executable)
        return f'"{exe}" {AUTOSTART_FLAG}'
    exe = _pythonw(sys.executable or "python.exe")
    entry = os.path.abspath(sys.argv[0] or "app.py")
    return f'"{exe}" "{entry}" {AUTOSTART_FLAG}'


def _norm(cmd: str) -> str:
    """比较用：去空白、统一大小写、正斜杠转反斜杠。"""
    text = str(cmd or "").strip().replace("/", "\\")
    while "  " in text:
        text = text.replace("  ", " ")
    return os.path.normcase(text)


def launched_at_boot(argv=None) -> bool:
    """本次是否由开机自启拉起（命令行里带 --autostart）。"""
    argv = list(sys.argv if argv is None else argv)
    return any(str(a).strip().lower() == AUTOSTART_FLAG for a in argv)


# --------------------------------------------------------------------------- #
# 读
# --------------------------------------------------------------------------- #
def registered_command(reg=None) -> str | None:
    """Run 键里登记的原始命令行；没有则 None。"""
    r = _regmod(reg)
    if r is None:
        return None
    try:
        with r.OpenKey(r.HKEY_CURRENT_USER, RUN_SUBKEY) as k:
            value, _ = r.QueryValueEx(k, VALUE_NAME)
        return str(value) if value else None
    except OSError:
        return None


def blocked(reg=None) -> bool:
    """是否被写进了 StartupApproved（首字节表示禁用）。"""
    r = _regmod(reg)
    if r is None:
        return False
    try:
        with r.OpenKey(r.HKEY_CURRENT_USER, APPROVED_SUBKEY) as k:
            data, _ = r.QueryValueEx(k, VALUE_NAME)
    except OSError:
        return False
    if isinstance(data, (bytes, bytearray)):
        raw = bytes(data)
    else:
        raw = b""
    if not raw:
        return False
    # 0x02 / 0x03 / 0x06 = 已禁用；0x02 后面跟时间戳，0x03 是「用户手动关」
    return raw[0] in (0x02, 0x03, 0x06)


def state(reg=None) -> str:
    if not supported(reg):
        return STATE_OFF
    cmd = registered_command(reg)
    if cmd is None:
        return STATE_OFF
    if blocked(reg):
        return STATE_BLOCKED
    if _norm(cmd) != _norm(expected_command()):
        return STATE_MOVED
    return STATE_OK


# --------------------------------------------------------------------------- #
# 写
# --------------------------------------------------------------------------- #
def _clear_block(reg=None) -> None:
    """删掉 StartupApproved 里的禁用标记（值为空 = 恢复启用）。"""
    r = _regmod(reg)
    if r is None:
        return
    for name in (VALUE_NAME, VALUE_NAME + ".exe"):
        try:
            with r.OpenKey(r.HKEY_CURRENT_USER, APPROVED_SUBKEY, 0,
                           r.KEY_SET_VALUE) as k:
                r.DeleteValue(k, name)
        except OSError:
            pass


def enable(reg=None, command: str | None = None) -> tuple[bool, str]:
    """登记开机自启，并回读校验。返回 (是否成功, 说明/命令行)。"""
    r = _regmod(reg)
    if r is None:
        return False, "当前系统不支持（非 Windows）"
    cmd = command or expected_command()
    try:
        # CreateKeyEx：Run 键不存在时（极少见，被策略清理过）也能补出来，
        # 旧实现用 OpenKey 在这种情况下直接抛异常，勾选等于没勾。
        with r.CreateKeyEx(r.HKEY_CURRENT_USER, RUN_SUBKEY, 0,
                           r.KEY_ALL_ACCESS) as k:
            r.SetValueEx(k, VALUE_NAME, 0, r.REG_SZ, cmd)
    except OSError as exc:
        return False, f"写入注册表失败：{exc}"
    _clear_block(reg)
    got = registered_command(reg)
    if got is None or _norm(got) != _norm(cmd):
        return False, f"写入后回读不一致（读回：{got or '空'}）"
    return True, cmd


def disable(reg=None) -> tuple[bool, str]:
    """取消开机自启；顺带清掉禁用标记，避免以后重新开启时被它按住。"""
    r = _regmod(reg)
    if r is None:
        return False, "当前系统不支持（非 Windows）"
    try:
        k = r.OpenKey(r.HKEY_CURRENT_USER, RUN_SUBKEY, 0, r.KEY_SET_VALUE)
    except OSError:
        # Run 键都不存在 = 本来就没登记，按「已关闭」处理
        _clear_block(reg)
        return True, "已关闭"
    try:
        with k:
            try:
                r.DeleteValue(k, VALUE_NAME)
            except FileNotFoundError:
                pass
    except OSError as exc:
        return False, f"删除注册表值失败：{exc}"
    _clear_block(reg)
    return True, "已关闭"


def repair(reg=None) -> tuple[bool, str]:
    """启动时自检：值过期 / 被禁用就顺手修掉。

    返回 (是否改动过, 说明)。刻意不理会「用户从没开过」的情况 —— 不能替用户
    打开一个他没要的功能。
    """
    st = state(reg)
    if st == STATE_OK:
        return False, "自启动登记正常"
    if st == STATE_OFF:
        return False, "未开启开机自启"
    ok, detail = enable(reg)
    if ok:
        reason = "指向旧路径" if st == STATE_MOVED else "被启动项管理禁用"
        return True, f"开机自启已修复（{reason}）：{detail}"
    return False, f"开机自启修复失败（{st}）：{detail}"


def status_text(st: str | None = None) -> str:
    """给托盘菜单 / 日志用的一句人话。"""
    st = state() if st is None else st
    return {
        STATE_OFF: "未开启",
        STATE_OK: "已开启",
        STATE_MOVED: "已开启，但指向旧路径（重新勾选可修复）",
        STATE_BLOCKED: "已登记，但被「任务管理器 → 启动」禁用",
    }.get(st, st)


if __name__ == "__main__":  # pragma: no cover - 手工排查用
    print("启用命令：", expected_command())
    print("当前状态：", state(), status_text())
