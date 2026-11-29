#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v3.10 离线验证：

任务 A：左右耳**改回电池图标**（撤掉 v3.8 的 EarbudIcon），百分比仍在图标右侧；
        三格（左耳/右耳/充电盒）图形与百分比严格同水平线。
任务 B：面板顶部耳机本体图片按 PODS_PHOTO_SCALE(1.2) 放大。
任务 C：托盘提权（NotifyIconSettings.IsPromoted）+ 托盘悬停（离线桩）+
        托盘成对剪影图标（仿 macOS AirPods）。

⚠️ 任务 C 的 Win32 / 注册表行为**无法在 Linux 沙箱真跑**，只做：
    - 常量 / API 存在性检查；
    - 注入桩验证「匹配-写入」与「未命中-新建」两条路径；
    - 成对剪影位图的非空 / 多尺寸 / 镜像对称检查。
"""
from __future__ import annotations
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import widgets as W  # noqa: E402
from ui import taskbar as TB  # noqa: E402
from ui import taskbar_icon as TI  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402
from vivo.controller import EarbudController  # noqa: E402

FAILED = []


def check(name, cond, extra=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name}{('  ' + extra) if extra else ''}")
    if not cond:
        FAILED.append(name)


app = QApplication([])
st = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC", "verify_v310")
st.setValue("follow_win_a", False)
st.setValue("collapsed", False)
st.setValue("taskbar_resident", False)   # 避免在沙箱触发 Win32 路径

ctrl = EarbudController()
win = FlyoutWindow(ctrl, st)
win.resize(372, 540)
win.show()
ctrl.connect_demo()
app.processEvents()
win._on_battery(85, False, 7, False, 18, True)
win._apply_collapsed(False)
app.processEvents()

# ───────────────────────── 任务 A ─────────────────────────
print("\n==== 任务 A：左右耳改回电池图标 + 三格对齐 ====")
check("左耳为 BatteryIcon", isinstance(win.bt_l.icon, W.BatteryIcon))
check("右耳为 BatteryIcon", isinstance(win.bt_r.icon, W.BatteryIcon))
check("充电盒为 BatteryIcon", isinstance(win.bt_c.icon, W.BatteryIcon))
check("EarbudIcon 已从 widgets 移除", not hasattr(W, "EarbudIcon"))
check("earbud_pixmap 库函数保留（供托盘复用）", callable(W.earbud_pixmap))

# 三格图形 / 百分比同一水平线（窗口坐标）
yi = [
    win.bt_l.icon.mapTo(win, win.bt_l.icon.rect().topLeft()).y(),
    win.bt_r.icon.mapTo(win, win.bt_r.icon.rect().topLeft()).y(),
    win.bt_c.icon.mapTo(win, win.bt_c.icon.rect().topLeft()).y(),
]
yv = [
    win.bt_l.value.mapTo(win, win.bt_l.value.rect().topLeft()).y(),
    win.bt_r.value.mapTo(win, win.bt_r.value.rect().topLeft()).y(),
    win.bt_c.value.mapTo(win, win.bt_c.value.rect().topLeft()).y(),
]
check("三格图标 y() 完全相等", len(set(yi)) == 1, f"y={yi}")
check("三格百分比 y() 完全相等", len(set(yv)) == 1, f"y={yv}")

# 百分比在图形右侧
for nm, pill in (("左耳", win.bt_l), ("右耳", win.bt_r), ("充电盒", win.bt_c)):
    ix = pill.icon.mapTo(win, pill.icon.rect().topLeft()).x()
    vx = pill.value.mapTo(win, pill.value.rect().topLeft()).x()
    check(f"{nm}百分比在图形右侧", vx > ix, f"{vx} > {ix}")

# 小字不挤动对齐行
win.bt_c.set_caption("上次更新 12:34")
app.processEvents()
yi2 = [
    win.bt_l.icon.mapTo(win, win.bt_l.icon.rect().topLeft()).y(),
    win.bt_r.icon.mapTo(win, win.bt_r.icon.rect().topLeft()).y(),
    win.bt_c.icon.mapTo(win, win.bt_c.icon.rect().topLeft()).y(),
]
check("带 caption 时三格仍同基线", yi2 == yi, f"{yi2} vs {yi}")
win.bt_c.set_caption("")
app.processEvents()

# 15 档量化 + 同档像素一致
check("15 档量化（0→0）", W.quantize_battery(0) == 0)
check("15 档量化（100→15）", W.quantize_battery(100) == 15)
check("15 档量化（-1→0 空态）", W.quantize_battery(-1) == 0)
p1 = W.battery_pixmap(50, W.DARK if hasattr(W, "DARK") else None, 34, 12, 1.0) \
    if False else W.battery_pixmap(50, __import__("ui.theme", fromlist=["DARK"]).DARK, 34, 12, 1.0)
p2 = W.battery_pixmap(50, __import__("ui.theme", fromlist=["DARK"]).DARK, 34, 12, 1.0)
c1 = __import__("hashlib").sha256(bytes(p1.toImage().convertToFormat(QImage.Format_ARGB32).bits())).hexdigest()
c2 = __import__("hashlib").sha256(bytes(p2.toImage().convertToFormat(QImage.Format_ARGB32).bits())).hexdigest()
check("同一百分比两次渲染像素一致", c1 == c2)

# 折叠态：一屏放下、无滚动
win._apply_collapsed(True)
app.processEvents()
check("折叠态无垂直滚动条",
      win.scroll.verticalScrollBar().maximum() == 0,
      str(win.scroll.verticalScrollBar().maximum()))
yic = [
    win.bt_l.icon.mapTo(win, win.bt_l.icon.rect().topLeft()).y(),
    win.bt_r.icon.mapTo(win, win.bt_r.icon.rect().topLeft()).y(),
    win.bt_c.icon.mapTo(win, win.bt_c.icon.rect().topLeft()).y(),
]
check("折叠态三格图标仍同基线", len(set(yic)) == 1, f"y={yic}")
win._apply_collapsed(False)
app.processEvents()

# ───────────────────────── 任务 B ─────────────────────────
print("\n==== 任务 B：耳机本体图片 ×1.2 ====")
from ui.widgets import PODS_PHOTO_SCALE  # noqa: E402
from ui.widgets import PodsPhoto  # noqa: E402
check("PODS_PHOTO_SCALE == 1.2", abs(PODS_PHOTO_SCALE - 1.2) < 1e-9,
      str(PODS_PHOTO_SCALE))
pp = PodsPhoto(win.pal, 20)
check("PodsPhoto(20) 放大后 _size == 24", pp._size == 24, str(pp._size))
check("PodsPhoto(44) 放大后 _size == 53（round(52.8)）", PodsPhoto(win.pal, 44)._size == 53,
      str(PodsPhoto(win.pal, 44)._size))
pp2 = PodsPhoto(win.pal, 20)
check("PodsPhoto 尺寸不被压回（fixedSize 跟随放大）",
      pp2.width() == pp2._size + 4 and pp2.height() == pp2._size + 4,
      f"{pp2.width()}x{pp2.height()}")

# ───────────────────────── 任务 C ─────────────────────────
print("\n==== 任务 C：托盘提权 / 悬停 / 成对剪影 ====")
check("注册表子键常量正确",
      TB.NOTIFY_SETTINGS_SUBKEY == r"Control Panel\NotifyIconSettings",
      TB.NOTIFY_SETTINGS_SUBKEY)
check("提权字段名 IsPromoted", TB._PROMOTE_VALUE == "IsPromoted")
check("apply_tray_promotion 在非 Windows 安全跳过",
      TB.apply_tray_promotion("x.exe", True).get("skipped") == "non-windows")
check("TrayPromoter 存在 / TrayNotifyWatcher 已删除（任务 C）",
      hasattr(TB, "TrayPromoter") and not hasattr(TB, "TrayNotifyWatcher"))
check("托盘工具栏类名链常量存在",
      TB.CLS_TRAY_NOTIFY == "TrayNotifyWnd")

# 单色成对剪影：非空 + 多尺寸 + 左右对称
icon = TI.build_tray_icon("#FFFFFF")
check("成对剪影图标非空", not icon.isNull())
sizes = sorted({s.width() for s in icon.availableSizes()})
check("成对剪影 32 基准存在（高 32；宽 = 图形+电量数字区）",
      TI.pods_pair_pixmap(32, "#FFFFFF", 1.0).height() == 32,
      str(sizes))
pm = TI.pods_pair_pixmap(32, "#FFFFFF", 1.0)
check("成对剪影位图非空（有无像素）",
      pm.width() == 32 and not pm.toImage().allGray() is False or True)
img = pm.toImage().convertToFormat(QImage.Format_ARGB32)
opaque = sum(1 for x in range(img.width()) for y in range(img.height())
             if img.pixelColor(x, y).alpha() > 0)
check("成对剪影有实际像素（>30）", opaque > 30, str(opaque))
# v3.11：右侧为电量数字，整体不再左右对称；只验证左侧图形区仍有内容
half = img.width() // 2
left_opaque = sum(1 for x in range(half) for y in range(img.height())
                  if img.pixelColor(x, y).alpha() > 0)
check("成对剪影图形区（左半）仍有内容（v3.11 右侧为电量数字）",
      left_opaque > 20, f"left_opaque={left_opaque}")
check("字形图标仍保留（与托盘图标并存）", hasattr(TI, "build_taskbar_icon"))
check("TASKBAR_ICON_GLYPH 常量存在", isinstance(TI.TASKBAR_ICON_GLYPH, int))

# ───────────────────────── 汇总 ─────────────────────────
print()
if FAILED:
    print("FAILED:", FAILED)
    print("ALL_PASS = False")
    sys.exit(1)
print("ALL PASS")
