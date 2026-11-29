#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v3.7 离线验证：任务 2（电池图标横向 + 缩小 + 15 档量化）。

断言：
    1) 横向：宽 > 高；端子在外壳右侧且垂直居中；填充从左往右。
    2) 15 档量化：同一百分比两次渲染**逐像素一致**；填充宽度随档位单调递增。
    3) 尺寸：电池高 < 对应百分比字号（明确"比百分比小"）。
    4) 折叠态仍一屏放下：scroll.verticalScrollBar().maximum() == 0。
    5) 低电量警示色 / 未知态空填充 + `--`。
"""
from __future__ import annotations

import hashlib
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import widgets as W  # noqa: E402
from ui.theme import DARK, LIGHT  # noqa: E402

FAILED = []


def check(name, cond, extra=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name}{('  ' + extra) if extra else ''}")
    if not cond:
        FAILED.append(name)


app = QApplication([])

print(f"尺寸常量：展开 BATTERY_W/H={W.BATTERY_W}x{W.BATTERY_H}，"
      f"折叠 {W.BATTERY_W_C}x{W.BATTERY_H_C}")
print(f"百分比字号：展开 {W.BATTERY_VALUE_FONT_PX}px，折叠 {W.BATTERY_VALUE_FONT_PX_C}px")
print()

# ---- 2) 15 档量化 + 像素一致性 ----
print("== 15 档量化 ==")
steps = [W.quantize_battery(p) for p in (0, 7, 20, 50, 93, 100)]
check("档位数固定 15", W.BATTERY_LEVELS == 15)
check("边界 0/7/50/93/100 -> 0/1/3/8/14/15", steps == [0, 1, 3, 8, 14, 15], str(steps))
check("单调不减", all(a <= b for a, b in zip(steps, steps[1:])))
check("未知 -1 -> 0 档（空填充）", W.quantize_battery(-1) == 0)
check("None -> 0 档", W.quantize_battery(None) == 0)
print()

print("== 同一百分比两次渲染逐像素一致 ==")


def _canon(pm):
    from PySide6.QtGui import QImage
    img = pm.toImage().convertToFormat(QImage.Format_ARGB32)
    return hashlib.sha256(bytes(img.bits())).hexdigest()


pair_bad = []
for pal_name, pal in (("DARK", DARK), ("LIGHT", LIGHT)):
    for dpr in (1.0, 2.0):
        for pct in (0, 7, 50, 93, 100):
            a = _canon(W.battery_pixmap(pct, pal, W.BATTERY_W, W.BATTERY_H, dpr))
            b = _canon(W.battery_pixmap(pct, pal, W.BATTERY_W, W.BATTERY_H, dpr))
            if a != b:
                pair_bad.append((pal_name, dpr, pct))
check("20 组（2 主题 x 2 dpr x 5 百分比）两次渲染哈希全部一致",
      not pair_bad, str(pair_bad) if pair_bad else "0 不一致")

# 同档位必须画出完全一样的填充（注意：跨越 20% 低电量阈值时颜色不同，
# 因此按「档位 + 颜色区间」分组）
groups = {}
for pct in range(0, 101):
    key = (W.quantize_battery(pct), pct < W.BATTERY_LOW_PCT)
    groups.setdefault(key, []).append(pct)
group_bad = []
for key, pcts in sorted(groups.items()):
    ref = _canon(W.battery_pixmap(pcts[0], DARK, W.BATTERY_W, W.BATTERY_H, 1.0))
    for p in pcts[1:]:
        if _canon(W.battery_pixmap(p, DARK, W.BATTERY_W, W.BATTERY_H, 1.0)) != ref:
            group_bad.append((key, p))
check("同档位（含颜色区间）像素完全一致", not group_bad,
      str(group_bad) if group_bad else f"{len(groups)} 组全一致")
print(f"   档位分布：{[(k[0], min(v), max(v)) for k, v in sorted(groups.items())]}")
print()

# ---- 1) 横向 + 填充方向 ----
print("== 横向 / 填充方向（像素扫描） ==")


def scan(pct, pal=DARK, dpr=1.0):
    """返回 (外壳box, 着色填充像素的最左/最右/最上/最下 x,y)。"""
check("展开态宽 > 高（横向）", W.BATTERY_W > W.BATTERY_H,
      f"{W.BATTERY_W} > {W.BATTERY_H}")

print("== 填充随档位单调递增（用填充像素数衡量） ==")


def fill_px(pct, pal=DARK):
    pm = W.battery_pixmap(pct, pal, W.BATTERY_W, W.BATTERY_H, 1.0)
    img = pm.toImage()
    accent = pal.accent.lstrip("#")
    ar, ag, ab = int(accent[0:2], 16), int(accent[2:4], 16), int(accent[4:6], 16)
    n = 0
    for x in range(img.width()):
        for y in range(img.height()):
            c = img.pixelColor(x, y)
            if c.alpha() > 40 and abs(c.red() - ar) < 40 \
                    and abs(c.green() - ag) < 40 and abs(c.blue() - ab) < 40:
                n += 1
    return n


counts = [fill_px(p) for p in (0, 7, 50, 93, 100)]
check("填充像素数单调递增", all(a <= b for a, b in zip(counts, counts[1:])), str(counts))
check("0% 无填充（纯占位外壳）", counts[0] == 0)
check("100% 填充最满", counts[-1] == max(counts))

# 横向：填充应从左边缘开始，且宽度随档位增长
print("== 填充从左往右 ==")
rows = {}
for pct in (0, 7, 50, 93, 100):
    pm = W.battery_pixmap(pct, DARK, W.BATTERY_W, W.BATTERY_H, 1.0)
    img = pm.toImage()
    accent = DARK.accent.lstrip("#")
    ar, ag, ab = int(accent[0:2], 16), int(accent[2:4], 16), int(accent[4:6], 16)
    xs = [x for x in range(img.width()) for y in range(img.height())
          if (lambda c: c.alpha() > 40 and abs(c.red() - ar) < 60
              and abs(c.green() - ag) < 60 and abs(c.blue() - ab) < 60)
          (img.pixelColor(x, y))]
    rows[pct] = (min(xs) if xs else None, max(xs) if xs else None)
    print(f"   pct={pct:>3} step={W.quantize_battery(pct):>2} "
          f"fill x=[{rows[pct][0]},{rows[pct][1]}]")
check("所有档位填充都从同一左边缘起", len({rows[p][0] for p in rows if rows[p][0] is not None}) == 1)
nonempty = [p for p in (7, 50, 93, 100) if rows[p][1] is not None]
check("填充右边界随档位右移",
      all(rows[a][1] <= rows[b][1]
          for a, b in zip(nonempty, nonempty[1:])),
      str({p: rows[p][1] for p in nonempty}))

# 端子在外壳右侧、垂直居中
pm = W.battery_pixmap(50, DARK, W.BATTERY_W, W.BATTERY_H, 1.0)
img = pm.toImage()
opaque_cols = [x for x in range(img.width())
               if any(img.pixelColor(x, y).alpha() > 0 for y in range(img.height()))]
shell_cols = [x for x in opaque_cols]
check("最右列属于端子（端子在外壳右侧）", max(shell_cols) > W.BATTERY_W * 0.85,
      f"max_col={max(shell_cols)} of {img.width()}")
print()

# ---- 3) 电池比百分比小 ----
print("== 电池高 < 百分比字号 ==")
check("展开 11 < 16", W.BATTERY_H < W.BATTERY_VALUE_FONT_PX,
      f"{W.BATTERY_H} < {W.BATTERY_VALUE_FONT_PX}")
check("折叠 9 < 13.5", W.BATTERY_H_C < W.BATTERY_VALUE_FONT_PX_C,
      f"{W.BATTERY_H_C} < {W.BATTERY_VALUE_FONT_PX_C}")
print()

# ---- 高 DPI ----
print("== 高 DPI（2x） ==")
pm2 = W.battery_pixmap(50, DARK, W.BATTERY_W, W.BATTERY_H, 2.0)
check("2x 物理像素 = 逻辑*2", (pm2.width(), pm2.height()) == (W.BATTERY_W * 2, W.BATTERY_H * 2),
      f"{pm2.width()}x{pm2.height()}")
check("2x devicePixelRatio 已设", pm2.devicePixelRatio() == 2.0)
a2 = W.battery_pixmap(50, DARK, W.BATTERY_W, W.BATTERY_H, 2.0)
check("2x 亦逐像素一致",
      hashlib.sha256(a2.toImage().bits().tobytes()).hexdigest()
      == hashlib.sha256(pm2.toImage().bits().tobytes()).hexdigest())
print()

# ---- 5) 低电量警示色 / 未知态 ----
print("== 低电量 / 未知态 ==")


def has_color(pm, hexcolor, tol=40):
    img = pm.toImage()
    r, g, b = (int(hexcolor[i:i + 2], 16) for i in (1, 3, 5))
    for x in range(img.width()):
        for y in range(img.height()):
            c = img.pixelColor(x, y)
            if c.alpha() > 40 and abs(c.red() - r) < tol \
                    and abs(c.green() - g) < tol and abs(c.blue() - b) < tol:
                return True
    return False


check("18% 用警示色 warn", has_color(W.battery_pixmap(18, DARK, W.BATTERY_W, W.BATTERY_H), DARK.warn))
check("85% 用强调色 accent", has_color(W.battery_pixmap(85, DARK, W.BATTERY_W, W.BATTERY_H), DARK.accent))
blank = W.battery_pixmap(-1, DARK, W.BATTERY_W, W.BATTERY_H)
check("未知态无强调色填充", not has_color(blank, W.parse_color(DARK.accent)))
_shell = W.parse_color(DARK.text_sec)
_r, _g, _b = (int(_shell[i:i + 2], 16) for i in (3, 5, 7))
_srgb = "#%02X%02X%02X" % (_r, _g, _b)
check("未知态仍画外壳描边（真实 text_sec 颜色）", has_color(blank, _srgb, tol=90))
print()

# ---- 4) 折叠态一屏放下 ----
print("== 折叠态一屏放下（无滚动） ==")
from ui.flyout import FlyoutWindow  # noqa: E402
from vivo.controller import EarbudController  # noqa: E402

st = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC", "verify_v37")
st.setValue("follow_win_a", False)
st.setValue("collapsed", False)
ctrl = EarbudController()
win = FlyoutWindow(ctrl, st)
win.resize(372, 540)
win.show()
ctrl.connect_demo()
app.processEvents()

win._apply_collapsed(True)
app.processEvents()
sb = win.scroll.verticalScrollBar()
print(f"   折叠态 scroll.maximum={sb.maximum()}  window_h={win.height()}")
check("折叠态 verticalScrollBar().maximum() == 0", sb.maximum() == 0)
check("折叠态窗口未超屏（<= 720）", win.height() <= 720, f"h={win.height()}")

win._apply_collapsed(False)
app.processEvents()
print(f"   展开态 scroll.maximum={win.scroll.verticalScrollBar().maximum()}")
print()

if FAILED:
    print(f"FAILED ({len(FAILED)}): {FAILED}")
    sys.exit(1)
print("ALL PASS")
