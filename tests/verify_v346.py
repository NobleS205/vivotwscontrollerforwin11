"""
v3.46 验证：OPPO 降噪多档型号表补齐（Free4 / Air4 Pro / Air5 Pro 等）。

需求原文：
  「但是我看 OPPO Enco Air 4 Pro 降噪也是有三个档位可调的。」

起因：v3.45 的 `MULTI_LEVEL_MODELS` 只收了 X4 / X3 / X2 / X 初代，
把 Free4 与整个 Air 系当成「只有降噪 / 通透 / 关」的单档型号 —— 连上
Enco Air4 Pro 时小角不出现，用户看到的和手机 App 里的三档对不上。

核对方式（逐个型号翻厂商官网「降噪模式」参数，不凭印象）：
  * Enco Free4     —— 官网参数：智能切换、自适应、深度、中度、轻度、通透
  * Enco Air5 Pro  —— 官网参数：智能动态、深度、中度、轻度、通透
  * Enco Air4 Pro  —— 官网 / 百科：智能动态、深度、中度、轻度 + 个性化
  * Enco Air3 Pro  —— 官网：Smart / Max / Moderate / Mild
  * OnePlus Buds Pro 3 —— Smart / Max / Moderate / Mild
  * realme Buds Air 6 Pro —— 智能 / 深度 / 中度 / 轻度 + 个性化
  * Enco X 初代    —— 只有强 / 弱两档，维持 (6, 4)

覆盖：
  1. 型号表：新增 6 款四档、Enco X 两档不变
  2. 名字归一：裸名 / 带位置后缀 / 带（演示）后缀都能命中
  3. 不误伤：未确认型号仍为空，靠回包动态发现
  4. 控制器 + 演示传输：Air4 Pro 连上即四档，切档回包正确
  5. 演示菜单：OPPO 项可选型号
  6. UI：小角出现、弹窗四行、选「轻度」生效
  7. 版本一致性

运行：python3 tests/verify_v346.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

import appmeta  # noqa: E402
from oppo import oppo_models as om  # noqa: E402
from oppo import oppo_protocol as op  # noqa: E402
from oppo.demo_transport import DemoTransport  # noqa: E402
from vivo import vivo_protocol as vp  # noqa: E402
from pods.hub import OPPO, VIVO, PodsHub  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402

TOTAL = 0
FAILED = 0

FOUR = (6, 5, 4, 11)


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
TMP = tempfile.gettempdir()


def wait(sec: float) -> None:
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def new_window(tag: str, dark: bool = True):
    s = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC",
                  f"v346_{tag}")
    s.setValue("dark", dark)
    s.setValue("collapsed", False)
    hub = PodsHub()
    win = FlyoutWindow(hub, s)
    win.resize(372, 560)
    win.show()
    wait(0.25)
    return hub, win


# --------------------------------------------------------------------- #
print("== 1. 型号表：这次补进来的型号 ==")
for name in ("OPPO Enco Free4", "OPPO Enco Air5 Pro", "OPPO Enco Air4 Pro",
             "OPPO Enco Air3 Pro", "OnePlus Buds Pro 3",
             "realme Buds Air 6 Pro"):
    got = om.noise_levels(name)
    check(got == FOUR, f"{name} → 轻/中/深/自适应", str(got))

check(om.noise_levels("OPPO Enco X4") == FOUR, "X4 仍是四档")
check(om.noise_levels("OPPO Enco X") == (6, 4), "Enco X 初代仍是两档",
      str(om.noise_levels("OPPO Enco X")))
check(len(om.MULTI_LEVEL_MODELS) == 10, "档位表共 10 款",
      str(len(om.MULTI_LEVEL_MODELS)))

print()
print("== 2. 名字归一：广播名什么写法都要认 ==")
check(om.noise_levels("Enco Air4 Pro") == FOUR, "裸名 Enco Air4 Pro")
check(om.noise_levels("OPPO Enco Air4 Pro（演示）") == FOUR,
      "带（演示）后缀（演示模式的设备名）")
check(om.noise_levels("OPPO Enco Air4 Pro L") == FOUR, "带 L/R 位置后缀")
check(om.noise_levels("Enco Air5 Pro (demo)") == FOUR, "英文括号后缀")
check(om.noise_levels("Buds Pro 3") == FOUR, "一加裸名 Buds Pro 3")
check(om.noise_levels("Buds Air 6 Pro") == FOUR, "realme 裸名 Buds Air 6 Pro")
check(om.display_name("OPPO Enco Air4 Pro") == "OPPO Enco Air4 Pro",
      "显示名保持 OPPO 全名")

print()
print("== 3. 不误伤：没核实的型号仍交给回包 ==")
for name in ("OPPO Enco Air4", "OPPO Enco Air2 Pro", "OPPO Enco Free3",
             "OPPO Enco Free2", "OnePlus Buds 3", "realme Buds Air 5 Pro",
             "OPPO Enco Air4 Pro Ultra"):
    check(om.noise_levels(name) == (), f"{name} 不写死档位")
check(om.noise_levels("OPPO Enco Air4 Pro Ultra") == (),
      "「Air4 Pro Ultra」不是 Air4 Pro，不套表")

print()
print("== 4. 控制器 + 演示传输：Air4 Pro 真的四档 ==")
from oppo.controller import EarbudController  # noqa: E402

ctrl = EarbudController()
seen = []
ctrl.noise_level.connect(seen.append)
ctrl.connect_demo("OPPO Enco Air4 Pro")
wait(2.2)
check(ctrl.noise_levels == FOUR, "Air4 Pro 连上即四档（型号表预判）",
      str(ctrl.noise_levels))
check(seen and seen[-1] == op.NOISE_LEVEL_DEEP, "演示默认落在深度（4）",
      str(seen[-1:]))

ctrl.set_noise_level(op.NOISE_LEVEL_LIGHT)
wait(0.9)
check(seen[-1] == op.NOISE_LEVEL_LIGHT, "选轻度 → 回包 6", str(seen[-1]))
check(ctrl._noise_mode == 0, "点档位后仍处于「降噪」模式")

ctrl.set_noise_level(op.NOISE_LEVEL_ADAPTIVE)
wait(0.9)
check(seen[-1] == op.NOISE_LEVEL_ADAPTIVE, "选自适应 → 回包 11", str(seen[-1]))
ctrl.disconnect()
wait(0.3)

# 传输层：Air4 Pro 的掩码要有「降噪」这一层（[00][01][01][mask]）
t = DemoTransport("OPPO Enco Air4 Pro（演示）")
check(t._levels == FOUR, "演示传输按型号表给出四档", str(t._levels))
t._noise = op.NOISE_LEVEL_ADAPTIVE
check(t._noise_mask_bytes() == bytes([0x00, 0x01, 0x01, 0x00, 0x08]),
      "自适应（11）两字节掩码", t._noise_mask_bytes().hex())
t._noise = op.NOISE_LEVEL_LIGHT
check(t._noise_mask_bytes().endswith(bytes([0x40])),
      "轻度（6）→ bit6 = 0x40", t._noise_mask_bytes().hex())
t.close()

# 表外型号：仍然只有顶层「降噪」
ctrl2 = EarbudController()
ctrl2.connect_demo("OPPO Enco Air4")
wait(2.2)
check(ctrl2.noise_levels == (), "Air4（非 Pro）不出档位", str(ctrl2.noise_levels))
ctrl2.disconnect()
wait(0.2)

print()
print("== 5. hub 与演示菜单 ==")
hub = PodsHub()
hub.connect_demo(OPPO, "OPPO Enco Air4 Pro")
wait(1.3)
check(hub.noise_levels == FOUR, "hub 转发 Air4 Pro 的四档", str(hub.noise_levels))
check(hub._info.name.endswith("（演示）"), "演示设备名带标记",
      hub._info.name)
check(hub._info.name.startswith("OPPO Enco Air4 Pro"),
      "设备名保留所选型号", hub._info.name)

from pods.hub import OPPO_DEMO_MODELS  # noqa: E402

demo_models = [m for _, m in OPPO_DEMO_MODELS]
check(len(demo_models) == 5, "演示菜单 5 个型号", str(len(demo_models)))
for model in ("OPPO Enco X4", "OPPO Enco Free4", "OPPO Enco Air5 Pro",
              "OPPO Enco Air4 Pro", "OPPO Enco X"):
    check(model in demo_models, f"演示菜单含 {model}")
check(om.noise_levels("OPPO Enco X") == (6, 4)
      and all(om.noise_levels(m) == FOUR for m in demo_models
              if m != "OPPO Enco X"),
      "菜单里的型号确实分别对应四档 / 两档")
flyout_src = read("ui/flyout.py")
tray_src = read("ui/tray.py")
check(flyout_src.count("OPPO_DEMO_MODELS") >= 2 and "OPPO_DEMO_MODELS" in tray_src,
      "浮窗两处 + 托盘一处都用同一份菜单数据")

print()
print("== 6. UI：Air4 Pro 的小角与弹窗 ==")
hub_a, win = new_window("a")
hub_a.connect_demo(OPPO, "OPPO Enco Air4 Pro")
wait(1.4)
check(win.level_btn.isVisible(), "Air4 Pro + 降噪 → 小角出现")
# v3.46：小角必须挂在「降噪」段按钮内部右端，而不是整排控件右侧
anc_btn = win.noise_seg.button_for(int(vp.NoiseMode.ANC))
check(win.level_btn.parent() is anc_btn, "小角的父控件 = 「降噪」按钮")
g_chev, g_anc = win.level_btn.geometry(), anc_btn.geometry()
check(0 <= g_chev.x() and g_chev.x() + g_chev.width() <= g_anc.width(),
      "小角横向落在降噪按钮内", f"{g_chev.x()}+{g_chev.width()} / {g_anc.width()}")
check(0 <= g_chev.y() and g_chev.y() + g_chev.height() <= g_anc.height(),
      "小角纵向落在降噪按钮内", f"{g_chev.y()}+{g_chev.height()} / {g_anc.height()}")
check(g_chev.x() > g_anc.width() * 0.5, "小角贴按钮右端，不离文字太远",
      f"x={g_chev.x()} / w={g_anc.width()}")
off_btn = win.noise_seg.button_for(int(vp.NoiseMode.OFF))
if off_btn is not None:
    g_off = off_btn.geometry()
    check(g_anc.x() + g_anc.width() <= g_off.x() + 1,
          "小角没有越界到「关闭」按钮", f"{g_anc.x()}+{g_anc.width()} vs {g_off.x()}")
check("深度" in win.level_btn.toolTip(), "小角 tooltip 带当前档位",
      win.level_btn.toolTip())

win._show_level_menu()
wait(0.3)
pop = win._level_popup
check(pop is not None and pop.isVisible(), "点小角弹出二级弹窗")
rows = []
if pop is not None:
    for b in pop.findChildren(QPushButton):
        labels = [l.text() for l in b.findChildren(QLabel)]
        rows.append(labels)
check(len(rows) == 4, "弹窗四行（含自适应）", str(len(rows)))
check([r[0] for r in rows] == ["轻度", "中度", "深度", "自适应"],
      "顺序为 轻度→中度→深度→自适应", str([r[0] for r in rows]))
check(rows[2][1] == "\u2713", "当前档位（深度）带勾")
if pop is not None:
    pop.close()

win._apply_noise_level(op.NOISE_LEVEL_LIGHT)
wait(1.0)
check(win._noise_level == op.NOISE_LEVEL_LIGHT, "选「轻度」后档位更新",
      str(win._noise_level))
check("轻度" in win.level_btn.toolTip(), "tooltip 跟着变成轻度",
      win.level_btn.toolTip())
win.close()

# 初代仍是两档，别被这次改动带跑
hub_b, win_b = new_window("b")
hub_b.connect_demo(OPPO, "OPPO Enco X")
wait(1.4)
win_b._show_level_menu()
wait(0.3)
pop_b = win_b._level_popup
texts_b = []
if pop_b is not None:
    for b in pop_b.findChildren(QPushButton):
        texts_b.append([l.text() for l in b.findChildren(QLabel)][0])
check(texts_b == ["轻度", "深度"], "Enco X 弹窗仍只有 轻度/深度", str(texts_b))
if pop_b is not None:
    pop_b.close()
win_b.close()

# vivo 链路：v3.51 起有自己的七档，档位名不与 OPPO 共用一张表
hub_c, win_c = new_window("c")
hub_c.connect_demo(VIVO, "vivo TWS 5")
wait(1.4)
check(hub_c.noise_levels == (3, 1, 0, 2, 5, 6, 7), "vivo 走自己的七档",
      str(hub_c.noise_levels))
check(hub_c.noise_level_label(3) == "自动调节", "vivo 的 03 = 自动调节")
win_c.close()

print()
print("== 7. 版本与文案 ==")
check(appmeta.APP_VERSION == "11.46.41", "appmeta 显示版本 11.46.41",
      appmeta.APP_VERSION)
check(appmeta.version_text() == "软件版本 V11.46.41", "关于页文案一致")
vt = read("VERSION.txt")
check("V11.46.41" in vt, "VERSION.txt 显示版本")
check("v3.50" in vt, "VERSION.txt 包标记 v3.50")
check("Air4 Pro" in vt, "VERSION.txt 写明 Air4 Pro")
readme = read("README.md")
check("### v3.50" in readme.split("### v3.45")[0], "README 顶部有 v3.50 条目")
# 锚点固定在 v3.46 条目本身：它讲的是 Air4 Pro，不该跟着最新版号漂
check("Air4 Pro" in readme.split("### v3.46")[1][:2500],
      "README v3.46 条目写明 Air4 Pro 的三档")
check("v3.46 修正" in readme, "README 标出对 v3.45 说法的修正")

print()
print(f"===== {TOTAL - FAILED}/{TOTAL} 项通过 =====")
if FAILED:
    print(f"!! {FAILED} 项失败")
    sys.exit(1)
print("全部通过")
