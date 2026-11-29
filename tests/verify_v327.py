"""
v3.27 验证：vivo「耳机在仓充电」图标（在盒 + 未充满 ⇒ 显示充电中）。

背景：vivo 固件在「耳机放回仓、保持开盖连接」时，0x8207 只置仓的充电位
（p[4] bit2），左右耳的 bit0/bit1 保持 0，于是面板上仓有闪电、耳机没有。
0x820D 的「在盒」位是可靠的，而「在盒 + 未充满」物理上必然在充电，
因此用它在 UI 层补出图标。

覆盖点（全部离线，不需要真机 / Windows / 蓝牙）：
  1. 在盒 + 80% ⇒ 显示充电中（固件位为 0）
  2. 在盒 + 100% ⇒ 不显示（已充满，不谎报）
  3. 在盒 + 电量未知 ⇒ 不显示
  4. 出仓未佩戴 ⇒ 不显示（推导只认 in_case）
  5. 报文顺序反转（先电量后佩戴 / 先佩戴后电量）结果一致
  6. 单耳在盒只影响对应那只耳朵
  7. 固件置位优先：不在盒但 hw_charging=True 仍然显示
  8. 华为链路不参与推导（wear_aggregate / 非 vivo 品牌）
  9. 断开后缓存清空，不会带到下一台耳机

运行：QT_QPA_PLATFORM=offscreen python3 tests/verify_v327.py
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


def wait(sec: float = 0.5) -> None:
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def settings_for(tag: str) -> QSettings:
    s = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC", f"t_{tag}")
    s.setValue("dark", True)
    s.setValue("collapsed", False)
    return s


from pods.detect import HUAWEI, VIVO  # noqa: E402
from pods.hub import PodsHub  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402


def icon(pill) -> bool:
    """BatteryPill 最近一次实际应用的充电标志。"""
    args = getattr(pill, "_last_args", None)
    return bool(args[1]) if args else False


def text(pill) -> str:
    return getattr(pill, "_last_args", (None, None, None, "?"))[3] if hasattr(pill, "_last_args") else "?"


hub = PodsHub()
win = FlyoutWindow(hub, settings_for("v327"))
hub.connect_demo(VIVO)
wait(1.2)
check(hub.vendor == VIVO, "演示 demo 走 vivo 链路", hub.vendor)

print("\n== 1. 在盒 + 未充满 ⇒ 补出充电图标 ==")
# 先给一个「刚连上、无在盒信息」的基线
win._on_wear("removed", "removed")
win._on_battery(80, False, 79, False, 100, True)
check(not icon(win.bt_l) and not icon(win.bt_r), "基线：不在盒且固件未置位 → 无图标")
win._on_wear("in_case", "in_case")
check(icon(win.bt_l) and icon(win.bt_r), "双耳在盒 + 80%/79% → 双耳显示充电中")
check(win.bt_l._percent == 80, "电量数值不受推导影响", str(win.bt_l._percent))

print("\n== 2. 已充满 / 电量未知 ⇒ 不显示 ==")
win._on_battery(100, False, 100, False, 100, True)
check(not icon(win.bt_l) and not icon(win.bt_r), "在盒但 100% → 不显示（不谎报）")
win._on_battery(-1, False, -1, False, 100, True)
check(not icon(win.bt_l) and not icon(win.bt_r), "在盒但电量未知 → 不显示")

print("\n== 3. 出仓后立刻回落 ==")
win._on_battery(80, False, 79, False, -1, False)
win._on_wear("removed", "removed")
check(not icon(win.bt_l) and not icon(win.bt_r), "出仓（removed）→ 图标收起")

print("\n== 4. 报文顺序无关 ==")
win._on_wear("unknown", "unknown")
win._on_battery(60, False, 61, False, 100, True)
check(not icon(win.bt_l), "只有电量帧（尚无在盒信息）→ 不显示")
win._on_wear("in_case", "in_case")
check(icon(win.bt_l) and icon(win.bt_r), "佩戴帧后到达 → 立即补上图标")

print("\n== 5. 单耳在盒只影响该耳 ==")
win._on_battery(50, False, 55, False, 100, True)
win._on_wear("in_case", "worn")
check(icon(win.bt_l) and not icon(win.bt_r), "左在盒右佩戴 → 只有左耳显示充电")

print("\n== 6. 固件置位优先 ==")
win._on_wear("removed", "removed")
win._on_battery(40, True, 41, False, 100, False)
check(icon(win.bt_l) and not icon(win.bt_r), "不在盒但固件说在充 → 左耳照旧显示")

print("\n== 7. 华为链路不推导 ==")
hub.connect_demo(HUAWEI, "HUAWEI FreeClip 2")
wait(1.2)
check(hub.vendor == HUAWEI, "已切到华为链路", hub.vendor)
win._on_battery(70, False, 71, False, 100, True)
win._on_wear("in_case", "in_case")
check(not icon(win.bt_l) and not icon(win.bt_r), "华为：即使出现 in_case 也不推导（is_charging 为权威）")
win._on_battery(70, True, 71, False, 100, True)
check(icon(win.bt_l) and not icon(win.bt_r), "华为：驱动给的 is_charging 正常透传")

print("\n== 8. 断开清缓存 ==")
win._on_connected(False)
check(win._buds_bat == (-1, False, -1, False) and win._buds_wear == ("unknown", "unknown"),
      "断开后推导缓存被清空", f"{win._buds_bat} / {win._buds_wear}")

print("\n== 9. 兼容裸 vivo 控制器（无 vendor 属性）==")
from vivo.controller import EarbudController  # noqa: E402

raw = EarbudController()
raw_win = FlyoutWindow(raw, settings_for("v327_raw"))
raw_win._on_wear("in_case", "in_case")
raw_win._on_battery(66, False, 67, False, 90, True)
check(icon(raw_win.bt_l) and icon(raw_win.bt_r),
      "未走 PodsHub（ctrl.vendor 为空）也能推导", str(getattr(raw, "vendor", "<无属性>")))

print("\n" + "=" * 60)
if FAILS:
    print(f"失败 {len(FAILS)} 项：")
    for f in FAILS:
        print("  -", f)
    raise SystemExit(1)
print("全部通过（v3.27 在盒充电推导）")
