"""
v3.30 验证：vivo / iQOO 全型号能力表与界面显隐一致。

背景：v3.29 之前能力表只覆盖 25 个型号，而上游官方 tws_config.json 是 41 个；
掉进「未知型号」分支的 16 个型号被乐观全开 —— 结果是 **vivo TWS Air / TWS 5i /
Neo 这类没有 ANC 的耳机，界面上照样出现「降噪 / 关闭 / 通透」三档**。
另外 `vivo_models._MODELS`（23 条）与 `vivo_features._KNOWN`（25 条）各抄一份，
本身就会漂移。

本脚本覆盖：
  1. 型号表与能力表同源：41 个型号，一一对应，无重复、无孤儿
  2. 上游快照覆盖：41 个型号在上游声明的能力与本程序一致
  3. 逐型号界面显隐：降噪 / 空间音频 / 低延迟 / 双连 / 查找 完全按能力位
  4. 无 ANC 型号（TWS Air / 5i / Neo）：不显示降噪
  5. TWS 3e：双连为强制常开 → 不显示分区，也不发 0x0249
  6. 收紧的兜底：非降噪型号回报「关闭」不补分区，回报「降噪」才补
  7. 端到端：TWS 5 上降噪 / 空间音频 / 低延迟 / EQ / 查找 都能往返生效

运行：QT_QPA_PLATFORM=offscreen python3 tests/verify_v330.py
"""

from __future__ import annotations

import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QSettings  # noqa: E402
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


from vivo import vivo_protocol as vp  # noqa: E402
from vivo.controller import EarbudController, DeviceInfo  # noqa: E402
from vivo.demo_transport import DemoTransport  # noqa: E402
from vivo.vivo_features import _KNOWN, resolve  # noqa: E402
from vivo.vivo_models import MODELS, find_model, normalize  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402

#: 上游 tws_config.json 的 41 个型号（`python tools/` 里也有一份同样快照，
#: 这里写死是为了让「上游新增型号 / 我们漏抄」这件事在测试里直接暴露）
UPSTREAM = {
    "iQOO 耳机": {"noise", "find", "spatial", "dual", "game"},
    "iQOO TWS 1": {"noise", "find"},
    "iQOO TWS 1e": {"noise", "find"},
    "iQOO TWS 1i": {"find"},
    "iQOO TWS 2": {"noise", "find", "game"},
    "iQOO TWS 5": {"noise", "find", "spatial", "dual", "game"},
    "iQOO TWS 5e": {"noise", "find", "dual", "game"},
    "iQOO TWS 5i": {"find", "dual", "game"},
    "iQOO TWS Air": {"find"},
    "iQOO TWS Air2": {"find"},
    "iQOO TWS Air3": {"find", "game"},
    "iQOO TWS Air3 Pro": {"noise", "find", "game"},
    "iQOO TWS Air Pro": {"noise", "find"},
    "vivo 耳机": {"noise", "find", "spatial", "dual", "game"},
    "vivo TWS 1": set(),
    "vivo TWS 2": {"noise", "find"},
    "vivo TWS 2e": {"find"},
    "vivo TWS 3": {"noise", "find"},
    "vivo TWS 3e": {"noise", "find", "wear", "dual"},
    "vivo TWS 3i": {"find"},
    "vivo TWS 3 Pro": {"noise", "find"},          # + spatial（本程序额外）
    "vivo TWS 4": {"noise", "find", "game"},      # + spatial（本程序额外）
    "vivo TWS 4 Hi-Fi": {"noise", "find", "game"},
    "vivo TWS 5": {"noise", "find", "spatial", "dual", "game"},
    "vivo TWS 5e": {"noise", "find", "dual", "game"},
    "vivo TWS 5 Hi-Fi": {"noise", "find", "spatial", "dual", "game"},
    "vivo TWS 5i": {"find", "dual", "game"},
    "vivo TWS 5 Pro": {"noise", "find", "spatial", "dual", "game"},
    "vivo TWS A1": {"find"},
    "vivo TWS A1 Pro": {"noise", "find"},
    "vivo TWS A2": {"find"},
    "vivo TWS A3": {"find"},
    "vivo TWS A4": {"find", "game"},
    "vivo TWS A5": {"find", "dual", "game"},
    "vivo TWS Air": {"find"},
    "vivo TWS Air2": {"find"},
    "vivo TWS Air3": {"find", "game"},
    "vivo TWS Air3 Pro": {"noise", "find", "game"},
    "vivo TWS Air Pro": {"noise", "find"},
    "vivo TWS Neo": {"find"},
    "vivo TWS X1": {"noise", "find"},
}

#: 本程序相对上游额外声明的空间音频（官方产品页有，tws_config 里没有）
EXTRA_SPATIAL = {"vivo TWS 3 Pro", "vivo TWS 4", "vivo TWS 4 Hi-Fi",
                 "vivo TWS 5e", "iQOO TWS 5e"}

# --------------------------------------------------------------------- #
print("\n== 1. 型号表与能力表同源 ==")
check(len(MODELS) == 41, "共 41 个型号", str(len(MODELS)))
check(len(_KNOWN) == 41, "归一化后仍是 41 个键（无撞名）", str(len(_KNOWN)))
check(all(find_model(n) == n for n in MODELS), "find_model 认得出每一个型号")
check(all(normalize(n) in _KNOWN for n in MODELS), "每个型号在能力表里都有条目")

# --------------------------------------------------------------------- #
print("\n== 2. 与上游快照对齐 ==")
mismatch = []
for name, caps in UPSTREAM.items():
    ours = set(resolve(name).supported)
    expect = set(caps) | ({"spatial"} if name in EXTRA_SPATIAL else set())
    if ours != expect:
        mismatch.append(f"{name}: 本程序{sorted(ours)} vs 期望{sorted(expect)}")
check(not mismatch, "41 个型号能力与上游一致（另有 5 个型号额外声明空间音频）",
      "；".join(mismatch[:3]))
check(all("spatial" in resolve(n).supported for n in EXTRA_SPATIAL),
      "TWS 3 Pro / 4 / 4 Hi-Fi / vivo·iQOO 5e 保留空间音频（官方规格有）")

# --------------------------------------------------------------------- #
print("\n== 3. 逐型号界面显隐 ==")
ctrl = EarbudController()
s = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC", "v330_ui")
s.setValue("dark", True)
s.setValue("collapsed", False)
win = FlyoutWindow(ctrl, s)
win.resize(372, 540)
win.show()
win._connected = True          # 只测显隐，不建真实连接

bad = []
for name in MODELS:
    fs = resolve(name)
    ctrl.features = fs
    win._noise_seen = False
    win._apply_feature_visibility()
    app.processEvents()
    want = {
        "noise": "noise" in fs.supported,
        "spatial": fs.visible("spatial"),
        "game": fs.visible("game"),
        "dual": fs.visible("dual"),
        "find": "find" in fs.supported,
    }
    got = {
        "noise": not win.noise_seg.isHidden(),
        "spatial": not win.spatial_row.isHidden(),
        "game": not win.game_row.isHidden(),
        "dual": not win.multi_box.isHidden(),
        "find": not win.find_btn.isHidden(),
    }
    if want != got:
        bad.append(f"{name}: 期望{want} 实际{got}")
check(not bad, "41 个型号的控件显隐与能力位一一对应", "；".join(bad[:3]))

# --------------------------------------------------------------------- #
print("\n== 4. 无 ANC 型号不再显示降噪 ==")
for name in ("vivo TWS Air", "vivo TWS 5i", "vivo TWS Neo"):
    ctrl.features = resolve(name)
    win._noise_seen = False
    win._apply_feature_visibility()
    check(win.noise_seg.isHidden() and win.noise_label.isHidden(),
          f"{name}：不显示降噪 / 通透")

ctrl.features = resolve("vivo TWS 5")
win._apply_feature_visibility()
check(not win.noise_seg.isHidden(), "对照组 TWS 5：显示降噪")

# --------------------------------------------------------------------- #
print("\n== 5. TWS 3e 双连强制常开 ==")
ctrl.features = resolve("vivo TWS 3e")
win._apply_feature_visibility()
check(win.multi_box.isHidden(), "不显示多设备分区")
check(ctrl.wants_dual() is False, "不查询 0x0249")
ctrl.features = resolve("vivo TWS 5")
check(ctrl.wants_dual() is True, "TWS 5 仍然查询 0x0249")

# --------------------------------------------------------------------- #
print("\n== 6. 兜底只在「真报了降噪/通透」时生效 ==")
ctrl.features = resolve("vivo TWS Air")
win._noise_seen = False
win._apply_feature_visibility()
win._on_noise_mode(int(vp.NoiseMode.OFF))       # 无 ANC 的耳机即使回包也只可能是「关闭」
check(win.noise_seg.isHidden(), "回报「关闭」不补出降噪分区")
check(win._noise_seen is False, "也没有把「关闭」记成已确认")
win._on_noise_mode(int(vp.NoiseMode.ANC))        # 真报了降噪 → 才认为它有
check(not win.noise_seg.isHidden(), "回报「降噪」才补出分区")
win._noise_seen = False
win.close()

# --------------------------------------------------------------------- #
print("\n== 7. 端到端：TWS 5 各项功能往返 ==")
ctrl2 = EarbudController()
s2 = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC", "v330_e2e")
s2.setValue("dark", True)
s2.setValue("collapsed", False)
win2 = FlyoutWindow(ctrl2, s2)
win2.resize(372, 540)
win2.show()
seen = {"noise": [], "spatial": [], "game": [], "eq": [], "find": []}
ctrl2.noise_mode.connect(lambda m: seen["noise"].append(m))
ctrl2.spatial.connect(lambda v: seen["spatial"].append(v))
ctrl2.game_mode.connect(lambda v: seen["game"].append(v))
ctrl2.eq_mode.connect(lambda v: seen["eq"].append(v))
ctrl2._start(DemoTransport(), DeviceInfo("vivo TWS 5", "DEMO:00:00"))
wait(1.4)
check(sorted(ctrl2.features.supported) == sorted(
    ["noise", "find", "spatial", "dual", "game"]),
    "TWS 5 能力位正确", str(sorted(ctrl2.features.supported)))
check(not win2.noise_seg.isHidden() and not win2.spatial_row.isHidden()
      and not win2.game_row.isHidden(), "三个分区都可见")

ctrl2.set_noise(int(vp.NoiseMode.ANC))
wait(0.5)
check(seen["noise"] and seen["noise"][-1] == int(vp.NoiseMode.ANC),
      "切「降噪」耳机回包并同步选中态", str(seen["noise"][-1:]))

win2.spatial_switch.set_on(True)
wait(0.5)
check(seen["spatial"] and seen["spatial"][-1] == 1, "空间音频开关往返",
      str(seen["spatial"][-1:]))

win2.game_switch.set_on(True)
wait(0.5)
check(seen["game"] and seen["game"][-1] == 1, "低延迟开关往返", str(seen["game"][-1:]))

ctrl2.set_eq(2)
wait(0.5)
check(seen["eq"] and seen["eq"][-1] == 2, "EQ 切到「超重低音」", str(seen["eq"][-1:]))

win2.find_btn.setChecked(True)
wait(0.4)
check(win2.find_btn.text() == "停止响铃", "查找耳机进入响铃态", win2.find_btn.text())
win2.find_btn.setChecked(False)
wait(0.3)
check(win2.find_btn.text() == "查找耳机（响铃）", "停止响铃后按钮复位", win2.find_btn.text())
ctrl2.disconnect()
wait(0.3)
win2.close()

# --------------------------------------------------------------------- #
print("\n" + ("全部通过" if not FAILS else f"失败 {len(FAILS)} 项"))
for f in FAILS:
    print("  -", f)
sys.exit(1 if FAILS else 0)
