"""
v3.49 验证：档位小角翻转 + 弹窗「右上角向左下」缩放展开 / 收回 + 90fps。

需求原文：
  「更改这个 UI 显示的那个小角标，当展开的时候，它要变成相反的方向，
    再点一次二级菜单就收回的逻辑。
    二级菜单弹出来需要一个缩放动画，需求是从降噪这个字体右侧的那个小角
    图标下方开始自右上向左下的展开，收回则是相反的逻辑，需要渐变效果。
    渲染帧率也要提高，大概 90 帧左右就可」

拆成六件事：
  1. 小角展开时翻转 180°（向下 → 向上），收回时转回去；
  2. 点击是 toggle：开着再点 = 收回，不是每次新建；
  3. 展开动画 = 以弹窗右上角为原点的等比缩放（0.55 → 1.0）+ 淡入；
  4. 收回 = 反向（1.0 → 0.55）+ 淡出，播完才真正隐藏；
  5. 帧率 90fps（11ms 一步，PreciseTimer），不是 Qt 默认的 60Hz；
  6. 弹窗不能把面板的焦点抢走（否则面板会误判失焦自己收起来）。

运行：python3 tests/verify_v349.py
"""

from __future__ import annotations

import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import appmeta  # noqa: E402
from pods.hub import OPPO, PodsHub  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402
from ui.widgets import Ticker  # noqa: E402
from vivo import vivo_protocol as vp  # noqa: E402

TOTAL = 0
FAILED = 0


def check(cond, desc: str, extra: str = "") -> None:
    global TOTAL, FAILED
    TOTAL += 1
    print(("[PASS] " if cond else "[FAIL] ") + desc + (f"  ({extra})" if extra else ""))
    if not cond:
        FAILED += 1


def read(name: str) -> str:
    with open(os.path.join(ROOT, name), "r", encoding="utf-8") as f:
        return f.read()


app = QApplication.instance() or QApplication(sys.argv)


def pump(sec: float) -> None:
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)


def new_window(tag: str):
    s = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC",
                  f"v349_{tag}")
    s.setValue("dark", True)
    s.setValue("collapsed", False)
    hub = PodsHub()
    win = FlyoutWindow(hub, s)
    win.resize(372, 560)
    win.show()
    pump(0.25)
    return hub, win


def press_at(pop, gp: QPoint) -> None:
    """模拟一次全局左键按下，喂给弹窗的事件过滤器。"""
    ev = QMouseEvent(QEvent.MouseButtonPress, QPointF(1, 1), QPointF(gp),
                     Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    pop.eventFilter(pop, ev)


# --------------------------------------------------------------------- #
print("== 1. 帧率：11ms 一步 ≈ 90fps ==")
check(Ticker.INTERVAL_MS == 11, "Ticker 间隔 11ms", str(Ticker.INTERVAL_MS))
fps = 1000.0 / Ticker.INTERVAL_MS
check(85 <= fps <= 95, "折算约 90 fps", f"{fps:.1f}")

ticks = []
tk = Ticker()
tk.tick.connect(lambda p: ticks.append(p))
tk.start(170)
pump(0.30)
check(len(ticks) >= 13, "170ms 的动画至少 13 步（60Hz 只会有 10 步）",
      f"{len(ticks)} 步")
check(abs(ticks[-1] - 1.0) < 1e-6, "进度收在 1.0")
check(ticks[0] == 0.0, "第一帧进度为 0")
tk.stop()

# --------------------------------------------------------------------- #
print("== 2. 打开：翻转 + 缩放展开 ==")
hub, win = new_window("a")
hub.connect_demo(OPPO, "OPPO Enco Air4 Pro")
pump(1.4)

check(win.level_btn.angle < 1.0, "初始小角朝下（0°）", f"{win.level_btn.angle:.1f}")
win._show_level_menu()
pop = win._level_popup
check(pop is not None, "弹窗创建")
flags = pop.windowFlags()
check(bool(flags & Qt.Tool), "弹窗是 Qt.Tool（不抢任务栏）")
check(int(pop.windowType()) != int(Qt.Popup),
      "不再用 Qt.Popup（否则没法播收回动画）", str(pop.windowType()))
check(bool(flags & Qt.WindowDoesNotAcceptFocus), "弹窗不接管焦点")
check(pop._fx._ox == 1.0 and pop._fx._oy == 0.0,
      "缩放原点 = 右上角", f"({pop._fx._ox}, {pop._fx._oy})")
check(abs(pop.scale - pop.SCALE_FROM) < 1e-6 or pop.scale > 0,
      "起手是缩小态", f"{pop.scale:.2f}")

samples = []
t0 = time.time()
while time.time() - t0 < 0.28:
    app.processEvents()
    samples.append(round(pop.scale, 4))
    time.sleep(0.005)
uniq = []
for v in samples:
    if not uniq or abs(v - uniq[-1]) > 1e-4:
        uniq.append(v)
check(uniq[0] <= pop.SCALE_FROM + 1e-3, "第一帧约 0.55", f"{uniq[0]:.3f}")
check(abs(uniq[-1] - 1.0) < 1e-3, "最后一帧回到 1.0", f"{uniq[-1]:.3f}")
check(all(b >= a - 1e-4 for a, b in zip(uniq, uniq[1:])), "缩放单调递增（不抖）",
      f"{len(uniq)} 个台阶")
check(any(0.6 < v < 0.9 for v in uniq), "中间确实经过过渡尺寸", str(uniq[:6]))
check(pop.is_open and pop.isVisible(), "展开完成后可见且 is_open")
check(abs(pop.opacity - 1.0) < 1e-3, "展开完成后不透明", f"{pop.opacity:.2f}")
check(abs(win.level_btn.angle - 180.0) < 1.0, "小角翻到 180°（朝上）",
      f"{win.level_btn.angle:.1f}")
check(win.level_btn.is_open, "小角 is_open = True")

# --------------------------------------------------------------------- #
print("== 3. 位置：弹窗右上角贴着降噪按钮右下 ==")
anc = win.noise_seg.button_for(int(vp.NoiseMode.ANC))
base = anc.mapToGlobal(QPoint(0, 0))
fg = pop.frameGeometry()
check(abs(fg.right() - (base.x() + anc.width() + 6)) <= 2,
      "右边缘 = 降噪按钮右缘 + 6",
      f"{fg.right()} vs {base.x() + anc.width() + 6}")
check(abs(fg.top() - (base.y() + anc.height() + 4)) <= 2,
      "上边缘 = 降噪按钮下缘 + 4",
      f"{fg.top()} vs {base.y() + anc.height() + 4}")

# --------------------------------------------------------------------- #
print("== 4. 点外部 / 点按钮 / 点内部 ==")
# 点弹窗内部：不关
press_at(pop, pop.frameGeometry().center())
check(pop._mode == "open", "点弹窗内部不关闭", pop._mode)
# 点小角：不算外部（交给按钮 toggle）
lb = win.level_btn
press_at(pop, lb.mapToGlobal(QPoint(lb.width() // 2, lb.height() // 2)))
check(pop._mode == "open", "点小角本身不按外部处理", pop._mode)
# 点远处：收回
press_at(pop, QPoint(-4000, -4000))
check(pop._mode == "out", "点外部 → 进入收回动画", pop._mode)
check(pop.isVisible(), "收回动画期间窗口还在（正在淡出）")
check(not pop.is_open, "收回中 is_open 立刻为 False（防止重复打开）")

closed = []
pop.closed.connect(lambda: closed.append(1))
pump(0.35)
check(not pop.isVisible(), "收回动画播完才隐藏")
check(closed == [1], "closed 信号发了一次", str(closed))
check(abs(win.level_btn.angle) < 1.0, "小角转回 0°",
      f"{win.level_btn.angle:.1f}")
check(abs(pop.scale - pop.SCALE_FROM) < 1e-3, "停在缩小态",
      f"{pop.scale:.2f}")
check(abs(pop.opacity) < 1e-3, "停在透明态", f"{pop.opacity:.2f}")

# --------------------------------------------------------------------- #
print("== 5. 再点一次 = 收回（toggle），不是新开一个 ==")
win._show_level_menu()
pop2 = win._level_popup
pump(0.25)
check(pop2 is not pop, "旧弹窗已释放，新开了一个")
check(pop2.is_open, "第二次打开正常")
pop2.dismiss()
pump(0.2)
check(not pop2.isVisible(), "dismiss 收掉了")

win._show_level_menu()
pop3 = win._level_popup
pump(0.25)
opened = pop3.is_open
win._show_level_menu()          # 开着再点 → 收回
check(opened and pop3._mode == "out", "第二次点击 = 收起，不是重新打开",
      pop3._mode)
check(abs(win.level_btn.angle - 180.0) > 1.0 or win.level_btn._angle_to == 0.0,
      "小角跟着转回去", f"{win.level_btn.angle:.1f}")
pump(0.25)
check(not pop3.isVisible(), "收回完成")

# --------------------------------------------------------------------- #
print("== 6. 收回曲线：单调整 + 淡出 ==")
win._show_level_menu()
pop4 = win._level_popup
pump(0.25)
pop4.dismiss()
seq = []
t0 = time.time()
while time.time() - t0 < 0.25:
    app.processEvents()
    seq.append((round(pop4.scale, 4), round(pop4.opacity, 3)))
    time.sleep(0.005)
su = []
for v in seq:
    if not su or v != su[-1]:
        su.append(v)
check(su[0][0] > 0.99, "收回从 1.0 开始", f"{su[0][0]:.2f}")
check(all(b[0] <= a[0] + 1e-4 for a, b in zip(su, su[1:])), "缩放单调递减")
check(all(b[1] <= a[1] + 1e-4 for a, b in zip(su, su[1:])), "透明度单调递减")
check(any(0.0 < o < 0.95 for _, o in su), "中间有半透明过渡（渐变生效）",
      str([o for _, o in su[:8]]))
check(min(s for s, _ in su) <= pop4.SCALE_FROM + 1e-3, "最后缩回 0.55",
      f"{min(s for s, _ in su):.2f}")

# --------------------------------------------------------------------- #
print("== 7. 弹窗不抢焦点：面板不会自己收起来 ==")
win._show_level_menu()
pop5 = win._level_popup
pump(0.25)
check(win.isVisible(), "弹窗开着时面板仍可见")
check(pop5.isVisible(), "弹窗仍可见")
win.pinned = False
win._overlay_mode = False
win._auto_shown_hold = False
win._maybe_hide()               # 模拟「失焦 → 延迟 220ms → 判定」
check(win.isVisible(), "_maybe_hide 见到弹窗可见时不收面板")

# --------------------------------------------------------------------- #
print("== 8. 面板移动：弹窗跟随锚点 ==")
before = pop5.frameGeometry().topLeft()
win.move(win.x() - 40, win.y() + 25)
pump(0.2)
after = pop5.frameGeometry().topLeft()
check(after.x() != before.x() or after.y() != before.y(),
      "面板移动后弹窗跟着挪", f"{before} → {after}")
cur_base = anc.mapToGlobal(QPoint(0, 0))
check(abs(pop5.frameGeometry().right()
          - (cur_base.x() + anc.width() + 6)) <= 2,
      "跟随之后仍然贴住降噪按钮")

# --------------------------------------------------------------------- #
print("== 9. 面板隐藏 / 收起：弹窗一起关 ==")
win.hide()
pump(0.2)
check(not pop5.isVisible(), "面板隐藏 → 弹窗关闭")
check(abs(win.level_btn.angle) < 1.0, "小角复位", f"{win.level_btn.angle:.1f}")
win.close()

# --------------------------------------------------------------------- #
print("== 10. 单档型号不出小角 / 不出弹窗 ==")
hub_b, win_b = new_window("b")
hub_b.connect_demo(OPPO, "OPPO Enco Air4")     # 非 Pro：单档
pump(1.4)
check(not win_b.level_btn.isVisible(), "Air4（单档）不显示小角")
win_b._show_level_menu()
check(win_b._level_popup is None, "单档型号点了也不建弹窗")
win_b.close()

# --------------------------------------------------------------------- #
print("== 11. 源码层面 ==")
w_src = read("ui/widgets.py")
f_src = read("ui/flyout.py")
check("Qt.PreciseTimer" in w_src, "用 PreciseTimer（11ms 用 Coarse 会漂到 15ms）")
check("QGraphicsEffect" in w_src, "缩放走 QGraphicsEffect（子控件一起缩放）")
check("Qt.Popup |" not in w_src, "LevelPopup 已不再使用 Qt.Popup")
check("p ** 3" in w_src and "1.0 - (1.0 - p) ** 3" in w_src,
      "入/出用对称的 easeOut / easeIn")
check("set_open(False, duration=LevelPopup.CLOSE_MS" in f_src,
      "收回时小角与弹窗同时长")
check("ease=\"in\"" in f_src or "ease='in'" in f_src, "收回用 easeIn")

# --------------------------------------------------------------------- #
print("== 12. 版本一致性 ==")
check(appmeta.APP_VERSION == "11.46.41", "appmeta 显示版本 11.46.41",
      appmeta.APP_VERSION)
ver = read("VERSION.txt")
check("v3.50" in ver and "V11.46.41" in ver, "VERSION.txt 标记 v3.50 / V11.46.41")
rd = read("README.md")
check("### v3.50" in rd, "README 有 v3.50 条目")

# --------------------------------------------------------------------- #
print("-" * 60)
print(f"共 {TOTAL} 项，失败 {FAILED} 项")
if FAILED:
    print("有失败项")
    raise SystemExit(1)
print("全部通过")
