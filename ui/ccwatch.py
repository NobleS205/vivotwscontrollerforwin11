"""检测 Windows 11 控制中心（快速设置面板）的弹出与关闭。

Windows 没有公开 API 让第三方程序订阅「控制中心已打开 / 已关闭」，
这里用轻量轮询：**同时枚举顶层窗口与外架子窗口**，按**优先级**识别控制中心，
再用「兜底」规则命中（新出现的可见窗口 + 浮窗尺寸 + 系统组件进程 +
位置启发：贴任务栏、锚在屏幕右下）。

v3.6 关键变化（针对 25H2 / build 26200 的实测）：
    - 真实控制中心在 25H2 上**不是独立顶层窗口**，而是外壳
      （explorer.exe / ShellExperienceHost.exe）的**子窗口**，EnumWindows
      看不见。因此本模块在顶层枚举之外，额外递归枚举外壳进程的**全部后代窗口**
      （含不可见），子窗口不强制 IsWindowVisible，但要求 w>0 且 h>0。
    - 「本轮新增」计数改为**自上次心跳以来的累计值**，避免被节流的心跳只采到
      瞬时差值（几乎恒为 0）而误判「new_hwnds 算法坏了」。

v3.7 关键变化（cc_probe 真机探测日志确证，屏幕 2048x1152）：
    - 25H2 build 26200 的控制中心是 **Xaml_WindowedPopupClass** 顶层窗口，由
      **explorer.exe** 承载（探测工具直接看得到它出现，98x57 → 稳定后放大）。
      旧白名单没有这个类名，且 MIN_W/MIN_H=200 会把 98x57 直接筛掉 —— 两道拦截。
      现补上该类名（**必须** explorer.exe 限定，否则误命中 WindowsTerminal.exe
      的 51x42 工具提示），并把它的最小尺寸下限按类名放宽到 60x40。
    - 新增「尺寸画像」日志：Xaml 弹窗出现时记尺寸、尺寸变化时再记一条，
      便于把匹配下限一次调准（枚举阶段对这类窗口只要求 w>0 且 h>0）。

为了让用户那边「什么都没发生」时也能定位，本模块会把**每次命中的窗口信息**、
**每轮新出现的候选窗口**、以及**未命中时的心跳**（含当时窗口数）写入日志：
    %LOCALAPPDATA%\\VivoPodsCC\\ccwatch.log
日志开关是设置项 `ccwatch_log`（默认开），由 app.py 注入。

命中优先级（v3.5 重写，修 24H2 误判；v3.6 扩展子窗口；v3.7 加 25H2 实测类名）：
    1) class == "controlcenterwindow"              （Win11 24H2+，explorer.exe）
    2) class == "xamlexplorerhostislandwindow"     （22H2 及更早，ShellExperienceHost）
    3) class == "xaml_windowedpopupclass" 且进程 == "explorer.exe"
       （**Win11 25H2 / build 26200 真机实测**：控制中心就是这个类名、由 explorer.exe
        承载。**必须**带进程限定——同类名也被 WindowsTerminal.exe 用作工具提示
        （实测 51x42），不加限定会误命中。该类名的最小尺寸下限放宽到 60x40，
        以便在弹出动画刚开始（实测首帧 98x57）就命中。）
    4) class == "windows.ui.core.corewindow" 且进程 == "shellexperiencehost.exe"
       （UWP 通用类，**必须**带进程限定；否则会误命中「设置」(systemsettings.exe)
        与「Windows 输入体验」(textinputhost.exe) 这类整屏窗口）
    5) 标题命中 CC_TITLE_HINTS（兜底提示，仍需过浮窗尺寸校验）
    以上全部还须通过「浮窗尺寸校验」（见 MAX_W_RATIO / MAX_H_RATIO）：
    控制中心是浮出小面板，不是整屏窗口。

非 Windows 平台为空实现（start() 不做事），便于跨平台开发；
纯判定逻辑（match_priority / is_panel_size / is_fallback / pick_control_center）
放在模块级，与 win32 API 解耦，便于离线用假窗口 dict 直接单测。
"""

from __future__ import annotations

import os
import sys
import time

from PySide6.QtCore import QObject, QTimer, Signal

IS_WINDOWS = sys.platform == "win32"

# ccwatch 判定逻辑版本号：仅用于日志确认「新代码已生效」，非程序版本号
CCWATCH_BUILD = "3.16.0"

# --- 白名单：无条件按类名命中（优先级 1 / 2） ------------------------------ #
CC_CLASS_PRIMARY = (
    "controlcenterwindow",           # 优先级 1：Win11 24H2+，explorer.exe
    "xamlexplorerhostislandwindow",  # 优先级 2：22H2 及更早，ShellExperienceHost
)

# 优先级 3：Win11 25H2（build 26200）控制中心 —— explorer.exe 承载的 Xaml 弹出窗。
# **必须**带进程限定：同类名也被 WindowsTerminal.exe 用作工具提示（实测 51x42）。
CC_CLASS_XAML_POPUP = "xaml_windowedpopupclass"
CC_XAML_POPUP_PROCS = ("explorer.exe",)

# 优先级 4：UWP 通用窗口类，**必须**带进程限定，否则误命中「设置 / 输入体验」
CC_CLASS_UWP = "windows.ui.core.corewindow"
CC_UWP_PROCS = ("shellexperiencehost.exe",)

# 标题关键字（中英）——兜底提示（优先级 5），仍需过浮窗尺寸校验
CC_TITLE_HINTS = ("quick settings", "control center", "快速设置", "控制中心")

# 面板最小尺寸（像素）——**匹配时**的默认下限（滤 0x0 影子窗）。
# 按类名可放宽：见 MIN_SIZE_BY_CLASS / min_size_for()。
MIN_W, MIN_H = 200, 200
# 需要按类名放宽「匹配下限」的类（Xaml_WindowedPopupClass：25H2 控制中心）。
MIN_SIZE_BY_CLASS = {
    "xaml_windowedpopupclass": (60, 40),
}
# 枚举下限：Xaml_WindowedPopupClass 一律保留（w>0 且 h>0 即可）。
# 这样即使把「匹配下限」调高，尺寸画像日志仍能看到真实面板的尺寸轨迹。
ENUM_SIZE_BY_CLASS = {
    "xaml_windowedpopupclass": (1, 1),
}
# 浮窗尺寸上限（相对屏幕）：控制中心是小浮窗、不是整屏。
# 收紧自 0.98 → 0.6/0.9，整屏「设置 / 输入体验」窗口从此过不了这一关。
MAX_W_RATIO, MAX_H_RATIO = 0.6, 0.9

# 兜底允许的宿主进程（控制中心由系统组件绘制）
FALLBACK_PROCS = ("explorer.exe", "shellexperiencehost.exe")
# 需要递归枚举「全部后代窗口」的外壳进程（任务 1b）：
# 25H2 控制中心是这些进程的子窗口，EnumWindows 看不到。
SHELL_PROCS = ("explorer.exe", "shellexperiencehost.exe",
               "startmenuexperiencehost.exe")
# 位置启发（仅兜底路径）：右边缘距屏幕右侧 ≤ 10% 屏宽，且顶部位于屏幕下半部
FALLBACK_RIGHT_MARGIN_RATIO = 0.10
FALLBACK_TOP_BOTTOM_RATIO = 0.50

# 候选日志每轮最多打印多少条（防刷屏）
MAX_CANDIDATE_LOG = 40
# 单个外壳窗口最多递归枚举多少个后代（防极端情况卡顿）
MAX_CHILDREN_PER_SHELL = 600

# 日志文件名（固定放在 %LOCALAPPDATA%\\VivoPodsCC 下）
LOG_DIR_NAME = "VivoPodsCC"
LOG_FILE_NAME = "ccwatch.log"
HEARTBEAT_TICKS = 40          # 每 N 次轮询记一条心跳（150ms * 40 ≈ 6s）


def log_path() -> str:
    """控制中心检测日志的绝对路径。"""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, LOG_DIR_NAME, LOG_FILE_NAME)


# --------------------------------------------------------------------------- #
# 纯判定逻辑（与平台无关，可离线单测）
# --------------------------------------------------------------------------- #
def title_matches(title: str) -> bool:
    low = (title or "").lower()
    return any(h in low for h in CC_TITLE_HINTS)


def match_priority(win: dict) -> str | None:
    """按优先级返回命中类别：'ccw' / 'xaml' / 'xwp' / 'uwp'，未命中返回 None。"""
    cls = (win.get("class") or "").lower()
    proc = (win.get("proc") or "").lower()
    if cls == CC_CLASS_PRIMARY[0]:
        return "ccw"                       # 优先级 1
    if cls == CC_CLASS_PRIMARY[1]:
        return "xaml"                      # 优先级 2
    if cls == CC_CLASS_XAML_POPUP and proc in CC_XAML_POPUP_PROCS:
        return "xwp"                       # 优先级 3（25H2，必须 explorer.exe）
    if cls == CC_CLASS_UWP and proc in CC_UWP_PROCS:
        return "uwp"                       # 优先级 4（必须带进程限定）
    return None


def min_size_for(cls: str) -> tuple:
    """**匹配**时该类名的最小尺寸下限 (w, h)；未登记则用默认 MIN_W/MIN_H。"""
    return MIN_SIZE_BY_CLASS.get((cls or "").lower(), (MIN_W, MIN_H))


def enum_min_size_for(cls: str) -> tuple:
    """**枚举**时该类名的最小尺寸下限；Xaml_WindowedPopupClass 放宽到 1x1。"""
    return ENUM_SIZE_BY_CLASS.get((cls or "").lower(), (MIN_W, MIN_H))


def passes_min_size(win: dict) -> bool:
    """窗口是否达到其类名对应的匹配下限（与浮窗尺寸上限校验是两回事）。"""
    mw, mh = min_size_for(win.get("class", ""))
    return win.get("w", 0) >= mw and win.get("h", 0) >= mh


def is_panel_size(win: dict) -> bool:
    """浮窗尺寸校验：控制中心不是整屏。拿不到屏幕尺寸时放行（保持宽松）。"""
    sw, sh = win.get("screen") or (0, 0)
    if not sw or not sh:
        return True
    return win.get("w", 0) < sw * MAX_W_RATIO and win.get("h", 0) < sh * MAX_H_RATIO


def is_fallback(win: dict, new_hwnds: set) -> bool:
    """兜底：新出现的可见窗口 + 浮窗尺寸 + 系统组件进程 + 位置启发（右下角）。

    new_hwnds 是「本次轮询相比上次新出现」的 hwnd 集合——这是区分控制中心
    与「一直开着的资源管理器窗口」的关键。
    """
    if win.get("hwnd") not in new_hwnds:
        return False
    if (win.get("proc") or "").lower() not in FALLBACK_PROCS:
        return False
    if not is_panel_size(win):
        return False
    sw, sh = win.get("screen") or (0, 0)
    if not sw or not sh:
        return True                        # 拿不到屏幕尺寸则不启用位置启发
    left, top, right, _bottom = win.get("rect", (0, 0, 0, 0))
    near_right = right >= (1.0 - FALLBACK_RIGHT_MARGIN_RATIO) * sw
    lower_half = top >= FALLBACK_TOP_BOTTOM_RATIO * sh
    return bool(near_right and lower_half)


def pick_control_center(wins, new_hwnds: set):
    """在给定窗口列表里按优先级挑出控制中心，返回 (rect, detail) 或 (None, None)。

    注意：**按优先级循环**，不是按枚举顺序随手取——这样即便「设置」窗口
    先被枚举到，也不会压过真正的 ControlCenterWindow。子窗口与顶层窗口
    一视同仁。
    """
    wins = list(wins or [])
    new_hwnds = new_hwnds or set()
    # 1-4) 类名白名单（含进程限定特例），必须过「匹配下限」+「浮窗尺寸上限」
    for rank in ("ccw", "xaml", "xwp", "uwp"):
        for win in wins:
            if match_priority(win) == rank and passes_min_size(win) \
                    and is_panel_size(win):
                return win.get("rect"), {"how": f"whitelist:{rank}", **win}
    # 5) 标题提示（仍需过尺寸）
    for win in wins:
        if title_matches(win.get("title", "")) and passes_min_size(win) \
                and is_panel_size(win):
            return win.get("rect"), {"how": "whitelist:title", **win}
    # 6) 兜底
    for win in wins:
        if is_fallback(win, new_hwnds):
            return win.get("rect"), {"how": "fallback", **win}
    return None, None


def panel_candidates(wins, new_hwnds: set) -> list:
    """本轮的「像控制中心的候选窗口」：新出现 + 浮窗尺寸 + 系统组件进程。

    用于候选窗口学习日志——即使规则没命中，日志也能告诉我们真控制中心长什么样。
    子窗口同样纳入（25H2 控制中心是子窗口）。
    """
    out = []
    for win in wins or []:
        if win.get("hwnd") not in (new_hwnds or set()):
            continue
        if (win.get("proc") or "").lower() not in FALLBACK_PROCS:
            continue
        if not is_panel_size(win):
            continue
        out.append(win)
    return out


def env_info() -> str:
    """启动时记录一次环境：系统版本 / Windows build 号 / 屏幕分辨率。

    注意：注册表 ProductName 在 Win11 上长期被微软写成 "Windows 10 Pro"
    （历史遗留），以 CurrentBuildNumber / DisplayVersion 为准，不要"修"它。
    """
    parts = []
    try:
        import platform
        parts.append(f"os={platform.system()} {platform.release()}")
        parts.append(f"version={platform.version()}")
    except Exception:
        pass
    if IS_WINDOWS:
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows NT\CurrentVersion")
            for name in ("ProductName", "DisplayVersion", "CurrentBuildNumber"):
                try:
                    parts.append(f"{name}={winreg.QueryValueEx(key, name)[0]}")
                except Exception:
                    pass
            winreg.CloseKey(key)
        except Exception:
            pass
        try:
            w, h = _screen_bounds()
            parts.append(f"screen={w}x{h}")
        except Exception:
            pass
    return "，".join(str(p) for p in parts)


if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32

    WNDENUMPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
    )

    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _proc_cache: dict = {}          # pid -> 进程名（小写），避免重复 OpenProcess

    def _class_name(hwnd) -> str:
        buf = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(hwnd, buf, 256)
        return buf.value

    def _window_title(hwnd) -> str:
        n = int(_user32.GetWindowTextLengthW(hwnd))
        buf = ctypes.create_unicode_buffer(max(8, n + 2))
        _user32.GetWindowTextW(hwnd, buf, len(buf))
        return buf.value

    def _pid_of(hwnd) -> int:
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    def _process_name(pid: int) -> str:
        if not pid:
            return ""
        cached = _proc_cache.get(pid)
        if cached is not None:
            return cached
        h = _kernel32.OpenProcess(
            _PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return ""
        try:
            size = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(size.value)
            if not _kernel32.QueryFullProcessImageNameW(
                    h, 0, buf, ctypes.byref(size)):
                return ""
            name = os.path.basename(buf.value).lower()
            _proc_cache[pid] = name
            return name
        finally:
            _kernel32.CloseHandle(h)

    def _screen_bounds():
        """返回主屏尺寸 (w, h)，供兜底规则过滤全屏窗口。"""
        try:
            w = int(_user32.GetSystemMetrics(0))   # SM_CXSCREEN
            h = int(_user32.GetSystemMetrics(1))   # SM_CYSCREEN
            return w, h
        except Exception:
            return 0, 0

    def _make_win(hwnd, sw, sh, level="top", parent=0):
        """把 hwnd 转成窗口 dict；失败返回 None。"""
        rect = _RECT()
        if not _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        w = int(rect.right) - int(rect.left)
        h = int(rect.bottom) - int(rect.top)
        return {
            "hwnd": int(hwnd),
            "class": _class_name(hwnd),
            "title": _window_title(hwnd),
            "proc": _process_name(_pid_of(hwnd)),
            "rect": (int(rect.left), int(rect.top),
                     int(rect.right), int(rect.bottom)),
            "w": w,
            "h": h,
            "screen": (sw, sh),
            "level": level,
            "parent": int(parent or 0),
        }

    def _enum_candidates():
        """枚举候选窗口：**可见顶层窗口** + **外壳进程的全部后代窗口**。

        - 顶层：要求 IsWindowVisible，且达到其类名对应的**枚举下限**
          （默认 MIN_W/MIN_H；Xaml_WindowedPopupClass 放宽到 1x1）；
        - 子窗口（任务 1b）：不强制可见，但要求 w>0 且 h>0；由
          EnumChildWindows 递归拿到所有后代。
        返回列表元素为窗口 dict（含 level / parent 便于日志区分）。
        """
        out: list = []
        seen: set = set()
        sw, sh = _screen_bounds()

        def _keep(win) -> bool:
            """按类名区分的最小尺寸过滤（v3.7）。"""
            if win is None:
                return False
            mw, mh = enum_min_size_for(win.get("class", ""))
            return win["w"] >= mw and win["h"] >= mh

        # --- 1) 可见顶层窗口 ---
        def _top_cb(hwnd, _lparam):
            if int(hwnd) in seen:
                return True
            if not _user32.IsWindowVisible(hwnd):
                return True
            win = _make_win(hwnd, sw, sh, "top", 0)
            if not _keep(win):
                return True
            seen.add(win["hwnd"])
            out.append(win)
            return True

        try:
            _user32.EnumWindows(WNDENUMPROC(_top_cb), 0)
        except Exception:
            pass

        # --- 2) 外壳进程的顶层窗口 + 全部后代窗口 ---
        def _shell_top_cb(hwnd, _lparam):
            pid = _pid_of(hwnd)
            if _process_name(pid) not in SHELL_PROCS:
                return True
            # 自身（允许不可见）
            if int(hwnd) not in seen:
                win = _make_win(hwnd, sw, sh, "top:shell", 0)
                if win is not None and win["w"] > 0 and win["h"] > 0:
                    seen.add(win["hwnd"])
                    out.append(win)
            # 所有后代（EnumChildWindows 递归到全部层级）
            count = {"n": 0}

            def _child_cb(child, _l):
                if count["n"] >= MAX_CHILDREN_PER_SHELL:
                    return False
                c = int(child)
                if c in seen:
                    return True
                cw = _make_win(child, sw, sh, "child", int(hwnd))
                if cw is not None and cw["w"] > 0 and cw["h"] > 0:
                    seen.add(c)
                    out.append(cw)
                    count["n"] += 1
                return True

            try:
                _user32.EnumChildWindows(
                    hwnd, WNDENUMPROC(_child_cb), 0)
            except Exception:
                pass
            return True

        try:
            _user32.EnumWindows(WNDENUMPROC(_shell_top_cb), 0)
        except Exception:
            pass
        return out

    def find_control_center(new_hwnds: set | None = None, wins=None):
        """返回控制中心面板的 (left, top, right, bottom) 与命中详情；
        未打开则 (None, None)。wins 可由调用方传入（复用一次枚举结果）。"""
        if wins is None:
            wins = _enum_candidates()
        return pick_control_center(wins, new_hwnds or set())
else:
    def find_control_center(new_hwnds: set | None = None, wins=None):
        """非 Windows：无窗口可枚举；若显式传入 wins 仍可走纯判定逻辑（便于单测）。"""
        if wins is None:
            return None, None
        return pick_control_center(wins, new_hwnds or set())


class ControlCenterWatcher(QObject):
    """轮询检测控制中心开关，状态变化时抛 opened(rect) / closed()。"""

    opened = Signal(object)   # (left, top, right, bottom)
    closed = Signal()

    INTERVAL_MS = 150
    CLOSE_DEBOUNCE = 2        # 连续 2 次检测不到才判定关闭，避开收起动画抖动

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setInterval(self.INTERVAL_MS)
        self._timer.timeout.connect(self._tick)
        self._active = False
        self._misses = 0
        self.last_rect = None
        self._hwnd = None            # 当前命中的 hwnd（修 _active 卡死用）
        # 日志（由 app.py 注入开关；默认开）
        self.log_enabled = True
        self._logfn = self._default_log
        self._seen_hwnds: set = set()
        self._ticks = 0
        self._last_heartbeat = 0.0
        # v3.6 遥测：本轮瞬时新增 / 自上次心跳以来的累计新增
        self._last_new: set = set()
        self._new_since_hb = 0
        # v3.7 尺寸画像：xaml_windowedpopupclass+explorer.exe 的 hwnd -> (w, h)
        self._xaml_sizes: dict = {}

    # ------------------------------------------------------------------ #
    # 日志
    # ------------------------------------------------------------------ #
    def set_logger(self, fn) -> None:
        """允许外部注入 logger（例如同时写 stderr）。"""
        if callable(fn):
            self._logfn = fn

    def _default_log(self, msg: str) -> None:
        if not self.log_enabled:
            return
        line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n"
        try:
            path = log_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception:
            pass

    def _log(self, msg: str) -> None:
        try:
            self._logfn(msg)
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    def start(self) -> None:
        """开始检测（非 Windows 或已在运行时为空操作）。"""
        if not IS_WINDOWS or self._timer.isActive():
            return
        self._misses = 0
        self._seen_hwnds = set()
        self._ticks = 0
        self._hwnd = None
        self._last_new = set()
        self._new_since_hb = 0
        self._xaml_sizes = {}
        self._log(f"检测启动（ccwatch build {CCWATCH_BUILD}）："
                  f"interval={self.INTERVAL_MS}ms，"
                  f"priority={CC_CLASS_PRIMARY} "
                  f"+ {CC_CLASS_XAML_POPUP}(proc={CC_XAML_POPUP_PROCS}) "
                  f"+ {CC_CLASS_UWP}(proc={CC_UWP_PROCS}) "
                  f"+ title={CC_TITLE_HINTS}，"
                  f"fallback_procs={FALLBACK_PROCS}，"
                  f"shell_procs(含子窗口枚举)={SHELL_PROCS}，"
                  f"min_size={MIN_W}x{MIN_H}（按类名放宽：{MIN_SIZE_BY_CLASS}），"
                  f"panel_size<{MAX_W_RATIO}/{MAX_H_RATIO}屏幕")
        self._log(f"环境：{env_info()}")
        self._timer.start()
        self._tick()

    def stop(self) -> None:
        if self._timer.isActive():
            self._log("检测停止。")
        self._timer.stop()
        self._active = False
        self._misses = 0
        self.last_rect = None
        self._hwnd = None
        self._seen_hwnds = set()

    @property
    def active(self) -> bool:
        return self._active

    def note_hotkey(self, ok: bool, detail: str = "") -> None:
        """记录 Win+A 热键兜底路径的工作状态（任务 4c）。"""
        state = "可用" if ok else "不可用"
        self._log(f"Win+A 热键兜底路径：{state}。{detail}")

    # ------------------------------------------------------------------ #
    @staticmethod
    def _fmt_win(win: dict) -> str:
        level = win.get("level", "top")
        parent = int(win.get("parent", 0) or 0)
        return (f"hwnd=0x{int(win.get('hwnd', 0)):X} "
                f"level={level} parent=0x{parent:X} "
                f"class={win.get('class')!r} "
                f"title={win.get('title')!r} "
                f"size={win.get('w')}x{win.get('h')} "
                f"proc={win.get('proc')!r} "
                f"rect={win.get('rect')}")

    def _log_candidates(self, cands: list) -> None:
        """候选窗口学习日志：逐一记录（超出上限则只记前 N 条并附计数）。"""
        shown = cands[:MAX_CANDIDATE_LOG]
        for win in shown:
            self._log(f"候选窗口：{self._fmt_win(win)}")
        extra = len(cands) - len(shown)
        if extra > 0:
            self._log(f"候选窗口：…另有 {extra} 个未列出（已截断）")

    def _log_xaml_sizes(self, wins: list) -> None:
        """尺寸画像日志（任务 1d）：Xaml_WindowedPopupClass + explorer.exe 窗口
        出现时记一条，尺寸变化时再记一条，便于把匹配下限一次调准。

        该类名也可能是「显示隐藏图标」的溢出弹窗，所以同时记 title/rect，
        依靠足够信息事后区分（任务 1e）。
        """
        cur = {}
        for win in wins:
            cls = (win.get("class") or "").lower()
            proc = (win.get("proc") or "").lower()
            if cls == CC_CLASS_XAML_POPUP and proc in CC_XAML_POPUP_PROCS:
                cur[win["hwnd"]] = (win.get("w"), win.get("h"))
        for hwnd, size in cur.items():
            if self._xaml_sizes.get(hwnd) != size:
                win = next(w for w in wins if w["hwnd"] == hwnd)
                self._log(f"Xaml 弹窗尺寸：{self._fmt_win(win)}")
        self._xaml_sizes = cur

    def _tick(self) -> None:
        self._ticks += 1
        # 同一次枚举同时供「新窗口判定 / 兜底 / 候选日志 / 命中」使用，
        # 保证 cur 与 new_hwnds 自洽（不会来自两次不同的枚举）。
        if IS_WINDOWS:
            try:
                wins = _enum_candidates()
            except Exception:
                wins = []
        else:
            wins = []
        cur = {w["hwnd"] for w in wins}
        new_hwnds = cur - self._seen_hwnds
        self._seen_hwnds = cur
        self._last_new = set(new_hwnds)
        self._new_since_hb += len(new_hwnds)

        # 尺寸画像日志（Xaml 弹窗出现 / 尺寸变化）
        self._log_xaml_sizes(wins)

        # 候选窗口学习日志：所有「新出现 + 浮窗尺寸 + 系统组件进程」窗口逐一记录
        cands = panel_candidates(wins, new_hwnds)
        if cands:
            self._log_candidates(cands)

        rect, detail = pick_control_center(wins, new_hwnds)
        if rect is not None:
            self._misses = 0
            hwnd = detail.get("hwnd")
            if not self._active:
                self._active = True
                self._hwnd = hwnd
                self.last_rect = rect
                self._log(f"命中控制中心：how={detail.get('how')} "
                          f"{self._fmt_win(detail)} rect={rect}")
                self.opened.emit(rect)
            elif hwnd != self._hwnd:
                # 修复②：命中窗口变了（如真实控制中心取代了早先的命中）→
                # 即便 _active 已为 True 也要重新定位，避免永久哑掉。
                self._log("控制中心目标窗口变化，重新定位："
                          f"hwnd=0x{int(self._hwnd or 0):X} → "
                          f"0x{int(hwnd or 0):X}，how={detail.get('how')} "
                          f"{self._fmt_win(detail)} rect={rect}")
                self._hwnd = hwnd
                self.last_rect = rect
                self.opened.emit(rect)
            return
        if not self._active:
            # 未命中也要留痕：仅当本轮「既没命中、也没有任何候选窗口」时
            # 才打低频心跳（含当时窗口数与本周期累计新增），避免刷屏。
            if not cands:
                now = time.monotonic()
                if self._ticks == 1 or (now - self._last_heartbeat) >= \
                        HEARTBEAT_TICKS * (self.INTERVAL_MS / 1000.0):
                    self._last_heartbeat = now
                    n = self._new_since_hb
                    self._new_since_hb = 0
                    self._log(f"心跳：未命中控制中心。当前窗口 "
                              f"{len(cur)} 个（含外壳子窗口），"
                              f"本周期新增 {n} 个。")
            return
        self._misses += 1
        if self._misses >= self.CLOSE_DEBOUNCE:
            self._active = False
            self._hwnd = None
            self.last_rect = None
            self._misses = 0
            self._log("控制中心关闭。")
            self.closed.emit()
