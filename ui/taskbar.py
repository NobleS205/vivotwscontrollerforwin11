"""
Windows 任务栏 / 托盘集成。

═══════════════════════════════════════════════════════════════════════════
⚠️ v3.11 重大变更（任务 C：修复「面板自己弹出来」）
    历史版本为「悬停弹出」实现过三类**基于光标位置的自动触发**：
        * v3.9 `TaskbarWatcher`：光标停留在任务栏条内 N 个 tick → 判为悬停；
        * v3.9 `TaskbarWatcher` 一级：`TB_GETITEMRECT` 命中按钮矩形 → 悬停；
        * v3.10 `TrayNotifyWatcher`：悬停托盘图标 → 悬停。
    真机实测：Edge 全屏看视频时任务栏会隐藏、鼠标下移使其浮现，被误判成
    「用户要弹面板」→ 面板在**很多场景自己弹出来**。

    **v3.11 起，上述所有悬停 / 启发式自动触发已全部删除（不留降级版本）。**
    现在**唯一的自动触发入口 = 用户点击托盘图标**（见 `ui/tray.py`
    `_on_activated`）；`Ctrl+Alt+V` 热键为**显式人工操作**，不算自动触发。
    每次面板弹出 / 收回都会在 `%LOCALAPPDATA%\\VivoPodsCC\\taskbar.log`
    记录 `PANEL[show|hide] source=... time=... visible_toplevels=...`，便于
    万一还有漏网触发时直接定位。

    本模块现仅保留：EXSTYLE 兜底工具（`apply_taskbar_exstyle`，供需要时
    手动把窗口放进任务栏——v3.11 默认**不再调用**）、托盘提权
    （`NotifyIconSettings.IsPromoted`，与窗口标志无关）、以及一个 ctypes 安全
    的可见顶层窗口计数器（给弹出日志用）。

ctypes 规范（血泪教训）
    历史上两次翻车都源于**未声明返回类型**：
      * `SetWindowsHookEx` 句柄被截断为 32 位 → `restype = c_void_p`；
      * `c_int` 溢出导致 DWM 参数错误 → 4 字节参数按无符号 `c_uint` 传。
    因此本模块**所有**返回句柄 / 指针 / 长整型的 API 都显式声明
    `restype` / `argtypes`：句柄 / 指针 → `c_void_p`（64 位安全）；
    `WPARAM` → `c_size_t`，`LPARAM` / `LRESULT` → `c_ssize_t`；
    `Get/SetWindowLongPtrW` → `c_ssize_t`（**64 位！**）。
"""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes

from PySide6.QtCore import QObject, QTimer, Signal

IS_WINDOWS = sys.platform == "win32"

CLS_TRAY = "Shell_TrayWnd"
CLS_TRAY_NOTIFY = "TrayNotifyWnd"


GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080   # 有它 → **不进**任务栏
WS_EX_APPWINDOW = 0x00040000    # 有它 → 强制进任务栏

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020





def _log_path() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "VivoPodsCC")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        return os.path.join(base, "VivoPodsCC_taskbar.log")
    return os.path.join(d, "taskbar.log")


def log(msg: str) -> None:
    """追加一行到 taskbar.log（失败静默，绝不影响主流程）。"""
    try:
        from datetime import datetime
        ts = datetime.now().strftime("%H:%M:%S")
        with open(_log_path(), "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except Exception:
        pass


def count_visible_toplevels() -> int:
    """统计当前可见的顶层窗口数量（供弹出日志用）。
    仅在 Windows 上真实统计；其它平台返回 -1（离线桩友好）。
    """
    if not IS_WINDOWS:
        return -1
    try:
        u = _User32()
        from ctypes import c_int, c_void_p
        u.u32.EnumWindows.restype = c_int
        count = [0]

        @ctypes.WINFUNCTYPE(c_int, c_void_p, c_void_p)
        def _cb(hwnd, lparam):
            if u.u32.IsWindowVisible(hwnd):
                count[0] += 1
            return 1

        u.u32.EnumWindows(_cb, None)
        return count[0]
    except Exception:
        return -1


def log_panel_event(action: str, source: str = "other",
                    visible_toplevels: int | None = None,
                    reason: str = "") -> None:
    """结构化记录一次面板 show/hide，便于定位「漏网的自动弹出」。
    action = show | hide；source = tray_click | hotkey | win-a-follow | other；
    附带可见顶层窗口数，用于复盘误弹出场景（如全屏视频/Edge）。
    """
    try:
        from datetime import datetime
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        v = visible_toplevels
        if v is None:
            v = count_visible_toplevels()
        line = f"PANEL[{action}] source={source} time={ts}"
        line += f" visible_toplevels={v}"
        if reason:
            line += f" reason={reason}"
        log(line)
    except Exception:
        pass


# 任务 1a：强制窗口进任务栏（EXSTYLE 修正）
# ═══════════════════════════════════════════════════════════════════════════
def apply_taskbar_exstyle(hwnd, _u=None) -> dict:
    """确保顶级窗口出现在 Windows 任务栏。

    做法（任务 1a）：
      * `GetWindowLongPtrW(hwnd, GWL_EXSTYLE)` 读扩展样式；
      * 清掉 `WS_EX_TOOLWINDOW`(0x80)（有它就不进任务栏）；
      * 加上 `WS_EX_APPWINDOW`(0x40000)（强制进任务栏）；
      * `SetWindowLongPtrW` 写回；
      * `SetWindowPos(..., SWP_FRAMECHANGED)` 让改动立即生效。

    ⚠️ 类型：`Get/SetWindowLongPtrW` 的 LONG_PTR 必须 64 位（`c_ssize_t`），
    绝不能用默认 `c_int`，否则 64 位句柄/样式会被截断。

    返回一个诊断 dict（会写进日志，便于真机定位）。
    """
    info: dict = {"hwnd": int(hwnd) if hwnd else 0}
    if not IS_WINDOWS and _u is None:
        info["skipped"] = "non-windows"
        return info
    if not hwnd:
        info["skipped"] = "no-hwnd"
        return info
    try:
        u = _u if _u is not None else ctypes.WinDLL("user32", use_last_error=True)
        # 仅在自建真实 DLL 时绑定 ctypes 声明（注入的桩自带行为，不重复声明）
        if _u is None:
            u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
            u.GetWindowLongPtrW.restype = ctypes.c_ssize_t          # LONG_PTR = 64 位
            u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int,
                                            ctypes.c_ssize_t]
            u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
            u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       wintypes.UINT]
            u.SetWindowPos.restype = wintypes.BOOL
            u.IsWindowVisible.argtypes = [wintypes.HWND]
            u.IsWindowVisible.restype = wintypes.BOOL

        h = wintypes.HWND(int(hwnd))
        before = u.GetWindowLongPtrW(h, GWL_EXSTYLE).value
        info["exstyle_before"] = f"0x{before & 0xFFFFFFFF:08X}"
        info["had_toolwindow"] = bool(before & WS_EX_TOOLWINDOW)

        after = (before & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW
        if after != before:
            u.SetWindowLongPtrW(h, GWL_EXSTYLE, ctypes.c_ssize_t(after))
        # 让样式改动立刻生效（framechanged）
        u.SetWindowPos(h, None, 0, 0, 0, 0,
                       SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER
                       | SWP_NOACTIVATE | SWP_FRAMECHANGED)

        now = u.GetWindowLongPtrW(h, GWL_EXSTYLE).value
        info["exstyle_after"] = f"0x{now & 0xFFFFFFFF:08X}"
        info["has_toolwindow"] = bool(now & WS_EX_TOOLWINDOW)
        info["has_appwindow"] = bool(now & WS_EX_APPWINDOW)
        info["visible"] = bool(u.IsWindowVisible(h))
        info["ok"] = (not info["has_toolwindow"]) and info["has_appwindow"]
    except Exception as exc:
        info["error"] = repr(exc)
    return info





class _User32:
    """显式声明了 restype / argtypes 的 user32 / kernel32 绑定（仅 Windows）。

    ⚠️ 句柄一律 `c_void_p`（64 位安全）；`SendMessage` 的 WPARAM 用 `c_size_t`、
    LPARAM 与返回值 LRESULT 用 `c_ssize_t`，避免 `c_int` 截断。
    """

    def __init__(self) -> None:
        self.u32 = ctypes.WinDLL("user32", use_last_error=True)
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u, k = self.u32, self.k32

        u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        u.FindWindowW.restype = wintypes.HWND
        u.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND,
                                    wintypes.LPCWSTR, wintypes.LPCWSTR]
        u.FindWindowExW.restype = wintypes.HWND

        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetClassNameW.restype = ctypes.c_int

        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                               ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD

        u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                   ctypes.c_size_t, ctypes.c_ssize_t]
        u.SendMessageW.restype = ctypes.c_ssize_t

        u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u.GetCursorPos.restype = wintypes.BOOL

        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.GetWindowRect.restype = wintypes.BOOL

        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.IsWindowVisible.restype = wintypes.BOOL

        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowTextW.restype = ctypes.c_int

        u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int,
                                        ctypes.c_ssize_t]
        u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wintypes.UINT]
        u.SetWindowPos.restype = wintypes.BOOL

        # EnumWindows：用于二级兜底扫描气泡窗口
        self.WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND,
                                              wintypes.LPARAM)
        u.EnumWindows.argtypes = [self.WNDENUMPROC, wintypes.LPARAM]
        u.EnumWindows.restype = wintypes.BOOL
        u.EnumChildWindows.argtypes = [wintypes.HWND, self.WNDENUMPROC,
                                       wintypes.LPARAM]
        u.EnumChildWindows.restype = wintypes.BOOL

        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL

        k.VirtualAllocEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                                     ctypes.c_size_t, wintypes.DWORD,
                                     wintypes.DWORD]
        k.VirtualAllocEx.restype = ctypes.c_void_p
        k.VirtualFreeEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                                    ctypes.c_size_t, wintypes.DWORD]
        k.VirtualFreeEx.restype = wintypes.BOOL

        k.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                                        ctypes.c_void_p, ctypes.c_size_t,
                                        ctypes.POINTER(ctypes.c_size_t)]
        k.ReadProcessMemory.restype = wintypes.BOOL


# ═══════════════════════════════════════════════════════════════════════════
# 任务 C（v3.10）：把托盘图标从「隐藏的图标」溢出弹层提到任务栏托盘区**直显**
# ═══════════════════════════════════════════════════════════════════════════
#
# ⚠️ 诚实标注：这是**修改 Windows 的托盘显示配置**。Windows 把「哪些托盘图标
#    直显在任务栏 / 哪些收进溢出弹层」记录在
#        HKCU\Control Panel\NotifyIconSettings\<键名>
#    其中 `IsPromoted`(DWORD)=1 表示直显。本模块按 `ExecutablePath` 匹配本程序
#    的项并写 `IsPromoted=1`；关闭时置 0（**可逆**）。用户自己在
#    「设置 → 个性化 → 任务栏 → 其他系统托盘图标」里也能改回来。
#    该行为**无法在 Linux 沙箱验证**，属启发式，需 Windows 11 真机确认。

NOTIFY_SETTINGS_SUBKEY = r"Control Panel\NotifyIconSettings"
_PROMOTE_VALUE = "IsPromoted"
NIC_CHECK_INTERVAL_MS = 500     # 轮询注册表项出现的间隔
NIC_MAX_WAIT_MS = 12000         # 最多等 12s（Explorer 建立记录有延迟）


def _notify_settings_root():
    """返回 NotifyIconSettings 的 (HKEY, 子键路径)；非 Windows 返回 None。"""
    if not IS_WINDOWS:
        return None
    import winreg
    return winreg.HKEY_CURRENT_USER, NOTIFY_SETTINGS_SUBKEY


def _read_dword(key, name):
    import winreg
    try:
        return int(winreg.QueryValueEx(key, name)[0])
    except OSError:
        return None


def find_notify_item_by_exe(exe_path: str):
    """在 NotifyIconSettings 下按 ExecutablePath 找本程序的项。

    返回 (key_name, is_promoted, initial_tooltip) 或 None。
    exe_path 为空时按「进程可执行文件」推断。
    """
    root = _notify_settings_root()
    if root is None:
        return None
    import winreg
    exe_path = (exe_path or "").strip().lower()
    try:
        with winreg.OpenKey(root[0], root[1]) as k:
            n = winreg.QueryInfoKey(k)[0]
            for i in range(n):
                try:
                    name = winreg.EnumKey(k, i)
                except OSError:
                    continue
                try:
                    with winreg.OpenKey(k, name) as sub:
                        ep = ""
                        try:
                            ep = str(winreg.QueryValueEx(sub, "ExecutablePath")[0])
                        except OSError:
                            ep = ""
                        tip = ""
                        try:
                            tip = str(winreg.QueryValueEx(sub,
                                                          "InitialTooltip")[0])
                        except OSError:
                            pass
                        promoted = _read_dword(sub, _PROMOTE_VALUE)
                        if ep and exe_path and ep.strip().lower() == exe_path:
                            return (name, promoted, tip)
                except OSError:
                    continue
    except OSError:
        return None
    return None


def set_promoted(key_name: str, value: int):
    """把指定项的 IsPromoted 写成 value(0/1)；返回 (ok, before, after)。"""
    root = _notify_settings_root()
    if root is None:
        return False, None, None
    import winreg
    try:
        with winreg.OpenKey(root[0], root[1]) as k:
            with winreg.OpenKey(k, key_name, 0, winreg.KEY_ALL_ACCESS) as sub:
                before = _read_dword(sub, _PROMOTE_VALUE)
                winreg.SetValueEx(sub, _PROMOTE_VALUE, 0, winreg.REG_DWORD,
                                  int(value))
                after = _read_dword(sub, _PROMOTE_VALUE)
                return True, before, after
    except OSError as exc:
        log(f"PROMOTE 写入失败 key={key_name} err={exc!r}")
        return False, None, None


def create_notify_item(exe_path: str, tooltip: str = "vivo 耳机控制台"):
    """未找到本程序项时，按 NotifyIconSettings 结构**新建**一项并置 IsPromoted=1。

    字段：ExecutablePath / InitialTooltip / IsPromoted / UID。
    键名用 `exe 路径的稳定哈希` 生成（Explorer 会用 GUID，这里不做强绑定；
    若 Explore 未采用，日志会记录失败原因，用户可手动在系统设置里开启）。
    返回 (key_name, ok)。
    """
    root = _notify_settings_root()
    if root is None:
        return None, False
    import winreg
    import hashlib
    h = hashlib.sha256((exe_path or "vivopodscc").lower().encode()).hexdigest()
    key_name = "{" + f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}" + "}"
    try:
        with winreg.CreateKeyEx(root[0], root[1], 0, winreg.KEY_ALL_ACCESS) as k:
            with winreg.CreateKeyEx(k, key_name, 0, winreg.KEY_ALL_ACCESS) as sub:
                winreg.SetValueEx(sub, "ExecutablePath", 0, winreg.REG_SZ,
                                  exe_path or "")
                winreg.SetValueEx(sub, "InitialTooltip", 0, winreg.REG_SZ, tooltip)
                winreg.SetValueEx(sub, "IsPromoted", 0, winreg.REG_DWORD, 1)
                uid = int(h[:8], 16)
                winreg.SetValueEx(sub, "UID", 0, winreg.REG_DWORD, uid)
        log(f"PROMOTE 新建项 key={key_name} exe={exe_path!r} "
            f"tooltip={tooltip!r} IsPromoted=1 UID={uid}")
        return key_name, True
    except OSError as exc:
        log(f"PROMOTE 新建失败 exe={exe_path!r} err={exc!r}")
        return key_name, False


def apply_tray_promotion(exe_path: str, enable: bool = True,
                         tooltip: str = "vivo 耳机控制台") -> dict:
    """任务 C1：把托盘图标提到任务栏直显（enable=True）/ 收回（False）。

    步骤：按 ExecutablePath 匹配 → 命中就改 IsPromoted；未命中且 enable 就新建。
    全程写日志：匹配到的键名、原 IsPromoted、写入后的值、成功/失败原因。
    """
    info = {"exe": exe_path, "enable": bool(enable)}
    if not IS_WINDOWS:
        info["skipped"] = "non-windows"
        return info
    exe_path = (exe_path or "").strip()
    if not exe_path:
        info["skipped"] = "no-exe-path"
        log("PROMOTE 跳过：未拿到 exe 路径")
        return info
    found = find_notify_item_by_exe(exe_path)
    if found is not None:
        key_name, before, tip = found
        info["key"] = key_name
        info["matched"] = True
        info["before"] = before
        info["tooltip"] = tip
        ok, b2, after = set_promoted(key_name, 1 if enable else 0)
        info["ok"] = bool(ok)
        info["after"] = after
        info["reason"] = "matched-and-written" if ok else "write-failed"
        log(f"PROMOTE {'提权' if enable else '收回'} key={key_name} "
            f"before={before} after={after} ok={ok}")
        return info
    info["matched"] = False
    if not enable:
        info["ok"] = True
        info["reason"] = "not-found-and-disable"
        log("PROMOTE 收回：未找到本程序项，无需处理")
        return info
    key_name, ok = create_notify_item(exe_path, tooltip)
    info["key"] = key_name
    info["ok"] = bool(ok)
    info["after"] = 1 if ok else None
    info["reason"] = "created" if ok else "create-failed"
    return info


def current_exe_path() -> str:
    """返回本程序可执行文件路径（源码运行时为 python.exe，打包后为 exe）。"""
    if getattr(sys, "frozen", False):
        return os.path.abspath(sys.executable)
    return os.path.abspath(sys.executable)


class TrayPromoter(QObject):
    """任务 C1 编排：等托盘图标建立记录后（延迟几秒）执行一次提权。

    ⚠️ Explorer 注册托盘项有延迟，因此按 `NIC_CHECK_INTERVAL_MS` 轮询
    `NotifyIconSettings`，最多等 `NIC_MAX_WAIT_MS`。
    """

    def __init__(self, exe_path: str, tooltip: str, parent=None) -> None:
        super().__init__(parent)
        self._exe = exe_path
        self._tooltip = tooltip
        self._waited = 0
        self._timer = QTimer(self)
        self._timer.setInterval(NIC_CHECK_INTERVAL_MS)
        self._timer.timeout.connect(self._poll)

    def start(self) -> None:
        if not IS_WINDOWS:
            log("TrayPromoter 跳过：非 Windows")
            return
        log(f"TrayPromoter 启动 exe={self._exe!r} tooltip={self._tooltip!r}")
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def _poll(self) -> None:
        self._waited += NIC_CHECK_INTERVAL_MS
        info = apply_tray_promotion(self._exe, True, self._tooltip)
        if info.get("ok") or self._waited >= NIC_MAX_WAIT_MS:
            self._timer.stop()
            log(f"TrayPromoter 结束 waited={self._waited}ms result={info}")


def promo_tooltip() -> str:
    """托盘提权用的提示文字（与托盘 tooltip 保持一致）。"""
    return "vivo 耳机控制台"


def log_tray_state(stage: str, **fields) -> None:
    parts = " ".join(f"{k}={v}" for k, v in fields.items())
    log(f"TRAY[{stage}] {parts}")
