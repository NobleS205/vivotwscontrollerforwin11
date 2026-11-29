"""
自动识别 / 自动连接管理器。

场景（用户需求）：耳机与电脑的蓝牙连上之后，程序应当**自己发现它**，并
直接进入对应的控制界面 —— 不需要点「选择耳机」。

实现方式（Windows）：
  1. `pods/btdevices.py` 每 `poll_ms`（默认 3s）枚举一次蓝牙设备，读系统给出
     的 `fConnected`；
  2. 只保留**型号表里明确支持**的条目（v3.34 起；以前只看名字像不像耳机，
     会把 HUAWEI 手机 / 笔记本也当成耳机弹窗）；
  3. 用「上一轮快照」做差分，只对**新出现（刚连上）**的设备动作，避免每 3 秒
     反复重连；
  4. 连接成功后通过 `auto_connected` 让上层弹面板；同一台设备保持连接期间
     只弹一次，兜底重连（`reason="重连"`）完全静默。

细节与防抖：
  * 演示模式 / 用户手动选择设备时不会被自动逻辑打断；
  * 同一台设备失败后 45s 内不重试；「断线后重新连上」若两次轮询之间完成
    （没被快照捕捉到），则用 60s 冷却的兜底重连兜住；
  * 线程模型：整个类跑在 Qt 主线程（QTimer），蓝牙枚举是极轻的本地 API 调用。
"""

from __future__ import annotations

import time
from typing import List

from PySide6.QtCore import QObject, QTimer, Signal

from . import btdevices
from .detect import is_supported_device, vendor_for
from .hub import DeviceInfo

#: 默认轮询间隔：1.5s。
#  v3.20：原来 3s 太慢 —— 耳机连上后最多要等 3s 才弹窗，用户体感就是
#  「弹窗慢」。`BluetoothFindFirstDevice` 读的是系统缓存（不发空中查询），
#  1.5s 一次的开销可以忽略；同时能捕获「秒连秒断」。
DEFAULT_POLL_MS = 1500
#: 同一台设备失败后的重试冷却
RETRY_COOLDOWN_S = 45.0
#: 「已连接但当前没连上」的兜底重连冷却
RECONNECT_COOLDOWN_S = 60.0


class AutoConnectManager(QObject):
    #: 自动连上了某台设备（DeviceInfo）
    auto_connected = Signal(object)
    #: 每轮检测到的「已连接且受支持」设备列表（list[BtDevice]）
    snapshot = Signal(list)
    #: 面向用户的提示文本（可为空）
    hint = Signal(str)

    def __init__(self, hub, settings, poll_ms: int = DEFAULT_POLL_MS,
                 parent=None) -> None:
        super().__init__(parent)
        self.hub = hub
        self.settings = settings
        self.poll_ms = int(poll_ms)
        self.enabled = bool(settings.value("auto_detect", True, type=bool))
        self.auto_show = bool(settings.value("auto_show", True, type=bool))
        self._timer = QTimer(self)
        self._timer.setInterval(self.poll_ms)
        self._timer.timeout.connect(self.poll)
        self._seen: set = set()          # 上一轮「已连接」的 MAC 集合
        self._last_sig = None            # 上一轮上报给 UI 的 (mac, name) 快照
        self._last_attempt: dict = {}    # mac -> monotonic 时间
        self._popped: set = set()        # 本轮「已自动弹过面板」的 MAC（v3.34）
        self._first_poll = True
        self._log_callback = None

    # ------------------------------------------------------------------ #
    # 生命周期
    # ------------------------------------------------------------------ #
    def start(self) -> None:
        if self._timer.isActive():
            return
        self._first_poll = True
        self._timer.start()
        # 启动即探一次：程序刚起来时耳机已经连着，应当立刻接管
        QTimer.singleShot(0, self.poll)

    def stop(self) -> None:
        self._timer.stop()

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        self.settings.setValue("auto_detect", self.enabled)
        self._log(f"自动识别：{'开启' if self.enabled else '关闭'}")
        if not self.enabled:
            self._seen.clear()
        else:
            # 重新开启后允许再弹一次（否则「已弹过」标记会跨开关残留）
            self._popped.clear()
            self._first_poll = True

    def set_auto_show(self, enabled: bool) -> None:
        self.auto_show = bool(enabled)
        self.settings.setValue("auto_show", self.auto_show)

    def set_log_callback(self, fn) -> None:
        self._log_callback = fn

    # ------------------------------------------------------------------ #
    # 核心：一轮检测
    # ------------------------------------------------------------------ #
    def poll(self) -> None:
        if not self.enabled:
            return
        # v3.34：严格型号白名单。`is_earbud_name` 以前只看名字像不像耳机，
        # HUAWEI 手机 / 笔记本、未适配的 FreeBuds 7 都会被当成耳机。
        devices = btdevices.connected_devices_matching(is_supported_device)
        current = {d.key for d in devices}
        # 设备真正离开（拔掉 / 关机）后清掉「已弹过」标记：下次连上仍会弹一次；
        # 只要它还连着，就绝不重复弹 —— 修掉「连接失败后每 60 秒弹一次」。
        self._popped &= current
        appeared = current - self._seen if not self._first_poll else set(current)
        self._seen = current
        self._first_poll = False

        # 只在「检测结果变化」时通知 UI：否则 1.5s 一次的信号会让 app 反复写
        # 日志（磁盘 IO）并刷新提示文本
        sig = tuple((d.key, d.name) for d in devices)
        if sig != self._last_sig:
            self._last_sig = sig
            self.snapshot.emit(devices)
            self.hint.emit(self._hint_text(devices))

        if not devices:
            return

        active = self.hub.info
        active_connected = bool(getattr(self.hub, "is_connected", False))

        # 演示模式：不要被真机打断
        if active is not None and active.is_demo:
            return

        # 当前设备还连着、并且没有「另一台耳机刚连上」→ 什么都不用做
        active_mac = (active.mac or "").upper() if active else ""
        fresh = [d for d in devices if d.key in appeared and d.key != active_mac]
        if active_mac and active_connected and not fresh:
            return

        if fresh:
            # 新连上的耳机优先；如果同时出现多台，取列表第一个
            self._try_connect(fresh[0])
            return

        # 兜底：当前设备已断线，但它仍然在「已连接」列表里（两次轮询之间
        # 完成了断开→重连，快照没抓到过程）→ 冷却后重连一次
        if (not active_connected) and active_mac and active_mac in current:
            if self._cooldown_ok(active_mac, RECONNECT_COOLDOWN_S):
                match = next((d for d in devices if d.key == active_mac), None)
                if match is not None:
                    # v3.34：兜底重连**不弹面板**。以前每次重连都发
                    # auto_connected，连不上的设备会变成「每分钟弹一次」。
                    self._try_connect(match, reason="重连", popup=False)

    def notify_resume(self) -> None:
        """睡眠唤醒 / 解锁后调用：丢掉旧快照与冷却，立刻重新识别一次。

        睡眠期间蓝牙必然断开，而 `_seen` 还记着「已连接」，差分逻辑会
        认为没有新设备；清空后按当前真实状态重新判断一遍。
        """
        self._seen.clear()
        self._popped.clear()
        self._last_attempt.clear()
        self._first_poll = True
        if self.enabled:
            QTimer.singleShot(800, self.poll)

    # ------------------------------------------------------------------ #
    def _try_connect(self, device, reason: str = "自动识别",
                     popup: bool = True) -> None:
        # v3.34：最后一道门槛。名单外设备不连接、不弹窗、也不再重试。
        if not is_supported_device(device.name):
            self._log(f"忽略未支持设备：{device.name}（{device.mac}）")
            return
        if not self._cooldown_ok(device.key, RETRY_COOLDOWN_S):
            return
        self._last_attempt[device.key] = time.monotonic()
        info = DeviceInfo(device.name, device.mac,
                          vendor=vendor_for(device.name))
        self._log(f"{reason}：{device.name}（{device.mac}）→ 开始连接")
        # v3.20：**先弹面板，再连接**。连接要拉起驱动（华为首次还要导入
        # vendor 树，几百毫秒），先 connect 再 show 会让用户觉得「弹窗慢」；
        # 用 singleShot(0) 把连接推到下一轮事件循环，保证面板先画出来。
        #
        # v3.34：同一台设备只要还挂在「已连接」列表里，面板最多弹一次。
        # 之前连接失败会走 60s 兜底重连，每次都弹，用户感受就是「一直弹」。
        if popup and device.key not in self._popped:
            self._popped.add(device.key)
            self.auto_connected.emit(info)
        QTimer.singleShot(0, lambda i=info: self.hub.connect_device(i))

    def _cooldown_ok(self, key: str, cooldown: float) -> bool:
        last = self._last_attempt.get(key)
        return last is None or (time.monotonic() - last) >= cooldown

    # ------------------------------------------------------------------ #
    def _hint_text(self, devices: List[btdevices.BtDevice]) -> str:
        if not devices:
            return ""
        if len(devices) == 1:
            return f"已检测到 {devices[0].name}（已连接）"
        return "已检测到：" + "、".join(d.name for d in devices)

    def _log(self, text: str) -> None:
        cb = self._log_callback
        if callable(cb):
            try:
                cb(text)
            except Exception:
                pass


def detect_connected_earbuds() -> List[btdevices.BtDevice]:
    """给 UI 的同步查询：当前有哪些受支持的耳机是已连接状态。"""
    return btdevices.connected_devices_matching(is_supported_device)
