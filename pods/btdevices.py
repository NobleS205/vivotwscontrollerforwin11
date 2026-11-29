"""
Windows 蓝牙设备枚举（**含「当前是否已连接」**）。

自动识别耳机要靠这个：程序需要每隔几秒问一次系统「哪些蓝牙设备现在是
连接状态」。Windows 上最省事、免管理员、免第三方库的办法是
`bthprops.cpl` 的 `BluetoothFindFirstDevice` / `BluetoothFindNextDevice`
（与 `vivo/transport.py` 里的已配对设备枚举同一套 API），只是这里额外读
`BLUETOOTH_DEVICE_INFO.fConnected`。

- 只读已配对 / 已记住的设备（`fIssueInquiry = 0`，不发起空中查询，不耗电）；
- 非 Windows 或 API 不可用时返回空列表，调用方自动降级为「手动选择设备」。
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import List

IS_WINDOWS = sys.platform == "win32"


@dataclass(frozen=True)
class BtDevice:
    """一条蓝牙设备记录。"""

    name: str
    mac: str
    connected: bool = False

    @property
    def key(self) -> str:
        return self.mac.upper()


# --------------------------------------------------------------------------- #
# Windows 实现
# --------------------------------------------------------------------------- #
if IS_WINDOWS:
    import ctypes

    class _SYSTEMTIME(ctypes.Structure):
        _fields_ = [
            ("wYear", ctypes.c_uint16),
            ("wMonth", ctypes.c_uint16),
            ("wDayOfWeek", ctypes.c_uint16),
            ("wDay", ctypes.c_uint16),
            ("wHour", ctypes.c_uint16),
            ("wMinute", ctypes.c_uint16),
            ("wSecond", ctypes.c_uint16),
            ("wMilliseconds", ctypes.c_uint16),
        ]

    class _BLUETOOTH_DEVICE_INFO(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.c_uint32),
            ("address", ctypes.c_uint64),          # BLUETOOTH_ADDRESS.ullLong
            ("ulClassofDevice", ctypes.c_uint32),
            ("fConnected", ctypes.c_int),
            ("fRemembered", ctypes.c_int),
            ("fAuthenticated", ctypes.c_int),
            ("stLastSeen", _SYSTEMTIME),
            ("stLastUsed", _SYSTEMTIME),
            ("szName", ctypes.c_wchar * 248),
        ]

    class _BLUETOOTH_DEVICE_SEARCH_PARAMS(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.c_uint32),
            ("fReturnAuthenticated", ctypes.c_int),
            ("fReturnRemembered", ctypes.c_int),
            ("fReturnUnknown", ctypes.c_int),
            ("fReturnConnected", ctypes.c_int),
            ("fIssueInquiry", ctypes.c_int),       # 0：只列已配对，不发起查询
            ("cTimeoutMultiplier", ctypes.c_ubyte),
            ("hRadio", ctypes.c_void_p),
        ]

    try:
        _bth = ctypes.WinDLL("bthprops.cpl")
        _bth.BluetoothFindFirstDevice.argtypes = [
            ctypes.POINTER(_BLUETOOTH_DEVICE_SEARCH_PARAMS),
            ctypes.POINTER(_BLUETOOTH_DEVICE_INFO),
        ]
        _bth.BluetoothFindFirstDevice.restype = ctypes.c_void_p
        _bth.BluetoothFindNextDevice.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(_BLUETOOTH_DEVICE_INFO)
        ]
        _bth.BluetoothFindNextDevice.restype = ctypes.c_int
        _bth.BluetoothFindDeviceClose.argtypes = [ctypes.c_void_p]
        _bth.BluetoothFindDeviceClose.restype = ctypes.c_int
        _BTH_AVAILABLE = True
    except OSError:
        _BTH_AVAILABLE = False

    def _addr_to_mac(addr: int) -> str:
        return ":".join(f"{(addr >> (8 * i)) & 0xFF:02X}" for i in range(5, -1, -1))

    def _list_windows() -> List[BtDevice]:
        out: List[BtDevice] = []
        if not _BTH_AVAILABLE:
            return out
        search = _BLUETOOTH_DEVICE_SEARCH_PARAMS()
        search.dwSize = ctypes.sizeof(_BLUETOOTH_DEVICE_SEARCH_PARAMS)
        search.fReturnAuthenticated = 1
        search.fReturnRemembered = 1
        search.fReturnConnected = 1
        search.fReturnUnknown = 0
        search.fIssueInquiry = 0
        search.hRadio = None
        info = _BLUETOOTH_DEVICE_INFO()
        info.dwSize = ctypes.sizeof(_BLUETOOTH_DEVICE_INFO)
        handle = _bth.BluetoothFindFirstDevice(
            ctypes.byref(search), ctypes.byref(info))
        if not handle:
            return out
        try:
            while True:
                mac = _addr_to_mac(info.address)
                name = (info.szName or "").strip() or mac
                out.append(BtDevice(name=name, mac=mac,
                                    connected=bool(info.fConnected)))
                info = _BLUETOOTH_DEVICE_INFO()
                info.dwSize = ctypes.sizeof(_BLUETOOTH_DEVICE_INFO)
                if not _bth.BluetoothFindNextDevice(handle, ctypes.byref(info)):
                    break
        finally:
            _bth.BluetoothFindDeviceClose(handle)
        return out

else:  # 非 Windows：本模块仍可 import，只是返回空

    def _list_windows() -> List[BtDevice]:
        return []


def list_bt_devices(connected_only: bool = False) -> List[BtDevice]:
    """列出已配对（或已连接）的蓝牙设备。

    `connected_only=True` 时只返回 `fConnected` 为真的设备 —— 自动识别用这个。
    """
    try:
        devices = _list_windows()
    except Exception:
        return []
    if connected_only:
        devices = [d for d in devices if d.connected]
    return devices


def connected_devices_matching(predicate) -> List[BtDevice]:
    """已连接且 `predicate(name)` 为真的设备（自动识别入口）。"""
    return [d for d in list_bt_devices(connected_only=True)
            if predicate(d.name)]
