"""本机蓝牙音频链路信息（v3.39）：当前走的 profile、编码格式、端点格式与标称码率。

背景与边界（先把「能不能」说清楚，避免 UI 上出现假数据）：

1. **协议（A2DP / HFP / LE Audio）—— 能可靠拿到。**
   Core Audio 把同一副耳机拆成两个 Render 端点（立体声 = A2DP，免手操 =
   HFP）。`IMMDeviceEnumerator` 枚举活跃端点，读 `PKEY_Device_EnumeratorName`
   与 FriendlyName 就能分开；LE Audio 走 `BTHLEEnum`，另算一类。

2. **编码格式（SBC / AAC / aptX / LDAC / LC3）—— Windows 没有公开 API。**
   微软只把 `SIDEBANDAUDIO_PARAM_A2DP_CODECS` 这类 sideband 参数开放给
   **音频驱动**，用户态拿不到。能做到「实时读 codec」的只有两条路：
   KS 属性探针（依赖厂商驱动，需实测）或 WPR/ETL 离线分析（要管理员 + 30 秒）。
   所以这里**不猜**：`codec` 字段为空时 UI 明确写「未获取」，码率标注为推算值。

3. **码率 —— 只能是标称值。**
   A2DP 是恒定码率编码，业界显示的 328 / 256 / 990 kbps 都是「编码 + 配置」
   推算出来的。要测真实瞬时吞吐必须抓 HCI（USB 蓝牙棒 + USBPcap，内置蓝牙
   连 HCI 总线都抓不到），不适合放进常驻软件。

4. **采样率 / 位深 —— 读「设备格式」，不是「混音格式」。**（v3.40 修正）
   旧版读 `IAudioClient::GetMixFormat`，那是**共享模式混音格式**：Windows 音频
   引擎内部一律用 32 位浮点混音，所以不管耳机实际是多少位，它都返回 32（
   `wFormatTag = 3 / EXTENSIBLE 且 SubFormat = IEEE_FLOAT`）。这就是面板显示
   「32 bit」而系统声音设置里明明是「16 位, 48000 Hz」的原因。
   现在改为读端点属性 `PKEY_AudioEngine_DeviceFormat`（`{F19F064D-...},0`，
   `VT_BLOB` 里装一个 `WAVEFORMATEXTENSIBLE`），拿到的才是设备原生格式；
   同时把混音位深一起带回来，UI 用来解释这个差异。两处都读不到才留空。

5. **码率是恒定值，不会随时间跳。** A2DP 下同一编码的码率是固定的，标称值
   289 → 每次采样都是同一个数。UI 角标不再写「实时」，改写「快照 时:分:秒」，
   避免让人以为那是每秒变化的实测吞吐。

所有 Windows 调用都是 ctypes 手写 COM，任何一步失败都返回 None 或降级字段，
绝不抛到调用方（面板打开时不该因为读不到音频设备就崩）。
"""

from __future__ import annotations

import ctypes
import re
import struct
import sys
from dataclasses import dataclass
from datetime import datetime
from ctypes import POINTER, byref, c_int, c_uint, c_uint32, c_ushort, c_void_p

IS_WINDOWS = sys.platform == "win32"

#: 常见编码的标称码率（kbps）。采样率不同，SBC 的码率也不同。
_CODEC_KBPS = {
    "SBC": {44100: 328, 48000: 345},
    "AAC": {44100: 256, 48000: 256},
    "aptX": {48000: 352},
    "aptX HD": {48000: 576},
    "aptX Adaptive": {48000: 420},
    "LDAC": {44100: 660, 48000: 660, 96000: 990},
    "LC3": {48000: 256},
}

#: HFP 语音链路的固定码率（CVSD / mSBC 都是 64 kbps）
HFP_KBPS = 64

#: 码率刻度条上要标出来的参考点
SCALE_MARKS = (0, 256, 576, 990)


@dataclass
class LinkInfo:
    """一次采样得到的链路信息。字段为空字符串 / 0 表示「没读到」。"""

    device: str = ""
    profile: str = ""            # A2DP / HFP / LE Audio
    codec: str = ""              # 空 = Windows 未公开 / 未获取
    sample_rate: int = 0
    bits: int = 0
    channels: int = 0
    kbps: int = 0
    estimated: bool = True       # 码率是否为推算值（而非耳机上报）
    endpoint: str = ""           # 端点友好名，排障用
    note: str = ""               # 给用户看的一句解释
    source: str = "windows"      # windows / demo
    bits_kind: str = "device"    # device = 设备格式；mix = 退回混音格式
    mix_bits: int = 0            # Windows 混音格式位深（通常 32 位浮点）
    mix_float: bool = False      # 混音格式是否为 IEEE float
    sampled_at: str = ""         # 采样时刻 HH:MM:SS

    @property
    def channel_text(self) -> str:
        return {1: "单声道", 2: "立体声"}.get(self.channels, f"{self.channels} 声道")

    @property
    def rate_text(self) -> str:
        if not self.sample_rate:
            return "—"
        khz = self.sample_rate / 1000.0
        return f"{khz:.1f} kHz".replace(".0 ", " ")

    @property
    def bits_text(self) -> str:
        return f"{self.bits} bit" if self.bits else "—"

    @property
    def kbps_text(self) -> str:
        return f"{self.kbps} kbps" if self.kbps else "—"

    @property
    def codec_text(self) -> str:
        if self.codec:
            return self.codec
        return "SBC（推算）" if self.profile == "A2DP" else "—"


# --------------------------------------------------------------------------- #
# 标称码率
# --------------------------------------------------------------------------- #
def nominal_kbps(codec: str, sample_rate: int, profile: str = "A2DP") -> int:
    """按编码 + 采样率给标称码率；未知编码按 SBC 兜底（由调用方标 estimated）。"""
    if profile == "HFP":
        return HFP_KBPS
    table = _CODEC_KBPS.get(codec) or _CODEC_KBPS["SBC"]
    if sample_rate in table:
        return table[sample_rate]
    # 采样率不在表里：取最接近的一档
    if table:
        key = min(table, key=lambda r: abs(r - (sample_rate or 48000)))
        return table[key]
    return 0


# --------------------------------------------------------------------------- #
# Windows：ctypes 手写 COM
# --------------------------------------------------------------------------- #
_HRESULT = ctypes.c_long
_CLSCTX_ALL = 0x17
_STGM_READ = 0
_DEVICE_STATE_ACTIVE = 0x01
_E_RENDER = 0
_E_CONSOLE = 0

_VT_LPWSTR = 31
_VT_BLOB = 65

#: {a45c254e-df1c-4efd-8020-67d146a850e0}
_PKEY_BASE = (0xA45C254E, 0xDF1C, 0x4EFD, (0x80, 0x20, 0x67, 0xD1, 0x46, 0xA8,
                                           0x50, 0xE0))
_PID_FRIENDLY_NAME = 14
_PID_ENUMERATOR_NAME = 24

#: PKEY_AudioEngine_DeviceFormat = {f19f064d-082c-4e27-bc73-6882a1bb8e4c}, 0
#: 值是 VT_BLOB，里面装一个 WAVEFORMATEX(TENSIBLE) —— 设备**原生**格式。
_PKEY_AUDIOENGINE = (0xF19F064D, 0x082C, 0x4E27,
                     (0xBC, 0x73, 0x68, 0x82, 0xA1, 0xBB, 0x8E, 0x4C))
_PID_DEVICE_FORMAT = 0

_WAVE_FORMAT_PCM = 1
_WAVE_FORMAT_IEEE_FLOAT = 3
_WAVE_FORMAT_EXTENSIBLE = 0xFFFE

_CLSID_MMDeviceEnumerator = (0xBCDE0395, 0xE52F, 0x467C, (0x8E, 0x3D, 0xC4, 0x57,
                                                          0x92, 0x91, 0x69, 0x2E))
_IID_IMMDeviceEnumerator = (0xA95664D2, 0x9614, 0x4F35, (0xA7, 0x46, 0xDE, 0x8D,
                                                         0xB6, 0x36, 0x17, 0xE6))
_IID_IAudioClient = (0x1CB9AD4C, 0xDBFA, 0x4C32, (0xB1, 0x78, 0xC2, 0xF5, 0x68,
                                                  0xA7, 0x03, 0xB2))


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", c_uint32), ("Data2", c_ushort), ("Data3", c_ushort),
                ("Data4", ctypes.c_ubyte * 8)]


def _guid(t: tuple) -> _GUID:
    d1, d2, d3, rest = t
    return _GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*rest))


class _PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", c_uint32)]


class _PROPVARIANT(ctypes.Structure):
    # x64 上总长 24 字节：4×WORD 头 + 16 字节 union
    _fields_ = [("vt", c_ushort), ("r1", c_ushort), ("r2", c_ushort),
                ("r3", c_ushort), ("pad", ctypes.c_byte * 16)]


class _WAVEFORMATEX(ctypes.Structure):
    _fields_ = [("wFormatTag", c_ushort), ("nChannels", c_ushort),
                ("nSamplesPerSec", c_uint32), ("nAvgBytesPerSec", c_uint32),
                ("nBlockAlign", c_ushort), ("wBitsPerSample", c_ushort),
                ("cbSize", c_ushort)]


def _ole():
    """加载 ole32（只在 Windows 上调用）。"""
    ole = ctypes.WinDLL("ole32")
    ole.CoInitializeEx.argtypes = [c_void_p, c_uint32]
    ole.CoInitializeEx.restype = _HRESULT
    ole.CoCreateInstance.argtypes = [POINTER(_GUID), c_void_p, c_uint32,
                                     POINTER(_GUID), POINTER(c_void_p)]
    ole.CoCreateInstance.restype = _HRESULT
    ole.CoTaskMemFree.argtypes = [c_void_p]
    ole.PropVariantClear.argtypes = [POINTER(_PROPVARIANT)]
    ole.CoUninitialize.argtypes = []
    return ole


def _fn(ptr, index, restype, *argtypes):
    """取 COM 接口 vtable 第 index 个方法。"""
    vtbl = ctypes.cast(ptr, POINTER(POINTER(c_void_p)))[0]
    proto = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
    return proto(vtbl[index])


def _call(ptr, index, restype, *argtypes):
    return _fn(ptr, index, restype, *argtypes)


def _release(ptr) -> None:
    try:
        if ptr:
            _fn(ptr, 2, ctypes.c_ulong)(ptr)
    except Exception:
        pass


def _pv_string(ole, pv: _PROPVARIANT) -> str:
    """从 PROPVARIANT 里取字符串（只认 VT_LPWSTR）。"""
    try:
        if pv.vt != _VT_LPWSTR:
            return ""
        addr = ctypes.addressof(pv) + 8
        p = ctypes.cast(addr, POINTER(c_void_p))[0]
        return ctypes.wstring_at(p) if p else ""
    finally:
        try:
            ole.PropVariantClear(byref(pv))
        except Exception:
            pass


def _prop_string(store, ole, pid: int) -> str:
    pkey = _PROPERTYKEY(_guid(_PKEY_BASE), pid)
    pv = _PROPVARIANT()
    hr = _call(store, 5, _HRESULT, POINTER(_PROPERTYKEY),
               POINTER(_PROPVARIANT))(store, byref(pkey), byref(pv))
    if hr != 0:
        return ""
    return _pv_string(ole, pv)


def _mix_format(ole, dev):
    """共享模式混音格式。返回 (采样率, 位深, 声道, 是否浮点)；失败全 0。

    注意：混音链一律 32 位浮点，**不能**用来代表耳机实际位深（v3.40 之前就是
    这里读错了，面板才显示 32 bit）。只在设备格式读不到时兜底。
    """
    client = c_void_p()
    iid = _guid(_IID_IAudioClient)
    hr = _call(dev, 3, _HRESULT, POINTER(_GUID), c_uint32, c_void_p,
               POINTER(c_void_p))(dev, byref(iid), _CLSCTX_ALL, None,
                                  byref(client))
    if hr != 0 or not client:
        return 0, 0, 0, False
    try:
        fmt = c_void_p()
        hr = _call(client, 8, _HRESULT, POINTER(c_void_p))(client, byref(fmt))
        if hr != 0 or not fmt:
            return 0, 0, 0, False
        try:
            wf = ctypes.cast(fmt, POINTER(_WAVEFORMATEX)).contents
            is_float = int(wf.wFormatTag) == _WAVE_FORMAT_IEEE_FLOAT
            return int(wf.nSamplesPerSec), int(wf.wBitsPerSample), \
                int(wf.nChannels), is_float
        finally:
            ole.CoTaskMemFree(fmt)
    finally:
        _release(client)


def parse_waveformat(blob: bytes) -> tuple[int, int, int, bool]:
    """解析 WAVEFORMATEX / WAVEFORMATEXTENSIBLE 字节。

    返回 (采样率, 有效位深, 声道, 是否浮点)。纯函数，非 Windows 也能单测。
    """
    if not blob or len(blob) < 18:
        return 0, 0, 0, False
    tag, channels, rate = struct.unpack_from("<HHI", blob, 0)
    bits = struct.unpack_from("<H", blob, 14)[0]
    is_float = tag == _WAVE_FORMAT_IEEE_FLOAT
    if tag == _WAVE_FORMAT_EXTENSIBLE and len(blob) >= 40:
        # cbSize(2)@16, wValidBitsPerSample@18, dwChannelMask@20, SubFormat@24
        valid = struct.unpack_from("<H", blob, 18)[0]
        if valid:
            bits = valid
        sub = struct.unpack_from("<I", blob, 24)[0]
        is_float = sub == _WAVE_FORMAT_IEEE_FLOAT
    return int(rate), int(bits), int(channels), bool(is_float)


def _store_of(dev):
    """IMMDevice::OpenPropertyStore → IPropertyStore（失败返回 None）。"""
    store = c_void_p()
    hr = _call(dev, 4, _HRESULT, c_uint32, POINTER(c_void_p))(
        dev, _STGM_READ, byref(store))
    return store if (hr == 0 and store) else None


def _format_from_store(ole, store, fmtid=_PKEY_AUDIOENGINE,
                       pid: int = _PID_DEVICE_FORMAT):
    """从 IPropertyStore 取一条 VT_BLOB 的 WAVEFORMATEX。"""
    pkey = _PROPERTYKEY(_guid(fmtid), pid)
    pv = _PROPVARIANT()
    hr = _call(store, 5, _HRESULT, POINTER(_PROPERTYKEY),
               POINTER(_PROPVARIANT))(store, byref(pkey), byref(pv))
    if hr != 0 or pv.vt != _VT_BLOB:
        return None
    try:
        base = ctypes.addressof(pv)
        cb = ctypes.cast(base + 8, POINTER(c_uint32))[0]
        ptr = ctypes.cast(base + 16, POINTER(c_void_p))[0]
        if not ptr or cb < 18:
            return None
        return parse_waveformat(ctypes.string_at(ptr, min(int(cb), 64)))
    except Exception:
        return None
    finally:
        try:
            ole.PropVariantClear(byref(pv))
        except Exception:
            pass


def _device_format(ole, dev):
    """设备**原生**格式（PKEY_AudioEngine_DeviceFormat）。"""
    store = _store_of(dev)
    if not store:
        return None
    try:
        return _format_from_store(ole, store)
    except Exception:
        return None
    finally:
        _release(store)


def _profile_of(name: str, enum_name: str) -> str:
    low = (name or "").lower()
    if "hands-free" in low or "handsfree" in low or "hfp" in low:
        return "HFP"
    if "bthle" in (enum_name or "").lower() or "le audio" in low:
        return "LE Audio"
    return "A2DP"


def _device_of(name: str) -> str:
    m = re.search(r"\(([^)]*)\)", name or "")
    text = m.group(1) if m else (name or "")
    text = re.sub(r"\s*\b(stereo|hands-free ag audio|hands-free|hfp)\b\s*$",
                  "", text, flags=re.I)
    return text.strip()


def _collect(ole):
    """枚举活跃 Render 端点，挑出蓝牙那一个。返回 (name, enum_name, dev)。"""
    enum_ptr = c_void_p()
    clsid = _guid(_CLSID_MMDeviceEnumerator)
    iid = _guid(_IID_IMMDeviceEnumerator)
    hr = ole.CoCreateInstance(byref(clsid), None, _CLSCTX_ALL, byref(iid),
                              byref(enum_ptr))
    if hr != 0 or not enum_ptr:
        return None
    try:
        coll = c_void_p()
        hr = _call(enum_ptr, 3, _HRESULT, c_int, c_uint32,
                   POINTER(c_void_p))(enum_ptr, _E_RENDER,
                                      _DEVICE_STATE_ACTIVE, byref(coll))
        if hr != 0 or not coll:
            return None
        picked = None
        try:
            count = c_uint()
            _call(coll, 3, _HRESULT, POINTER(c_uint))(coll, byref(count))
            for i in range(min(count.value, 32)):
                dev = c_void_p()
                hr = _call(coll, 4, _HRESULT, c_uint,
                           POINTER(c_void_p))(coll, i, byref(dev))
                if hr != 0 or not dev:
                    continue
                keep = False
                try:
                    store = _store_of(dev)
                    if store:
                        try:
                            name = _prop_string(store, ole, _PID_FRIENDLY_NAME)
                            enum_name = _prop_string(store, ole,
                                                     _PID_ENUMERATOR_NAME)
                        finally:
                            _release(store)
                        if "bth" in (enum_name or "").lower():
                            profile = _profile_of(name, enum_name)
                            # A2DP 优先；只有 HFP 时先记下当兜底
                            if picked is None or profile == "A2DP":
                                if picked is not None:
                                    _release(picked[2])
                                picked = (name, enum_name, dev)
                                keep = profile == "A2DP"
                finally:
                    if not keep:
                        _release(dev)
                if keep:
                    break
        finally:
            _release(coll)
        return picked
    finally:
        _release(enum_ptr)


def probe() -> LinkInfo | None:
    """读取当前蓝牙音频链路；不是 Windows / 没有活跃蓝牙音频端点时返回 None。"""
    if not IS_WINDOWS:
        return None
    try:
        ole = _ole()
    except Exception:
        return None
    try:
        ole.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
    except Exception:
        return None
    try:
        got = _collect(ole)
        if not got:
            return None
        name, enum_name, dev = got
        try:
            dev_fmt = _device_format(ole, dev)
            mix_fmt = _mix_format(ole, dev)
        finally:
            _release(dev)

        profile = _profile_of(name, enum_name)
        if dev_fmt and dev_fmt[0] and dev_fmt[1]:
            rate, bits, ch, _dev_float = dev_fmt
            bits_kind = "device"
        elif mix_fmt[0]:
            rate, bits, ch = mix_fmt[0], mix_fmt[1], mix_fmt[2]
            bits_kind = "mix"
        else:
            rate = bits = ch = 0
            bits_kind = ""

        info = LinkInfo(
            device=_device_of(name),
            profile=profile,
            sample_rate=rate,
            bits=bits,
            channels=ch,
            endpoint=name,
            source="windows",
            bits_kind=bits_kind,
            mix_bits=mix_fmt[1] if mix_fmt[0] else 0,
            mix_float=bool(mix_fmt[3]) if mix_fmt[0] else False,
            sampled_at=datetime.now().strftime("%H:%M:%S"),
        )
        # Windows 不公开编码格式：A2DP 按 SBC 推算，HFP 固定 64k
        info.codec = "" if profile != "HFP" else "CVSD / mSBC"
        info.kbps = nominal_kbps(info.codec, rate, profile)
        info.estimated = True

        notes = []
        if profile == "A2DP":
            notes.append("编码格式 Windows 未公开，码率按 SBC 标称推算")
            notes.append("A2DP 恒定码率；切到 HFP 才掉到 64 kbps")
        else:
            notes.append("语音链路固定 64 kbps（CVSD / mSBC）")
        if bits_kind == "mix":
            notes.append("只读到混音格式，位深可能是 32 位浮点")
        elif info.mix_float and info.mix_bits and info.bits != info.mix_bits:
            notes.append(f"混音链是 {info.mix_bits} 位浮点，"
                         f"设备实际 {info.bits} 位")
        info.note = "\n".join(notes)
        return info
    except Exception:
        return None
    finally:
        try:
            ole.CoUninitialize()
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# 演示 / 离线渲染用
# --------------------------------------------------------------------------- #
def demo(profile: str = "A2DP", codec: str = "AAC") -> LinkInfo:
    """给截图 / 单元测试用的固定样本（不碰系统接口）。"""
    now = datetime.now().strftime("%H:%M:%S")
    if profile == "HFP":
        return LinkInfo(device="FreeBuds Pro 5", profile="HFP",
                        codec="CVSD / mSBC", sample_rate=16000, bits=16,
                        channels=1, kbps=HFP_KBPS, estimated=False,
                        endpoint="Headset (FreeBuds Pro 5 Hands-Free AG Audio)",
                        note="语音链路固定 64 kbps（CVSD / mSBC）",
                        source="demo", bits_kind="device", mix_bits=32,
                        mix_float=True, sampled_at=now)
    rate = 48000
    info = LinkInfo(device="FreeBuds Pro 5", profile=profile, codec=codec,
                    sample_rate=rate, bits=16, channels=2,
                    endpoint=f"Headphones ({codec} Stereo)",
                    note="编码格式 Windows 未公开，码率按标称值显示",
                    source="demo", bits_kind="device", mix_bits=32,
                    mix_float=True, sampled_at=now)
    info.kbps = nominal_kbps(codec, rate, profile)
    info.estimated = not bool(codec)
    return info


def snapshot(codec: str = "") -> tuple[LinkInfo | None, bool]:
    """探测一次；失败时回退到演示样本。

    返回 (信息, 是否为真实数据)。UI 用第二项决定要不要显示「演示」角标。
    """
    info = probe()
    if info is not None:
        return info, True
    fake = demo()
    if codec:
        fake.codec = codec
        fake.kbps = nominal_kbps(codec, fake.sample_rate, fake.profile)
    return fake, False
