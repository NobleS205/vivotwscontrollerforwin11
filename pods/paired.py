"""
已配对设备列表（v3.42）：把三个品牌的「已配对且受支持」耳机与 Windows 的
实时连接状态合并成一份 UI 可直接渲染的数据。

为什么单独一层：
  * `hub.discover()` 只回答「有哪些已配对的受支持耳机」，**不带连接状态**
    （各品牌控制器走的是注册表 / 蓝牙枚举，拿不到 `fConnected`）；
  * `btdevices.list_bt_devices()` 有连接状态，但不过滤型号 —— 手机、鼠标、
    键盘全在里面；
  * 两份数据按 MAC 合并，才能得到「已配对 + 受支持 + 当前是否连着」。
    这正是 Win11 控制中心蓝牙面板表达的那三件事。

设计约束：
  * 纯函数 `merge()` 不碰系统接口，单测直接在内存里造数据；
  * `collect()` 的所有异常都吞掉并退化为空列表 —— 未连接页是用户第一眼
    看到的东西，宁可少列一台，也不能抛异常把浮窗打崩。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, List, Sequence

from . import btdevices
from .detect import is_supported_device, vendor_for


def norm_mac(mac: str) -> str:
    """统一 MAC 写法（大写、冒号分隔）。注册表可能是 `AA-BB-...`。"""
    return (mac or "").replace("-", ":").strip().upper()


@dataclass(frozen=True)
class PairedItem:
    """列表里一行：一台已配对、受支持的耳机。"""

    name: str
    mac: str
    vendor: str = ""
    connected: bool = False
    is_demo: bool = False

    @property
    def key(self) -> str:
        return norm_mac(self.mac)

    @property
    def subtitle(self) -> str:
        return "已连接到这台电脑" if self.connected else "已配对"


def merge(infos: Iterable, bt: Sequence["btdevices.BtDevice"]) -> List[PairedItem]:
    """按 MAC 合并「受支持设备」与「当前连接状态」。

    `infos` 是 `hub.discover()` 的结果（任何有 name/mac/vendor 的对象）。
    不在 `bt` 里的设备一律视为未连接 —— 耳机被删配对后注册表可能还有残留，
    但不能凭残留就显示「已连接」。
    """
    live = {}
    for d in bt or ():
        key = norm_mac(getattr(d, "mac", ""))
        if key:
            live[key] = bool(getattr(d, "connected", False))

    out: List[PairedItem] = []
    seen = set()
    for info in infos or ():
        name = str(getattr(info, "name", "") or "").strip()
        mac = str(getattr(info, "mac", "") or "").strip()
        key = norm_mac(mac)
        if not name or not key or key in seen:
            continue
        seen.add(key)
        out.append(PairedItem(
            name=name,
            mac=mac,
            vendor=str(getattr(info, "vendor", "") or "") or vendor_for(name),
            connected=bool(live.get(key, False)),
            is_demo=bool(getattr(info, "is_demo", False)),
        ))
    # 已连着的排前面（Win11 控制中心也是这么排的），其余按名字排
    out.sort(key=lambda it: (not it.connected, it.name.lower()))
    return out


def collect(unused_hub=None) -> List[PairedItem]:
    """枚举一次：已配对 + 受支持 + 当前连接状态。失败返回空列表。

    数据源只用 `btdevices`（`BluetoothFindFirstDevice`，一次调用同时给出
    名字 / MAC / 是否已连接），**不走 `hub.discover()`**：
      * 后者要创建三个品牌控制器（华为侧还会拉起 vendored 驱动），
        放在首屏会卡住浮窗的滑入动画；
      * 型号门槛由 `detect.is_supported_device` 统一把关，与 `discover()`
        内部那套过滤逐字等价（vivo 型号表 / 华为驱动表 / OPPO 产品线）。

    `unused_hub` 只为兼容旧调用签名（`collect(hub)`）保留。
    """
    try:
        bt = btdevices.list_bt_devices()
    except Exception:
        return []
    # 型号门槛在这里一刀切；`merge` 负责补连接状态 + 排序，两条路径共用
    infos = [
        PairedItem(name=str(d.name or "").strip(),
                   mac=str(d.mac or ""),
                   vendor=vendor_for(d.name))
        for d in bt
        if str(getattr(d, "name", "") or "").strip()
        and is_supported_device(d.name)
    ]
    return merge(infos, bt)


def connected_macs() -> set:
    """当前已连接的蓝牙设备 MAC 集合（轻量，只读系统缓存，不含型号过滤）。"""
    try:
        return {norm_mac(d.mac) for d in btdevices.list_bt_devices()
                if d.connected}
    except Exception:
        return set()
