#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v3.11 离线验证：
任务 A：托盘图标 = 左侧 AirPods Pro 成对剪影 + 右侧电量数字 min(左,右)%，实时刷新；
任务 B：点击托盘图标 → 面板从下往上滑入（QPropertyAnimation, ~190ms, ease-out）；
任务 C：所有悬停/启发式自动弹出已删除，唯一自动入口 = 托盘点击；
        面板无自己的任务栏按钮（Qt.Tool）；CC 跟随默认关闭。
⚠️ 沙箱是 Linux：托盘点击 / 任务栏按钮 / 真实弹出动画无法真机验证，
   只验证「离线可验证」部分（契约、常量、纯函数、桩行为）。
"""
from __future__ import annotations
import os, sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtCore import QSettings, QTimer, Qt, QEasingCurve  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import taskbar as T  # noqa: E402
from ui import tray as TR  # noqa: E402
from ui import taskbar_icon as TI  # noqa: E402
from ui.flyout import FlyoutWindow, SLIDE_MS  # noqa: E402
from vivo.controller import EarbudController  # noqa: E402

app = QApplication([])
st = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC", "verify_v311")
st.setValue("follow_win_a", False)
st.setValue("collapsed", False)
st.setValue("dark", True)

FAILED = []

def check(name, cond, extra=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name}{('  ' + extra) if extra else ''}")
    if not cond:
        FAILED.append(name)

print("==== 任务 C：唯一自动入口 = 托盘点击 ====")
check("TaskbarWatcher 已删除", not hasattr(T, "TaskbarWatcher"))
check("TrayNotifyWatcher 已删除", not hasattr(T, "TrayNotifyWatcher"))
check("log_panel_event 可调用", callable(T.log_panel_event))
check("count_visible_toplevels 非 Windows 安全降级",
      T.count_visible_toplevels() in (0, -1))
check("TrayController 无 _on_tray_hovered", not hasattr(TR.TrayController, "_on_tray_hovered"))
check("托盘点击调用 toggle_flyout(source='tray_click')",
      'toggle_flyout(source="tray_click")' in open(os.path.join(BASE, "ui/tray.py"), encoding="utf-8").read())

print("\n==== 任务 C：面板无自己的任务栏按钮（Qt.Tool） ====")
src = open(os.path.join(BASE, "ui/flyout.py"), encoding="utf-8").read()
check("窗口标志含 Qt.Tool（不进任务栏 / 无窗口按钮）",
      "Qt.Window | Qt.FramelessWindowHint" in src
      and "Qt.WindowStaysOnTopHint | Qt.Tool" in src)
# 文档注释里允许提到历史类名；只校验 import 行不含 TaskbarWatcher
fly_import_lines = [ln for ln in open(os.path.join(BASE, "ui/flyout.py"), encoding="utf-8").read().splitlines()
                    if ln.strip().startswith(("from ", "import "))]
check("flyout 不再 import TaskbarWatcher",
      not any("TaskbarWatcher" in ln for ln in fly_import_lines),
      "imports=" + "; ".join(fly_import_lines))

print("\n==== 任务 C：CC 跟随默认关闭 ====")
app_src = open(os.path.join(BASE, "app.py"), encoding="utf-8").read()
check("app.py follow_control_center 默认 False",
      '"follow_control_center", False' in app_src)
tray_src = open(os.path.join(BASE, "ui/tray.py"), encoding="utf-8").read()
check("托盘菜单 follow_control_center 默认 False",
      '"follow_control_center", False' in tray_src)

print("\n==== 任务 A：托盘图标 = 剪影 + 右侧电量 min(左,右) ====")
check("tray_battery_percent = min(左,右)",
      TI.tray_battery_percent(80, 65) == 65 and TI.tray_battery_percent(65, 80) == 65)
check("tray_battery_text 双未知 → '--'", TI.tray_battery_text(-1, -1) == "--")
check("tray_battery_text 单未知取已知",
      TI.tray_battery_text(79, -1) == "79%" and TI.tray_battery_text(-1, 79) == "79%")
icon = TI.build_tray_icon("#FFFFFF", 80, 65)
check("build_tray_icon(left,right) 非空", not icon.isNull())
pm = TI.pods_pair_pixmap(32, "#FFFFFF", 1.0, left=80, right=65)
# v3.13 起托盘图标回归 1:1 方形（电量数字改由 tooltip 兜底）
check("成对剪影位图尺寸合理（1:1 方形）", pm.width() == pm.height())
img = pm.toImage().convertToFormat(QImage.Format_ARGB32)
opaque = sum(1 for x in range(img.width()) for y in range(img.height())
             if img.pixelColor(x, y).alpha() > 0)
check("复合位图有实际像素", opaque > 30, str(opaque))

fly_src = open(os.path.join(BASE, "ui/flyout.py"), encoding="utf-8").read()
check("flyout._on_battery 调用 bud_battery_callback（实时刷新）",
      "bud_battery_callback" in fly_src
      and 'cb2 = getattr(self, "bud_battery_callback", None)' in fly_src)
tray_src2 = open(os.path.join(BASE, "ui/tray.py"), encoding="utf-8").read()
check("tray 绑定 flyout.bud_battery_callback = _on_buds_battery",
      "flyout.bud_battery_callback = self._on_buds_battery" in tray_src2)

print("\n==== 任务 B：滑入动画（QPropertyAnimation, ease-out） ====")
check("SLIDE_MS 在用时长区间（180~320ms）", 180 <= SLIDE_MS <= 320, str(SLIDE_MS))
check("使用 QPropertyAnimation 驱动 geometry",
      "QPropertyAnimation" in fly_src and 'b"geometry"' in fly_src)
check("缓动为 OutQuart（强 ease-out）", "QEasingCurve.OutQuart" in fly_src)
check("show_flyout 调用 _slide_in（任务 B 接入）",
      "self._slide_in(target)" in fly_src)

ctrl = EarbudController()
win = FlyoutWindow(ctrl, st)
win.resize(372, 540)
win.show()
ctrl.connect_demo()
app.processEvents()

win._on_battery(85, False, 65, False, 18, True)
win.show_flyout(source="tray_click")
app.processEvents()
target = win._anchor_geometry()
check("_geo_anim 存在且可运行", hasattr(win, "_geo_anim"))
check("_geo_anim 使用 QEasingCurve.OutQuart（ease-out）",
      win._geo_anim.easingCurve().type() == QEasingCurve.OutQuart)
sv = win._geo_anim.startValue()
ev = win._geo_anim.endValue()
check("滑入动画起点在锚点下方（起点 y > 终点 y）",
      sv.y() > ev.y(), f"start={sv} end={ev}")
check("滑入动画终点 == 锚点", ev == target, f"end={ev} anchor={target}")

win.hide_flyout(source="hotkey")
app.processEvents()
win.show_flyout(source="tray_click")
app.processEvents()
sv2 = win._geo_anim.startValue()
ev2 = win._geo_anim.endValue()
check("再次 show：起点仍在终点下方（竖向滑动契约）",
      sv2.y() > ev2.y(), f"start={sv2} end={ev2}")
check("再次 show：终点 y == 锚点 y", ev2.y() == target.y(), str(ev2))

print()
if FAILED:
    print("FAILED:", FAILED)
    sys.exit(1)
print("ALL PASS")
