"""系统会话监控（v3.34）：睡眠 / 锁屏之后，把常驻逻辑重新叫醒。

用户反馈的真实现象：电脑一直开着，但夜里进过睡眠，早上回来「后台挂载没了」。
拆开看是两件不同的事：

1. **进程还在，托盘图标没了** —— Windows 唤醒 / 解锁会重建通知区域，
   之前 `Shell_NotifyIcon` 注册的图标不一定还挂着，看起来就像程序被关掉；
2. **链路断了，程序还以为连着** —— 睡眠时蓝牙必然断开，控制器却记着
   「已连接」，自动识别因此不会重连。

本模块只负责**在正确的时机发出信号**，不碰 UI、不碰协议。判定方式刻意
不依赖窗口消息（`WM_POWERBROADCAST` 要真实 HWND，还容易漏）：

- **睡眠**：`time.time()` 与 `time.monotonic()` 的差值跳变。睡眠期间单调
  时钟暂停、墙钟继续走，差值超过阈值就是睡了一觉，数值约等于睡眠时长。
- **锁屏 / 解锁**：轮询当前输入桌面是否为 Winlogon（锁屏桌面）。
- 轮询间隔 15s，开销是一次两个时钟读取 + 一次 `OpenInputDesktop`。

两条信号可能在同一次 tick 里一起出现（睡眠唤醒往往同时解锁），去抖交给
调用方（`app._after_resume`）。
"""

from __future__ import annotations

import sys
import time

from PySide6.QtCore import QObject, QTimer, Signal

IS_WINDOWS = sys.platform == "win32"

#: 轮询间隔
DEFAULT_INTERVAL_MS = 15_000
#: 墙钟与单调时钟的偏移超过这个值，判定中间系统睡过（正常调度误差 < 2s）
SLEEP_DRIFT_S = 20.0


def session_locked() -> bool:
    """当前是否处于锁屏（Winlogon 输入桌面）。

    取不到桌面信息时返回 False：宁可漏报一次解锁，也不要在正常使用中
    反复触发「重挂托盘」。
    """
    if not IS_WINDOWS:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        u = ctypes.WinDLL("user32.dll")
        u.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL,
                                       wintypes.DWORD]
        u.OpenInputDesktop.restype = wintypes.HANDLE
        u.GetUserObjectInformationW.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
            wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        u.GetUserObjectInformationW.restype = wintypes.BOOL
        u.CloseDesktop.argtypes = [wintypes.HANDLE]
        u.CloseDesktop.restype = wintypes.BOOL

        DESKTOP_READOBJECTS = 0x0001
        UOI_NAME = 2
        h = u.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
        if not h:
            return False
        try:
            buf = ctypes.create_unicode_buffer(128)
            need = wintypes.DWORD()
            ok = u.GetUserObjectInformationW(
                h, UOI_NAME, ctypes.cast(buf, ctypes.c_void_p),
                ctypes.sizeof(buf), ctypes.byref(need))
            if ok:
                return buf.value.strip().lower() == "winlogon"
        finally:
            u.CloseDesktop(h)
    except Exception:
        pass
    return False


class SessionWatcher(QObject):
    """定时检查「睡过没有 / 解锁了没有」，命中就发信号。"""

    #: 系统刚从睡眠回来，参数为睡眠时长（秒，约值）
    woke = Signal(float)
    #: 会话从锁屏恢复到桌面
    unlocked = Signal()

    def __init__(self, interval_ms: int = DEFAULT_INTERVAL_MS,
                 clock=time.monotonic, wall=time.time,
                 lock_probe=session_locked, parent=None) -> None:
        super().__init__(parent)
        self._interval = max(1000, int(interval_ms))
        self._clock = clock
        self._wall = wall
        self._lock_probe = lock_probe
        self._mono = self._clock()
        self._last_wall = self._wall()
        self._locked = bool(self._lock_probe())
        self._slept_total = 0.0
        self._last_wake_wall = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(self._interval)
        self._timer.timeout.connect(self.tick)

    # ------------------------------------------------------------------ #
    def start(self) -> None:
        if self._timer.isActive():
            return
        self._mono = self._clock()
        self._last_wall = self._wall()
        self._locked = bool(self._lock_probe())
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    @property
    def slept_total(self) -> float:
        """累计检测到的睡眠时长（秒），仅用于日志。"""
        return self._slept_total

    def tick(self) -> dict:
        """做一次检查；返回本次结论（测试直接调它，不必等定时器）。"""
        mono, wall_now = self._clock(), self._wall()
        drift = (wall_now - self._last_wall) - (mono - self._mono)
        self._mono, self._last_wall = mono, wall_now

        slept = 0.0
        if drift >= SLEEP_DRIFT_S:
            slept = drift
            self._slept_total += drift
            self._last_wake_wall = wall_now
            self.woke.emit(float(drift))

        locked = bool(self._lock_probe())
        just_unlocked = self._locked and not locked
        self._locked = locked
        if just_unlocked:
            self.unlocked.emit()

        return {"drift": drift, "slept": slept, "locked": locked,
                "unlocked": just_unlocked}
