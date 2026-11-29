"""
v3.40 验证：音频链路面板的数据口径修正。

用户实测反馈两个问题，这版就是修它们：

  1. 「我实际是 16 位 / 48 kHz，你为什么显示 32 bit？」
     → 旧版读 `IAudioClient::GetMixFormat`，那是**共享模式混音格式**。Windows
       音频引擎内部一律 32 位浮点混音，所以无论耳机是 16 位还是 24 位，它都
       返回 32（`wFormatTag = 3`，或 EXTENSIBLE + SubFormat = IEEE_FLOAT）。
     本版改读端点属性 `PKEY_AudioEngine_DeviceFormat`，拿设备原生格式。

  2. 「右上角写实时，但码率一直是 345，点重新检测也不变。」
     → A2DP 是恒定码率，同一编码下标称值本来就不会变，写「实时」是错的。
     本版改成显示采样时刻；数据确实没变时直说「无变化」；面板可见时每 3 秒
     真的重探，协议变化（A2DP ↔ HFP）才刷新并标「已更新」。

本脚本覆盖（Linux 可跑，Qt offscreen）：
  1. 版本号三处一致（V11.46.41 / v3.40）
  2. WAVEFORMATEX 解析：PCM16 / EXT float32 / EXT 16 有效位 / 24 有效位 / 退化
  3. probe 取值优先级：设备格式 > 混音格式 > 空
  4. 说明文案：混音 32 位浮点要解释、恒定码率要说明
  5. 面板：位深显示 16、角标是采样时刻、码率带 ≈、混音态改 caption
  6. 重检无变化 → 角标写「无变化」；_tick 只有变化才刷新
  7. 显示/隐藏时轮询定时器启停
  8. 文档写明修正

运行：python3 tests/verify_v340.py
"""

from __future__ import annotations

import os
import struct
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
from ui.linkinfo import LinkInfoDialog  # noqa: E402

FAILS: list[str] = []
TOTAL = 0


def check(cond, desc: str, extra: str = "") -> None:
    global TOTAL
    TOTAL += 1
    print(("[PASS] " if cond else "[FAIL] ") + desc + (f"  ({extra})" if extra else ""))
    if not cond:
        FAILS.append(desc)


def read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


# --------------------------------------------------------------------------- #
# 1. 版本号
# --------------------------------------------------------------------------- #
print("== 1. 版本号 ==")
version_txt = read("VERSION.txt")
readme = read("README.md")
check(appmeta.APP_VERSION == "11.46.41", "显示版本 11.46.41", appmeta.APP_VERSION)
check(appmeta.version_text() == "软件版本 V11.46.41", "关于页版本文案一致")
check("构建版本（本包标记）  : v3.53" in version_txt, "包标记 v3.53")
check("V11.46.41" in version_txt, "VERSION.txt 显示版本")
check("### v3.40" in readme, "README 顶部有 v3.40 条目")


# --------------------------------------------------------------------------- #
# 2. WAVEFORMATEX 解析（这是修「32 bit」的核心）
# --------------------------------------------------------------------------- #
print("\n== 2. WAVEFORMATEX 解析 ==")


def wf_pcm16(rate=48000, ch=2) -> bytes:
    """普通 WAVEFORMATEX：PCM / 16 位。"""
    return struct.pack("<HHIIHH", 1, ch, rate, rate * ch * 2, ch * 2, 16) \
        + struct.pack("<H", 0)


def wf_ext(valid_bits: int, sub_format: int, container_bits: int = 32,
           rate: int = 48000, ch: int = 2) -> bytes:
    """WAVEFORMATEXTENSIBLE：容器位深 + 有效位深 + SubFormat。"""
    block = ch * container_bits // 8
    out = struct.pack("<HHIIHH", 0xFFFE, ch, rate,
                      rate * block, block, container_bits)
    out += struct.pack("<H", 22)                 # cbSize
    out += struct.pack("<H", valid_bits)         # wValidBitsPerSample
    out += struct.pack("<I", 3)                  # dwChannelMask
    out += struct.pack("<IHH", sub_format, 0, 0x0010)
    out += bytes([0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71])
    return out


GUID_IEEE_FLOAT = 0x00000003
GUID_PCM = 0x00000001

r = audiolink.parse_waveformat(wf_pcm16())
check(r == (48000, 16, 2, False), "PCM16：48000 / 16 / 2 / 非浮点", str(r))

r = audiolink.parse_waveformat(wf_ext(32, GUID_IEEE_FLOAT))
check(r == (48000, 32, 2, True), "混音格式 EXT-float32：识别为 32 位浮点", str(r))

r = audiolink.parse_waveformat(wf_ext(16, GUID_PCM))
check(r == (48000, 16, 2, False), "设备格式 EXT-PCM：有效位 16（容器 32）", str(r))

r = audiolink.parse_waveformat(wf_ext(24, GUID_PCM))
check(r[1] == 24, "EXT-PCM 24 有效位 → 24", str(r[1]))

r = audiolink.parse_waveformat(wf_pcm16(rate=44100, ch=1))
check(r == (44100, 16, 1, False), "44.1k 单声道也正确", str(r))

check(audiolink.parse_waveformat(b"") == (0, 0, 0, False), "空 blob 不炸")
check(audiolink.parse_waveformat(b"\x01\x00\x02") == (0, 0, 0, False),
      "短 blob 不炸")

# 同一副 16 位耳机：设备格式 vs 混音格式，位深必须不同 —— 这就是 bug 的根源
dev = audiolink.parse_waveformat(wf_ext(16, GUID_PCM))
mix = audiolink.parse_waveformat(wf_ext(32, GUID_IEEE_FLOAT))
check(dev[1] == 16 and mix[1] == 32,
      "16 位设备：设备格式读 16，混音格式读 32（旧版取了后者）")


# --------------------------------------------------------------------------- #
# 3. probe 取值优先级
# --------------------------------------------------------------------------- #
print("\n== 3. probe 取值优先级 ==")


class _FakeOle:
    def CoInitializeEx(self, *a, **k):
        return 0

    def CoUninitialize(self, *a, **k):
        return None

    def CoTaskMemFree(self, *a, **k):
        return None

    def PropVariantClear(self, *a, **k):
        return 0


_PROBE_NAMES = ("IS_WINDOWS", "_ole", "_collect", "_device_format",
                "_mix_format", "_release")


def fake_probe(dev_fmt, mix_fmt):
    saved = {n: getattr(audiolink, n) for n in _PROBE_NAMES}
    audiolink.IS_WINDOWS = True
    audiolink._ole = lambda: _FakeOle()
    audiolink._collect = lambda ole: ("Headphones (vivo TWS 5 Stereo)",
                                      "BTHENUM", object())
    audiolink._device_format = lambda ole, dev: dev_fmt
    audiolink._mix_format = lambda ole, dev: mix_fmt
    audiolink._release = lambda ptr: None
    try:
        return audiolink.probe()
    finally:
        for k, v in saved.items():
            setattr(audiolink, k, v)


info = fake_probe((48000, 16, 2, False), (48000, 32, 2, True))
check(info is not None, "mock 下 probe 能返回")
check(info.bits == 16, "优先用设备格式：位深 16（不是 32）", str(info.bits))
check(info.bits_kind == "device", "标记来源为设备格式", info.bits_kind)
check(info.sample_rate == 48000, "采样率 48000", str(info.sample_rate))
check(info.mix_bits == 32 and info.mix_float, "混音位深仍被记录，用于解释",
      f"{info.mix_bits}/{info.mix_float}")
check("32 位浮点" in info.note, "说明里解释了混音链是 32 位浮点", info.note)
check("设备实际 16 位" in info.note, "说明里写明设备实际位深")
check("恒定码率" in info.note, "说明里写明 A2DP 恒定码率")
check(info.kbps == 345, "SBC 48k 标称 345", str(info.kbps))
check(info.estimated, "码率标记为推算")
check(len(info.sampled_at) == 8, "带采样时刻 HH:MM:SS", info.sampled_at)

info = fake_probe(None, (48000, 32, 2, True))
check(info.bits == 32 and info.bits_kind == "mix",
      "设备格式读不到 → 退回混音格式并标明", f"{info.bits}/{info.bits_kind}")
check("只读到混音格式" in info.note, "退回时说明写着「只读到混音格式」")

info = fake_probe(None, (0, 0, 0, False))
check(info.bits == 0 and info.bits_kind == "", "两者都读不到 → 留空不编造")
check(info.sample_rate == 0, "采样率也留空")

info = fake_probe((44100, 16, 2, False), (44100, 32, 2, True))
check(info.kbps == 328, "44.1k 换档到 328", str(info.kbps))

# HFP 分支
saved = audiolink._profile_of
audiolink._profile_of = lambda name, enum: "HFP"
try:
    info = fake_probe((16000, 16, 1, False), (16000, 32, 1, True))
finally:
    audiolink._profile_of = saved
check(info.profile == "HFP" and info.kbps == 64, "HFP 固定 64 kbps",
      f"{info.profile}/{info.kbps}")
check("恒定码率" not in info.note, "HFP 不该出现 A2DP 那句恒定码率说明")


# --------------------------------------------------------------------------- #
# 4. 面板显示
# --------------------------------------------------------------------------- #
print("\n== 4. 面板显示 ==")

_orig_snapshot = audiolink.snapshot
audiolink.snapshot = lambda codec="": (audiolink.demo("A2DP", ""), True)
st = QSettings(os.path.join(tempfile.gettempdir(), "v340_ui.ini"),
               QSettings.IniFormat)
st.setValue("dark", True)
dlg = LinkInfoDialog(dark=True)

check(dlg.bits_val.text() == "16 bit", "位深格显示 16 bit", dlg.bits_val.text())
check(dlg.bits_cap.text() == "位深", "正常态 caption 是「位深」", dlg.bits_cap.text())
check(dlg.kbps_lab.text() == "≈345", "码率带 ≈ 号", dlg.kbps_lab.text())
check("推算" in dlg.kbps_unit.text(), "单位写明推算", dlg.kbps_unit.text())
check(dlg.src_chip.text().startswith("快照"), "角标是采样时刻，不是「实时」",
      dlg.src_chip.text())
check("实时" not in dlg.src_chip.text(), "角标里没有「实时」二字")
check(dlg.ruler.kbps == 345, "刻度条指针拿到 345", str(dlg.ruler.kbps))

# 重检无变化
dlg.reload()
check("无变化" in dlg.src_chip.text(), "重检数据未变 → 角标写「无变化」",
      dlg.src_chip.text())

# 混音态
mixed = audiolink.demo("A2DP", "")
mixed.bits, mixed.bits_kind = 32, "mix"
dlg.apply(mixed, True)
check(dlg.bits_cap.text() == "位深（混音）", "混音态 caption 改成「位深（混音）」",
      dlg.bits_cap.text())
check(dlg.bits_val.text() == "32 bit", "混音态显示 32 bit（并已标明来源）")

# 示例态
fake = audiolink.demo("A2DP", "")
dlg.apply(fake, False)
check(dlg.src_chip.text() == "示例", "非实测角标仍是「示例」")

# _sig 忽略采样时刻
a = audiolink.demo("A2DP", "")
b = audiolink.demo("A2DP", "")
b.sampled_at = "00:00:01"
check(dlg._sig(a) == dlg._sig(b), "_sig 忽略采样时刻（否则每 3 秒都算「变化」）")
b.kbps = 999
check(dlg._sig(a) != dlg._sig(b), "_sig 对码率敏感")


# --------------------------------------------------------------------------- #
# 5. 自动重探
# --------------------------------------------------------------------------- #
print("\n== 5. 自动重探 ==")


class _Chip:
    def __init__(self):
        self.text = ""

    def setText(self, t):
        self.text = t


class _FakePanel:
    _sig = staticmethod(LinkInfoDialog._sig)
    _tick = LinkInfoDialog._tick

    def __init__(self, info):
        self._info = info
        self._real = True
        self.applied = []
        self.src_chip = _Chip()

    def isVisible(self):
        return True

    def apply(self, info, real=True):
        self.applied.append(info)


panel = _FakePanel(audiolink.demo("A2DP", ""))
audiolink.snapshot = lambda codec="": (audiolink.demo("A2DP", ""), True)
panel._tick()
check(not panel.applied, "数据没变 → 不刷新界面（避免每 3 秒闪一次）")

audiolink.snapshot = lambda codec="": (audiolink.demo("HFP"), True)
panel._tick()
check(len(panel.applied) == 1, "协议变 A2DP → HFP → 刷新一次")
check("已更新" in panel.src_chip.text, "刷新后角标标「已更新」",
      panel.src_chip.text)

audiolink.snapshot = _orig_snapshot
panel._real = False
panel.applied.clear()
panel._tick()
check(not panel.applied, "示例态不轮询")

# 定时器启停
audiolink.snapshot = lambda codec="": (audiolink.demo("A2DP", ""), True)
dlg.show()
check(dlg._timer.isActive(), "显示时启动 3 秒轮询")
check(dlg._timer.interval() == 3000, "轮询间隔 3 秒",
      str(dlg._timer.interval()))
dlg.hide()
check(not dlg._timer.isActive(), "隐藏时停止轮询")
audiolink.snapshot = _orig_snapshot
dlg.close()


# --------------------------------------------------------------------------- #
# 6. 文档
# --------------------------------------------------------------------------- #
print("\n== 6. 文档 ==")
check("PKEY_AudioEngine_DeviceFormat" in readme, "README 写明改读设备格式")
check("32 位浮点" in readme, "README 解释了 32 位浮点的来历")
check("恒定码率" in readme, "README 说明 A2DP 恒定码率")
check("无变化" in readme, "README 说明重检无变化的处理")
check("PKEY_AudioEngine_DeviceFormat" in read("pods/audiolink.py"),
      "代码注释写明设备格式来源")


# --------------------------------------------------------------------------- #
print("\n" + "=" * 60)
if FAILS:
    print(f"{len(FAILS)} 项失败：")
    for f in FAILS:
        print("  - " + f)
    sys.exit(1)
print(f"全部通过（{TOTAL} 项，v3.40 数据口径修正）")
