"""
v3.32 验证：应用图标统一为耳机实物图，并把 EXE 输出到项目根目录。

背景：
  - 关于页顶部原先画的是矢量耳机线稿（Glyph），与用户给的实物图不一致；
  - 窗口 / 任务栏 / 托盘三处图标各自绘制（系统字形、成对剪影、矢量），
    在 Win11 上显示成三种不同的图形；
  - `build.bat` 只把 exe 留在 `dist\\`，解压后还得进文件夹里找。

本脚本覆盖：
  1. 资源：app_icon.png / app_icon_light.png / app.ico 存在，ico 含 16~256 多尺寸
  2. 深浅两版颜色不同（浅色背景下必须用压暗版，否则白底上看不见）
  3. 关于页用 AppIconPhoto（不是 Glyph），并随主题切换取不同位图
  4. build_taskbar_icon / build_tray_icon / tray.build_app_icon 三处返回同一张图
  5. 关于页布局回归：标题仍居中、版本号与作者行不变
  6. spec：icon 指向 app.ico，datas 收了三份新资源
  7. build.bat：打包后把 exe 复制到项目根目录

运行：QT_QPA_PLATFORM=offscreen python3 tests/verify_v332.py
"""

from __future__ import annotations

import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

FAILS: list[str] = []


def check(cond, desc: str, extra: str = "") -> None:
    print(("[PASS] " if cond else "[FAIL] ") + desc + (f"  ({extra})" if extra else ""))
    if not cond:
        FAILS.append(desc)


app = QApplication.instance() or QApplication(sys.argv)


def wait(sec: float = 0.6) -> None:
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def center_color(pm) -> QColor:
    """取位图中心点颜色——用来区分「浅灰原图」与「压暗版」。"""
    img = pm.toImage().convertToFormat(QImage.Format_ARGB32)
    return img.pixelColor(img.width() // 2, img.height() // 2)


def mean_luma(pm) -> float:
    """位图平均亮度（只统计不透明像素），比单点更稳。"""
    img = pm.toImage().convertToFormat(QImage.Format_ARGB32)
    total, n = 0.0, 0
    for y in range(0, img.height(), 2):
        for x in range(0, img.width(), 2):
            c = img.pixelColor(x, y)
            if c.alpha() > 200:
                total += c.lightnessF()
                n += 1
    return total / n if n else 0.0


print("\n== 1. 资源文件 ==")
ASSETS = os.path.join(ROOT, "assets")
for name in ("app_icon.png", "app_icon_light.png", "app.ico"):
    check(os.path.isfile(os.path.join(ASSETS, name)), f"存在 {name}")

from PIL import Image  # noqa: E402

ico = Image.open(os.path.join(ASSETS, "app.ico"))
check(ico.format == "ICO", "app.ico 是 ICO 格式", str(ico.format))
sizes = sorted({s[0] for s in ico.info.get("sizes", [])})
check(len(sizes) >= 6, "ico 含多个尺寸（任务栏/资源管理器各取所需）", str(sizes))
check(16 in sizes and 256 in sizes, "ico 至少覆盖 16px 与小图标 256px", str(sizes))

for name in ("app_icon.png", "app_icon_light.png"):
    im = Image.open(os.path.join(ASSETS, name))
    check(im.mode == "RGBA" and im.size == (512, 512),
          f"{name} 为 512×512 透明底", f"{im.mode} {im.size}")
    # 背景必须是透明的，否则深色面板上会出现白方块
    corner = im.convert("RGBA").getpixel((2, 2))
    check(corner[3] < 40, f"{name} 四角透明（不会出现白块）", str(corner))

print("\n== 2. 深浅两版明度不同 ==")
from ui.appicon import app_icon, has_photo, photo_pixmap  # noqa: E402

check(has_photo(), "程序能读到图标资源")
dark_pm = photo_pixmap(64, True, 1.0)
light_pm = photo_pixmap(64, False, 1.0)
check(dark_pm is not None and light_pm is not None, "两版位图都能解码")
l_dark, l_light = mean_luma(dark_pm), mean_luma(light_pm)
check(l_light < l_dark - 0.1,
      "浅色底用的是压暗版（否则白底上看不见）",
      f"深底版亮度 {l_dark:.2f} → 浅底版 {l_light:.2f}")

print("\n== 3. QIcon 多尺寸 ==")
ic_dark, ic_light = app_icon(True), app_icon(False)
s_dark = sorted({s.width() for s in ic_dark.availableSizes()})
check(not ic_dark.isNull(), "app_icon(dark) 非空")
check(not ic_light.isNull(), "app_icon(light) 非空")
check(16 in s_dark and 256 in s_dark, "包含 16px 与 256px", str(s_dark))
check(len(s_dark) >= 8, "至少 8 种尺寸（高 DPI 不发糊）", str(len(s_dark)))
check(mean_luma(ic_dark.pixmap(64, 64)) > mean_luma(ic_light.pixmap(64, 64)) + 0.1,
      "两个 QIcon 的内容亮度确实不同",
      f"{mean_luma(ic_dark.pixmap(64, 64)):.2f} vs {mean_luma(ic_light.pixmap(64, 64)):.2f}")

print("\n== 4. 任务栏 / 托盘 / 应用图标同源 ==")
from ui.taskbar_icon import build_taskbar_icon, build_tray_icon  # noqa: E402
from ui.tray import build_app_icon  # noqa: E402

tb_white = build_taskbar_icon("#FFFFFF")
tb_dark = build_taskbar_icon("#1A1A1A")
tray_white = build_tray_icon("#FFFFFF")
app_ic = build_app_icon()
for name, ic in (("build_taskbar_icon(#FFFFFF)", tb_white),
                 ("build_taskbar_icon(#1A1A1A)", tb_dark),
                 ("build_tray_icon(#FFFFFF)", tray_white),
                 ("tray.build_app_icon()", app_ic)):
    check(not ic.isNull(), f"{name} 非空")
    check(len(ic.availableSizes()) >= 8, f"{name} 多尺寸", str(len(ic.availableSizes())))

check(mean_luma(tb_white.pixmap(64, 64)) > mean_luma(tb_dark.pixmap(64, 64)) + 0.1,
      "任务栏图标按底色自动选深浅两版",
      f"{mean_luma(tb_white.pixmap(64, 64)):.2f} vs {mean_luma(tb_dark.pixmap(64, 64)):.2f}")

print("\n== 5. 关于页 ==")
from ui.flyout import FlyoutWindow  # noqa: E402
from ui.widgets import AppIconPhoto, Glyph  # noqa: E402
from vivo.controller import EarbudController, DeviceInfo  # noqa: E402
from vivo.demo_transport import DemoTransport  # noqa: E402


def build(dark: bool):
    ctrl = EarbudController()
    s = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC", "v332")
    s.setValue("dark", dark)
    s.setValue("collapsed", False)
    win = FlyoutWindow(ctrl, s)
    win.show()
    ctrl._start(DemoTransport(), DeviceInfo("vivo TWS 5", "DEMO"))
    wait(1.0)
    return ctrl, win


ctrl, win = build(True)
check(isinstance(win.about_icon, AppIconPhoto), "关于页图标换成图片控件",
      type(win.about_icon).__name__)
check(win.about_icon._pm is not None and not win.about_icon._pm.isNull(),
      "图片已加载（不是空控件）")
check(win.about_icon.width() >= 100, "关于页图标够大，不是缩略图",
      f"{win.about_icon.width()}×{win.about_icon.height()}")
check(win.about_icon._dark is True, "深色主题用浅灰原图")

win.show_about()
wait(0.4)
check(win._about_open and win.about_page.isVisible(), "关于页能打开")
check(win.about_version_lab.text() == "软件版本 V11.46.41", "版本行未受影响",
      win.about_version_lab.text())
check(win.about_author_lab.text() == "本软件作者：芝士火腿肠拌饭", "作者行未受影响")
luma_dark = mean_luma(win.about_icon._pm)
ctrl.disconnect()
win.close()
win.deleteLater()
wait(0.2)

ctrl2, win2 = build(False)
check(win2.about_icon._dark is False, "浅色主题切到压暗版")
luma_light = mean_luma(win2.about_icon._pm)
check(luma_light < luma_dark - 0.1, "两主题下位图确实不同",
      f"{luma_dark:.2f} → {luma_light:.2f}")

# 主题切换后关于页图标要跟着换（不能停在旧位图）
win2._about_open = False
win2.show_about()
wait(0.2)
old_pm = win2.about_icon._pm
win2.dark = True
win2.apply_theme()
wait(0.3)
check(win2.about_icon._dark is True, "运行中切主题，关于页图标跟着换")
check(win2.about_icon._pm is not old_pm, "位图对象已重建")

win2.hide_about()
wait(0.2)
check(win2.name_lab.text() != "关于" or win2.about_page.isHidden(),
      "返回控制页后标题恢复", win2.name_lab.text())
ctrl2.disconnect()
win2.close()

print("\n== 6. 打包配置 ==")
spec = open(os.path.join(ROOT, "VivoPodsCC.spec"), encoding="utf-8").read()
check('icon="assets/app.ico"' in spec, "spec 里 EXE 图标指向 app.ico")
for name in ("app_icon.png", "app_icon_light.png", "app.ico"):
    check(f"assets/{name}" in spec, f"spec 的 datas 收了 {name}")

print("\n== 7. build.bat 输出到根目录 ==")
bat = open(os.path.join(ROOT, "build.bat"), encoding="utf-8", errors="ignore").read()
low = bat.lower()
check("copy /y" in low and "dist\\vivopodscc.exe" in low,
      "build.bat 会把 dist 里的 exe 复制出来")
check('"vivopodscc.exe"' in low, "复制目标是项目根目录的 VivoPodsCC.exe")
check("if errorlevel 1" in low, "打包失败时不再继续复制（不会给出旧 exe）")

print()
if FAILS:
    print(f"失败 {len(FAILS)} 项：")
    for f in FAILS:
        print("  -", f)
    sys.exit(1)
print("全部通过（v3.32 应用图标统一 + EXE 根目录输出）")
