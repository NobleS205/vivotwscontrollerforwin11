"""
无头渲染：双品牌界面预览（offscreen，无需 Windows / 真机）。

生成：
    preview_v317_vivo_dark.png
    preview_v317_pro5_dark.png / _light.png
    preview_v317_freeclip2_dark.png

用途：改 UI 后快速肉眼比对「vivo 原样 + 华为按能力位裁剪」是否还成立。

运行：QT_QPA_PLATFORM=offscreen python3 tests/render_brands.py
"""

import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pods.hub import PodsHub  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402

OUT = os.path.dirname(os.path.abspath(__file__))

app = QApplication(sys.argv)
settings = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC", "render")
settings.setValue("dark", True)
settings.setValue("collapsed", False)
settings.setValue("follow_win_a", False)

hub = PodsHub()
win = FlyoutWindow(hub, settings)
win.resize(372, 540)
win.show()


def pump(sec: float = 0.8) -> None:
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def snap(name: str) -> None:
    pump(0.3)
    win._fit_window(animate=False)
    pump(0.2)
    path = os.path.join(OUT, name)
    win.grab().save(path)
    print("saved", path, "visible widgets:",
          sum(1 for w in win.findChildren(type(win)) if w.isVisible()))


def shot(tag: str) -> None:
    win.dark = True
    win.apply_theme()
    pump(0.3)
    snap(f"preview_v317_{tag}_dark.png")
    win.dark = False
    win.apply_theme()
    pump(0.3)
    snap(f"preview_v317_{tag}_light.png")
    win.dark = True
    win.apply_theme()
    pump(0.2)


hub.connect_demo("vivo")
pump(1.2)
shot("vivo")

hub.connect_demo("huawei", "HUAWEI FreeBuds Pro 5")
pump(1.4)
shot("pro5")

hub.connect_demo("huawei", "HUAWEI FreeClip 2")
pump(1.4)
shot("freeclip2")

print("done")
app.quit()
