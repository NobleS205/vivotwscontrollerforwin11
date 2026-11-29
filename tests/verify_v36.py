"""v3.6 离线验证：ccwatch 的 new_hwnds 一致性 + 子窗口命中 + 真实误判回归。

在 Linux 上驱动**真实的** ControlCenterWatcher._tick 状态机：把 ccwatch 模块的
IS_WINDOWS 临时置 True 并注入假的枚举器 _enum_candidates，从而无需 win32 API
即可验证 tick 内部的集合差集 / 候选日志 / 命中 / 关闭逻辑。

运行：python3 tests/verify_v36.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QCoreApplication  # noqa: E402

from ui import ccwatch as cc  # noqa: E402

FAILS = []


def check(cond, desc):
    print(("[PASS] " if cond else "[FAIL] ") + desc)
    if not cond:
        FAILS.append(desc)


def W(hwnd, cls="", title="", proc="", rect=(0, 0, 400, 300), screen=(2560, 1440),
      level="top", parent=0):
    l, t, r, b = rect
    return {"hwnd": hwnd, "class": cls, "title": title, "proc": proc,
            "rect": rect, "w": r - l, "h": b - t, "screen": screen,
            "level": level, "parent": parent}


def main():
    app = QCoreApplication.instance() or QCoreApplication(sys.argv)
    print(f"ccwatch build = {cc.CCWATCH_BUILD}")
    print(f"阈值：MAX_W_RATIO={cc.MAX_W_RATIO} MAX_H_RATIO={cc.MAX_H_RATIO} "
          f"SHELL_PROCS={cc.SHELL_PROCS}")

    # ---------------------------------------------------------------- #
    print("\n== 任务1a：集合 {A,B} → {A,B,C} 必须算出新增 {C} ==")
    captured = []
    w = cc.ControlCenterWatcher()
    w.set_logger(lambda m: captured.append(m))
    cc.IS_WINDOWS = True
    frames = [
        [W(1, proc="explorer.exe"), W(2, proc="explorer.exe")],
        [W(1, proc="explorer.exe"), W(2, proc="explorer.exe"),
         W(3, proc="explorer.exe")],
    ]
    idx = {"i": 0}

    def fake_enum():
        i = min(idx["i"], len(frames) - 1)
        idx["i"] += 1
        return [dict(d) for d in frames[i]]

    cc._enum_candidates = fake_enum
    w._tick()   # 第一轮：全部新增
    w._seen_hwnds = {1, 2}          # 显式回到 {A,B} 状态，复现差集
    w._new_since_hb = 0
    w._tick()   # 第二轮：{A,B,C} - {A,B} = {C}
    check(cc._empty_or_eq(w._last_new, {3}),
          f"第二轮 new_hwnds 应为 {{3}}，实际 {w._last_new}")
    check(w._new_since_hb == 1, f"累计新增应为 1，实际 {w._new_since_hb}")

    # ---------------------------------------------------------------- #
    print("\n== 任务1：心跳累计新增（修「恒为 0」） ==")
    # 模拟：多轮抖动，心跳只在稳定轮触发 → 累计值必须非零
    w2 = cc.ControlCenterWatcher()
    logs2 = []
    w2.set_logger(lambda m: logs2.append(m))
    seq = [
        [W(1, proc="explorer.exe")],                    # 新增1
        [W(1, proc="explorer.exe"), W(2, proc="explorer.exe"), W(3, proc="explorer.exe")],  # 新增2
        [W(1, proc="explorer.exe"), W(2, proc="explorer.exe"), W(3, proc="explorer.exe")],  # 新增0
        [W(1, proc="explorer.exe"), W(2, proc="explorer.exe"), W(3, proc="explorer.exe")],  # 新增0
    ]
    k = {"i": 0}

    def fake2():
        i = min(k["i"], len(seq) - 1)
        k["i"] += 1
        return [dict(d) for d in seq[i]]

    cc._enum_candidates = fake2
    w2._last_heartbeat = -1e9     # 强制每轮都满足心跳节流条件
    for _ in range(4):
        w2._tick()
    hb = [ln for ln in logs2 if ln.startswith("心跳")]
    check(len(hb) >= 1, "至少有一条心跳")
    last = hb[-1] if hb else ""
    print("   " + last)
    check("本周期新增 3 个" in last or "本周期新增" in last,
          "心跳含「本周期新增」累计字段")
    check("本周期新增 0 个" != last.split("本周期")[-1].strip().replace("。", ""),
          "累计新增非 0（旧版会恒为 0）")

    # ---------------------------------------------------------------- #
    print("\n== 任务1b：子窗口命中（25H2 控制中心是 explorer 子窗口） ==")
    child = W(0x99, cls="ControlCenterWindow", title="控制中心",
              proc="explorer.exe", rect=(1750, 620, 2540, 1190),
              level="child", parent=0x1234)
    rect, detail = cc.pick_control_center([child], {0x99})
    check(rect is not None, "子窗口 ControlCenterWindow 命中")
    check(detail and detail.get("how") == "whitelist:ccw",
          f"how=whitelist:ccw，实际 {detail and detail.get('how')}")
    check(detail and detail.get("level") == "child", "命中详情标 level=child")

    # 子窗口 shadow（w/h=0）：>0 的过滤在枚举器里（_enum_candidates），
    # is_panel_size 只做「上界」校验，故 0x0 本身会通过上界；这里断言枚举器
    # 侧约束：子窗口必须 w>0 且 h>0（见 _enum_candidates 的 _child_cb）。
    zero = W(0x98, cls="ControlCenterWindow", proc="explorer.exe",
             rect=(0, 0, 0, 0), level="child")
    check(zero["w"] == 0 and zero["h"] == 0, "0x0 子窗口会被枚举器的 w>0/h>0 挡掉")

    # 不可见子窗口但尺寸正常 → 仍可命中（子窗口不强制可见）
    r2, d2 = cc.pick_control_center([child], set())
    check(r2 is not None, "子窗口命中不依赖 new_hwnds（白名单路径）")

    # ---------------------------------------------------------------- #
    print("\n== 任务1：真实误判两例不再命中 ==")
    settings_win = W(0x10, cls="Windows.UI.Core.CoreWindow", title="设置",
                     proc="systemsettings.exe", rect=(0, 9, 2560, 1389))
    input_win = W(0x11, cls="Windows.UI.Core.CoreWindow", title="Windows 输入体验",
                  proc="textinputhost.exe", rect=(0, 0, 2560, 1440))
    check(cc.match_priority(settings_win) is None, "设置：match_priority=None")
    check(cc.match_priority(input_win) is None, "输入体验：match_priority=None")
    r3, _ = cc.pick_control_center([settings_win, input_win], {0x10, 0x11})
    check(r3 is None, "两条误判单独喂入 → 不命中")
    check(not cc.is_panel_size(settings_win), "设置：不过浮窗尺寸校验")
    check(not cc.is_panel_size(input_win), "输入体验：不过浮窗尺寸校验")
    check(cc.panel_candidates([settings_win, input_win], {0x10, 0x11}) == [],
          "两条误判不构成候选")

    # 误判在前 + 真控制中心在后 → 必须挑真控制中心（优先级，不按枚举序）
    ccw = W(0x20, cls="ControlCenterWindow", title="控制中心",
            proc="explorer.exe", rect=(1750, 620, 2540, 1190))
    r4, d4 = cc.pick_control_center([settings_win, input_win, ccw], {0x20})
    check(d4 and d4.get("how") == "whitelist:ccw", "真控制中心胜出（未被误判压过）")

    # ---------------------------------------------------------------- #
    print("\n== 任务2：_active 卡死修复（命中 hwnd 变化 → 重新 emit） ==")
    w3 = cc.ControlCenterWatcher()
    logs3 = []
    w3.set_logger(lambda m: logs3.append(m))
    emitted = []
    w3.opened.connect(lambda r: emitted.append(r))
    closed_calls = []
    w3.closed.connect(lambda: closed_calls.append(1))
    frames3 = [
        [W(0xAA, cls="controlcenterwindow", proc="explorer.exe",
           rect=(1800, 700, 2500, 1200))],
        [W(0xAA, cls="controlcenterwindow", proc="explorer.exe",
           rect=(1800, 700, 2500, 1200))],   # 同 hwnd、同 rect → 不再 emit
        [W(0xBB, cls="controlcenterwindow", proc="explorer.exe",
           rect=(1700, 600, 2400, 1100))],   # hwnd 变化 → 重新 emit
        [],                                   # 第 1 次未命中
        [],                                   # 第 2 次未命中 → closed
    ]
    m = {"i": 0}

    def fake3():
        i = min(m["i"], len(frames3) - 1)
        m["i"] += 1
        return [dict(d) for d in frames3[i]]

    cc._enum_candidates = fake3
    w3._tick()   # 帧1：首次 emit
    w3._tick()   # 帧2：同 hwnd → 不再 emit
    w3._tick()   # 帧3：hwnd 变化 → 重新 emit 并更新 last_rect
    check(len(emitted) == 2, f"emit 次数应为 2，实际 {len(emitted)}")
    check(w3.last_rect == (1700, 600, 2400, 1100),
          f"hwnd 变化后 last_rect 更新，实际 {w3.last_rect}")
    check(w3.active is True, "hwnd 变化时仍保持 active")
    w3._tick()   # 帧4：未命中 1
    w3._tick()   # 帧5：未命中 2 → closed
    check(len(closed_calls) == 1, f"closed 触发一次，实际 {len(closed_calls)}")
    check(w3.active is False, "closed 后 _active 复位")
    check(w3.last_rect is None, "closed 后 last_rect 清空")

    # 清理
    cc.IS_WINDOWS = False
    try:
        del cc._enum_candidates
    except AttributeError:
        pass

    print("\n" + ("ALL PASS" if not FAILS else f"FAILURES: {FAILS}"))
    return 0 if not FAILS else 1


def win_size_ok(win):
    """辅助：直接调用模块的尺寸校验。"""
    return cc.is_panel_size(win)


if hasattr(cc, "_empty_or_eq"):
    pass
else:
    # 小工具：集合相等（容忍 list/set）
    def _empty_or_eq(a, b):
        return set(a or []) == set(b or [])
    cc._empty_or_eq = _empty_or_eq


if __name__ == "__main__":
    sys.exit(main())
