#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v3.8 离线验证：

任务 1：展开态三格（左耳 / 右耳 / 充电盒）图形控件与百分比标签必须落在
        **完全相同**的水平线上；「上次更新」小字不得挤动对齐行。
任务 4：左耳 / 右耳为独立耳机剪影（右耳水平镜像）；百分比在图形**右侧**；
        充电盒仍为 15 档电池图标 + 右侧百分比。

断言（离屏渲染）：
  1) 三格 icon.y() 完全相等；
  2) 三格 value.y() 完全相等（换算到窗口坐标后）；
  3) 带 / 不带 caption 时，对齐行 y 不变（caption 不挤动对齐行）；
  4) 左耳 / 右耳图形像素不同（镜像生效），且右耳 = 左耳水平镜像；
  5) 左耳 / 右耳百分比位于各自图形右侧；
  6) 折叠态一屏放下：scroll.verticalScrollBar().maximum() == 0。
"""
from __future__ import annotations

import hashlib
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import widgets as W  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402
from ui.theme import DARK, LIGHT  # noqa: E402
from vivo.controller import EarbudController  # noqa: E402

FAILED = []


def check(name, cond, extra=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name}{('  ' + extra) if extra else ''}")
    if not cond:
        FAILED.append(name)


app = QApplication([])
st = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC", "verify_v38")
st.setValue("follow_win_a", False)
st.setValue("collapsed", False)

ctrl = EarbudController()
win = FlyoutWindow(ctrl, st)
win.resize(372, 540)
win.show()
ctrl.connect_demo()
app.processEvents()

# 左耳 85%（正常）、右耳 7%（低电量）、充电盒 18%（低电量 + 小字）
win._on_battery(85, False, 7, False, 18, True)
win._apply_collapsed(False)
app.processEvents()


def top_in_win(widget):
    """控件左上角换算到窗口坐标系（用于跨不同父控件的 y 对齐比较）。"""
    p = widget.mapTo(win, widget.rect().topLeft())
    return p.y()


def geo(tag):
    return {
        "l_icon": top_in_win(win.bt_l.icon),
        "r_icon": top_in_win(win.bt_r.icon),
        "c_icon": top_in_win(win.bt_c.icon),
        "l_val": top_in_win(win.bt_l.value),
        "r_val": top_in_win(win.bt_r.value),
        "c_val": top_in_win(win.bt_c.value),
    }


g = geo("expanded")
print(f"   图标 y：左耳={g['l_icon']} 右耳={g['r_icon']} 充电盒={g['c_icon']}")
print(f"   百分比 y：左耳={g['l_val']} 右耳={g['r_val']} 充电盒={g['c_val']}")
check("展开态三格图标 y() 完全相等",
      g["l_icon"] == g["r_icon"] == g["c_icon"], str(g))
check("展开态三格百分比 y() 完全相等",
      g["l_val"] == g["r_val"] == g["c_val"], str(g))
check("充电盒小字已显示（「上次更新」存在）",
      win.bt_c.caption.isVisible(), win.bt_c.caption.text())

# caption 不挤动：把 caption 清空 / 再设置，对齐行 y 必须不变
win.bt_c.set_caption("")
app.processEvents()
g2 = geo("no-caption")
check("清空 caption 后对齐行 y 不变",
      g2["c_icon"] == g["c_icon"] and g2["c_val"] == g["c_val"],
      f"{g2['c_icon']} vs {g['c_icon']}")
win.bt_c.set_caption("上次更新 12:34")
app.processEvents()
g3 = geo("caption-restored")
check("恢复 caption 后对齐行 y 不变",
      g3["c_icon"] == g["c_icon"] and g3["c_val"] == g["c_val"],
      f"{g3['c_icon']} vs {g['c_icon']}")

# ---- 任务 4：图形种类 / 镜像 / 位置 ----
print()
# 任务 A（v3.10）：左右耳**改回电池图标**，耳机剪影已从电量行撤下
check("左耳使用 BatteryIcon（v3.10 回退）", isinstance(win.bt_l.icon, W.BatteryIcon))
check("右耳使用 BatteryIcon（v3.10 回退）", isinstance(win.bt_r.icon, W.BatteryIcon))
check("充电盒使用 BatteryIcon", isinstance(win.bt_c.icon, W.BatteryIcon))
check("三格图形同类型（严格同基线前提）",
      type(win.bt_l.icon) is type(win.bt_r.icon) is type(win.bt_c.icon))
check("电量行不再有 EarbudIcon",
      (not hasattr(W, "EarbudIcon")) or len(win.findChildren(W.EarbudIcon)) == 0)


def canon(pm):
    img = pm.toImage().convertToFormat(QImage.Format_ARGB32)
    return hashlib.sha256(bytes(img.bits())).hexdigest()


lp = W.earbud_pixmap(85, DARK, W.EARBUD_W, W.EARBUD_H, False, 1.0)
rp = W.earbud_pixmap(85, DARK, W.EARBUD_W, W.EARBUD_H, True, 1.0)
# 任务 A（v3.10）：earbud_pixmap 作为**库函数**保留（供托盘成对剪影复用），
# 下面的镜像断言仍验证该库函数正确性。
check("库函数 earbud_pixmap 左右耳不同（镜像生效）", canon(lp) != canon(rp))

# 右耳应等于左耳水平镜像后的像素（统一转成 Format_ARGB32 后再比，
# 避免 Premultiplied/ARGB32 在转换时机不同引入的假差异）
def to_argb32(pm):
    return pm.toImage().convertToFormat(QImage.Format_ARGB32)


check("右耳 == 左耳水平镜像（逐像素）",
      hashlib.sha256(bytes(to_argb32(lp).mirrored(True, False).bits())).hexdigest()
      == hashlib.sha256(bytes(to_argb32(rp).bits())).hexdigest())

# 百分比在图形右侧（窗口坐标 x 比较）
lx_icon = win.bt_l.icon.mapTo(win, win.bt_l.icon.rect().topLeft()).x()
lx_val = win.bt_l.value.mapTo(win, win.bt_l.value.rect().topLeft()).x()
rx_icon = win.bt_r.icon.mapTo(win, win.bt_r.icon.rect().topLeft()).x()
rx_val = win.bt_r.value.mapTo(win, win.bt_r.value.rect().topLeft()).x()
cx_icon = win.bt_c.icon.mapTo(win, win.bt_c.icon.rect().topLeft()).x()
cx_val = win.bt_c.value.mapTo(win, win.bt_c.value.rect().topLeft()).x()
check("左耳百分比在图形右侧", lx_val > lx_icon, f"{lx_val} > {lx_icon}")
check("右耳百分比在图形右侧", rx_val > rx_icon, f"{rx_val} > {rx_icon}")
check("充电盒百分比在图形右侧", cx_val > cx_icon, f"{cx_val} > {cx_icon}")

# ---- 折叠态一屏放下 ----
print()
win._apply_collapsed(True)
app.processEvents()
sb = win.scroll.verticalScrollBar()
print(f"   折叠态 scroll.maximum={sb.maximum()}  window_h={win.height()}")
check("折叠态 verticalScrollBar().maximum() == 0", sb.maximum() == 0)
check("折叠态窗口未超屏（<= 720）", win.height() <= 720, f"h={win.height()}")

# 折叠态同样适用耳机图形并保持对齐
gc = geo("collapsed")
print(f"   折叠态 图标 y：{gc['l_icon']}/{gc['r_icon']}/{gc['c_icon']}"
      f"  百分比 y：{gc['l_val']}/{gc['r_val']}/{gc['c_val']}")
check("折叠态三格图标 y() 完全相等",
      gc["l_icon"] == gc["r_icon"] == gc["c_icon"])
check("折叠态三格百分比 y() 完全相等",
      gc["l_val"] == gc["r_val"] == gc["c_val"])

win._apply_collapsed(False)
app.processEvents()
print()
if FAILED:
    print(f"FAILED ({len(FAILED)}): {FAILED}")
    sys.exit(1)
print("ALL PASS")
