"""
v3.45 验证：OPPO 降噪多档调节（轻度 / 中度 / 深度 / 自适应）。

需求原文：
  「B 吧，另外你查询下 OPPO 哪一些耳机降噪是支持多档调节的，支持多档调节的
    你就给它适配上多档调节选项。UI 方面，当选择到降噪档位的时候，右侧出现一
    个向下的小角图标点击它，就出现一个二级弹窗，可以选择轻度、中度、深度，或
    者有自适应的话，再加上一个自适应。」

协议事实（`oppo_protocol` 注释与公开资料一致）：
  * 0 关闭 / 1 降噪（顶层）/ 2 通透；
  * 降噪节点下的子档：4 深度、5 中度、6 轻度、7 智能、11 自适应
    （12/13/14 是自适应的环境子档）；
  * 下发 `0x0404 [01][01][掩码]`，掩码是位图，bit N = protocolIndex N。

覆盖：
  1. 协议：档位常量、level_of 归一、掩码字节数（11 要两字节）
  2. 型号表：X4/X3/X2/Free4/Air4·5 Pro 四档、X 初代两档、单档为空、X4 Ultra 不误套
  3. 控制器：型号预判 + 回包动态发现 + 单档不出档位 + 切档回读
  4. hub：noise_level 信号与 noise_levels 属性转发
  5. UI：小角显隐四态、弹窗条目与勾选、选项下发、折叠态不显示
  6. 文案与版本

运行：python3 tests/verify_v345.py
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
from pods.hub import OPPO, VIVO, PodsHub  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402
from ui.widgets import LEVEL_TEXT  # noqa: E402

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
TMP = tempfile.gettempdir()


def wait(sec: float) -> None:
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def new_window(tag: str, dark: bool = True):
    s = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC",
                  f"v345_{tag}")
    s.setValue("dark", dark)
    s.setValue("collapsed", False)
    hub = PodsHub()
    win = FlyoutWindow(hub, s)
    win.resize(372, 560)
    win.show()
    wait(0.25)
    return hub, win


# --------------------------------------------------------------------- #
print("== 1. 协议：档位常量与归一 ==")
check(op.NOISE_LEVEL_DEEP == 4 and op.NOISE_LEVEL_MID == 5
      and op.NOISE_LEVEL_LIGHT == 6, "4/5/6 = 深度/中度/轻度")
check(op.NOISE_LEVEL_ADAPTIVE == 11, "11 = 自适应")
check(op.NOISE_LEVEL_SMART in op.ADAPTIVE_INDEXES, "7（智能）归入「自动」类")
check({12, 13, 14} <= op.ADAPTIVE_INDEXES, "12/13/14 自适应子档一并归一")

check(op.level_of(4) == 4 and op.level_of(6) == 6, "level_of 原样返回 4/6")
check(op.level_of(7) == 11 and op.level_of(12) == 11,
      "level_of 把智能/环境子档统一成 11（自适应）")
check(op.level_of(1) is None and op.level_of(0) is None,
      "顶层 index（关闭/降噪）没有档位含义 → None")
check(op.level_of(None) is None and op.level_of("x") is None,
      "非法输入不抛异常")

check(op.is_level_index(11) and not op.is_level_index(2),
      "is_level_index 只认强度子档")
check([k for k, _ in op.NOISE_LEVEL_ORDER] == [6, 5, 4, 11],
      "菜单顺序是 轻→中→深→自适应")

print()
print("== 2. 下发帧：掩码位图 ==")
f4 = op.cmd_noise_set_level(4)
f11 = op.cmd_noise_set_level(11)
check(f4.hex().endswith("10"), "深度（4）→ 单字节掩码 0x10", f4.hex()[-8:])
check(f11.hex().endswith("01010008"),
      "自适应（11）→ 两字节掩码 0x0800（小端 00 08）", f11.hex()[-10:])
# 帧结构：[AA][len varint][00 00][cmd LE][seq][len LE][payload]
check(f4[4:6] == f11[4:6] == bytes([0x04, 0x04]),
      "深度与自适应都走 0x0404 设置命令（只差掩码）", f4[4:6].hex())

print()
print("== 3. 型号表：哪些 OPPO 耳机有多档 ==")
X4 = om.noise_levels("OPPO Enco X4")
check(X4 == (6, 5, 4, 11), "Enco X4 = 轻/中/深/自适应", str(X4))
check(om.noise_levels("OPPO Enco X3") == (6, 5, 4, 11), "Enco X3 同样四档")
check(om.noise_levels("Enco X2") == (6, 5, 4, 11),
      "裸名 Enco X2 也能查（广播名常不带 OPPO）")
check(om.noise_levels("OPPO Enco X") == (6, 4),
      "Enco X 初代只有强/弱两档（无中度、无自适应）")
# v3.46 修正：Free4 / Air4·5 Pro 经官网参数核对确实有强度档，已并入型号表
check(om.noise_levels("OPPO Enco Free4") == (6, 5, 4, 11),
      "Free4 官网列智能/自适应/深/中/轻 → 四档")
check(om.noise_levels("OPPO Enco Air3") == (), "Air3 无 ANC → 无档位")
check(om.noise_levels("OPPO Enco X4 Ultra") == (),
      "X4 Ultra 是未收录型号，不套 X4 的档位表")
check(om.noise_levels("OnePlus Buds 3") == (),
      "未确认型号不写死（留给回包动态发现）")

print()
print("== 4. 控制器：型号预判 + 回包动态发现 ==")
from oppo.controller import EarbudController  # noqa: E402

ctrl = EarbudController()
levels_seen = []
ctrl.noise_level.connect(levels_seen.append)
ctrl.connect_demo("OPPO Enco X4")
# 初始命令是逐条发的（每条间隔 0.18s），等够一轮再断言
wait(2.2)
check(ctrl.noise_levels == (6, 5, 4, 11), "X4 连上即有四档（型号表预判）",
      str(ctrl.noise_levels))
check(levels_seen and levels_seen[-1] == 4,
      "演示默认落在深度档，UI 收到 index=4", str(levels_seen[-1:]))

ctrl.set_noise_level(op.NOISE_LEVEL_MID)
wait(0.9)
check(levels_seen[-1] == op.NOISE_LEVEL_MID, "选中度 → 回包 5", str(levels_seen[-1]))

ctrl.set_noise_level(op.NOISE_LEVEL_ADAPTIVE)
wait(0.9)
check(levels_seen[-1] == op.NOISE_LEVEL_ADAPTIVE, "选自适应 → 回包 11",
      str(levels_seen[-1]))
check(ctrl._noise_mode == 0, "点档位后仍处于「降噪」模式")
ctrl.disconnect()
wait(0.3)

ctrl2 = EarbudController()
seen2 = []
ctrl2.noise_level.connect(seen2.append)
ctrl2.connect_demo("OPPO Enco Air4")   # 非 Pro：单档样本
wait(2.2)
check(ctrl2.noise_levels == (), "Air4（非 Pro）演示不放出档位（单档）",
      str(ctrl2.noise_levels))
check(seen2 and seen2[-1] == -1, "单档型号上报 -1（无档位信息）", str(seen2[-1:]))
ctrl2.disconnect()
wait(0.2)

# 动态发现：型号表里没有、但回包带子档 → 自动放开
ctrl3 = EarbudController()
ctrl3.connect_demo("OnePlus Buds Pro 3")
wait(0.5)
ctrl3._handle_noise(bytes([0x00, 0x01, 0x01, 1 << 5]))
wait(0.1)
check(5 in ctrl3.noise_levels, "未收录型号回包 index=5 → 动态放开档位",
      str(ctrl3.noise_levels))
ctrl3.disconnect()
wait(0.2)

print()
print("== 5. hub：信号与档位属性转发 ==")
hub = PodsHub()
got = []
hub.noise_level.connect(got.append)
check(hub.noise_levels == (), "未连接时 hub 档位为空")
hub.connect_demo(OPPO, "OPPO Enco X4")
wait(1.3)
check(hub.noise_levels == (6, 5, 4, 11), "hub 转发当前耳机的档位",
      str(hub.noise_levels))
check(got and got[-1] == 4, "hub 转发 noise_level 信号", str(got[-1:]))
hub.set_noise_level(6)
wait(0.9)
check(got[-1] == 6, "hub.set_noise_level 直达控制器", str(got[-1]))

print()
print("== 6. UI：小角、弹窗、选择 ==")
hub_a, win = new_window("a")
hub_a.connect_demo(OPPO, "OPPO Enco X4")
wait(1.4)
check(win.level_btn.isVisible(), "X4 + 选中降噪 → 小角出现")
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
check([r[1] for r in rows].count("\u2713") == 1, "只有一个勾")
if pop is not None:
    pop.close()

win._apply_noise_level(op.NOISE_LEVEL_MID)
wait(1.0)
check(win._noise_level == op.NOISE_LEVEL_MID, "选「中度」后档位更新",
      str(win._noise_level))
check("中度" in win.level_btn.toolTip(), "tooltip 跟着变成中度",
      win.level_btn.toolTip())

win.ctrl.set_noise(1)          # 关闭
wait(0.9)
check(not win.level_btn.isVisible(), "切到「关闭」→ 小角隐藏")

win.ctrl.set_noise(0)          # 回降噪
wait(0.9)
check(win.level_btn.isVisible(), "切回「降噪」→ 小角重新出现")

win.toggle_collapsed()
wait(0.8)
check(not win.level_btn.isVisible(), "折叠态不显示小角")
win.toggle_collapsed()
wait(0.8)
check(win.level_btn.isVisible(), "展开回来仍显示")
win.close()

# 初代：两档
hub_b, win_b = new_window("b")
hub_b.connect_demo(OPPO, "OPPO Enco X")
wait(1.4)
check(hub_b.noise_levels == (6, 4), "Enco X 初代只有两档", str(hub_b.noise_levels))
win_b._show_level_menu()
wait(0.3)
pop_b = win_b._level_popup
texts_b = []
if pop_b is not None:
    for b in pop_b.findChildren(QPushButton):
        texts_b.append([l.text() for l in b.findChildren(QLabel)][0])
check(texts_b == ["轻度", "深度"], "初代弹窗只有 轻度/深度", str(texts_b))
if pop_b is not None:
    pop_b.close()
win_b.close()

# vivo：v3.51 起有自己的七档（码位与 OPPO 完全不同，不能互相串味）
hub_c, win_c = new_window("c")
hub_c.connect_demo(VIVO, "vivo TWS 5")
wait(1.4)
check(hub_c.noise_levels == (3, 1, 0, 2, 5, 6, 7), "vivo 走自己的七档",
      str(hub_c.noise_levels))
check(hub_c.noise_level_label(5) == "飞机" and LEVEL_TEXT[5] == "中度",
      "同一个码 05：vivo 是飞机、OPPO 是中度，互不污染")
win_c.close()

print()
print("== 7. 文案一致性与版本 ==")
order_text = [t for _, t in op.NOISE_LEVEL_ORDER]
check(order_text == ["轻度", "中度", "深度", "自适应"], "协议侧文案一致",
      str(order_text))
check(all(LEVEL_TEXT[k] == v for k, v in op.NOISE_LEVEL_ORDER),
      "UI 文案表与协议档位表逐项一致")

spec = read("VivoPodsCC.spec")
check("oppo" in spec.lower(), "spec 已收集 oppo 包（档位代码在包内）")

check(appmeta.APP_VERSION == "11.46.41", "appmeta 显示版本 11.46.41",
      appmeta.APP_VERSION)
check(appmeta.version_text() == "软件版本 V11.46.41", "关于页文案一致")
vt = read("VERSION.txt")
check("V11.46.41" in vt, "VERSION.txt 显示版本")
check("v3.51" in vt, "VERSION.txt 包标记 v3.51")
check("多档" in vt, "VERSION.txt 写明降噪多档")
readme = read("README.md")
check("### v3.50" in readme.split("### v3.44")[0], "README 顶部有 v3.50 条目")
# 这条断言查的是 v3.45 那条更新记录本身，锚点不该跟着版本号漂
check("自适应" in readme.split("### v3.45")[1][:2000],
      "README v3.45 条目写明档位与自适应")

print()
print(f"===== {TOTAL - FAILED}/{TOTAL} 项通过 =====")
if FAILED:
    print(f"!! {FAILED} 项失败")
    sys.exit(1)
print("全部通过")
