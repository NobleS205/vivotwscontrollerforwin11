#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""字形对照图生成器（任务 3）—— **在 Windows 上运行**。

用途
    把若干候选字形渲染成一张带「码点 + 十六进制」标注的对照图
    `icon_sheet.png`，发回即可指认哪个才是「Win11 自带蓝牙耳机图标」，
    随后把 `ui/taskbar_icon.py` 里的 `TASKBAR_ICON_GLYPH` 定死。

用法（Windows）
    python tools/icon_sheet.py                 # 输出 icon_sheet.png（当前目录）
    python tools/icon_sheet.py --out D:\\a.png  # 指定输出
    python tools/icon_sheet.py --color "#FFFFFF"

图头会写明系统里实际存在哪个字体（`Segoe Fluent Icons` 是否存在、
回退到哪个）。Linux 上跑会显示「NO FONT」，属预期（沙箱无该字体）。
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# 候选字形（耳机 / 头戴 / 音频 / 蓝牙），供用户指认
CANDIDATES = [
    (0xE7F6, "Headphone"),
    (0xE95B, "Headset"),
    (0xE836, "HeadsetMic"),
    (0xE7F5, "Headphone-v2"),
    (0xE8D6, "Audio"),
    (0xE720, "Bluetooth"),
    (0xE8F7, "Volume"),
    (0xE93C, "MusicNote"),
    (0xE8CB, "AudioAlt"),
    (0xE994, "Devices"),
    (0xE967, "Wireless?"),
    (0xEC4F, "Earbuds?"),
]


def main() -> int:
    ap = argparse.ArgumentParser(description="渲染候选字形对照图 icon_sheet.png")
    ap.add_argument("--out", default="icon_sheet.png", help="输出 PNG 路径")
    ap.add_argument("--color", default="#FFFFFF", help="字形颜色，默认 #FFFFFF")
    args = ap.parse_args()

    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication(sys.argv)  # noqa: F841

    from ui.taskbar_icon import available_glyph_font, glyph_sheet

    fam = available_glyph_font()
    if not fam:
        print("警告：系统里未找到 Segoe Fluent Icons / Segoe MDL2 Assets，"
              "对照图将显示 NO FONT。")
    else:
        print(f"使用字体：{fam}")

    pm = glyph_sheet(CANDIDATES, color=args.color)
    ok = pm.save(args.out)
    print(f"{'已写出' if ok else '写出失败'}：{os.path.abspath(args.out)}"
          f"  ({pm.width()}x{pm.height()})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
