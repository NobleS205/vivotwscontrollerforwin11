"""
v3.38 验证：开机自启动（ui/autostart.py）与「勾了却不启动」的四类成因。

背景：
  用户反馈「勾选开机自启动，开机仍然不启动」。旧实现（v3.37 及以前）只有
  8 行，四个坑都会导致静默失败，而且表现完全一致：

    1. 冻结版把 `sys.executable` 原样写进 Run 键，**不加引号** ——
       目录里只要有空格，Windows 按空格切分命令行就找不到程序；
    2. 写注册表没有 try/except，`console=False` 时 stderr 指向 devnull，
       异常完全无痕，用户只看到一个亮着的勾；
    3. 勾选状态只看「Run 键里有没有这个值」，不看「指向的是不是当前 exe」。
       换目录 / 重装后旧值仍在 → 菜单亮勾，实际永远不会启动；
    4. 「任务管理器 → 启动」里关过一次，Windows 会在
       `Explorer\\StartupApproved\\Run` 写一条 0x03 的禁用标记，
       只重写 Run 键救不回来。

本脚本覆盖（Linux 可跑，不需要真注册表：注入假的 winreg）：
  1. 版本号三处一致（V11.46.41 / v3.38）
  2. 命令行生成：冻结 / 源码两种模式、整条加引号、带 --autostart
  3. enable / disable / 回读校验 / 写入被拒绝时的失败返回
  4. state() 四态：off / ok / moved / blocked
  5. repair()：只在「开过但失效」时动手，off 时绝不替用户打开
  6. StartupApproved 禁用标记在两个方向都要清理
  7. tray 接线：勾选看 ok；失败撤回勾选并弹提示；菜单文案
  8. app 接线：--autostart 静默驻留，开机那次不弹面板

运行：python3 tests/verify_v338.py
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import appmeta  # noqa: E402
from ui import autostart  # noqa: E402

FAILS: list[str] = []


def check(cond, desc: str, extra: str = "") -> None:
    print(("[PASS] " if cond else "[FAIL] ") + desc + (f"  ({extra})" if extra else ""))
    if not cond:
        FAILS.append(desc)


def read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


# --------------------------------------------------------------------------- #
# 假注册表：只实现 autostart 用到的那 6 个 API
# --------------------------------------------------------------------------- #
class _Key:
    def __init__(self, reg, sub):
        self.reg = reg
        self.sub = sub

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __repr__(self):  # pragma: no cover
        return f"<Key {self.sub}>"


class FakeReg:
    HKEY_CURRENT_USER = -2147483647
    KEY_SET_VALUE = 0x0002
    KEY_ALL_ACCESS = 0xF003F
    REG_SZ = 1

    def __init__(self) -> None:
        self.run: dict[str, str] = {}
        self.approved: dict[str, bytes] = {}
        self.run_exists = True
        self.deny_sets = False

    # --- API ---
    def CreateKeyEx(self, root, sub, reserved=0, access=0):
        if self.deny_sets:
            raise PermissionError(5, "拒绝访问")
        self.run_exists = True
        return _Key(self, sub)

    def OpenKey(self, root, sub, reserved=0, access=None):
        if sub == autostart.RUN_SUBKEY and self.run_exists:
            return _Key(self, sub)
        if sub == autostart.APPROVED_SUBKEY:
            return _Key(self, sub)
        raise FileNotFoundError(2, "系统找不到指定的文件")

    def QueryValueEx(self, key, name):
        book = self.run if key.sub == autostart.RUN_SUBKEY else self.approved
        if name not in book:
            raise FileNotFoundError(2, "系统找不到指定的文件")
        return (book[name], self.REG_SZ)

    def SetValueEx(self, key, name, reserved, typ, value):
        if self.deny_sets:
            raise PermissionError(5, "拒绝访问")
        self.run[name] = value

    def DeleteValue(self, key, name):
        book = self.run if key.sub == autostart.RUN_SUBKEY else self.approved
        if name not in book:
            raise FileNotFoundError(2, "系统找不到指定的文件")
        del book[name]


# --------------------------------------------------------------------------- #
# 1. 版本号
# --------------------------------------------------------------------------- #
print("== 1. 版本 ==")
check(appmeta.APP_VERSION == "11.46.41", "显示版本 11.46.41", appmeta.APP_VERSION)
check("V11.46.41" in read("README.md"), "README 记录 V11.46.41")
check("v3.38" in read("VERSION.txt"), "VERSION.txt 包标记 v3.38")
check("v3.38" in read("VERSION.txt") and "开机自启动" in read("VERSION.txt"),
      "VERSION.txt 说明本次自启动修复")


# --------------------------------------------------------------------------- #
# 2. 命令行生成
# --------------------------------------------------------------------------- #
print("\n== 2. 启动命令 ==")
FROZEN_EXE = "/opt/Vivo Pods/VivoPodsCC.exe"  # 用绝对 POSIX 路径模拟（Linux 上 abspath 不会改动它）
_had_frozen = hasattr(sys, "frozen")
_old_exe = sys.executable
_old_argv = list(sys.argv)
sys.frozen = True
sys.executable = FROZEN_EXE
frozen_cmd = autostart.expected_command()
check(frozen_cmd == f'"{FROZEN_EXE}" --autostart',
      "冻结版：整条路径加引号 + --autostart", frozen_cmd)
check(frozen_cmd.split('"')[1] == FROZEN_EXE,
      "含空格的路径被一对引号完整包住")
check(frozen_cmd.strip().endswith(autostart.AUTOSTART_FLAG),
      "命令末尾带 --autostart")

del sys.frozen
sys.executable = "/usr/bin/python3.11"
sys.argv = [os.path.join(ROOT, "app.py")]
src_cmd = autostart.expected_command()
check(src_cmd.startswith('"'),
      "源码版：解释器路径带引号", src_cmd)
check("app.py" in src_cmd and src_cmd.endswith("--autostart"),
      "源码版：带 app.py 路径与 --autostart")
check(os.path.isabs(src_cmd.split('"')[3]),
      "源码版：入口是绝对路径（开机时 cwd 是 system32）")

# 还原
if _had_frozen:
    sys.frozen = True
else:
    sys.executable = _old_exe
sys.executable = _old_exe
sys.argv = _old_argv


# --------------------------------------------------------------------------- #
# 3. enable / disable / 回读
# --------------------------------------------------------------------------- #
print("\n== 3. 写入与回读 ==")
sys.frozen = True
sys.executable = FROZEN_EXE
CMD = autostart.expected_command()

reg = FakeReg()
ok, detail = autostart.enable(reg)
check(ok, "enable 成功", detail)
check(reg.run.get("VivoPodsCC") == CMD, "Run 键里就是当前命令")
check(autostart.state(reg) == autostart.STATE_OK, "state == ok")

# Run 键不存在时也要能建出来（被策略清理过的情况）
reg2 = FakeReg()
reg2.run_exists = False
ok2, _ = autostart.enable(reg2)
check(ok2 and reg2.run.get("VivoPodsCC") == CMD,
      "Run 键不存在时用 CreateKeyEx 补出来（旧实现这里会抛异常）")

# 写入被安全软件拒绝：必须明确失败，而不是静默
reg3 = FakeReg()
reg3.deny_sets = True
ok3, detail3 = autostart.enable(reg3)
check(not ok3 and "失败" in detail3, "写入被拒绝时返回失败", detail3)
check(autostart.state(reg3) == autostart.STATE_OFF, "失败后状态仍是 off")

# 关闭
ok4, _ = autostart.disable(reg)
check(ok4 and "VivoPodsCC" not in reg.run, "disable 删除 Run 值")
check(autostart.state(reg) == autostart.STATE_OFF, "disable 后 state == off")
ok5, _ = autostart.disable(FakeReg())  # 本来就没开
check(ok5, "没开过时 disable 也算成功（不报错打扰用户）")


# --------------------------------------------------------------------------- #
# 4. 四态判定
# --------------------------------------------------------------------------- #
print("\n== 4. 状态判定 ==")
r = FakeReg()
check(autostart.state(r) == autostart.STATE_OFF, "空注册表 → off")

r.run["VivoPodsCC"] = CMD
check(autostart.state(r) == autostart.STATE_OK, "命令一致 → ok")

r.run["VivoPodsCC"] = r"C:\Old\VivoPodsCC.exe"  # v3.37 写进去的无引号旧值
check(autostart.state(r) == autostart.STATE_MOVED,
      "旧路径（换目录后会「亮着勾但不启动」）→ moved")

r.run["VivoPodsCC"] = CMD
r.approved["VivoPodsCC"] = b"\x03\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"
check(autostart.state(r) == autostart.STATE_BLOCKED,
      "StartupApproved 里 0x03 → blocked")
r.approved["VivoPodsCC"] = b"\x02\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"
check(autostart.state(r) == autostart.STATE_BLOCKED, "0x02（带时间戳）也算禁用")
r.approved["VivoPodsCC"] = b"\x0a\x00\x00\x00"
check(autostart.state(r) == autostart.STATE_OK, "0x0A（启用）不算禁用")

check(len({autostart.status_text(s) for s in
           (autostart.STATE_OFF, autostart.STATE_OK,
            autostart.STATE_MOVED, autostart.STATE_BLOCKED)}) == 4,
      "四种状态各有独立文案")


# --------------------------------------------------------------------------- #
# 5. repair
# --------------------------------------------------------------------------- #
print("\n== 5. 启动自检 ==")
r = FakeReg()
changed, detail = autostart.repair(r)
check(not changed and autostart.state(r) == autostart.STATE_OFF,
      "没开过 → 不替用户打开（不写注册表）", detail)

r.run["VivoPodsCC"] = r"C:\Old\VivoPodsCC.exe"
changed, detail = autostart.repair(r)
check(changed and r.run.get("VivoPodsCC") == CMD,
      "旧路径 → 自动改写为当前 exe", detail)
check(autostart.state(r) == autostart.STATE_OK, "改写后 state == ok")

r.approved["VivoPodsCC"] = b"\x03\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"
changed, detail = autostart.repair(r)
check(changed and "VivoPodsCC" not in r.approved,
      "被启动项管理禁用 → 清掉标记", detail)
check(autostart.state(r) == autostart.STATE_OK, "清标记后回到 ok")

changed, detail = autostart.repair(r)
check(not changed, "一切正常时不重复写注册表", detail)


# --------------------------------------------------------------------------- #
# 6. StartupApproved 的双向清理
# --------------------------------------------------------------------------- #
print("\n== 6. 禁用标记清理 ==")
r = FakeReg()
r.approved["VivoPodsCC"] = b"\x03\x00\x00\x00"
ok, _ = autostart.enable(r)
check(ok and "VivoPodsCC" not in r.approved,
      "enable 会顺手清掉旧禁用标记（否则重写 Run 键也不启动）")

r = FakeReg()
r.run["VivoPodsCC"] = CMD
r.approved["VivoPodsCC"] = b"\x03\x00\x00\x00"
ok, _ = autostart.disable(r)
check(ok and not r.run and not r.approved,
      "disable 连禁用标记一起清（避免以后重开被按住）")


# --------------------------------------------------------------------------- #
# 7. tray 接线
# --------------------------------------------------------------------------- #
print("\n== 7. 托盘菜单 ==")
tray_src = read("ui/tray.py")
check("_autostart_enabled" not in tray_src,
      "旧的「值存在就算开启」判断已删除")
check("autostart.enable()" in tray_src and "autostart.disable()" in tray_src,
      "菜单切换走 autostart.enable / disable")
check("self._autostart_state == autostart.STATE_OK" in tray_src,
      "勾选状态改看 state == ok")
check("setChecked(self._autostart_state == autostart.STATE_OK)" in tray_src,
      "构建菜单时按 ok 态决定勾选")
check("status_text" in tray_src, "异常状态在菜单里给一行灰字说明")
check("showMessage" in tray_src and "开机自启动设置失败" in tray_src,
      "失败时弹托盘提示（不再静默）")
check("self._refresh_autostart_ui(autostart.state())" in tray_src,
      "无论成败都按真实状态刷新勾选（失败即撤回）")

from PySide6.QtWidgets import QApplication  # noqa: E402

_qt = QApplication.instance() or QApplication([])
from ui import tray as tray_mod  # noqa: E402

check(tray_mod.autostart is autostart, "tray 直接引用同一个 autostart 模块")
check(autostart.state() == autostart.STATE_OFF,
      "非 Windows 上 state() 恒为 off（不 import winreg、不炸）")


# --------------------------------------------------------------------------- #
# 8. app 接线：--autostart 静默驻留
# --------------------------------------------------------------------------- #
print("\n== 8. 开机静默 ==")
app_src = read("app.py")
check("autostart.launched_at_boot(argv)" in app_src,
      "app 解析 --autostart")
check("self._repair_autostart()" in app_src, "启动时自检注册表")
check("if self.boot_launch:" in app_src, "开机那次不弹面板")
check("self._auto_log(\"开机自启\"", "开机静默驻留有日志可查")
check(autostart.launched_at_boot(["app.exe", "--autostart"]),
      "launched_at_boot 识别 --autostart")
check(not autostart.launched_at_boot(["app.exe", "--demo"]),
      "普通启动不误判为开机自启")
check(not autostart.launched_at_boot(["app.exe", "--autostart=0"]),
      "带值的形式不误判")

# 开机自启 + 没有记忆设备 → 不弹浮窗（源码分支顺序）
fb = app_src.split("def _bootstrap_fallback", 1)[1].split("def _on_auto_connected", 1)[0]
check("if self.boot_launch:" in fb and fb.index("if self.boot_launch:") < fb.index("self.flyout.show_flyout()"),
      "未记忆设备时开机那次直接 return，不走到 show_flyout")
check("show_flyout" in fb, "非开机启动仍保留引导浮窗")

ac = app_src.split("def _on_auto_connected", 1)[1].split("def _on_auto_snapshot", 1)[0]
check("self.boot_launch and not self._boot_shown" in ac,
      "开机后首次自动接管不弹，后续照常")


# --------------------------------------------------------------------------- #
print("\n" + "=" * 60)
if FAILS:
    print(f"{len(FAILS)} 项失败：")
    for f in FAILS:
        print("  -", f)
    sys.exit(1)
print("全部通过（v3.38 开机自启动修复）")
