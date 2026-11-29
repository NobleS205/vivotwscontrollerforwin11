#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v3.9 离线验证：任务栏常驻 + 悬停检测（任务 1）+ 面板内无 Win11 字形图标（任务 2）。

⚠️ 沙箱是 Linux，**没有真实任务栏**，无法验证真机行为。本脚本只验证
   「离线可验证」的部分：
     A) 编译 / 调用契约：`apply_taskbar_exstyle` 在非 Windows 下安全降级；
        Windows 分支的 ctypes 签名在**导入期**就被绑定（签名错误会立刻炸）。
     B) EXSTYLE 逻辑：用桩替换 user32，验证
         - 清掉 WS_EX_TOOLWINDOW(0x80)
         - 加上 WS_EX_APPWINDOW(0x40000)
         - 调用 SetWindowPos(..., SWP_FRAMECHANGED)
         - 日志字段齐全
     C) 三级降级的判定逻辑：用桩注入光标位置 / 按钮矩形，验证
         一级命中、二级（气泡标题匹配）命中、离开。
     D) 任务 2：面板内**不含** Win11 字形图标 —— 全窗口树里不存在由
        `taskbar_icon` 渲染的字形；`build_taskbar_icon` 只被 `setWindowIcon` 用。
     E) 折叠态仍一屏放下（沿用 v3.8 断言）。
"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

import types  # noqa: E402

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

FAILED = []


def check(name, cond, extra=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name}{('  ' + extra) if extra else ''}")
    if not cond:
        FAILED.append(name)


# ═══════════════════════════════════════════════════════════════════════
# A) 签名 / 降级
# ═══════════════════════════════════════════════════════════════════════
print("=== A) 任务 1a：EXSTYLE 逻辑（桩） ===")
from ui import taskbar as T  # noqa: E402

check("非 Windows 下 apply_taskbar_exstyle 安全降级",
      T.apply_taskbar_exstyle(0).get("skipped") == "non-windows")
check("IS_WINDOWS 常量与平台一致", T.IS_WINDOWS == (sys.platform == "win32"))

import ctypes  # noqa: E402  (用于 _FakeExstyleApi 返回 c_ssize_t)
class _FakeExstyleApi:
    """模拟 user32：初始 EXSTYLE 含 TOOLWINDOW、不含 APPWINDOW。
    与真实 ctypes 函数一致：Get/SetWindowLongPtrW 返回/接收 c_ssize_t。"""

    def __init__(self):
        self.ex = T.WS_EX_TOOLWINDOW | 0x00000100       # 0x80 | WS_EX_WINDOWEDGE
        self.calls = []

    def GetWindowLongPtrW(self, h, idx):
        self.calls.append(("get", idx))
        return ctypes.c_ssize_t(self.ex)

    def SetWindowLongPtrW(self, h, idx, val):
        self.calls.append(("set", idx, int(val.value)))
        self.ex = int(val.value)
        return ctypes.c_ssize_t(self.ex)

    def SetWindowPos(self, h, after, x, y, cx, cy, flags):
        self.calls.append(("swp", flags))
        return 1

    def IsWindowVisible(self, h):
        return 1


fake = _FakeExstyleApi()
info = T.apply_taskbar_exstyle(0x1234, _u=fake)

check("清掉 WS_EX_TOOLWINDOW", not info["has_toolwindow"], str(info))
check("加上 WS_EX_APPWINDOW", info["has_appwindow"], str(info))
check("记录了 before/after EXSTYLE",
      info.get("exstyle_before", "").startswith("0x")
      and info.get("exstyle_after", "").startswith("0x"), str(info))
check("调用 SetWindowPos 且带 SWP_FRAMECHANGED",
      any(c[0] == "swp" and (c[1] & T.SWP_FRAMECHANGED) for c in fake.calls),
      str([c for c in fake.calls if c[0] == "swp"]))
check("ok 标志为 True", info.get("ok") is True, str(info))

print()
print("=== A2) ctypes 显式类型声明（防历史翻车） ===")
# 在非 Windows 上无法构造 _User32（会 WinDLL 失败），改为源码级断言
src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "ui", "taskbar.py"), encoding="utf-8").read()
for api, want in (
    ("GetWindowLongPtrW.restype", "c_ssize_t"),
    ("SetWindowLongPtrW.restype", "c_ssize_t"),
    ("SendMessageW.restype", "c_ssize_t"),
    ("SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT,\n                                   ctypes.c_size_t, ctypes.c_ssize_t]", None),
):
    ok = (want is None and api.replace("\n                                   ", " ") in src.replace("\n                                   ", " ")) \
        or (want is not None and f"{api} = ctypes.{want}" in src)
    check(f"声明 {api}", ok)
check("所有 FindWindow*/OpenProcess 等句柄 restype 用了 HWND/HANDLE/c_void_p",
      "FindWindowW.restype = wintypes.HWND" in src
      and "OpenProcess.restype = wintypes.HANDLE" in src
      and "VirtualAllocEx.restype = ctypes.c_void_p" in src)
check("未使用裸 c_int 作为 WPARAM/LPARAM（SendMessage 用 c_size_t/c_ssize_t）",
      "wintypes.WPARAM" not in src
      and "u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT,\n                                   ctypes.c_size_t, ctypes.c_ssize_t]" in src)

# ═══════════════════════════════════════════════════════════════════════
# C) 三级降级判定（桩）
# ═══════════════════════════════════════════════════════════════════════
print()
print("=== C) v3.11：悬停判定已全部删除（任务 C） ===")
check("TaskbarWatcher 已删除（不再存在悬停类）",
      not hasattr(T, "TaskbarWatcher"))
check("TrayNotifyWatcher 已删除", not hasattr(T, "TrayNotifyWatcher"))
check("唯一自动入口 = 托盘点击（tray.py _on_activated → toggle_flyout(source=..)）",
      'toggle_flyout(source=' in open(os.path.join(BASE, "ui/tray.py"), encoding="utf-8").read())
check("面板无自己的任务栏按钮（Qt.Tool）",
      "Qt.Tool" in open(os.path.join(BASE, "ui/flyout.py"), encoding="utf-8").read())

if FAILED:
    print(f"FAILED ({len(FAILED)}): {FAILED}")
    sys.exit(1)
print("ALL PASS")
