"""
v3.39 验证：新增「音频链路信息」二级菜单入口 + 面板数据与排版。

背景：
  Windows 不公开 A2DP 编码格式，也没有「当前码率」这种读数。这个面板能给的是
  三件确定的事 + 一件推算的事：

    确定：当前 profile（A2DP / HFP / LE Audio，由端点判定）、
          端点采样率 / 位深 / 声道（v3.40 起读设备格式 PKEY_AudioEngine_DeviceFormat）、
          端点友好名（排障用）；
    推算：标称码率（按编码 + 采样率查表；编码读不到时按 SBC 推算并标注）。

本脚本覆盖（Linux 可跑，Qt offscreen）：
  1. 版本号三处一致（V11.46.41 / v3.39）
  2. 纯逻辑：编码 → 标称码率、HFP 固定 64k、采样率兜底、文案 helper
  3. 端点判定：立体声→A2DP、Hands-Free→HFP、BTHLE→LE Audio、设备名提取
  4. probe() 在非 Windows 上返回 None（不抛异常），snapshot() 退回示例
  5. 面板：数值 / 角标 / 刻度条 / 示例态说明
  6. 菜单接线：浮窗二级菜单 + 托盘菜单都有「音频链路信息…」
  7. 文档：README / VERSION.txt 写明新增内容

运行：python3 tests/verify_v339.py
"""

from __future__ import annotations

import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

_qt = QApplication.instance() or QApplication([])

import appmeta  # noqa: E402
from pods import audiolink  # noqa: E402
from pods.hub import PodsHub  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402
from ui.linkinfo import LinkInfoDialog  # noqa: E402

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
print("== 1. 版本 ==")
check(appmeta.APP_VERSION == "11.46.41", "显示版本 11.46.41", appmeta.APP_VERSION)
check("V11.46.41" in read("README.md"), "README 记录 V11.46.41")
check("v3.39" in read("VERSION.txt"), "VERSION.txt 包标记 v3.39")
check("音频链路" in read("VERSION.txt"), "VERSION.txt 说明新增面板")


# --------------------------------------------------------------------------- #
# 2. 码率计算
# --------------------------------------------------------------------------- #
print("\n== 2. 标称码率 ==")
check(audiolink.nominal_kbps("SBC", 44100) == 328, "SBC 44.1k = 328")
check(audiolink.nominal_kbps("SBC", 48000) == 345, "SBC 48k = 345")
check(audiolink.nominal_kbps("AAC", 48000) == 256, "AAC 48k = 256")
check(audiolink.nominal_kbps("LDAC", 96000) == 990, "LDAC 96k = 990")
check(audiolink.nominal_kbps("LDAC", 48000) == 660, "LDAC 48k = 660")
check(audiolink.nominal_kbps("aptX HD", 48000) == 576, "aptX HD = 576")
check(audiolink.nominal_kbps("", 48000) == 345,
      "未知编码按 SBC 兜底（并标 estimated）")
check(audiolink.nominal_kbps("SBC", 0) == 345, "采样率缺失时取最近一档")
check(audiolink.nominal_kbps("AAC", 48000, "HFP") == 64, "HFP 链路固定 64k")


# --------------------------------------------------------------------------- #
# 3. 端点判定
# --------------------------------------------------------------------------- #
print("\n== 3. 端点判定 ==")
check(audiolink._profile_of("Headphones (FreeBuds Pro 5 Stereo)", "BTHENUM")
      == "A2DP", "立体声端点 → A2DP")
check(audiolink._profile_of("Headset (FreeBuds Pro 5 Hands-Free AG Audio)",
                            "BTHENUM") == "HFP", "Hands-Free 端点 → HFP")
check(audiolink._profile_of("耳机 (X LE Audio)", "BTHLEEnum") == "LE Audio",
      "BTHLE 枚举 → LE Audio")
check(audiolink._device_of("Headphones (FreeBuds Pro 5 Stereo)")
      == "FreeBuds Pro 5", "设备名去掉端点修饰", audiolink._device_of(
          "Headphones (FreeBuds Pro 5 Stereo)"))
check(audiolink._device_of("扬声器 (Realtek)") == "Realtek",
      "普通端点也能剥括号")


# --------------------------------------------------------------------------- #
# 4. 采集与回退
# --------------------------------------------------------------------------- #
print("\n== 4. 采集与回退 ==")
check(audiolink.probe() is None, "非 Windows 上 probe() 返回 None（不抛）")
info, real = audiolink.snapshot()
check(info is not None and real is False, "拿不到真实数据时退回示例样本")
check(info.profile == "A2DP" and info.kbps > 0, "示例样本字段完整",
      f"{info.codec_text} {info.kbps_text}")

d = audiolink.demo("HFP")
check(d.profile == "HFP" and d.kbps == 64 and d.channels == 1,
      "HFP 示例：64k / 单声道")
check(d.estimated is False, "HFP 码率不是推算（协议固定）")
check(d.rate_text == "16 kHz", "采样率文案", d.rate_text)
check(audiolink.demo("A2DP", "AAC").channel_text == "立体声", "声道文案")


# --------------------------------------------------------------------------- #
# 5. 面板
# --------------------------------------------------------------------------- #
print("\n== 5. 面板 ==")
dlg = LinkInfoDialog(dark=True)
sample = audiolink.demo("A2DP", "AAC")
dlg.apply(sample, real=True)
check(dlg.dev_lab.text() == "FreeBuds Pro 5", "设备名写入", dlg.dev_lab.text())
check(dlg.proto_lab.text() == "A2DP", "协议标签", dlg.proto_lab.text())
check(dlg.kbps_lab.text() == "256", "码率主数字", dlg.kbps_lab.text())
check(dlg.codec_chip.text() == "AAC", "编码 chip", dlg.codec_chip.text())
check(dlg.rate_val.text() == "48 kHz", "采样率格", dlg.rate_val.text())
check(dlg.bits_val.text() == "16 bit", "位深格", dlg.bits_val.text())
check(dlg.ruler.kbps == 256, "刻度条指针落在 256")
check(dlg.src_chip.text().startswith("快照"), "真实数据角标为采样时刻（v3.40 起不再写「实时」）",
      dlg.src_chip.text())

dlg.apply(sample, real=False)
check(dlg.src_chip.text() == "示例", "回退数据角标为「示例」")
check("示例数据" in dlg.note_lab.text(), "回退时说明写着示例")

# 未知编码：必须写明是推算，不能冒充实测
unknown = audiolink.demo("A2DP", "")
dlg.apply(unknown, real=True)
check("推算" in dlg.codec_chip.text(), "编码未知时写「SBC（推算）」",
      dlg.codec_chip.text())
check("推算" in dlg.kbps_unit.text(), "码率单位写明推算",
      dlg.kbps_unit.text())


# --------------------------------------------------------------------------- #
# 6. 菜单接线
# --------------------------------------------------------------------------- #
print("\n== 6. 菜单 ==")
hub = PodsHub()
settings = QSettings(os.path.join(tempfile.gettempdir(), "v339_link.ini"),
                     QSettings.IniFormat)
settings.setValue("dark", True)
win = FlyoutWindow(hub, settings)
menu = win._build_menu()
texts = [a.text() for a in menu.actions()]
check("音频链路信息…" in texts, "浮窗二级菜单含「音频链路信息…」", str(texts[:6]))
check(hasattr(win, "show_link_info"), "浮窗有 show_link_info 入口")

tray_src = read("ui/tray.py")
check("音频链路信息…" in tray_src, "托盘菜单含同一入口")
check("def show_link_info" in tray_src, "托盘也有 show_link_info")
check("linkinfo.show_link_info" in tray_src + read("ui/flyout.py"),
      "两个入口都走同一个面板实现")

link_src = read("ui/linkinfo.py")
check("QDialog" in link_src and "BitrateRuler" in link_src, "面板是独立窗口")
check("audiolink.snapshot" in link_src, "面板通过 snapshot 取数")
check("示例" in link_src, "面板对非实测数据有提示")


# --------------------------------------------------------------------------- #
# 7. 文档
# --------------------------------------------------------------------------- #
print("\n== 7. 文档 ==")
readme = read("README.md")
check("音频链路" in readme, "README 说明面板")
check("标称" in readme, "README 注明码率是标称值")
check("编码" in readme and "未公开" in readme, "README 说明编码读不到的原因")


# --------------------------------------------------------------------------- #
print("\n" + "=" * 60)
if FAILS:
    print(f"{len(FAILS)} 项失败：")
    for f in FAILS:
        print("  -", f)
    sys.exit(1)
print("全部通过（v3.39 音频链路信息）")
