"""
v3.35 验证：TWS 5e 空间音频 + vivo / iQOO 头戴实验分支。

背景：
  - TWS 5e 官方规格明确支持空间音频，但上游 tws_config 的 FeatureID 12
    漏标，导致面板整行被隐藏；
  - vivo 2026-05 首款头戴 "vivo Headphones"（XE W42）与 iQOO 头戴电竞耳机
    的系统名是英文，旧型号表只有中文 "vivo 耳机"，识别不到，功能自然用不上。

本脚本覆盖（Linux 可跑，Qt offscreen）：
  1. 版本号三处一致（V11.46.41 / v3.38）
  2. TWS 5e 能力位含空间音频；界面空间音频行可见
  3. 头戴蓝牙名 / 中文名都能识别，且不增加型号数量（仍 41 个）
  4. 头戴走独立 HEADPHONES_V4 实验 profile，能力全开
  5. 头戴界面：降噪 / 空间音频 / 低延迟 / 双连 / 查找均可见
  6. 自动识别白名单接受头戴、仍拒绝手机 / 笔记本

运行：python3 tests/verify_v335.py
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import appmeta  # noqa: E402
from pods.detect import is_supported_device, vendor_for  # noqa: E402
from vivo import vivo_protocol as vp  # noqa: E402
from vivo.controller import EarbudController  # noqa: E402
from vivo.vivo_features import resolve  # noqa: E402
from vivo.vivo_models import (MODELS, display_name, find_model,  # noqa: E402
                              is_headphones, select_profile)
from ui.flyout import FlyoutWindow  # noqa: E402

app = QApplication.instance() or QApplication([])
FAILS: list[str] = []


def check(cond, desc: str, extra: str = "") -> None:
    print(("[PASS] " if cond else "[FAIL] ") + desc + (f"  ({extra})" if extra else ""))
    if not cond:
        FAILS.append(desc)


def read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


# --------------------------------------------------------------------------- #
# 1. 版本
# --------------------------------------------------------------------------- #
check(appmeta.APP_VERSION == "11.46.41", "appmeta 显示版本为 11.46.41",
      appmeta.APP_VERSION)
readme = read("README.md")
check("### v3.35" in readme.split("### v3.34")[0], "README 顶部是 v3.35 更新要点")
version_txt = read("VERSION.txt")
check("v3.50" in version_txt and "V11.46.41" in version_txt,
      "VERSION.txt 版本标记一致")

# --------------------------------------------------------------------------- #
# 2. TWS 5e 空间音频
# --------------------------------------------------------------------------- #
fs = resolve("vivo TWS 5e")
check(fs.has("spatial"), "vivo TWS 5e 能力位包含空间音频")
check(fs.visible("spatial"), "vivo TWS 5e 空间音频不是强制常开")
check(resolve("iQOO TWS 5e").has("spatial"), "iQOO TWS 5e 同样补回空间音频")

ctrl = EarbudController()
settings = QSettings(QSettings.IniFormat, QSettings.UserScope,
                     "VivoPodsCC", "v335_ui")
settings.setValue("dark", True)
settings.setValue("collapsed", False)
win = FlyoutWindow(ctrl, settings)
win.resize(372, 540)
win.show()
win._connected = True
ctrl.features = fs
win._noise_seen = False
win._apply_feature_visibility()
app.processEvents()
check(not win.spatial_row.isHidden(), "TWS 5e 面板出现空间音频行")
check(not win.game_row.isHidden(), "TWS 5e 低延迟行仍在")

# --------------------------------------------------------------------------- #
# 3. 头戴型号识别
# --------------------------------------------------------------------------- #
check(len(MODELS) == 41, "别名不增加型号数量（仍 41 个）", str(len(MODELS)))
for name, model in [
    ("vivo Headphones", "vivo 耳机"),
    ("vivo 头戴降噪耳机", "vivo 耳机"),
    ("vivo Headphones XE W42", "vivo 耳机"),
    ("iQOO Headphones", "iQOO 耳机"),
    ("iQOO 头戴电竞耳机", "iQOO 耳机"),
]:
    check(find_model(name) == model, f"识别 {name} → {model}", str(find_model(name)))
    check(is_supported_device(name), f"白名单接受 {name}")
    check(vendor_for(name) == "vivo", f"品牌判定 vivo：{name}", vendor_for(name))
    check(is_headphones(name), f"标记为头戴：{name}")

check(display_name("vivo Headphones") == "vivo Headphones（头戴）",
      "头戴显示名可读", display_name("vivo Headphones"))

# 头戴后缀（系统名可能带型号 / 颜色）仍按家族识别
check(is_supported_device("vivo Headphones 2"), "头戴新型号按家族兼容放行")
check(find_model("vivo Headphones 2") is None, "未收录后缀不冒充具体型号")

# 手机 / 笔记本仍拒绝
for name in ("vivo X100", "iQOO 12", "HUAWEI MateBook X Pro", "HONOR MagicBook 14"):
    check(not is_supported_device(name), f"仍拒绝非耳机设备：{name}")

# --------------------------------------------------------------------------- #
# 4. 实验 profile
# --------------------------------------------------------------------------- #
for name in ("vivo Headphones", "iQOO Headphones"):
    p = select_profile(name)
    check(p is vp.HEADPHONES_V4, f"{name} 使用 HEADPHONES_V4 实验分支", p.label)
    check(p.gaia_version == vp.FAMILY_DEFAULT_V4.gaia_version,
          f"{name} 帧层与 TWS 5 同为 v{p.gaia_version}")
    check(p.noise_set_suffix == vp.FAMILY_DEFAULT_V4.noise_set_suffix,
          f"{name} 降噪 payload 套用 TWS 5")
    fs = resolve(name)
    check(fs.has("noise") and fs.has("spatial") and fs.has("game")
          and fs.has("dual") and fs.has("find"),
          f"{name} 能力全开（降噪/空间/低延迟/双连/查找）")

# --------------------------------------------------------------------------- #
# 5. 头戴界面显隐
# --------------------------------------------------------------------------- #
ctrl.features = resolve("vivo Headphones")
win._noise_seen = False
win._apply_feature_visibility()
app.processEvents()
check(not win.noise_seg.isHidden(), "头戴：降噪分段可见")
check(not win.spatial_row.isHidden(), "头戴：空间音频可见")
check(not win.game_row.isHidden(), "头戴：低延迟可见")
check(not win.multi_box.isHidden(), "头戴：多设备可见")
check(not win.find_btn.isHidden(), "头戴：查找耳机可见")

print()
if FAILS:
    print(f"{len(FAILS)} 项失败：")
    for name in FAILS:
        print("  -", name)
    raise SystemExit(1)
print("全部通过")
