"""v3.52 验证：降噪档位改成两级（主菜单四项 + 深度降噪的子菜单）。

运行：`python3 tests/verify_v352.py`
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QSettings, QTimer, Qt  # noqa: E402
from PySide6.QtTest import QTest                                # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

import appmeta                                                  # noqa: E402
from pods.hub import PodsHub                                    # noqa: E402
from ui.flyout import FlyoutWindow                              # noqa: E402
from ui.widgets import LevelPopup, RowChevron                   # noqa: E402
from vivo import vivo_models as vm                              # noqa: E402

VIVO, OPPO = "vivo", "oppo"
TOTAL = 0
FAILED = 0


def check(cond, name, extra: str = "") -> None:
    global TOTAL, FAILED
    TOTAL += 1
    if cond:
        print(f"[PASS] {name}" + (f"  ({extra})" if extra else ""))
    else:
        FAILED += 1
        print(f"[FAIL] {name}" + (f"  ({extra})" if extra else ""))


def read(path: str) -> str:
    with open(os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), path), encoding="utf-8") as fh:
        return fh.read()


app = QApplication.instance() or QApplication(sys.argv)


def pump(sec: float) -> None:
    """跑真实事件循环（不用 processEvents 忙等）。

    忙等会让 QTimer 与手动 processEvents 交错，PySide6 在这种模式下对
    带 QGraphicsEffect 的窗口容易出现 GC 期崩溃；用嵌套事件循环就和真实
    运行一致了。
    """
    loop = QEventLoop()
    QTimer.singleShot(int(sec * 1000), loop.quit)
    loop.exec()


def new_window(tag: str):
    s = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC", f"v352_{tag}")
    s.setValue("dark", True)
    s.setValue("collapsed", False)
    hub = PodsHub()
    win = FlyoutWindow(hub, s)
    win.resize(372, 540)
    win.show()
    return hub, win


# --------------------------------------------------------------------- #
print("== 1. 数据结构：一层四项 + 深度四个子项 ==")
check(vm.NOISE_LEVEL_TEXT[2] == "深度降噪", "主菜单里 02 叫「深度降噪」")
check(vm.NOISE_DEEP_TEXT == "通用深度", "子菜单里 02 叫「通用深度」")
check(vm.NOISE_DEEP_LEVEL == 2, "深度父项指向 02")
check(vm.NOISE_SCENE_LEVELS == (5, 6, 7), "场景档仍是 05/06/07")

hub, win = new_window("main")
pump(0.3)
hub.connect_demo(VIVO)
pump(1.6)
choices = hub.noise_level_choices()
check([c[0] for c in choices] == [3, 1, 0, 2],
      "主菜单顺序：自动 → 轻度 → 常规 → 深度降噪", str([c[0] for c in choices]))
check([c[1] for c in choices] == ["自动调节", "轻度", "常规", "深度降噪"],
      "主菜单文案逐项吻合", str([c[1] for c in choices]))
kids = choices[3][2]
check(kids == [(2, "通用深度"), (5, "飞机"), (6, "地铁"), (7, "公交")],
      "深度降噪子菜单四项（通用深度 + 飞机/地铁/公交）", str(kids))
check(all(c[2] is None for c in choices[:3]), "前三个基础档没有子菜单")

# 表外型号只报场景档时：没有 02 可当父项，平铺三项（不硬造一个假父行）
from vivo.controller import EarbudController                     # noqa: E402
c = EarbudController()
c._levels = (5, 6, 7)
flat = c.noise_level_choices()
check([x[0] for x in flat] == [5, 6, 7] and all(x[2] is None for x in flat),
      "只报出场景档时平铺，不硬造父行", str(flat))
c._levels = (2,)
only = c.noise_level_choices()
check(len(only) == 1 and only[0][2] is None,
      "只有 02 时就是普通一项，不挂空子菜单", str(only))

# --------------------------------------------------------------------- #
print("== 2. UI：主菜单四项，只有深度那行有小角 ==")
hub.set_noise(0)
pump(0.6)
check(win.level_btn.isVisible(), "降噪态下小角可见")
win._show_level_menu()
pump(0.4)
pop = win._level_popup
check(isinstance(pop, LevelPopup) and pop.is_open, "主菜单展开")
rows = pop.findChildren(QPushButton)
check(len(rows) == 4, "主菜单 4 个按钮（不再有 7 项 + 标题）", str(len(rows)))
check(pop.width() == LevelPopup.WIDE, "带子菜单时用加宽版", str(pop.width()))
chev = pop.chevron_for(2)
check(isinstance(chev, RowChevron), "「深度降噪」行右侧有小角")
check(pop.chevron_for(3) is None and pop.chevron_for(1) is None,
      "基础档没有小角")
check(pop.submenu is None, "刚展开时子菜单没出来")

# --------------------------------------------------------------------- #
print("== 3. 点小角 → 子菜单从该行下方、右对齐展开 ==")
QTest.mouseClick(chev, Qt.LeftButton)
pump(0.45)
sub = pop.submenu
check(sub is not None and sub.is_open, "子菜单展开")
check([r[0] for r in sub._spec] == [2, 5, 6, 7], "子菜单四个码",
      str([r[0] for r in sub._spec]))
check([r[1] for r in sub._spec] == ["通用深度", "飞机", "地铁", "公交"],
      "子菜单文案")
check(sub.pos().x() + sub.width() == pop.pos().x() + pop.width(),
      "子菜单右边缘与主菜单对齐",
      f"{sub.pos().x() + sub.width()} vs {pop.pos().x() + pop.width()}")
row = pop.row_for(2)
row_bottom = row.mapToGlobal(row.rect().bottomLeft()).y()
check(sub.pos().y() > row_bottom, "子菜单在该行下方展开",
      f"{sub.pos().y()} > {row_bottom}")
check(chev.is_open, "小角翻成向上")

# --------------------------------------------------------------------- #
print("== 4. 再点小角 → 收回 ==")
QTest.mouseClick(chev, Qt.LeftButton)
pump(0.45)
check(pop.submenu is None, "子菜单已收起")
check(not chev.is_open, "小角翻回向下")
check(pop.is_open, "主菜单还开着（只收子菜单）")

# --------------------------------------------------------------------- #
print("== 5. 点行主体 → 直接切深度降噪（02），不弹子菜单 ==")
QTest.mouseClick(pop.row_for(2), Qt.LeftButton)
pump(0.9)
check(win._noise_level == 2, "点「深度降噪」主体直接下发 02", str(win._noise_level))
check(not pop.isVisible(), "选完主菜单收起")

# 重开主菜单：父行应高亮但不显示子档名（02 = 通用深度本身）
win._show_level_menu()
pump(0.4)
pop = win._level_popup
labs = [l.text() for l in pop.row_for(2).findChildren(QLabel)]
check("深度降噪" in labs, "父行文案是「深度降噪」")
check("通用深度" not in labs, "当前就是 02 时不额外显示子档名", str(labs))
check(pop.chevron_for(2) is not None, "重开后小角还在")

# --------------------------------------------------------------------- #
print("== 6. 子菜单选「地铁」→ 下发 06，两级一起收 ==")
QTest.mouseClick(pop.chevron_for(2), Qt.LeftButton)
pump(0.4)
sub = pop.submenu
check(sub is not None, "子菜单再次展开")
QTest.mouseClick(sub.row_for(6), Qt.LeftButton)
pump(0.9)
check(win._noise_level == 6, "选「地铁」下发 06", str(win._noise_level))
check(not pop.isVisible(), "主菜单也一起收起了")
check(pop.submenu is None, "子菜单引用已清空")

# 再开：父行显示「地铁」，且文字高亮
win._show_level_menu()
pump(0.45)
pop = win._level_popup
row2 = pop.row_for(2)
labs = [l.text() for l in row2.findChildren(QLabel)]
check("地铁" in labs, "父行右侧显示当前子档名「地铁」", str(labs))
accent = win.pal.accent.lower()
styled = [l.styleSheet().lower() for l in row2.findChildren(QLabel)
          if l.text() == "深度降噪"]
check(bool(styled) and accent in styled[0], "父行文字用强调色（算作选中）")
chev = pop.chevron_for(2)

# --------------------------------------------------------------------- #
print("== 7. 点外部 → 两级一起收 ==")
QTest.mouseClick(chev, Qt.LeftButton)
pump(0.4)
check(pop.submenu is not None, "子菜单开着")
QTest.mouseClick(win.noise_seg.button_for(0), Qt.LeftButton)   # 面板空白处
pump(0.6)
check(not pop.isVisible() and pop.submenu is None, "点面板别处两级全收")

# --------------------------------------------------------------------- #
print("== 8. 子菜单开着时点主菜单其它档位 ==")
win._show_level_menu()
pump(0.4)
pop = win._level_popup
QTest.mouseClick(pop.chevron_for(2), Qt.LeftButton)
pump(0.4)
check(pop.submenu is not None, "子菜单开着")
QTest.mouseClick(pop.row_for(1), Qt.LeftButton)                # 轻度
pump(0.9)
check(win._noise_level == 1, "直接切到轻度 01", str(win._noise_level))
check(not pop.isVisible() and pop.submenu is None, "整条菜单收起")

# --------------------------------------------------------------------- #
print("== 9. 面板移动时子菜单跟随 ==")
hub.set_noise(0)
pump(0.4)
win._show_level_menu()
pump(0.4)
pop = win._level_popup
QTest.mouseClick(pop.chevron_for(2), Qt.LeftButton)
pump(0.4)
sub = pop.submenu
before = sub.pos()
win.move(win.x() - 40, win.y() - 30)
pump(0.3)
check(sub.pos() != before, "面板移动后子菜单跟着走",
      f"{before.toTuple()} -> {sub.pos().toTuple()}")
check(sub.pos().x() + sub.width() == pop.pos().x() + pop.width(),
      "跟随之后仍然右对齐")

# --------------------------------------------------------------------- #
print("== 10. OPPO 链路不受影响 ==")
hub2, win2 = new_window("oppo")
pump(0.3)
hub2.connect_demo(OPPO, "OPPO Enco Air4 Pro")
pump(1.6)
check(hub2.noise_level_choices() == [], "OPPO 不给两级结构（走老 LEVEL_TEXT）")
hub2.set_noise(0)
pump(0.6)
win2._show_level_menu()
pump(0.4)
pop2 = win2._level_popup
check(pop2.width() == LevelPopup.WIDTH, "OPPO 弹窗保持原宽 132",
      str(pop2.width()))
check(pop2.chevron_for(6) is None, "OPPO 的行没有小角")
check(pop2.submenu is None, "OPPO 不弹子菜单")
check(len(pop2.findChildren(QPushButton)) == len(hub2.noise_levels),
      "OPPO 仍是平铺 N 项", str(len(pop2.findChildren(QPushButton))))
win2._show_level_menu()
pump(0.4)

# --------------------------------------------------------------------- #
print("== 11. 版本与文档 ==")
check(appmeta.APP_VERSION.startswith("11.46"), "版本线 11.46", appmeta.APP_VERSION)
ver = read("VERSION.txt")
check("v3.52" in ver, "VERSION.txt 记录 v3.52")
check("深度降噪" in ver and "通用深度" in ver, "VERSION.txt 写明两级菜单")
readme = read("README.md")
check("v3.52" in readme, "README 记录 v3.52")
check("两级" in readme or "子菜单" in readme, "README 说明两级菜单")

# --------------------------------------------------------------------- #
print("-" * 60)
print(f"共 {TOTAL} 项，失败 {FAILED} 项")
if FAILED:
    print("有失败项")
else:
    print("全部通过")

# 说明：本用例会反复开关带 QGraphicsEffect 的顶层弹窗，PySide6 6.12 在
# 解释器 finalize 阶段的 GC 里会报 `bool_dealloc`（与本次改动无关，只发生在
# 进程退出时）。用 os._exit 跳过 finalize，让退出码如实反映断言结果。
sys.stdout.flush()
os._exit(1 if FAILED else 0)
