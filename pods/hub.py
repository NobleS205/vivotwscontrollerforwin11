"""
统一控制器：把 vivo / iQOO、华为 / HONOR 与 OPPO / 一加 / realme 三条
完全不同的控制链路（GAIA 风格帧 / 上游 OpenFreebuds 驱动 / OPO v1 帧）
收敛成**同一个对象**。

UI（`ui/flyout.py`、`ui/tray.py`）只认这个对象，不认识品牌：

    hub = PodsHub()          # 内部持有 vivo / huawei 两个 EarbudController
    hub.connect_device(info) # 按型号自动路由到对应品牌
    hub.set_noise(0)         # 指令转给当前激活的那个控制器

设计要点：
  * **vivo 路径完全不变**：vivo 控制器一行没改，hub 只是转发；
  * **信号只转发「当前激活」的控制器**，切换设备时旧链路不会污染新 UI；
  * 华为包**延迟导入**：vendor 树缺失 / 导入失败时 vivo 功能不受影响，
    只是设备列表里不会出现华为耳机（并在日志里说明原因）；
  * OPPO 包同样延迟导入，能力（ANC / 空间音频）由连接后的协议回包决定，
    不按型号名猜；
  * 对外暴露 `features` / `eq_options` / `vendor` 等能力元数据，UI 据此
    动态显隐控件（华为 FreeClip 2 没有 ANC → 降噪分段自动隐藏）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Optional

from PySide6.QtCore import QObject, Signal

from vivo import bt_local
from vivo import vivo_protocol as vivo_proto
from vivo.controller import EarbudController as VivoController
from vivo.vivo_features import resolve as resolve_vivo_features

from .detect import HUAWEI, OPPO, VIVO, is_supported_device, vendor_for

# 状态未知时用 -1 传递（Qt 信号不支持 Optional[int]）
UNKNOWN = -1

#: OPPO 演示模式可选型号（菜单文案, 型号）。
#: 只为直观对比「这台有几档」——型号表决定档位，不等同于能力判断。
OPPO_DEMO_MODELS = (
    ("Enco X4（四档）", "OPPO Enco X4"),
    ("Enco Free4（四档）", "OPPO Enco Free4"),
    ("Enco Air5 Pro（四档）", "OPPO Enco Air5 Pro"),
    ("Enco Air4 Pro（四档）", "OPPO Enco Air4 Pro"),
    ("Enco X（两档）", "OPPO Enco X"),
)

#: 需要从子控制器转发到 UI 的信号名（两边控制器签名逐字一致）
_RELAYED_SIGNALS = (
    "connected", "status", "battery", "noise_mode", "noise_level", "spatial",
    "game_mode", "eq_mode", "wear", "firmware", "multipoint", "error", "log",
)


@dataclass
class DeviceInfo:
    """UI / 托盘 / 设置里通用的设备描述（带品牌，便于直接路由）。"""

    name: str
    mac: str
    is_demo: bool = False
    vendor: str = ""

    @property
    def label(self) -> str:
        return self.name or self.mac


class PodsHub(QObject):
    # 与 vivo/huawei 两个控制器完全一致的公开信号面
    connected = Signal(bool)
    status = Signal(str)
    battery = Signal(int, bool, int, bool, int, bool)
    noise_mode = Signal(int)
    noise_level = Signal(int)      # 降噪强度档位（-1 = 无分档信息 / 单档）
    spatial = Signal(int)
    game_mode = Signal(int)
    eq_mode = Signal(int)
    wear = Signal(str, str)
    firmware = Signal(str)
    multipoint = Signal(list)
    error = Signal(str)
    log = Signal(str)
    #: 当前激活设备变化（None=无设备）；供托盘 / 标题栏刷新
    device_changed = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._vivo: VivoController = VivoController()
        self._huawei = None                 # 延迟创建（导入 vendor 较重）
        self._huawei_failed = False
        self._oppo = None                   # 延迟创建
        self._oppo_failed = False
        self._active = None                 # 当前激活的子控制器
        self._info: Optional[DeviceInfo] = None
        self._vendor = ""
        self._connected = False
        self._wire(self._vivo)
        # 默认激活 vivo：这样未连接时 `features` 等属性也有合理默认值
        self._active = self._vivo

    # ------------------------------------------------------------------ #
    # 信号转发
    # ------------------------------------------------------------------ #
    def _wire(self, ctrl) -> None:
        """把子控制器的信号接到 hub 上，但**只转发当前激活的那一个**。

        为什么要过滤：切换品牌时会先停掉旧链路，旧控制器在退出过程中仍可能
        吐出「已断开 / 电量未知」等信号；若不过滤，新设备刚连上就会被这些
        迟到信号覆盖成未连接。
        """

        def make_relay(signal_name: str, source):
            target = getattr(self, signal_name)

            def _relay(*args) -> None:
                if source is self._active:
                    if signal_name == "connected":
                        self._connected = bool(args[0]) if args else False
                    target.emit(*args)

            return _relay

        for name in _RELAYED_SIGNALS:
            sig = getattr(ctrl, name, None)
            if sig is not None:
                sig.connect(make_relay(name, ctrl))

    # ------------------------------------------------------------------ #
    # 能力元数据（UI 只看这些，不关心品牌）
    # ------------------------------------------------------------------ #
    @property
    def vendor(self) -> str:
        return self._vendor

    @property
    def is_connected(self) -> bool:
        """当前激活链路是否已建立（自动识别用它判断要不要重连）。"""
        return bool(self._connected) and not (
            self._info is not None and self._info.is_demo)

    @property
    def device(self) -> Optional[Any]:
        return self._active.device if self._active is not None else None

    @property
    def info(self) -> Optional[DeviceInfo]:
        """当前设备（统一类型，含品牌）。"""
        return self._info

    @property
    def features(self):
        if self._active is not None and getattr(self._active, "features", None):
            return self._active.features
        return resolve_vivo_features(None)

    @property
    def eq_options(self) -> List[tuple]:
        """当前设备的音效选项 [(UI 序号, 名称)]；无选项时 UI 隐藏 EQ 分区。"""
        opts = getattr(self._active, "eq_options", None)
        if opts is not None:
            try:
                return list(opts)
            except TypeError:
                return []
        # vivo（及任何没有 eq_options 的控制器）：沿用协议里的固定表
        return sorted(vivo_proto.AUDIO_EFFECT_CODES.items())

    @property
    def noise_levels(self) -> tuple:
        """当前耳机可选的降噪档位 index（弱→强）；空 = 单档 / 未确认。

        OPPO 走型号表（index 4/5/6/11）；vivo 走档位码（3/1/0/2/5/6/7，
        见 `vivo/vivo_models.py`）；华为没有强度分档，恒为空。
        """
        try:
            return tuple(getattr(self._active, "noise_levels", ()) or ())
        except TypeError:
            return ()

    def noise_level_choices(self) -> list:
        """档位菜单项 `[(码, 文案)]`；`码=None` 表示分组标题行（不可点）。

        只有实现了 `noise_level_choices` 的控制器（vivo）才给这套分组文案；
        其余返回空表，UI 用内置 `LEVEL_TEXT` 兜底。
        """
        fn = getattr(self._active, "noise_level_choices", None)
        if fn is None:
            return []
        try:
            return list(fn())
        except Exception:
            return []

    def noise_level_label(self, index: int) -> str:
        """档位码 → 人类可读文案；不认识返回空串（UI 自行兜底）。"""
        fn = getattr(self._active, "noise_level_label", None)
        if fn is None:
            return ""
        try:
            return str(fn(int(index)))
        except Exception:
            return ""

    @property
    def wear_aggregate(self) -> bool:
        """佩戴状态只有「是否佩戴」一个布尔（华为上游如此），文案不能写「双耳」。"""
        return bool(getattr(self._active, "wear_aggregate", False))

    @property
    def multipoint_experimental(self) -> bool:
        """多设备列表的断开/连接是否为实验性命令（vivo 0x014A 是，华为不是）。"""
        return bool(getattr(self._active, "multipoint_experimental", True))

    # ------------------------------------------------------------------ #
    # 设备发现
    # ------------------------------------------------------------------ #
    def discover(self) -> List[DeviceInfo]:
        """列出三个品牌下已配对**且受支持**的耳机（去重，按品牌标注）。

        v3.34：在聚合处再过滤一次。各品牌自己的 `discover` 只用名字粗筛，
        会把 `HUAWEI MateBook` / `vivo X100` 这类设备带进来；手动选择列表
        一旦列出来，用户点了也只会得到「暂不支持」。
        """
        out: List[DeviceInfo] = []
        seen = set()

        def add(items, vendor: str) -> None:
            for d in items:
                key = (d.mac or "").upper()
                if key in seen:
                    continue
                if not is_supported_device(getattr(d, "name", "")):
                    continue
                seen.add(key)
                out.append(DeviceInfo(d.name, d.mac, bool(getattr(d, "is_demo", False)),
                                      vendor))

        try:
            add(self._vivo.discover(), VIVO)
        except Exception as exc:
            self.log.emit(f"vivo 设备枚举失败：{exc}")
        hw = self._ensure_huawei()
        if hw is not None:
            try:
                add(hw.discover(), HUAWEI)
            except Exception as exc:
                self.log.emit(f"华为设备枚举失败：{exc}")
        op = self._ensure_oppo()
        if op is not None:
            try:
                add(op.discover(), OPPO)
            except Exception as exc:
                self.log.emit(f"OPPO 设备枚举失败：{exc}")
        return out

    # ------------------------------------------------------------------ #
    # 连接管理
    # ------------------------------------------------------------------ #
    def connect_device(self, info: Any) -> None:
        """按设备名自动选择品牌并连接（`info` 只要有 name/mac 即可）。"""
        name = str(getattr(info, "name", "") or "")
        mac = str(getattr(info, "mac", "") or "")
        vendor = getattr(info, "vendor", "") or vendor_for(name)
        is_demo = bool(getattr(info, "is_demo", False))

        # v3.34：非演示设备必须先过「支持型号」这一关。自动识别已在上游
        # 过滤，这里兜住手动连接 / 上次设备记忆 / 旧配置残留三条路径。
        if not is_demo and not is_supported_device(name):
            self.error.emit(f"暂不支持该设备：{name}")
            self.status.emit("未连接")
            return

        unified = DeviceInfo(name, mac, is_demo, vendor)

        if vendor == HUAWEI:
            ctrl = self._ensure_huawei()
            if ctrl is None:
                self.error.emit("华为驱动不可用（vendored OpenFreebuds 未就绪）")
                return
            self._activate(ctrl, HUAWEI)
            try:
                ctrl.connect_device(_hw_device_info(ctrl, name, mac))
            except Exception as exc:
                # 非 Windows / 通道被占用等：不要抛回 UI，走统一错误提示
                self.error.emit(f"连接失败：{exc}")
                self.status.emit("连接失败")
        elif vendor == OPPO:
            ctrl = self._ensure_oppo()
            if ctrl is None:
                self.error.emit("OPPO 驱动不可用")
                return
            self._activate(ctrl, OPPO)
            try:
                ctrl.connect_device(_oppo_device_info(name, mac))
            except Exception as exc:
                self.error.emit(f"连接失败：{exc}")
                self.status.emit("连接失败")
        else:
            self._activate(self._vivo, VIVO)
            try:
                self._vivo.connect_device(_vivo_device_info(name, mac))
            except Exception as exc:
                self.error.emit(f"连接失败：{exc}")
                self.status.emit("连接失败")
        self._info = unified
        self.device_changed.emit(unified)

    def connect_demo(self, vendor: str = VIVO, model: str = "") -> None:
        """演示模式：不需要任何硬件，用于看 UI / 验证信号流。"""
        if vendor == HUAWEI:
            ctrl = self._ensure_huawei()
            if ctrl is None:
                self.error.emit("华为驱动不可用，无法进入华为演示模式")
                return
            self._activate(ctrl, HUAWEI)
            ctrl.connect_demo(model or "HUAWEI FreeBuds Pro 5")
            self._info = DeviceInfo(model or "HUAWEI FreeBuds Pro 5",
                                    "DEMO:00:00", True, HUAWEI)
        elif vendor == OPPO:
            ctrl = self._ensure_oppo()
            if ctrl is None:
                self.error.emit("OPPO 驱动不可用，无法进入 OPPO 演示模式")
                return
            self._activate(ctrl, OPPO)
            base = model or "OPPO Enco X4"
            # 统一带「（演示）」后缀：标题栏一眼看出是模拟，型号判定会自动去尾
            name = base if base.endswith("（演示）") else f"{base}（演示）"
            ctrl.connect_demo(name)
            self._info = DeviceInfo(name, "DEMO:00:00", True, OPPO)
        else:
            self._activate(self._vivo, VIVO)
            if model:
                self._vivo.connect_demo()   # vivo 演示固定型号
            else:
                self._vivo.connect_demo()
            self._info = DeviceInfo("vivo TWS 4（演示）", "DEMO:00:00", True, VIVO)
        self.device_changed.emit(self._info)

    def disconnect(self) -> None:
        ctrl = self._active
        if ctrl is not None:
            try:
                ctrl.disconnect()
            except Exception as exc:
                self.log.emit(f"断开失败：{exc}")
        self._connected = False
        self._info = None
        self.device_changed.emit(None)

    def _activate(self, ctrl, vendor: str) -> None:
        """切换激活控制器：先屏蔽并停掉旧链路，再把新链路设为转发源。"""
        old = self._active
        if old is not None and old is not ctrl:
            # 先把自己从「激活」摘掉：旧链路在断开过程中发出的
            # 「已断开 / 电量未知」不应被转发，否则新设备刚连上就被打回未连接
            self._active = None
            self._connected = False
            self.connected.emit(False)
            self.status.emit("正在切换设备…")
            # 立刻清掉上一台的读数：否则新设备初始化这几秒里，面板还挂着
            # 旧耳机的电量 / 佩戴 / 多设备列表（用户看到的「信息更新很慢」）
            self.battery.emit(-1, False, -1, False, -1, False)
            self.wear.emit("unknown", "unknown")
            self.multipoint.emit([])
            self.firmware.emit("")
            try:
                old.disconnect()
            except Exception:
                pass
        self._active = ctrl
        self._vendor = vendor
        self._info = None

    def _ensure_oppo(self):
        """延迟创建 OPPO 控制器（协议层很轻，失败也不影响其它品牌）。"""
        if self._oppo is not None:
            return self._oppo
        if self._oppo_failed:
            return None
        try:
            from oppo.controller import EarbudController as OppoController
            self._oppo = OppoController()
            self._wire(self._oppo)
            return self._oppo
        except Exception as exc:
            self._oppo_failed = True
            self.log.emit(f"OPPO 驱动加载失败（其它品牌不受影响）：{exc}")
            return None

    def _ensure_huawei(self):
        """延迟创建华为控制器（首次会拉起 vendored 上游驱动表）。"""
        if self._huawei is not None:
            return self._huawei
        if self._huawei_failed:
            return None
        try:
            from huawei.controller import EarbudController as HuaweiController
            self._huawei = HuaweiController()
            self._wire(self._huawei)
            return self._huawei
        except Exception as exc:
            self._huawei_failed = True
            self.log.emit(f"华为驱动加载失败（vivo 功能不受影响）：{exc}")
            return None

    # ------------------------------------------------------------------ #
    # 控制指令（全部转发给当前激活控制器）
    # ------------------------------------------------------------------ #
    def _call(self, method: str, *args, **kwargs):
        ctrl = self._active
        fn = getattr(ctrl, method, None) if ctrl is not None else None
        if fn is None:
            self.log.emit(f"当前设备不支持 {method}")
            return None
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            self.error.emit(f"{method} 失败：{exc}")
            return None

    def set_noise(self, mode: int) -> None:
        self._call("set_noise", mode)

    def set_noise_level(self, index: int) -> None:
        """下发具体降噪强度档位；非 OPPO 链路没有这个方法（记日志后忽略）。"""
        self._call("set_noise_level", int(index))

    def set_spatial(self, on: bool) -> None:
        self._call("set_spatial", on)

    def set_game(self, on: bool) -> None:
        self._call("set_game", on)

    def set_eq(self, code: int) -> None:
        self._call("set_eq", code)

    def find(self, start: bool) -> None:
        self._call("find", start)

    def set_multi_connect_status(self, mac: str, connect: bool) -> None:
        """多设备列表里「连接 / 断开」某台主机。

        vivo：实验性私有命令 0x014A 全量下发；
        华为：上游正式双连 handler（CONNECT / DISCONNECT）。
        """
        self._call("set_multi_connect_status", mac, connect)

    # ------------------------------------------------------------------ #
    # 本机（这台电脑）蓝牙侧操作：与品牌无关，统一走 Windows 标准接口
    # ------------------------------------------------------------------ #
    def local_mac_set(self) -> set:
        out = set()
        try:
            for r in bt_local.list_radios():
                mac = (r.get("mac") or "").upper()
                if mac:
                    out.add(mac)
        except Exception:
            pass
        return out

    def is_local_device(self, name: str, mac: str = "") -> bool:
        target = (mac or "").replace("-", ":").upper()
        if target and target in self.local_mac_set():
            return True
        n = (name or "").strip().lower()
        if not n:
            return False
        if "这台电脑" in n or "本机" in n:
            return True
        try:
            import socket
            host = socket.gethostname().strip().lower()
            if host and host in n:
                return True
        except Exception:
            pass
        return False

    def local_disconnect(self, mac: str) -> bool:
        res = bt_local.disconnect_local(mac)
        self.log.emit(f"[本机断开] {res.detail}")
        return bool(res.ok)

    def local_connect(self, mac: str) -> bool:
        res = bt_local.connect_local(mac)
        self.log.emit(f"[本机连接] {res.detail}")
        return bool(res.ok)


# --------------------------------------------------------------------------- #
# 内部小工具：把统一 DeviceInfo 转成各品牌控制器认的 dataclass
# --------------------------------------------------------------------------- #

def _vivo_device_info(name: str, mac: str):
    from vivo.controller import DeviceInfo as VivoDeviceInfo
    return VivoDeviceInfo(name, mac, False)


def _oppo_device_info(name: str, mac: str):
    from oppo.controller import DeviceInfo as OppoDeviceInfo
    return OppoDeviceInfo(name, mac, False)


def _hw_device_info(ctrl, name: str, mac: str):
    from huawei.controller import DeviceInfo as HuaweiDeviceInfo
    # 华为驱动按**权威型号名**查表（HUAWEI FreeBuds Pro 5 等），
    # 蓝牙名可能是 "FreeBuds Pro 5" 之类，这里统一规范成注册表里的名字。
    try:
        from huawei.huawei_models import find_model
        name = find_model(name) or name
    except Exception:
        pass
    return HuaweiDeviceInfo(name, mac, False)
