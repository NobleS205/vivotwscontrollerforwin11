"""v3.5 离线验证：用假窗口 dict 直接驱动 ccwatch 的纯判定逻辑（无需 Windows）。

覆盖：
  ① 喂入真机日志里那两条真实误判记录 → 断言不再命中
  ② 喂入构造的 ControlCenterWindow        → 断言命中（优先级 1）
  ③ 喂入构造的 shellexperiencehost 浮窗    → 断言命中（优先级 3，带进程限定）
  ④ 误判窗口 + 真控制中心同场             → 断言优先挑真控制中心（不被枚举顺序左右）
  ⑤ 模拟 _active 卡死场景：先误命中 → 修好后窗口变化应重新 emit
"""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# --- 离线沙箱无 PySide6：注入最小 Qt 桩，仅为让 ui.ccwatch 可导入 ---------- #
# （只影响本测试进程；生产代码不做任何 Qt 相关改动）
if "PySide6" not in sys.modules:
    try:
        import PySide6  # noqa: F401
    except Exception:
        pkg = types.ModuleType("PySide6")
        qtcore = types.ModuleType("PySide6.QtCore")

        class _Signal:
            def __init__(self, *a, **k):
                self._subs = []

            def connect(self, fn):
                self._subs.append(fn)

            def emit(self, *a):
                for fn in self._subs:
                    fn(*a)

        class _QObject:
            def __init__(self, *a, **k):
                pass

        class _QTimer(_QObject):
            def __init__(self, *a, **k):
                self._interval = 0
                self._active = False

            def setInterval(self, ms):
                self._interval = ms

            def interval(self):
                return self._interval

            def setSingleShot(self, b):
                pass

            def isActive(self):
                return self._active

            def start(self, *a):
                self._active = True

            def stop(self):
                self._active = False

            @property
            def timeout(self):
                return _Signal()

        qtcore.QObject = _QObject
        qtcore.QTimer = _QTimer
        qtcore.Signal = _Signal
        pkg.QtCore = qtcore
        sys.modules["PySide6"] = pkg
        sys.modules["PySide6.QtCore"] = qtcore

from ui.ccwatch import (                       # noqa: E402
    match_priority, is_panel_size, pick_control_center, panel_candidates,
    CC_CLASS_PRIMARY, CC_CLASS_UWP, CC_UWP_PROCS,
    MAX_W_RATIO, MAX_H_RATIO,
)

SCREEN = (2560, 1440)
FAILS = []


def win(hwnd, cls, title, proc, rect, screen=SCREEN):
    l, t, r, b = rect
    return {"hwnd": hwnd, "class": cls, "title": title, "proc": proc,
            "rect": rect, "w": r - l, "h": b - t, "screen": screen}


def check(name, cond):
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")
    if not cond:
        FAILS.append(name)


# --- 真实误判记录（来自用户 ccwatch.log） ---------------------------------- #
SETTINGS = win(0x1001, "Windows.UI.Core.CoreWindow", "设置",
               "systemsettings.exe", (0, 9, 2560, 1389))
TEXTINPUT = win(0x1002, "Windows.UI.Core.CoreWindow", "Windows 输入体验",
                "textinputhost.exe", (0, 0, 2560, 1440))

# --- 构造的真控制中心 ----------------------------------------------------- #
CCW = win(0x2001, "ControlCenterWindow", "控制中心",
          "explorer.exe", (1750, 620, 2540, 1190))
# 22H2 的 ShellExperienceHost XAML 岛浮窗（UWP 通用类 + 进程限定命中）
SHEX = win(0x2002, "Windows.UI.Core.CoreWindow", "快速设置",
           "shellexperiencehost.exe", (1780, 640, 2530, 1180))

print(f"阈值：MAX_W_RATIO={MAX_W_RATIO} MAX_H_RATIO={MAX_H_RATIO} "
      f"screen={SCREEN[0]}x{SCREEN[1]}")

# ---------------------------------------------------------------- ① 不再误命中
print("\n== ① 真实误判记录：断言不再命中 ==")
check("设置(systemsettings.exe) match_priority 为 None",
      match_priority(SETTINGS) is None)
check("输入体验(textinputhost.exe) match_priority 为 None",
      match_priority(TEXTINPUT) is None)
check("设置 整屏不过浮窗尺寸校验", is_panel_size(SETTINGS) is False)
check("输入体验 整屏不过浮窗尺寸校验", is_panel_size(TEXTINPUT) is False)
new = {SETTINGS["hwnd"], TEXTINPUT["hwnd"]}
r1, d1 = pick_control_center([SETTINGS, TEXTINPUT], new)
check("两条误判单独喂入 → 不命中 (rect is None)", r1 is None and d1 is None)
check("两条误判也不构成兜底候选",
      panel_candidates([SETTINGS, TEXTINPUT], new) == [])

# ---------------------------------------------------------------- ② 真 CC 命中
print("\n== ② 构造 ControlCenterWindow：断言命中 ==")
r2, d2 = pick_control_center([CCW], {CCW["hwnd"]})
check("命中", r2 == CCW["rect"])
check("how=whitelist:ccw", d2 and d2.get("how") == "whitelist:ccw")

# ------------------------------------------------------------ ③ shell 经验浮窗
print("\n== ③ 构造 shellexperiencehost 浮窗：断言命中 ==")
r3, d3 = pick_control_center([SHEX], {SHEX["hwnd"]})
check("命中", r3 == SHEX["rect"])
check("how=whitelist:uwp", d3 and d3.get("how") == "whitelist:uwp")

# -------------------------------------------------- ④ 同场：优先级不被枚举顺序左右
print("\n== ④ 误判窗口在前 + 真控制中心在后：断言挑真控制中心 ==")
r4, d4 = pick_control_center([SETTINGS, TEXTINPUT, CCW], {CCW["hwnd"]})
check("挑中 ControlCenterWindow", r4 == CCW["rect"])
check("how=whitelist:ccw（未被前面的设置窗压过）",
      d4 and d4.get("how") == "whitelist:ccw")
r4b, d4b = pick_control_center([CCW, SETTINGS], {CCW["hwnd"]})
check("顺序颠倒仍挑真控制中心", r4b == CCW["rect"])

# -------------------------------------------------- ⑤ _active 卡死：窗口变化重新定位
print("\n== ⑤ 模拟 _active 卡死修复：命中 hwnd 变化 → 重新 emit ==")
import ui.ccwatch as cc                              # noqa: E402

detail_ccw = {"how": "whitelist:ccw", **CCW}
detail_shex = {"how": "whitelist:uwp", **SHEX}
script = [detail_ccw, detail_ccw, detail_shex, detail_shex]
state = {"i": 0}
orig_pick = cc.pick_control_center

def fake_pick(wins, new_hwnds):
    i = min(state["i"], len(script) - 1)
    state["i"] += 1
    d = script[i]
    return d["rect"], d

cc.pick_control_center = fake_pick
try:
    w = cc.ControlCenterWatcher()
    emits = []
    w.opened.connect(lambda r: emits.append(r))
    for _ in range(4):
        w._tick()
finally:
    cc.pick_control_center = orig_pick

check("同 hwnd 持续命中 → 只 emit 一次；hwnd 变化 → 重新 emit（共 2 次）",
      len(emits) == 2 and emits[0] == CCW["rect"] and emits[1] == SHEX["rect"])
check("最后一次命中的 hwnd 被记住", w.active is True and w._hwnd == SHEX["hwnd"])

# 关闭路径：连续 2 轮 None → closed
state2 = {"i": 0}
script2 = [detail_ccw, None, None]
orig_pick2 = cc.pick_control_center

def fake_pick2(wins, new_hwnds):
    i = min(state2["i"], len(script2) - 1)
    state2["i"] += 1
    d = script2[i]
    return (None, None) if d is None else (d["rect"], d)

cc.pick_control_center = fake_pick2
try:
    w2 = cc.ControlCenterWatcher()
    closed = []
    w2.closed.connect(lambda: closed.append(1))
    for _ in range(3):
        w2._tick()
finally:
    cc.pick_control_center = orig_pick2
check("连续 2 轮未命中 → closed 触发一次，_active 复位",
      closed == [1] and w2.active is False and w2._hwnd is None)

print("\n== 常量 ==")
check("CC_CLASS_PRIMARY 顺序正确（ccw 优先）",
      CC_CLASS_PRIMARY == ("controlcenterwindow", "xamlexplorerhostislandwindow"))
check("UWP 类仅作带进程限定的特例",
      CC_CLASS_UWP == "windows.ui.core.corewindow"
      and CC_UWP_PROCS == ("shellexperiencehost.exe",))

print("\n" + ("ALL PASS" if not FAILS else f"FAILED: {FAILS}"))
sys.exit(1 if FAILS else 0)
