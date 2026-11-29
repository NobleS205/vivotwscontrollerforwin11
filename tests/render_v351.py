"""
v3.51 渲染检查：vivo 分档降噪（七档 + 场景分组）的二级弹窗。

产物：
  v351_vivo_levels.png    面板 + 小角
  v351_level_popup.png    弹窗本体（含「深度场景」分组标题）
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication

from pods.hub import PodsHub
from ui.flyout import FlyoutWindow

OUT = "/workspace"
app = QApplication([])
settings = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC", "v351")
settings.setValue("dark", True)
settings.setValue("follow_win_a", False)

hub = PodsHub()
win = FlyoutWindow(hub, settings)
win.resize(372, 540)
win.show()
hub.connect_demo("vivo")


def shot():
    hub.set_noise(0)                     # 先切到降噪，小角才会出现
    app.processEvents()
    print("levels:", hub.noise_levels, "current:", win._noise_level)
    print("choices:", hub.noise_level_choices())
    win._show_level_menu()
    app.processEvents()


def shot2():
    pop = getattr(win, "_level_popup", None)
    print("level btn visible:", win.level_btn.isVisible(),
          "geo:", win.level_btn.geometry().getRect())
    panel = win.grab()
    panel.save(os.path.join(OUT, "v351_vivo_levels.png"))
    if pop is not None:
        print("popup geo:", pop.geometry().getRect(), "open:", pop.is_open)
        pm = pop.grab()
        pm.save(os.path.join(OUT, "v351_level_popup.png"))
        print("saved popup", pm.size().width(), pm.size().height())
        # 合成一张「弹窗贴在面板上」的效果图，方便一次看全
        try:
            from PIL import Image
            base = Image.open(os.path.join(OUT, "v351_vivo_levels.png")).convert("RGBA")
            over = Image.open(os.path.join(OUT, "v351_level_popup.png")).convert("RGBA")
            dx = pop.pos().x() - win.pos().x()
            dy = pop.pos().y() - win.pos().y()
            canvas = Image.new("RGBA", base.size, (0, 0, 0, 0))
            canvas.alpha_composite(base, (0, 0))
            canvas.alpha_composite(over, (max(0, dx), max(0, dy)))
            canvas.save(os.path.join(OUT, "v351_vivo_menu.png"))
            print("saved composite at", dx, dy)
        except Exception as exc:
            print("composite skipped:", exc)
    print("saved panel")
    # 再选一个场景档，验证勾选跟着变
    hub.set_noise_level(6)
    app.processEvents()


def shot3():
    pop = getattr(win, "_level_popup", None)
    print("current after pick:", win._noise_level)
    if pop is not None and pop.isVisible():
        pop.grab().save(os.path.join(OUT, "v351_level_picked.png"))
    win.grab().save(os.path.join(OUT, "v351_vivo_picked.png"))
    app.quit()


QTimer.singleShot(2600, shot)
QTimer.singleShot(3400, shot2)
QTimer.singleShot(4400, shot3)
sys.exit(app.exec())
