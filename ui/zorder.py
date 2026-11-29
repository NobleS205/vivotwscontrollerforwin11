"""z-order 层级控制：让面板在「退出淡出」时降到任务栏之下（v3.15 / v3.16）。

用户反馈（v3.15 复测）：
    弹出时「任务栏在上」已符合预期，但**收回时任务栏又被压到下方**。
成因：
    收起路径里 `restore_panel_topmost()` 把面板重新设为 `HWND_TOPMOST`。
    任务栏此刻也是 topmost；对一个 topmost 窗口设 `HWND_TOPMOST` 会把它
    插到**已存在的 topmost 组的最上方** → 面板又跑到任务栏之上。

v3.16 修法（收起序列，全程不再把面板提到任务栏之上）：
    1. `sink_below_taskbar()`  淡出**开始前**：摘掉面板 topmost + 任务栏提到最前
                               + 面板显式插到任务栏「之后（下方）」；
    2. 淡出动画（flyout 里做 opacity / 几何）；
    3. `hide()`                真正隐藏窗口（否则留下 topmost 空窗压住任务栏、
                               并拦截托盘悬停）；
    4. `raise_tray_topmost()`  hide() **之后**再补一次任务栏置顶，确保它最前。
    置顶只在**下次弹出**时由 `panel_popup_topmost()` 完成（移除收起路径的 restore）。

⚠️ 沙箱为 Linux：**无 Windows、无任务栏，本模块逻辑无法离线验证**，
    仅能静态/桩验证。真机请查看日志 `%LOCALAPPDATA%\\VivoPodsCC\\zorder.log`：
    记录 sink / popup / raise-tray 的**调用时机**、面板可见性、opacity、
    是否 topmost、`hide()` 是否真的执行、以及每个 SetWindowPos 的
    调用与返回值（成功/失败 + GetLastError）。
"""

from __future__ import annotations

import ctypes
import os
import sys

IS_WINDOWS = sys.platform == "win32"

# --- Win32 常量 --------------------------------------------------------- #
TRAY_CLASS = "Shell_TrayWnd"          # 任务栏窗口类名
HWND_TOPMOST = -1                     # hWndInsertAfter（置于所有非置顶窗口之上）
HWND_NOTOPMOST = -2                   # hWndInsertAfter（撤出置顶层）
HWND_TOP = 0                          # hWndInsertAfter（放到最前，但**不越过** topmost 窗口）
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008

# 组合标志：只改 z-order，不动位置 / 大小 / 激活态
_FLAGS_ZONLY = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE


# --- 日志 --------------------------------------------------------------- #
def _log_path() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "VivoPodsCC")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        return os.path.join(base, "VivoPodsCC_zorder.log")
    return os.path.join(d, "zorder.log")


def log(msg: str) -> None:
    """追加一行到 zorder.log（失败静默，绝不影响主流程）。"""
    try:
        from datetime import datetime
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(_log_path(), "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except Exception:
        pass


def log_path() -> str:
    """当前 z-order 日志路径（供 README / 真机核对）。"""
    return _log_path()


def log_state(tag: str, panel_hwnd, **fields) -> None:
    """记录一次 z-order 状态快照（需求 7）。

    字段示例：visible=..., opacity=..., topmost=..., hidden=True/False,
              source=tray-click ...
    """
    try:
        h = int(panel_hwnd) if panel_hwnd else 0
    except Exception:
        h = 0
    parts = " ".join(f"{k}={v}" for k, v in fields.items())
    log(f"{tag} panel=0x{h:X} {parts}".rstrip())


# --- ctypes 绑定（全部显式声明 argtypes / restype）---------------------- #
_user32 = None
if IS_WINDOWS:
    from ctypes import wintypes  # noqa: WPS433

    _user32 = ctypes.WinDLL("user32", use_last_error=True)

    # ⚠️ 句柄一律 c_void_p（wintypes.HWND 即 c_void_p），64 位安全，
    #    绝不使用默认 c_int，否则句柄被截断（我们被这个坑过多次）。
    _user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    _user32.FindWindowW.restype = wintypes.HWND

    _user32.SetWindowPos.argtypes = [
        wintypes.HWND,      # hWnd
        wintypes.HWND,      # hWndInsertAfter（c_void_p，可传 -1 / -2 / 0 / 句柄）
        ctypes.c_int,       # X
        ctypes.c_int,       # Y
        ctypes.c_int,       # cx
        ctypes.c_int,       # cy
        wintypes.UINT,      # uFlags
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL

    _user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t  # LONG_PTR（64 位）

    _user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.GetWindowLongW.restype = ctypes.c_long


# --- 基础查询 ----------------------------------------------------------- #
def find_tray_hwnd() -> int:
    """取任务栏窗口句柄（`Shell_TrayWnd`）。找不到返回 0。"""
    if not IS_WINDOWS:
        return 0
    try:
        h = _user32.FindWindowW(TRAY_CLASS, None)
        return int(h) if h else 0
    except Exception:
        return 0


def _exstyle(hwnd) -> int:
    """读窗口扩展样式（GWL_EXSTYLE）。非 Windows / 失败返回 0。"""
    if not IS_WINDOWS or not hwnd:
        return 0
    try:
        h = ctypes.c_void_p(int(hwnd))
        try:
            return int(_user32.GetWindowLongPtrW(h, GWL_EXSTYLE))
        except Exception:
            return int(_user32.GetWindowLongW(h, GWL_EXSTYLE))
    except Exception:
        return 0


def panel_is_topmost(hwnd) -> bool:
    """面板当前是否带 `WS_EX_TOPMOST`。"""
    return bool(_exstyle(hwnd) & WS_EX_TOPMOST)


# --- 单次 SetWindowPos（带日志字段）------------------------------------ #
def _setpos(hwnd, insert_after, stage: str) -> dict:
    info = {
        "stage": stage,
        "hwnd": int(hwnd) if hwnd else 0,
        "after": int(insert_after),
        "flags": f"0x{_FLAGS_ZONLY:04X}",
    }
    if not IS_WINDOWS:
        info["ok"] = None
        info["skipped"] = "non-windows"
        return info
    if not hwnd:
        info["ok"] = False
        info["skipped"] = "no-hwnd"
        return info
    try:
        rv = _user32.SetWindowPos(
            ctypes.c_void_p(int(hwnd)),
            ctypes.c_void_p(int(insert_after)),
            0, 0, 0, 0, _FLAGS_ZONLY,
        )
        info["ok"] = bool(rv)
        info["ret"] = int(rv)
        if not rv:
            info["error"] = int(ctypes.get_last_error())
    except Exception as exc:
        info["ok"] = False
        info["error"] = repr(exc)
    return info


def _fmt(info: dict) -> str:
    after = info.get("after")
    if after == HWND_TOPMOST:
        where = "HWND_TOPMOST"
    elif after == HWND_NOTOPMOST:
        where = "HWND_NOTOPMOST"
    elif after == HWND_TOP:
        where = "HWND_TOP"
    else:
        where = f"hwnd=0x{after:X}" if after else "hwnd=None"
    s = (f"SetWindowPos({info.get('stage')}) hwnd=0x{info.get('hwnd', 0):X} "
         f"after={where} flags={info.get('flags')} "
         f"ret={info.get('ret', '-')} ok={info.get('ok')}")
    if info.get("error") is not None:
        s += f" GetLastError={info['error']}"
    if info.get("skipped"):
        s += f" skipped={info['skipped']}"
    return s


# --- 对外：语义化操作 --------------------------------------------------- #
def panel_popup_topmost(panel_hwnd) -> dict:
    """弹出阶段：把面板临时置顶（可见于其它窗口之上，但不与任务栏矩形重叠）。

    这是**唯一**会让面板位于任务栏之上的时机；收起路径不再调用。
    """
    before = panel_is_topmost(panel_hwnd)
    step = _setpos(panel_hwnd, HWND_TOPMOST, "panel-popup-topmost")
    log(f"POPUP panel=0x{int(panel_hwnd) if panel_hwnd else 0:X} "
        f"topmost_before={before} | {_fmt(step)}")
    return {"action": "popup", "panel": int(panel_hwnd) if panel_hwnd else 0,
            "topmost_before": before, "steps": [step]}


def sink_below_taskbar(panel_hwnd) -> dict:
    """退出/淡出**开始前**：把面板降到任务栏**之下**。

    a. 摘掉面板 topmost；b. 任务栏提到最前；c. 面板显式插到任务栏之后。
    任一步失败都会写进日志（含 GetLastError），不影响主流程。
    """
    tray = find_tray_hwnd()
    before = panel_is_topmost(panel_hwnd)
    steps = [_setpos(panel_hwnd, HWND_NOTOPMOST, "panel-notopmost")]
    if tray:
        steps.append(_setpos(tray, HWND_TOPMOST, "tray-topmost"))
        steps.append(_setpos(panel_hwnd, tray, "panel-below-tray"))
    else:
        log("SINK 未找到 Shell_TrayWnd，仅摘除面板 topmost")
    after = panel_is_topmost(panel_hwnd)
    log(f"SINK panel=0x{int(panel_hwnd) if panel_hwnd else 0:X} "
        f"tray=0x{tray:X} topmost_before={before} topmost_after={after} | "
        + " | ".join(_fmt(s) for s in steps))
    return {"action": "sink", "panel": int(panel_hwnd) if panel_hwnd else 0,
            "tray": tray, "topmost_before": before, "topmost_after": after,
            "steps": steps}


def raise_tray_topmost() -> dict:
    """`hide()` **之后**补一次任务栏置顶，确保任务栏在最前（v3.16 需求 5）。

    只对**任务栏**操作，绝不再动面板的 z-order —— 这才是「任务栏盖在面板上方」
    在收起结束后的最终态。
    """
    tray = find_tray_hwnd()
    info = {"action": "raise-tray", "tray": tray, "steps": []}
    if not IS_WINDOWS:
        info["skipped"] = "non-windows"
        return info
    if not tray:
        info["skipped"] = "no-tray"
        log("RAISE-TRAY 未找到 Shell_TrayWnd")
        return info
    step = _setpos(tray, HWND_TOPMOST, "tray-topmost-after-hide")
    info["steps"].append(step)
    log(f"RAISE-TRAY tray=0x{tray:X} | {_fmt(step)}")
    return info
