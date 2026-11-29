"""
pods——多品牌耳机的统一控制层。

    pods.hub.PodsHub          统一的控制器外观（vivo / 华为自动路由）
    pods.detect               品牌识别（名字 → vivo / 华为）
    pods.btdevices            Windows 蓝牙设备枚举（含「是否已连接」）
    pods.autoconnect          自动识别 / 自动连接管理器
"""

from .hub import DeviceInfo, PodsHub, UNKNOWN

__all__ = ["PodsHub", "DeviceInfo", "UNKNOWN"]
