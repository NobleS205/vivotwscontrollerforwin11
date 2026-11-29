"""应用图标：耳机实物图（关于页 / 窗口任务栏 / 托盘 / EXE 共用同一张）。

两张资源，内容相同、明度不同：

| 文件 | 用途 | 原因 |
| --- | --- | --- |
| `assets/app_icon.png` | 深色主题、深色任务栏 | 原图浅灰，深底上清晰 |
| `assets/app_icon_light.png` | 浅色主题、白色资源管理器 | 压暗版，白底上才看得见 |

`assets/app.ico` 是给 PyInstaller 用的多尺寸图标（取自浅色版）。
任何一步失败都回退旧的矢量字形，绝不留空白图标。
"""

from __future__ import annotations

import os
import shutil
import sys
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPixmap

#: 深色背景（深色主题 / 深色任务栏）
DARK_REL = "assets/app_icon.png"
#: 浅色背景（浅色主题 / 白色资源管理器）
LIGHT_REL = "assets/app_icon_light.png"
#: PyInstaller 打包时嵌入 EXE 的图标
ICO_REL = "assets/app.ico"

#: QIcon 里预置的位图边长（逻辑像素）
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def resource_path(rel: str) -> str:
    """资源绝对路径：PyInstaller 单文件模式解包到 `sys._MEIPASS`。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, rel)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, rel)


def is_dark_background(color: str) -> bool:
    """按调用方给的图标颜色判断它贴在深底还是浅底上。

    约定沿用 `ui/taskbar_icon.py`：深色背景配浅色图标（#FFFFFF），
    浅色背景配深色图标（#1A1A1A）。
    """
    c = QColor(color)
    return c.isValid() and c.lightness() > 128


def photo_pixmap(size, dark: bool = True,
                 dpr: float = 1.0) -> Optional[QPixmap]:
    """取指定尺寸的耳机图；资源缺失返回 None。

    `size` 可以是单个边长，也可以是 `(宽, 高)`——后者按较长边取方形位图，
    由调用方居中裁剪（图片四周本身就是透明留白，裁掉不影响观感）。
    """
    rel = DARK_REL if dark else LIGHT_REL
    src = QPixmap(resource_path(rel))
    if src.isNull():
        return None
    if isinstance(size, (tuple, list)):
        side = max(int(size[0]), int(size[1]))
    else:
        side = int(size)
    s = max(1, int(round(side * (dpr or 1.0))))
    pm = src.scaled(s, s, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    pm.setDevicePixelRatio(float(dpr or 1.0))
    return pm


def app_icon(dark: bool = True) -> QIcon:
    """多尺寸 QIcon：16~256 各带 2x 位图，高 DPI 下不发糊。"""
    icon = QIcon()
    for px in SIZES:
        for dpr in (1.0, 2.0):
            pm = photo_pixmap(px, dark, dpr)
            if pm is not None:
                icon.addPixmap(pm)
    return icon


def has_photo() -> bool:
    """资源是否可用（用于 UI 选择图片或回退字形）。"""
    return not QPixmap(resource_path(DARK_REL)).isNull()


def copy_ico(dst: str) -> bool:
    """把打包用的 .ico 复制到指定位置（失败返回 False，不影响主流程）。"""
    src = resource_path(ICO_REL)
    try:
        if not os.path.isfile(src):
            return False
        if os.path.abspath(src) == os.path.abspath(dst):
            return True                      # 已经是同一个文件，不用复制
        d = os.path.dirname(dst)
        if d:
            os.makedirs(d, exist_ok=True)
        shutil.copyfile(src, dst)
        return True
    except Exception:
        return False
