#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v3.15 离线验证：面板**退出淡出时降到任务栏之下**（z-order）。

用户诉求：点击托盘图标时，面板的弹出/退出动画盖在任务栏上方；
        退出淡出阶段任务栏应覆盖在面板上方。

⚠️ 沙箱是 Linux：**无 Windows、无任务栏**，z-order 的真实行为
   （SetWindowPos 生效、Shell_TrayWnd 被提到最前）**无法离线验证**。
   本脚本只做「静态 / 桩」验证：
     - ui/zorder.py 存在且 API 完整、ctypes 类型已显式声明；
     - flyout 在 show/hide 的正确时机调用 popup / sink / restore；
     - 日志路径为 %LOCALAPPDATA%\\VivoPodsCC\\zorder.log；
     - 非 Windows 下所有调用安全降级（不抛异常、不写坏日志）。
   真机请查看 zorder.log 核对 SetWindowPos 的返回值 / GetLastError。
"""
from __future__ import annotations
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import zorder as Z  # noqa: E402
from ui import flyout as FL  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402
from vivo.controller import EarbudController  # noqa: E402

app = QApplication([])
st = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC", "verify_v315")
st.setValue("follow_win_a", False)
st.setValue("collapsed", False)

FAILED = []


def check(name, cond, extra=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name}{('  ' + extra) if extra else ''}")
    if not cond:
        FAILED.append(name)


zsrc = open(os.path.join(BASE, "ui/zorder.py"), encoding="utf-8").read()
flysrc = open(os.path.join(BASE, "ui/flyout.py"), encoding="utf-8").read()

print("==== zorder 模块 API ====")
for fn in ("find_tray_hwnd", "panel_popup_topmost", "sink_below_taskbar",
           "raise_tray_topmost", "panel_is_topmost", "log", "log_path",
           "log_state"):
    check(f"zorder.{fn} 存在", callable(getattr(Z, fn, None)))

print("\n==== 任务栏句柄 / 常量 ====")
check("Shell_TrayWnd 类名正确", Z.TRAY_CLASS == "Shell_TrayWnd")
check("HWND_TOPMOST == -1", Z.HWND_TOPMOST == -1)
check("HWND_NOTOPMOST == -2", Z.HWND_NOTOPMOST == -2)
check("SWP_NOMOVE|SWP_NOSIZE|SWP_NOACTIVATE 组合正确",
      Z.SWP_NOMOVE == 0x0002 and Z.SWP_NOSIZE == 0x0001
      and Z.SWP_NOACTIVATE == 0x0010)
check("FindWindowW 源码含 Shell_TrayWnd 调用", "FindWindowW" in zsrc)

print("\n==== ctypes 类型全部显式声明（防句柄截断） ====")
check("FindWindowW.restype 已声明", "FindWindowW.restype" in zsrc)
check("SetWindowPos.argtypes 已声明", "SetWindowPos.argtypes" in zsrc)
check("SetWindowPos.restype 已声明", "SetWindowPos.restype" in zsrc)
check("句柄用 c_void_p / wintypes.HWND（非默认 c_int）",
      "c_void_p" in zsrc and "wintypes.HWND" in zsrc
      and "wintypes.UINT" in zsrc)
check("LONG_PTR 用 c_ssize_t（64 位）", "c_ssize_t" in zsrc)

print("\n==== 退出阶段：面板沉到任务栏之下 ====")
check("sink_below_taskbar：先摘面板 topmost",
      "HWND_NOTOPMOST" in zsrc and "panel-notopmost" in zsrc)
check("sink_below_taskbar：任务栏提到最前（tray-topmost + HWND_TOPMOST）",
      "tray-topmost" in zsrc and "HWND_TOPMOST" in zsrc)
check("sink_below_taskbar：面板显式插到任务栏之后（panel-below-tray）",
      "panel-below-tray" in zsrc)
check("find_tray_hwnd 失败时仍摘 topmost（else 分支）",
      "未找到 Shell_TrayWnd" in zsrc)

print("\n==== flyout 接入时机 ====")
check("hide_flyout 在淡出前调用 _sink_below_taskbar",
      "self._sink_below_taskbar()" in flysrc)
check("show_flyout 调用 _popup_topmost（弹出阶段置顶）",
      "self._popup_topmost()" in flysrc)
check("v3.16：收起路径**不再**调用 restore/HWND_TOPMOST 提升面板",
      "zorder.restore_panel_topmost(" not in flysrc
      and "self._restore_topmost(" not in flysrc)
check("v3.16：_safe_hide 真正 hide() 并复位 opacity=1",
      "self.hide()" in flysrc and "setOpacity(1.0)" in flysrc)
check("v3.16：hide 后对任务栏补一次置顶（_raise_tray_topmost）",
      "self._raise_tray_topmost()" in flysrc)
check("淡出用窗口级 windowOpacity 动画（v3.18：不再靠 QGraphicsOpacityEffect 离屏重绘）",
      "QGraphicsOpacityEffect" in flysrc and 'b"windowOpacity"' in flysrc)
check("flyout import zorder", "from . import zorder" in flysrc
      or "import zorder" in flysrc)

print("\n==== 日志路径 ====")
check("日志名 zorder.log", "zorder.log" in zsrc)
check("日志目录 %LOCALAPPDATA%/VivoPodsCC",
      'os.path.join(base, "VivoPodsCC")' in zsrc)
check("log_path() 指向 zorder.log", Z.log_path().endswith("zorder.log"))
check("每次 SetWindowPos 记录 ret/GetLastError",
      "GetLastError" in zsrc and '"ret"' in zsrc)

print("\n==== 非 Windows 安全降级（桩） ====")
check("find_tray_hwnd 非 Windows 返回 0", Z.find_tray_hwnd() == 0)
r1 = Z.sink_below_taskbar(0)
r2 = Z.panel_popup_topmost(0)
r3 = Z.raise_tray_topmost()
check("sink_below_taskbar 非 Windows 不抛异常", isinstance(r1, dict))
check("非 Windows 步骤标记 skipped=non-windows",
      all(s.get("skipped") == "non-windows" for s in r1["steps"]))
check("panel_popup_topmost 非 Windows 不抛异常", isinstance(r2, dict))
check("raise_tray_topmost 非 Windows 不抛异常", isinstance(r3, dict))
check("非 Windows 不报 topmost", Z.panel_is_topmost(0) is False)

print("\n==== 真实 FlyoutWindow 上调用不崩 ====")
ctrl = EarbudController()
win = FlyoutWindow(ctrl, st)
win.resize(372, 540)
win.show()
ctrl.connect_demo()
app.processEvents()
try:
    win.show_flyout(source="tray_click")
    app.processEvents()
    win.hide_flyout(source="tray_click")
    app.processEvents()
    ok = True
    err = ""
except Exception as exc:  # noqa: BLE001
    ok = False
    err = repr(exc)
check("show→hide 全流程在非 Windows 不抛异常", ok, err)
check("面板有 _panel_hwnd / _popup_topmost / _sink_below_taskbar / _raise_tray_topmost",
      all(hasattr(win, m) for m in
          ("_panel_hwnd", "_popup_topmost", "_sink_below_taskbar", "_raise_tray_topmost")))
check("v3.16：面板**不再**有 _restore_topmost", not hasattr(win, "_restore_topmost"))
win._opacity.setOpacity(0.0)
win._safe_hide()
app.processEvents()
check("v3.16：收起后 opacity 复位为 1.0（非 Windows 也生效）",
      abs(float(win._opacity.opacity()) - 1.0) < 1e-6)

print()
if FAILED:
    print("FAILED:", FAILED)
    sys.exit(1)
print("ALL PASS")
