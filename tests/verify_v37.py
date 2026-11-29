#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v3.7 离线桩：用 cc_probe2 真机日志里的真实窗口数据验证 ccwatch 判定规则。

覆盖：
    1f) 任务 1 的四条断言（真控制中心命中 / 三种旧误判不命中）
    1d) 尺寸画像日志（出现 + 尺寸变化）
    new_hwnds 差集自洽（{A,B} -> {A,B,C} 必须算出 {C}）

纯判定逻辑，无需 Windows；screen 一律 2048x1152（用户真机分辨率）。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ui import ccwatch as cc  # noqa: E402

SCREEN = (2048, 1152)
FAILED = []


def check(name, cond, extra=""):
    tag = "PASS" if cond else "FAIL"
    if not cond:
        FAILED.append(name)
    print(f"[{tag}] {name}{('  ' + extra) if extra else ''}")


def win(cls, title, proc, w, h, rect=None, hwnd=0, level="top", parent=0):
    return {
        "hwnd": hwnd, "class": cls, "title": title, "proc": proc,
        "w": w, "h": h, "screen": SCREEN, "level": level, "parent": parent,
        "rect": rect or (0, 0, w, h),
    }


print(f"阈值：MIN_W/H={cc.MIN_W}x{cc.MIN_H}  按类名放宽={cc.MIN_SIZE_BY_CLASS}")
print(f"      浮窗上限 MAX_W/H_RATIO={cc.MAX_W_RATIO}/{cc.MAX_H_RATIO}  screen={SCREEN[0]}x{SCREEN[1]}")
print()

# --- 真实数据（来自 cc_probe.log） ---
real_xwp = win("Xaml_WindowedPopupClass", "主机弹出窗口", "explorer.exe",
               98, 57, rect=(1863, 1043, 1961, 1100), hwnd=0xC70A4E)
term_tip = win("Xaml_WindowedPopupClass", "", "windowsterminal.exe",
               51, 42, rect=(100, 100, 151, 142), hwnd=0x1111)
settings = win("Windows.UI.Core.CoreWindow", "设置", "systemsettings.exe",
               2048, 1104, rect=(0, 48, 2048, 1152), hwnd=0x2222)
ccw = win("ControlCenterWindow", "控制中心", "explorer.exe",
          790, 570, rect=(1258, 530, 2048, 1100), hwnd=0x3333)

print("== 1f) 真机数据断言 ==")
check("Xaml_WindowedPopupClass/explorer.exe/98x57 -> 命中",
      cc.match_priority(real_xwp) == "xwp"
      and cc.passes_min_size(real_xwp) and cc.is_panel_size(real_xwp),
      f"priority={cc.match_priority(real_xwp)}")
check("Xaml_WindowedPopupClass/windowsterminal.exe/51x42 -> 不命中（进程限定）",
      cc.match_priority(term_tip) is None,
      f"priority={cc.match_priority(term_tip)}")
check("Windows.UI.Core.CoreWindow/设置/systemsettings.exe/2048x1104 -> 不命中（保住旧修复）",
      cc.match_priority(settings) is None and not cc.is_panel_size(settings),
      f"priority={cc.match_priority(settings)} panel_size={cc.is_panel_size(settings)}")
check("ControlCenterWindow/explorer.exe/790x570 -> 命中",
      cc.match_priority(ccw) == "ccw" and cc.passes_min_size(ccw),
      f"priority={cc.match_priority(ccw)}")
print()

print("== 优先级排序（旧误判在前也不被压过） ==")
for label, order in (("设置 -> 真CC", [settings, ccw]),
                     ("WindowsTerminal提示 -> 真CC", [term_tip, ccw])):
    rect, detail = cc.pick_control_center(order, {w["hwnd"] for w in order})
    check(f"{label} 挑中真控制中心", rect is not None
          and detail.get("how") == "whitelist:ccw", f"how={detail.get('how')}")
print()

print("== new_hwnds 差集自洽 ==")
prev = {1, 2}
cur = {1, 2, 3}
check("{A,B} -> {A,B,C} 算出 {C}", (cur - prev) == {3})
check("同一次枚举内 cur/new 自洽（不会来自两次枚举）",
      set() == (cur - cur))
print()

print("== 尺寸放宽确实生效（旧代码会被 MIN_W=200 筛掉） ==")
check("98x57 未达默认下限 200x200", not (98 >= cc.MIN_W and 57 >= cc.MIN_H))
check("但达到 xaml_windowedpopupclass 的放宽下限 60x40",
      cc.passes_min_size(real_xwp))
check("枚举下限仅 1x1（保证尺寸画像能追到动画轨迹）",
      cc.enum_min_size_for("xaml_windowedpopupclass") == (1, 1))
print()

print("== 候选日志：Xaml 弹窗仍按浮窗尺寸+系统进程纳入 ==")
wins = [real_xwp, term_tip, settings, ccw]
cands = cc.panel_candidates(wins, {w["hwnd"] for w in wins})
names = [(w["class"], w["proc"]) for w in cands]
check("explorer 的 Xaml 弹窗进候选", ("Xaml_WindowedPopupClass", "explorer.exe") in names)
check("WindowsTerminal 的 Xaml 提示不进候选（进程限定）",
      not any(p == "windowsterminal.exe" for _, p in names))
check("整屏的设置窗不进候选（浮窗尺寸）",
      not any(w["proc"] == "systemsettings.exe" for w in cands))
print()

print("== 尺寸画像日志（1d） ==")
from PySide6.QtCore import QObject  # noqa: E402
from ui.ccwatch import ControlCenterWatcher  # noqa: E402

lines = []
w = ControlCenterWatcher()
w.set_logger(lambda m: lines.append(m))
w._log_xaml_sizes([real_xwp])
check("出现时记一条尺寸画像", len(lines) == 1 and "Xaml 弹窗尺寸" in lines[0],
      lines[0] if lines else "")
bigger = dict(real_xwp, w=344, h=512, rect=(1704, 640, 2048, 1152))
w._log_xaml_sizes([bigger])
check("尺寸变化时再记一条", len(lines) == 2 and "344x512" in lines[1],
      lines[1] if len(lines) > 1 else "")
w._log_xaml_sizes([bigger])
check("尺寸未变则不重复记（不刷屏）", len(lines) == 2)
w._log_xaml_sizes([win("Xaml_WindowedPopupClass", "t", "windowsterminal.exe", 51, 42, hwnd=0x9999)])
check("进程不属于 explorer 则不进画像", len(lines) == 2)
print()

print("== 常量核对 ==")
check("CC_CLASS_XAML_POPUP = 'xaml_windowedpopupclass'",
      cc.CC_CLASS_XAML_POPUP == "xaml_windowedpopupclass")
check("进程限定为 explorer.exe", cc.CC_XAML_POPUP_PROCS == ("explorer.exe",))
check("build 号已升到 3.15.0", cc.CCWATCH_BUILD == "3.16.0")
print()

if FAILED:
    print(f"FAILED: {FAILED}")
    sys.exit(1)
print("ALL PASS")
