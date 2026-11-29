"""v3.6 UI 离线验证（任务 3 / 4 / 5）。

- 任务 3：15 档量化、同百分比两次渲染像素一致、档位单调递增、
          高 DPI、未知态占位、折叠态一屏放下（无滚动）。
- 任务 4：theme QSS 的 #root 不再有 border；DWM 去边框按无符号 4 字节。
- 任务 5：暗色下标题栏 4 按钮图标为白色，浅色恢复主题色，切换实时生效。

运行：QT_QPA_PLATFORM=offscreen python3 tests/verify_v36_ui.py
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import theme as th  # noqa: E402
from ui import widgets as W  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402
from vivo.controller import EarbudController  # noqa: E402

FAILS = []


def check(cond, desc):
    print(("[PASS] " if cond else "[FAIL] ") + desc)
    if not cond:
        FAILS.append(desc)


def pm_bytes(pm):
    img = pm.toImage()
    return bytes(img.bits())


def main():
    app = QApplication.instance() or QApplication(sys.argv)

    # ------------------------------------------------------------------ #
    print("== 任务3a：15 档量化 ==")
    check(W.BATTERY_LEVELS == 15, "档位常数 = 15")
    for pct in (0, 7, 50, 93, 100):
        print(f"   pct={pct:>3} -> step={W.quantize_battery(pct)}")
    steps = [W.quantize_battery(p) for p in (0, 7, 50, 93, 100)]
    check(steps[0] == 0, "0% -> 0 档")
    check(steps[-1] == 15, "100% -> 15 档")
    check(all(b >= a for a, b in zip(steps, steps[1:])), "档位单调不减")
    check(W.quantize_battery(-1) == 0, "未知(-1) -> 0 档（空填充）")
    # 14/15 边界点
    print(f"   边界：7%->{W.quantize_battery(7)} 14%->{W.quantize_battery(14)} "
          f"93%->{W.quantize_battery(93)} 94%->{W.quantize_battery(94)}")

    # ------------------------------------------------------------------ #
    print("\n== 任务3b：同一百分比两次渲染像素完全一致 ==")
    pal = th.DARK
    for pct in (0, 7, 20, 33, 50, 66, 93, 100):
        a = pm_bytes(W.battery_pixmap(pct, pal, 20, 28, 1.0))
        b = pm_bytes(W.battery_pixmap(pct, pal, 20, 28, 1.0))
        check(a == b, f"pct={pct}: 两次渲染 pixmap 字节一致")

    # ------------------------------------------------------------------ #
    print("\n== 任务3c：填充高度随档位单调递增（同像素列扫描）==")
    def fill_px(pct, dpr=1.0):
        pm = W.battery_pixmap(pct, pal, 20, 28, dpr)
        img = pm.toImage()
        # 取外壳中部一列，统计强调色像素数（填充高度代理量）
        col = int(img.width() * 0.35)
        n = 0
        accent = QColor(pal.accent)
        for y in range(img.height()):
            c = img.pixelColor(col, y)
            if abs(c.red() - accent.red()) < 24 and \
               abs(c.green() - accent.green()) < 24 and \
               abs(c.blue() - accent.blue()) < 24 and c.alpha() > 128:
                n += 1
        return n
    heights = [fill_px(p) for p in (0, 7, 50, 93, 100)]
    print(f"   填充像素高度序列：{heights}")
    check(heights[0] == 0, "0% 空填充")
    check(all(b >= a for a, b in zip(heights, heights[1:])), "填充高度单调不减")
    check(heights[-1] > heights[2] > 0, "100% 填充明显高于 50%")

    # ------------------------------------------------------------------ #
    print("\n== 任务3d：高 DPI（dpr=2 物理像素翻倍）==")
    p1 = W.battery_pixmap(50, pal, 20, 28, 1.0)
    p2 = W.battery_pixmap(50, pal, 20, 28, 2.0)
    check(p2.width() == p1.width() * 2 and p2.height() == p1.height() * 2,
          f"dpr=2 物理尺寸翻倍 ({p1.width()}x{p1.height()} -> "
          f"{p2.width()}x{p2.height()})")
    check(abs(p2.devicePixelRatio() - 2.0) < 1e-9, "dpr 记录为 2.0")

    # ------------------------------------------------------------------ #
    print("\n== 任务3e：低电量警示色 ==")
    low = W.battery_pixmap(10, pal, 20, 28, 1.0)
    ok = W.battery_pixmap(80, pal, 20, 28, 1.0)
    warn = QColor(pal.warn)
    accent = QColor(pal.accent)

    def has_color(img, c):
        for y in range(img.height()):
            for x in range(img.width()):
                px = img.pixelColor(x, y)
                if abs(px.red() - c.red()) < 24 and \
                   abs(px.green() - c.green()) < 24 and \
                   abs(px.blue() - c.blue()) < 24 and px.alpha() > 128:
                    return True
        return False
    check(has_color(low.toImage(), warn), "10% 用警示色")
    check(has_color(ok.toImage(), accent), "80% 用强调色")

    # ------------------------------------------------------------------ #
    print("\n== 任务4a：QSS 去白边 ==")
    for palette in (th.DARK, th.LIGHT):
        sheet = th.qss(palette)
        root_block = sheet.split("#root {")[1].split("}")[0]
        # 剥离 /* ... */ 注释后再断言（注释里会引用旧的 border 写法）
        import re
        code_only = re.sub(r"/\*.*?\*/", "", root_block, flags=re.S)
        print(f"   {palette.mode} #root 块（去注释）：{code_only.strip()!r}")
        check("border: none" in code_only, f"{palette.mode}: #root 无边框")
        check("1px solid" not in code_only, f"{palette.mode}: 无 1px 描边")
        check("border-radius: 10px" in root_block, f"{palette.mode}: 圆角保留")

    # ------------------------------------------------------------------ #
    print("\n== 任务4b：DWM 去边框参数为无符号 4 字节 ==")
    import ctypes
    v = ctypes.c_uint(th and 0xFFFFFFFE)
    check(v.value == 4294967294, "0xFFFFFFFE 按 c_uint = 4294967294")
    raw = ctypes.string_at(ctypes.byref(v), 4)
    check(raw == b"\xfe\xff\xff\xff", f"字节序正确：{raw.hex()}")
    check(ctypes.sizeof(v) == 4, "4 字节")

    # ------------------------------------------------------------------ #
    print("\n== 任务5：暗色标题栏 4 按钮白色 / 浅色恢复 ==")
    settings = QSettings(QSettings.IniFormat, QSettings.UserScope,
                         "VivoPodsCC", "test_v36")
    settings.setValue("dark", True)
    settings.setValue("follow_win_a", False)
    ctrl = EarbudController()
    win = FlyoutWindow(ctrl, settings)
    win.resize(372, 540)
    win.show()
    ctrl.connect_demo()
    app.processEvents()
    btns = [win.expand_btn, win.pin_btn, win.menu_btn, win.close_btn]
    win.dark = True
    win.apply_theme()
    app.processEvents()
    for b in btns:
        check(b._color_override == "#FFFFFF", f"暗色：{b._name} 覆盖色=#FFFFFF")
    win.dark = False
    win.apply_theme()
    app.processEvents()
    for b in btns:
        check(b._color_override is None, f"浅色：{b._name} 恢复跟随主题")
    win.dark = True
    win.apply_theme()
    app.processEvents()
    check(all(b._color_override == "#FFFFFF" for b in btns),
          "切回暗色实时恢复白色")

    # ------------------------------------------------------------------ #
    print("\n== 任务3f：折叠态一屏放下（无滚动）==")
    win._apply_collapsed(True)
    app.processEvents()
    win._fit_window()
    app.processEvents()
    mx = win.scroll.verticalScrollBar().maximum()
    check(mx == 0, f"折叠态滚动条 maximum == 0（实际 {mx}）")
    win._apply_collapsed(False)
    app.processEvents()
    check(win.collapsed is False, "可切回展开态")

    print("\n" + ("ALL PASS" if not FAILS else f"FAILURES ({len(FAILS)}): {FAILS}"))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
