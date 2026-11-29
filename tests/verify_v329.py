"""
v3.29 验证：vivo TWS 3e 的「出声模式（降噪 / 通透）」以及双连分区的显隐。

背景（用户实测）：连接 vivo TWS 3e 时面板上没有降噪 / 通透选项。
自查结论：能力矩阵里 `vivotws3e` 本来就带 NOISE，profile 也是上游真机验证过的
`[mode, 0x03]`。所以真正脆弱的地方不是矩阵内容，而是「只按名字查矩阵」这条链：
蓝牙名带后缀 / 被改过名 → 认不出型号 → 只能靠矩阵兜底；而一旦某步 UI 代码抛错，
`_apply_feature_visibility()` 会被整块跳过，面板就变成「连上了、电量正常，但
出声模式 / 空间音频 / 多设备全都不出现」，看起来和「型号不支持」一模一样。

本脚本覆盖：
  1. vivo TWS 3e：出声模式可见；双连是强制常开 → 多设备分区隐藏、且不发 0x0249
  2. vivo TWS 5：出声模式 + 多设备都可见，仍会查询 0x0249
  3. 名字认不出（带后缀）：乐观全开 → 出声模式可见
  4. 矩阵说「无降噪」但耳机回报了 mode ⇒ 以耳机为准补出分区
  5. 断开后「亲口确认」被清空，不会带到下一台耳机
  6. UI 局部步骤抛错（换图失败）不再连累分区显隐
  7. 折叠态同样有紧凑降噪切换

运行：QT_QPA_PLATFORM=offscreen python3 tests/verify_v329.py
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


def settings_for(tag: str, collapsed: bool = False) -> QSettings:
    s = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC", f"v329_{tag}")
    s.setValue("dark", True)
    s.setValue("collapsed", collapsed)
    return s


from vivo.controller import EarbudController, DeviceInfo  # noqa: E402
from vivo.demo_transport import DemoTransport  # noqa: E402
from vivo.vivo_features import FeatureSet, resolve  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402


def build(name: str, tag: str, collapsed: bool = False):
    ctrl = EarbudController()
    win = FlyoutWindow(ctrl, settings_for(tag, collapsed))
    win.resize(372, 540)
    win.show()
    ctrl._start(DemoTransport(), DeviceInfo(name, "DEMO:00:00"))
    wait(1.2)
    return ctrl, win


# --------------------------------------------------------------------- #
print("\n== 1. vivo TWS 3e：出声模式可见，多设备分区隐藏 ==")
ctrl, win = build("vivo TWS 3e", "tws3e")
check(ctrl.profile.label.startswith("vivo TWS 3e"), "TWS 3e 用实测 v3 profile",
      ctrl.profile.label)
check(ctrl.features.has("noise"), "能力矩阵声明了降噪")
check(not win.noise_seg.isHidden() and not win.noise_label.isHidden(),
      "出声模式（降噪 / 关闭 / 通透）可见")
check(win.noise_seg._group.buttons()[0].text() == "降噪", "第一个选项是「降噪」")
check(win.multi_label.isHidden() and win.multi_box.isHidden(),
      "多设备分区隐藏（TWS 3e 双连强制常开，耳机不实现 0x0249）")
check(ctrl.wants_dual() is False, "不会去查 0x0249")
check(ctrl.features.visible("dual") is False and ctrl.features.has("dual") is True,
      "dual 仍是「有能力、只是强制常开」")
ctrl.disconnect()
wait(0.3)
win.close()

# --------------------------------------------------------------------- #
print("\n== 2. vivo TWS 5：出声模式 + 多设备都可见 ==")
ctrl, win = build("vivo TWS 5", "tws5")
check(not win.noise_seg.isHidden(), "出声模式可见")
check(not win.multi_label.isHidden(), "多设备分区可见")
check(ctrl.wants_dual() is True, "会查询 0x0249")
ctrl.disconnect()
wait(0.3)
win.close()

# --------------------------------------------------------------------- #
print("\n== 3. 名字带后缀（矩阵认不出）⇒ 乐观全开 ==")
ctrl, win = build("vivo TWS 3e (L)", "suffix")
check(ctrl.features.supported == resolve(None).supported, "退回「未知型号乐观全开」")
check(not win.noise_seg.isHidden(), "出声模式仍然可见")
ctrl.disconnect()
wait(0.3)
win.close()

# --------------------------------------------------------------------- #
print("\n== 4. 矩阵说无降噪，但耳机回报了 mode ⇒ 以耳机为准 ==")
ctrl, win = build("vivo TWS 3e", "rescue")
ctrl.features = FeatureSet(frozenset({"find"}), frozenset())
win._noise_seen = False          # 清掉「演示传输已经回报过 mode」的影响
win._apply_feature_visibility()
check(win.noise_seg.isHidden(), "先按矩阵隐藏（模拟矩阵判断失误）")
win._on_noise_mode(0)
check(win._noise_seen is True, "记录了「耳机亲口确认」")
check(not win.noise_seg.isHidden() and not win.noise_label.isHidden(),
      "回报 mode 后补出「出声模式」")
check(win.noise_seg._group.checkedId() == 0, "选中态同步为「降噪」", str(win.noise_seg._group.checkedId()))

# --------------------------------------------------------------------- #
print("\n== 5. 断开清空确认，不带到下一台 ==")
ctrl.disconnect()
wait(0.4)
check(win._noise_seen is False, "断开后 _noise_seen 清零")
win.close()

# --------------------------------------------------------------------- #
print("\n== 6. UI 局部步骤抛错不连累分区显隐 ==")
ctrl = EarbudController()
win = FlyoutWindow(ctrl, settings_for("robust"))
win.show()
orig = win._apply_device_photo


def boom(_name):
    raise RuntimeError("照片切换失败（模拟）")


win._apply_device_photo = boom  # type: ignore[method-assign]
ctrl._start(DemoTransport(), DeviceInfo("vivo TWS 3e", "DEMO:00:00"))
wait(1.2)
check(not win.noise_seg.isHidden(), "换图抛错时出声模式照样出现")
check(not win.eq_box.isHidden(), "EQ 也照样出现")
win._apply_device_photo = orig  # type: ignore[method-assign]
ctrl.disconnect()
wait(0.3)
win.close()

# --------------------------------------------------------------------- #
print("\n== 7. 折叠态：紧凑降噪切换 ==")
ctrl, win = build("vivo TWS 3e", "collapsed", collapsed=True)
check(win.collapsed is True, "处于折叠态")
check(not win.collapsed_noise_seg.isHidden(), "折叠态仍有紧凑降噪 / 通透切换")
check(win.noise_seg.isHidden(), "展开态分段隐藏")
ctrl.disconnect()
wait(0.3)
win.close()

# --------------------------------------------------------------------- #
print("\n" + ("全部通过" if not FAILS else f"失败 {len(FAILS)} 项"))
for f in FAILS:
    print("  -", f)
sys.exit(1 if FAILS else 0)
