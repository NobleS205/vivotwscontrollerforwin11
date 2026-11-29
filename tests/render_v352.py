"""v3.52 渲染：主菜单四项 + 深度降噪的子菜单。

跑法：`python3 tests/render_v352.py`
产出（写到 /workspace）：
    v352_menu.png        主菜单（自动 / 轻度 / 常规 / 深度降噪，深度那行带小角）
    v352_submenu.png     点小角后的子菜单（通用深度 / 飞机 / 地铁 / 公交）
    v352_panel.png       整个面板 + 两级菜单的相对位置
    v352_picked.png      切到「地铁」后，父行显示「深度降噪 地铁」
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QSettings, QTimer, Qt  # noqa: E402
from PySide6.QtGui import QPainter, QPixmap                   # noqa: E402
from PySide6.QtTest import QTest                              # noqa: E402
from PySide6.QtWidgets import QApplication                    # noqa: E402

from pods.hub import PodsHub                                  # noqa: E402
from ui.flyout import FlyoutWindow                            # noqa: E402

OUT = "/workspace"


def compose(win, path, *pops) -> None:
    """面板 + 独立顶层弹窗的合成图（画布按全局包围盒扩展）。

    弹窗是 Qt.Tool 顶层窗口，`win.grab()` 抓不到；而且档位菜单比「降噪」
    段按钮宽，左边缘会探出面板外 —— 所以画布要按两者的全局范围算，
    否则看起来像被面板裁掉。
    """
    from PySide6.QtGui import QColor
    items = [(win, win.mapToGlobal(win.rect().topLeft()), win.size())]
    for pop in pops:
        if pop is not None and pop.isVisible():
            items.append((pop, pop.pos(), pop.size()))
    x0 = min(p[1].x() for p in items) - 8
    y0 = min(p[1].y() for p in items) - 8
    x1 = max(p[1].x() + p[2].width() for p in items) + 8
    y1 = max(p[1].y() + p[2].height() for p in items) + 8
    canvas = QPixmap(x1 - x0, y1 - y0)
    canvas.fill(QColor("#0e0f11"))
    p = QPainter(canvas)
    for widget, pos, size in items:
        # 用 render 而不是 grab：grab 对 WA_TranslucentBackground 的顶层窗口
        # 返回的 pixmap 可能没有 alpha，贴上去就是一个白块。
        p.drawPixmap(pos.x() - x0, pos.y() - y0, widget.grab())
    p.end()
    canvas.save(path)

app = QApplication([])
s = QSettings(QSettings.IniFormat, QSettings.UserScope, "PodsCC", "v352_render")
s.setValue("dark", True)
s.setValue("follow_win_a", False)

hub = PodsHub()
win = FlyoutWindow(hub, s)
win.resize(372, 560)
win.move(90, 60)
win.show()


def pump(sec: float) -> None:
    loop = QEventLoop()
    QTimer.singleShot(int(sec * 1000), loop.quit)
    loop.exec()


pump(2.2)
hub.connect_demo("vivo")
pump(2.0)
hub.set_noise(0)                       # 切到降噪，小角才出现
pump(0.8)
print("levels:", hub.noise_levels, "current:", win._noise_level)

win._show_level_menu()
pump(0.45)
pop = win._level_popup
print("menu:", [r[:2] for r in pop._spec])
pop.grab().save(os.path.join(OUT, "v352_menu.png"))
compose(win, os.path.join(OUT, "v352_combo.png"), pop)

# 点「深度降噪」行右侧的小角
chev = pop.chevron_for(2)
print("chevron:", chev, chev.size().toTuple() if chev else None)
QTest.mouseClick(chev, Qt.LeftButton)
pump(0.45)
sub = pop.submenu
print("submenu:", sub, [r[:2] for r in sub._spec] if sub else None)
if sub is not None:
    sub.grab().save(os.path.join(OUT, "v352_submenu.png"))
    compose(win, os.path.join(OUT, "v352_panel.png"), pop, sub)
    compose(win, os.path.join(OUT, "v352_combo.png"), pop, sub)

# 再点一次小角：应该收回
QTest.mouseClick(chev, Qt.LeftButton)
pump(0.35)
print("after toggle off:", pop.submenu, "open:", pop.is_open)

# 重新打开子菜单，点「地铁」
QTest.mouseClick(chev, Qt.LeftButton)
pump(0.4)
sub = pop.submenu
row = sub.row_for(6) if sub else None
print("metro row:", row)
if row is not None:
    QTest.mouseClick(row, Qt.LeftButton)
pump(0.9)
print("after pick 6: level=", win._noise_level, "popup:", pop.isVisible())
# 选完之后的整图在最后重开菜单时补拍

# 再开一次看父行是否显示「地铁」
win._show_level_menu()
pump(0.4)
pop2 = win._level_popup
pop2.grab().save(os.path.join(OUT, "v352_menu_after.png"))
compose(win, os.path.join(OUT, "v352_picked.png"), pop2)
sys.stdout.flush()
os._exit(0)
