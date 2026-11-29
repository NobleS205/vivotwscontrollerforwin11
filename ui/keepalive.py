"""
常驻保活（v3.28）：让程序在后台一直活着，除非用户主动结束它。

三件事，各管一段：

1. **崩溃不静默**（`install_crash_guard`）
   - `faulthandler` 打开 → 原生崩溃（ctypes 越界、驱动里的段错误）会写进
     `crash.log`，这类崩溃 Python 层根本抓不到，没有它就是「进程凭空消失」。
   - `sys.excepthook` / `threading.excepthook` / `sys.unraisablehook` 全部接管
     → 槽函数、后台线程、析构里的异常只写日志，**不让进程退出**。
   - `atexit` → 补一条退出记录，用来区分「自己退的」和「被杀的」。

2. **被杀了能自己回来**（`watchdog`）
   - 主进程起一个**独立的看门狗进程**，用 `WaitForSingleObject` 零开销等主进程结束。
   - 主进程正常退出（`app.exec()` 返回 → atexit 写了 `clean_exit` 标记）→ 看门狗静默退出。
   - 主进程崩溃（没有 clean 标记，且 `crash.log` 变长）→ 重新拉起一次。
   - 主进程被任务管理器 / 安全软件强杀（没有 clean 标记，也没有 crash 输出）→
     **不重启**，这就是用户要的「手动杀死就真死」。
   - 1 小时内最多重启 3 次，防止「一启动就崩」的死循环。

3. **可追溯**（`runtime.log`）
   - 启动 / 退出 / 心跳（每 10 分钟，带 RSS 内存）/ 托盘自愈 / 重启，都记一行。
   - 下次再出现「挂机后没了」，看一眼日志最后一行就知道是崩溃、被外部结束，
     还是内存一路涨上去被系统回收的。

日志目录与 `taskbar.log` / `ccwatch.log` 一致：`%LOCALAPPDATA%\\VivoPodsCC\\`。
本模块**不 import PySide6**，看门狗进程可以直接在导入 Qt 之前走掉。
"""

from __future__ import annotations

import atexit
import os
import subprocess
import sys
import threading
import time
import traceback

IS_WINDOWS = sys.platform == "win32"

#: 同目录下所有日志/状态文件的落点
_APP_DIR_NAME = "VivoPodsCC"

#: 异常日志限流：同一秒最多写这么多条，防止某个槽函数每帧抛异常把磁盘刷满
_MAX_EXC_PER_SEC = 20
_exc_counter = {"sec": 0, "n": 0}
_lock = threading.Lock()
_crash_fh = None
_installed = False


# --------------------------------------------------------------------------- #
# 路径 / 基础写入
# --------------------------------------------------------------------------- #
def state_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, _APP_DIR_NAME)
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        return base
    return d


def _path(name: str) -> str:
    return os.path.join(state_dir(), name)


def _append(name: str, text: str) -> None:
    """追加一行（自带时间戳），任何失败都静默 —— 日志不能把主程序拖死。"""
    try:
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(_path(name), "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {text}\n")
    except Exception:
        pass


def log_runtime(msg: str) -> None:
    _append("runtime.log", msg)


def _file_size(name: str) -> int:
    try:
        return os.path.getsize(_path(name))
    except Exception:
        return 0


def crash_log_size() -> int:
    return _file_size("crash.log")


# --------------------------------------------------------------------------- #
# 异常兜底
# --------------------------------------------------------------------------- #
def _rate_ok() -> bool:
    sec = int(time.time())
    with _lock:
        if _exc_counter["sec"] != sec:
            _exc_counter["sec"] = sec
            _exc_counter["n"] = 0
        _exc_counter["n"] += 1
        return _exc_counter["n"] <= _MAX_EXC_PER_SEC


def _format(exc_type, exc, tb) -> str:
    head = f"{getattr(exc_type, '__name__', exc_type)}: {exc}"
    body = "".join(traceback.format_exception(exc_type, exc, tb))
    return f"!!! 未捕获异常（进程继续运行）\n{head}\n{body.rstrip()}"


def _excepthook(exc_type, exc, tb) -> None:
    try:
        if _rate_ok():
            _append("crash.log", _format(exc_type, exc, tb))
    except Exception:
        pass
    # 刻意不调用 sys.__excepthook__、不退出：常驻程序宁可带病运行也不消失


def _thread_excepthook(args) -> None:
    try:
        if _rate_ok():
            name = getattr(getattr(args, "thread", None), "name", "?")
            _append("crash.log", f"!!! 线程异常（{name}）\n" + _format(
                args.exc_type, args.exc_value, args.exc_traceback))
    except Exception:
        pass


def _unraisable_hook(args) -> None:
    try:
        if _rate_ok():
            _append("crash.log", "!!! 析构异常\n" + _format(
                type(args.exc_value), args.exc_value, args.exc_traceback))
    except Exception:
        pass


def _rotate_crash_log(max_bytes: int = 2 * 1024 * 1024) -> None:
    """crash.log 超过 2MB 就滚成 crash.log.1（只留一份旧档，防长期挂机刷满磁盘）。"""
    try:
        p = _path("crash.log")
        if os.path.getsize(p) > max_bytes:
            os.replace(p, p + ".1")
    except Exception:
        pass


def install_crash_guard() -> None:
    """打开原生崩溃转储 + 接管所有 Python 异常出口（幂等）。"""
    global _crash_fh, _installed
    if _installed:
        return
    _installed = True
    # 1) 原生崩溃：段错误 / abort / 栈溢出 → crash.log（Python 抓不到的那些）
    try:
        import faulthandler
        if _crash_fh is None:
            _rotate_crash_log()
            _crash_fh = open(_path("crash.log"), "a", encoding="utf-8", buffering=1)
            faulthandler.enable(file=_crash_fh, all_threads=True)
    except Exception:
        _crash_fh = None
    # 2) Python 层异常：只记录，不退出
    sys.excepthook = _excepthook
    try:
        threading.excepthook = _thread_excepthook          # 3.8+
    except Exception:
        pass
    try:
        sys.unraisablehook = _unraisable_hook              # 3.8+
    except Exception:
        pass
    atexit.register(_on_exit)
    log_runtime(f"守卫已安装 pid={os.getpid()} argv={' '.join(sys.argv[1:])}")


def _on_exit() -> None:
    _append("runtime.log", f"进程正常退出 pid={os.getpid()}（atexit）")
    mark_clean_exit()


# --------------------------------------------------------------------------- #
# 「干净退出」标记：看门狗靠它区分「自己退」和「被杀」
# --------------------------------------------------------------------------- #
def _clean_marker() -> str:
    return _path("clean_exit")


def mark_clean_exit() -> None:
    """记录一次主动退出（时间戳 + pid），看门狗看到就不再拉起。"""
    try:
        with open(_clean_marker(), "w", encoding="utf-8") as f:
            f.write(f"{time.time():.3f} {os.getpid()}\n")
    except Exception:
        pass


def _clean_exit_after(started_at: float, pid: int) -> bool:
    """是否由**这个 pid** 主动退出过（必须连 pid 一起校验：
    用户重复双击会短暂出现第二个进程，它的退出标记不能算到第一个头上）。"""
    try:
        with open(_clean_marker(), "r", encoding="utf-8") as f:
            parts = f.read().split()
        ts = float(parts[0])
        who = int(parts[1]) if len(parts) > 1 else pid
        return ts >= started_at and who == pid
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# 单实例
# --------------------------------------------------------------------------- #
_SERVER_NAME = "VivoPodsController.instance"


def acquire_single_instance():
    """拿到实例锁返回 QLocalServer；已有实例在跑则返回 None（并把对方唤出）。

    用 QLocalServer 而不是文件锁：进程无论怎么死，命名管道都会由内核回收，
    不会留下「幽灵锁」让程序再也起不来。
    """
    from PySide6.QtNetwork import QLocalServer, QLocalSocket   # 局部导入，看门狗不加载

    sock = QLocalSocket()
    sock.connectToServer(_SERVER_NAME)
    if sock.waitForConnected(200):
        try:
            sock.write(b"show")
            sock.flush()
            sock.waitForBytesWritten(200)
        finally:
            sock.disconnectFromServer()
        return None

    QLocalServer.removeServer(_SERVER_NAME)   # 清掉上次异常退出留下的名字
    srv = QLocalServer()
    if not srv.listen(_SERVER_NAME):
        return None
    return srv


def install_instance_activator(server, on_activate) -> None:
    """第二个实例启动时发来的 "show" → 唤出面板。"""
    def _new_conn() -> None:
        while server.hasPendingConnections():
            conn = server.nextPendingConnection()
            if conn is None:
                continue
            try:
                conn.readyRead.connect(lambda c=conn: (c.readAll(), on_activate()))
            except Exception:
                pass
    server.newConnection.connect(_new_conn)


# --------------------------------------------------------------------------- #
# 内存读数（心跳日志用）
# --------------------------------------------------------------------------- #
def rss_mb() -> float:
    """当前进程常驻内存（MB）；取不到返回 -1。"""
    if IS_WINDOWS:
        try:
            import ctypes
            from ctypes import wintypes

            class _PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            k32 = ctypes.WinDLL("kernel32.dll")
            psapi = ctypes.WinDLL("psapi.dll")
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            pmc = _PMC()
            pmc.cb = ctypes.sizeof(_PMC)
            if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(),
                                          ctypes.byref(pmc), pmc.cb):
                return pmc.WorkingSetSize / (1024 * 1024)
        except Exception:
            pass
        return -1.0
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except Exception:
        pass
    return -1.0


def log_heartbeat() -> None:
    """心跳：多久还活着、占多少内存 —— 唯一能证明「不是自己退的」的证据。"""
    log_runtime(f"心跳 pid={os.getpid()} rss={rss_mb():.1f}MB "
                f"threads={threading.active_count()}")


# --------------------------------------------------------------------------- #
# 看门狗
# --------------------------------------------------------------------------- #
def _wait_process_exit(pid: int) -> None:
    """零 CPU 等进程结束（Windows 用内核对象；其它平台退化为轮询）。"""
    if IS_WINDOWS:
        try:
            import ctypes
            from ctypes import wintypes

            SYNCHRONIZE = 0x00100000
            INFINITE = 0xFFFFFFFF
            k32 = ctypes.WinDLL("kernel32.dll")
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            k32.WaitForSingleObject.restype = wintypes.DWORD
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            h = k32.OpenProcess(SYNCHRONIZE, False, pid)
            if h:
                try:
                    k32.WaitForSingleObject(h, INFINITE)
                finally:
                    k32.CloseHandle(h)
                return
            return   # 进程已经不在了
        except Exception:
            pass
    # 兜底：轮询（Linux 开发机）
    while True:
        try:
            os.kill(pid, 0)
        except Exception:
            return
        time.sleep(2.0)


def _restart_history() -> list:
    try:
        with open(_path("restart_history.txt"), "r", encoding="utf-8") as f:
            return [float(x) for x in f.read().split()]
    except Exception:
        return []


def _record_restart() -> list:
    now = time.time()
    hist = [t for t in _restart_history() if now - t < 3600] + [now]
    try:
        with open(_path("restart_history.txt"), "w", encoding="utf-8") as f:
            f.write(" ".join(f"{t:.0f}" for t in hist))
    except Exception:
        pass
    return hist


def _relaunch_argv() -> list:
    """重建「重新启动主程序」的命令行（源码运行与 PyInstaller 打包都适用）。

    `--watchdog` 连同它后面 3 个位置参数（pid / 启动时间 / crash.log 基线）
    必须一起丢掉，否则重启出来的主进程会把自己的 pid 当成看门狗参数。
    """
    argv = list(sys.argv)
    if "--watchdog" in argv:
        i = argv.index("--watchdog")
        argv = argv[:i] + argv[i + 4:]
    if not argv:
        return [sys.executable]
    argv0 = os.path.abspath(argv[0])
    rest = [a for a in argv[1:] if a != "--restarted"]
    if getattr(sys, "frozen", False):
        return [sys.executable] + rest
    return [sys.executable, argv0] + rest


def spawn_watchdog() -> bool:
    """主进程调用：起一个独立看门狗进程。失败静默（不影响主功能）。"""
    if not IS_WINDOWS:
        return False
    try:
        args = ["--watchdog", str(os.getpid()), f"{_started_at():.3f}",
                str(crash_log_size())]
        cmd = _relaunch_argv() + args
        flags = 0
        for name in ("DETACHED_PROCESS", "CREATE_NO_WINDOW"):
            flags |= getattr(subprocess, name, 0)
        subprocess.Popen(cmd, close_fds=True, creationflags=flags,
                         cwd=os.path.dirname(os.path.abspath(sys.argv[0])) or None,
                         stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        log_runtime(f"看门狗已启动（监控 pid={os.getpid()}）")
        return True
    except Exception as exc:
        log_runtime(f"看门狗启动失败：{exc}")
        return False


_STARTED_AT = time.time()


def _started_at() -> float:
    return _STARTED_AT


def set_started_at(ts: float) -> None:
    """由 app 在最早时机调用，保证与命令行里传给看门狗的时间一致。"""
    global _STARTED_AT
    _STARTED_AT = ts


def _recent_restarts() -> int:
    """最近 1 小时内的自动拉起次数。"""
    now = time.time()
    return len([t for t in _restart_history() if now - t < 3600])


def decide_action(clean_exit: bool, crash_grew: bool, recent_restarts: int) -> str:
    """看门狗的判定（独立成纯函数，便于离线验证）。

    - ``none``          ：用户主动退出（菜单退出 / Qt quit）→ 不打扰
    - ``external-kill`` ：没有崩溃证据 → 被任务管理器 / 安全软件结束 → 尊重用户，不拉起
    - ``stop-loop``     ：1 小时内已拉起 3 次 → 停在崩溃循环里没有意义
    - ``restart``       ：有崩溃证据且未超限 → 拉起一次
    """
    if clean_exit:
        return "none"
    if not crash_grew:
        return "external-kill"
    if recent_restarts >= 3:
        return "stop-loop"
    return "restart"


def watchdog_main(argv: list) -> int:
    """看门狗进程入口（**不加载 Qt**）。返回进程退出码。"""
    try:
        i = argv.index("--watchdog")
        pid = int(argv[i + 1])
        started = float(argv[i + 2])
        base_size = int(argv[i + 3])
    except Exception:
        return 0

    _wait_process_exit(pid)

    decision = decide_action(
        clean_exit=_clean_exit_after(started, pid),
        crash_grew=crash_log_size() > base_size,
        recent_restarts=_recent_restarts(),
    )

    if decision == "none":
        _append("watchdog.log", f"主进程 {pid} 正常退出，看门狗结束")
        return 0
    if decision == "external-kill":
        _append("watchdog.log",
                f"主进程 {pid} 被外部结束（无崩溃记录），看门狗不重启")
        return 0
    if decision == "stop-loop":
        _append("watchdog.log",
                f"主进程 {pid} 崩溃，但 1 小时内已重启 {_recent_restarts()} 次，"
                f"停止自动拉起（请查看 crash.log）")
        return 0

    _record_restart()
    _append("crash.log", f"--- 主进程 {pid} 异常结束，看门狗重新拉起 ---")
    try:
        flags = 0
        for name in ("DETACHED_PROCESS", "CREATE_NO_WINDOW"):
            flags |= getattr(subprocess, name, 0)
        cmd = _relaunch_argv() + ["--restarted"]
        subprocess.Popen(cmd, close_fds=True, creationflags=flags,
                         cwd=os.path.dirname(os.path.abspath(sys.argv[0])) or None,
                         stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        _append("watchdog.log", f"已重新拉起主进程（崩溃证据 {base_size}→{crash_log_size()} 字节）")
    except Exception as exc:
        _append("watchdog.log", f"重新拉起失败：{exc}")
    return 0
