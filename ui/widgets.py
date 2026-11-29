"""
Win11 Fluent 风格基础控件：SVG 图标、ToggleSwitch、分段按钮、控制行、电量胶囊。
"""

from __future__ import annotations

import os
import sys
from typing import List, Optional

from PySide6.QtCore import (
    QEasingCurve, QElapsedTimer, QEvent, QObject, QPoint, QPointF,
    QPropertyAnimation, QRect, QRectF, QSize, Qt, QTimer, Property, Signal,
)
from PySide6.QtGui import (
    QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPixmap,
)
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QFrame, QGraphicsEffect, QHBoxLayout, QLabel,
    QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)
from PySide6.QtSvg import QSvgRenderer

from .theme import ICONS, FluentPalette, parse_color


# --------------------------------------------------------------------------- #
# 资源路径（源码运行 / PyInstaller 单文件打包都可用）
# --------------------------------------------------------------------------- #

def resource_path(rel: str) -> str:
    """返回打包资源（如 assets/pods.png）的绝对路径。

    PyInstaller 单文件模式把 datas 解包到 sys._MEIPASS；源码运行时退回到
    本文件所在包目录的上一级（工程根目录）。
    """
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, rel)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, rel)


# 耳机真机图（vivo TWS 5）。文件缺失时静默回退到矢量图标。
PODS_IMAGE_REL = os.path.join("assets", "pods.png")

# --------------------------------------------------------------------------- #
# 画框 / 取景参数（任务 A：实拍产品图取景微调）
# 耳机图标改为「正方形圆角画框」，默认把整张图完整放进画框、不裁切，
# 因此充电盒与两只耳机都能完整显示；如需微调构图，改下面几个常量即可。
# --------------------------------------------------------------------------- #
# 任务 B（v3.10）：面板顶部「耳机本体」图片显示尺寸倍率（1.2 = 放大 20%）。
# 只影响展示尺寸，不改变取景/裁切参数；后续想再调只改这一个常量。
PODS_PHOTO_SCALE = 1.2

ICON_CORNER_RADIUS = 6   # 画框圆角半径（px）；设 0 即纯直角正方形
CROP_ZOOM = 1.0          # 缩放倍数：1.0=整图完整显示；<1 四周留白；>1 重新裁切
CROP_OFFSET_X = 0.0      # 水平偏移：-0.5~0.5，正数向右（仅 CROP_ZOOM>1 裁切时可见）
CROP_OFFSET_Y = 0.0      # 垂直偏移：-0.5~0.5，正数向下（仅 CROP_ZOOM>1 裁切时可见）
CROP_STROKE = True       # 是否绘制 1px 描边（沿正方形/圆角矩形，贴合 Fluent 卡片风格）


def themed_photo_rel(image_rel: Optional[str], pal: FluentPalette) -> str:
    """按主题选出实际要加载的图片。

    v3.44：实物图可以带浅色主题专用版本（`<name>_light.png`）。
    白色耳机在透明底 + 浅色卡片上几乎看不见；有浅色版就用它，
    没有则沿用原图（老图不受影响）。
    """
    rel = image_rel or PODS_IMAGE_REL
    if image_rel and getattr(pal, "mode", "dark") == "dark":
        return rel
    if image_rel:
        cand = image_rel[:-4] + "_light.png"
        if os.path.isfile(resource_path(cand)):
            return cand
    return rel


def load_pods_photo(size: int, pal: FluentPalette,
                    dpr: float = 1.0,
                    image_rel: Optional[str] = None) -> Optional[QPixmap]:
    """把耳机照片处理成「正方形圆角画框」图标：整图完整放入、不裁切。

    `image_rel`：照片相对路径（如 assets/freeclip2.png）；缺省用默认的
    assets/pods.png（v3.23：FreeClip 2 连接时切换为其实物图）。
    

    任务 A（v3.2）改动要点：
    - 缩放由 cover 改为 contain（KeepAspectRatio）：整张图完整放进画框，
      充电盒与两只耳机都完整显示（旧版 cover 会裁掉边缘）；
    - 遮罩由圆形（addEllipse）改为圆角矩形（addRoundedRect），
      圆角半径 ICON_CORNER_RADIUS，设 0 即纯直角正方形；
    - CROP_ZOOM：1.0=完整显示；<1 四周留白；>1 才重新裁切（此时
      CROP_OFFSET_X / CROP_OFFSET_Y 生效）；
    - CROP_STROKE 控制是否沿画框绘制 1px 描边（颜色取 pal.stroke，跟随主题）；
    - dpr（设备像素比）用于高 DPI 屏，避免 2x 屏发糊。

    任何一步失败（文件缺失 / 解码失败）都返回 None，调用方回退矢量图标。
    仅做缩放 / 裁切，不加滤镜 / 暗角等额外处理，保持原图观感。
    """
    # v3.44：实物图可以带浅色主题专用版本（<name>_light.png）。
    # 白色耳机在透明底 + 浅色卡片上几乎看不见；有对应的浅色版就用它，
    # 没有则沿用原图（旧图不受影响）。
    path = resource_path(themed_photo_rel(image_rel, pal))
    src = QPixmap(path)
    if src.isNull():
        return None
    try:
        logical = int(size)
        dpr = float(dpr) if dpr and dpr > 0 else 1.0
        px = max(1, int(round(logical * dpr)))
        # 内容框边长：CROP_ZOOM=1 时等于画框，整图刚好铺满画框（短边方向留白）
        zoom = max(0.05, float(CROP_ZOOM))
        box = max(1, int(round(px * zoom)))
        # contain：整图等比缩放到完全放进 box×box，绝不裁切
        scaled = src.scaled(
            box, box,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )
        out = QPixmap(px, px)
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        # 正方形圆角画框（圆角半径随 dpr 换算物理像素）
        radius = max(0.0, float(ICON_CORNER_RADIUS) * dpr)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0.0, 0.0, float(px), float(px)),
                            radius, radius)
        p.setClipPath(clip)
        # 居中放置；CROP_ZOOM>1 时图大于画框，由上面的 clip 裁切，
        # 此时偏移量才可见（以画框边长为 1.0）
        dx = (px - scaled.width()) / 2.0 - float(CROP_OFFSET_X) * px
        dy = (px - scaled.height()) / 2.0 - float(CROP_OFFSET_Y) * px
        p.drawPixmap(
            QRectF(dx, dy, float(scaled.width()), float(scaled.height())),
            scaled,
            QRectF(0.0, 0.0, float(scaled.width()), float(scaled.height())),
        )
        # v3.44：只有「自带实心底」的图才画这圈描边。
        # 实物图是透明底时，描边会变成一个空圆角框 —— 看起来像给耳机
        # 套了个相框，用户要的是「只显示图标本体」。
        has_backdrop = False
        try:
            im = scaled.toImage()
            for px_x, px_y in ((0, 0), (im.width() - 1, 0),
                               (0, im.height() - 1),
                               (im.width() - 1, im.height() - 1)):
                if im.pixelColor(px_x, px_y).alpha() > 32:
                    has_backdrop = True
                    break
        except Exception:
            has_backdrop = True
        if CROP_STROKE and has_backdrop:
            # 1px 描边：沿圆角矩形绘制（用逻辑像素换算，贴合当前 dpr）
            p.setClipping(False)
            stroke_w = max(1.0, dpr)
            pen = QPen(QColor(parse_color(pal.stroke)))
            pen.setWidthF(stroke_w)
            inset = stroke_w / 2.0
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            rr = max(0.0, radius - inset)
            p.drawRoundedRect(
                QRectF(inset, inset, float(px) - stroke_w, float(px) - stroke_w),
                rr, rr)
        p.end()
        out.setDevicePixelRatio(dpr)
        return out
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# SVG 图标
# --------------------------------------------------------------------------- #

def svg_icon(name: str, color: str, size: int = 18) -> QSvgRenderer:
    path = ICONS.get(name, "")
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 24 24" fill="none" stroke="rgb({_rgb(color)})" '
        f'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
        f'<path d="{path}"/></svg>'
    )
    return QSvgRenderer(svg.encode("utf-8"))


def _rgb(color: str) -> str:
    c = QColor(parse_color(color))
    return f"{c.red()},{c.green()},{c.blue()}"


class ElideLabel(QLabel):
    """按可用宽度省略显示的 QLabel —— **不会把窗口顶宽**。

    为什么需要它：QLabel 的 `minimumSizeHint()` 默认等于整段文字的宽度，
    一旦文字很长（蓝牙设备名可长达 30+ 字符、状态栏提示句），布局的最小宽度
    就会超过 `PANEL_WIDTH`，Qt 只能把窗口"撑大"，表现为「点一下按钮，整个
    UI 突然变大」（v3.17 实测：387 → 476 且不再缩回）。

    这里把最小宽度归零（`QSizePolicy.Ignored`），并在 resize / 字体变化时用
    `QFontMetrics.elidedText` 截断；完整文本保留在 tooltip 里。
    """

    def __init__(self, text: str = "", parent=None,
                 mode: Qt.TextElideMode = Qt.ElideRight,
                 short_prefixes: tuple = ()) -> None:
        super().__init__(parent)
        self._full_text = ""
        self._elide_mode = mode
        #: 放不下时优先剥掉的前缀（如 "HUAWEI " → 只显示 "FreeBuds Pro 5"），
        #: 比截断成 "HUAWEI FreeBud…" 有用得多
        self._short_prefixes = tuple(short_prefixes)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(0)
        self.setText(text)

    # -- 对外：始终以完整文本为准 ------------------------------------- #
    def setText(self, text) -> None:  # noqa: N802 (Qt 命名)
        self._full_text = "" if text is None else str(text)
        if self._full_text:
            self.setToolTip(self._full_text)
        else:
            self.setToolTip("")
        self._apply_elide()

    def full_text(self) -> str:
        return self._full_text

    # -- 尺寸 / 字体变化时重新截断 ------------------------------------- #
    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._apply_elide()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.FontChange:
            self._apply_elide()

    def _apply_elide(self) -> None:
        avail = max(0, self.width() - 2)
        if avail <= 0 or not self._full_text:
            super().setText(self._full_text)
            return
        fm = self.fontMetrics()
        text = self._full_text
        if fm.horizontalAdvance(text) > avail:
            # 先尝试去掉品牌前缀（"HUAWEI FreeBuds Pro 5" → "FreeBuds Pro 5"）
            for prefix in self._short_prefixes:
                if text.upper().startswith(prefix.upper()):
                    short = text[len(prefix):]
                    if fm.horizontalAdvance(short) <= avail:
                        text = short
                        break
        super().setText(fm.elidedText(text, self._elide_mode, avail))


class Glyph(QWidget):
    """按当前主题色绘制的 SVG 图标。"""

    def __init__(self, name: str, pal: FluentPalette, size: int = 18,
                 color: Optional[str] = None, parent=None) -> None:
        super().__init__(parent)
        self._name = name
        self._pal = pal
        self._size = size
        self._color = color
        self.setFixedSize(size + 4, size + 4)

    def recolor(self, pal: FluentPalette, color: Optional[str] = None) -> None:
        self._pal = pal
        self._color = color
        self.update()

    def set_size(self, size: int) -> None:
        self._size = size
        self.setFixedSize(size + 4, size + 4)
        self.update()

    def paintEvent(self, event) -> None:
        color = self._color or self._pal.icon
        renderer = svg_icon(self._name, color, self._size)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(2, 2, self._size, self._size)
        renderer.render(p, rect)


class IconButton(QPushButton):
    def __init__(self, name: str, pal: FluentPalette, tip: str = "",
                 size: int = 32, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("icon")
        self._name = name
        self._pal = pal
        self._color_override = None      # 任务 5：标题栏按钮暗色置白
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tip)
        self._render()

    def recolor(self, pal: FluentPalette) -> None:
        self._pal = pal
        self._render()

    def set_icon_color(self, color: Optional[str]) -> None:
        """覆盖图标颜色（None = 恢复跟随主题）。任务 5：暗色下标题栏 4 按钮置白。

        悬停/按下态的层次由 QSS 背景层（#icon:hover / #icon:pressed）区分，
        不需要在此叠加透明度，避免与主题图标语义耦合。
        """
        self._color_override = color
        self._render()

    def set_icon_name(self, name: str) -> None:
        """切换图标（名字取自 theme.ICONS）。"""
        if name != self._name:
            self._name = name
            self._render()

    def _render(self) -> None:
        from PySide6.QtGui import QIcon, QPixmap
        color = self._color_override or self._pal.icon
        pm = QPixmap(18, 18)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        svg_icon(self._name, color, 18).render(p, QRectF(0, 0, 18, 18))
        p.end()
        self.setIcon(QIcon(pm))
        self.setIconSize(QSize(18, 18))


class PodsPhoto(QWidget):
    """耳机头像：优先绘制 assets/pods.png（正方形圆角画框真机图，
    任务 A：整图完整显示、不裁切），文件缺失或解码失败时自动回退到
    矢量 Glyph，绝不白屏。"""

    def __init__(self, pal: FluentPalette, size: int = 20, parent=None) -> None:
        super().__init__(parent)
        self._pal = pal
        # 任务 B（v3.10）：顶部耳机本体图片按 PODS_PHOTO_SCALE 放大（默认 1.2）。
        self._size = max(1, int(round(int(size) * PODS_PHOTO_SCALE)))
        side = self._size + 4
        self.setFixedSize(side, side)
        self._image_rel: Optional[str] = None   # None = 默认 pods.png
        self._pm = None
        self._load()

    def _load(self) -> None:
        dpr = float(self.devicePixelRatioF()) or 1.0
        self._pm = load_pods_photo(self._size, self._pal, dpr,
                                   image_rel=self._image_rel)

    def set_photo(self, image_rel: Optional[str]) -> None:
        """切换照片（None = 恢复默认 assets/pods.png）。"""
        rel = image_rel or None
        if rel == self._image_rel:
            return
        self._image_rel = rel
        self._load()
        self.update()

    def recolor(self, pal: FluentPalette) -> None:
        self._pal = pal
        self._load()
        self.update()

    def set_size(self, size: int) -> None:
        self._size = max(1, int(round(int(size) * PODS_PHOTO_SCALE)))
        side = self._size + 4
        self.setFixedSize(side, side)
        self._load()
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        if self._pm is not None and not self._pm.isNull():
            # 居中绘制（QPixmap 已带 devicePixelRatio，逻辑尺寸即 size）
            w = self._pm.width() / max(1.0, self._pm.devicePixelRatio())
            h = self._pm.height() / max(1.0, self._pm.devicePixelRatio())
            x = (self.width() - w) / 2.0
            y = (self.height() - h) / 2.0
            p.drawPixmap(QRectF(x, y, w, h), self._pm,
                         QRectF(0, 0, self._pm.width(), self._pm.height()))
            return
        # 兜底：矢量耳机图标
        renderer = svg_icon("headphone", self._pal.icon, self._size)
        p.translate(2, 2)
        renderer.render(p, QRectF(0, 0, self._size, self._size))


class AppIconPhoto(QWidget):
    """关于页顶部的应用图标：耳机实物图，跟随主题切深浅两版。

    深色主题用浅灰原图，浅色主题用压暗版（否则白底上几乎看不见）；
    资源缺失时回退矢量耳机字形，绝不空白。
    """

    def __init__(self, pal: FluentPalette, size: int = 120,
                 parent=None) -> None:
        super().__init__(parent)
        self._pal = pal
        if isinstance(size, (tuple, list)):
            w, h = int(size[0]), int(size[1])
        else:
            w, h = int(size), int(round(int(size) * 0.74))
        self._w, self._h = max(8, w), max(8, h)
        self._dark = getattr(pal, "mode", "dark") == "dark"
        self.setFixedSize(self._w, self._h)
        self._pm = None
        self._load()

    def _load(self) -> None:
        try:
            from .appicon import photo_pixmap
            dpr = float(self.devicePixelRatioF()) or 1.0
            self._pm = photo_pixmap((self._w, self._h), self._dark, dpr)
        except Exception:
            self._pm = None

    def recolor(self, pal: FluentPalette) -> None:
        dark = getattr(pal, "mode", "dark") == "dark"
        self._pal = pal
        if dark != self._dark:
            self._dark = dark
            self._load()
            self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        if self._pm is not None and not self._pm.isNull():
            dpr = max(1.0, self._pm.devicePixelRatio())
            pw = self._pm.width() / dpr
            ph = self._pm.height() / dpr
            p.drawPixmap(QRectF((self.width() - pw) / 2.0,
                                (self.height() - ph) / 2.0, pw, ph),
                         self._pm,
                         QRectF(0, 0, self._pm.width(), self._pm.height()))
            return
        renderer = svg_icon("headphone", self._pal.icon, self._h - 8)
        p.translate(4, 4)
        renderer.render(p, QRectF(0, 0, self._h - 8, self._h - 8))


# --------------------------------------------------------------------------- #
# Win11 ToggleSwitch
# --------------------------------------------------------------------------- #

class ToggleSwitch(QWidget):
    toggled = Signal(bool)

    def __init__(self, pal: FluentPalette, parent=None) -> None:
        super().__init__(parent)
        self._pal = pal
        self._on = False
        self._knob = 4.0
        self.setFixedSize(40, 20)
        self.setCursor(Qt.PointingHandCursor)
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

    @Property(float)
    def knob(self) -> float:
        return self._knob

    @knob.setter
    def knob(self, v: float) -> None:
        self._knob = v
        self.update()

    def palette_changed(self, pal: FluentPalette) -> None:
        self._pal = pal
        self.update()

    def set_on(self, on: bool, animate: bool = True) -> None:
        """用户操作入口：更新视觉并发出 toggled。"""
        if on == self._on:
            return
        self._on = on
        self._anim.stop()
        self._anim.setStartValue(self._knob)
        self._anim.setEndValue(20.0 if on else 4.0)
        if animate:
            self._anim.start()
        else:
            self.knob = 20.0 if on else 4.0
        self.toggled.emit(on)

    def sync_state(self, on: bool) -> None:
        """外部状态同步入口：只更新视觉，不发 toggled（避免命令回环）。"""
        self._on = on
        self._anim.stop()
        self.knob = 20.0 if on else 4.0
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.set_on(not self._on)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        track_color = QColor(parse_color(self._pal.track_on if self._on else self._pal.track))
        p.setPen(Qt.NoPen)
        p.setBrush(track_color)
        p.drawRoundedRect(0, 0, 40, 20, 10, 10)
        # 滑块
        p.setBrush(QColor("#FFFFFF"))
        x = self._knob
        p.drawEllipse(QRectF(x, 3.5, 13, 13))


# --------------------------------------------------------------------------- #
# 分段控件（降噪 | 关闭 | 通透）
# --------------------------------------------------------------------------- #

class Segmented(QFrame):
    changed = Signal(int)

    def __init__(self, pal: FluentPalette, items: List[tuple], parent=None,
                 compact: bool = False) -> None:
        """items: [(key, icon_name, text), ...]
        compact=True 时用于折叠态：更矮、更小的控件。"""
        super().__init__(parent)
        self.setObjectName("card")
        self._pal = pal
        self._compact = bool(compact)
        self._buttons: List[QPushButton] = []
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for key, icon_name, text in items:
            btn = QPushButton(text)
            btn.setObjectName("segCompact" if self._compact else "seg")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setProperty("key", key)
            lay.addWidget(btn)
            self._group.addButton(btn, key)
            self._buttons.append(btn)
        self._group.idClicked.connect(self.changed.emit)
        # v3.46：段内「尾随控件」（例如降噪段右端的档位小角）。
        # key → (按钮, 控件, 右侧留白)
        self._trails: dict = {}

    def button_for(self, key: int) -> Optional[QPushButton]:
        """取某一段的按钮（找不到返回 None）。"""
        return self._group.button(key)

    def set_inner_widget(self, key: int, widget: QWidget,
                         gap: int = 6) -> None:
        """把控件贴到某一段按钮**内部**的右端（像下拉箭头）。

        v3.45 把箭头挂在整排分段控件右侧，看起来像「整个出声模式」的箭头；
        挂进「降噪」按钮后，箭头就在降噪那一块的右端。文字仍按段居中，
        与「关闭 / 通透」对齐，不改 QSS 内边距（改了文字会整体左移）。
        """
        btn = self._group.button(key)
        if btn is None:
            return
        widget.setParent(btn)
        self._trails[key] = (btn, widget, int(gap))
        btn.installEventFilter(self)
        self._place_trails()

    @staticmethod
    def _repolish(w: QWidget) -> None:
        """属性变了手动重算样式 —— QSS 属性选择器不会自己刷新。"""
        st = w.style()
        st.unpolish(w)
        st.polish(w)
        w.update()

    def eventFilter(self, obj, ev) -> bool:
        # 按钮尺寸变化（窗口缩放 / 首次布局）时把尾随控件重新贴到右端
        if ev.type() == QEvent.Resize:
            for btn, _w, _p in self._trails.values():
                if obj is btn:
                    self._place_trails()
                    break
        return super().eventFilter(obj, ev)

    def _place_trails(self) -> None:
        for btn, widget, gap in self._trails.values():
            x = max(0, btn.width() - widget.width() - gap)
            y = max(0, (btn.height() - widget.height()) // 2)
            widget.move(x, y)
            widget.raise_()

    def set_selected(self, key: int) -> None:
        btn = self._group.button(key)
        if btn and not btn.isChecked():
            btn.setChecked(True)

    def set_enabled(self, enabled: bool) -> None:
        for b in self._buttons:
            b.setEnabled(enabled)

    def checked_key(self) -> Optional[int]:
        """当前选中的 key；一个都没选中时返回 None。"""
        try:
            return int(self._group.checkedId())
        except (TypeError, ValueError):
            return None


#: 降噪档位文案（protocolIndex → 中文）。
#: 与 `oppo/oppo_protocol.NOISE_LEVEL_ORDER` 严格一一对应（测试会校验）。
LEVEL_TEXT = {
    4: "深度",
    5: "中度",
    6: "轻度",
    11: "自适应",
}


# --------------------------------------------------------------------------- #
# 90 fps 插值器 + 以「角」为原点的缩放特效（档位弹窗的展开 / 收回动画）
# --------------------------------------------------------------------------- #

class Ticker(QObject):
    """手动插值器，约 90 帧/秒。

    `QPropertyAnimation` / `QVariantAnimation` 走 Qt 默认的动画定时器
    （约 60Hz），170ms 这种短动画只有 10 帧，看着会顿。这里用 11ms 的
    `PreciseTimer` 自己发进度，1000 / 11 ≈ 90.9 fps；进度按 `QElapsedTimer`
    的真实耗时算，定时器抖动不会让动画忽快忽慢（掉帧时自动跳帧补上）。
    """

    tick = Signal(float)      # 0.0 → 1.0
    finished = Signal()

    #: 11ms ≈ 90 fps（1000/90 = 11.1）
    INTERVAL_MS = 11

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setInterval(self.INTERVAL_MS)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.timeout.connect(self._on_timeout)
        self._clock = QElapsedTimer()
        self._dur_ms = 1
        self._running = False

    @property
    def running(self) -> bool:
        return self._running

    def start(self, duration_ms: int) -> None:
        self._dur_ms = max(1, int(duration_ms))
        self._running = True
        self._clock.restart()
        self._timer.start()
        self.tick.emit(0.0)

    def stop(self) -> None:
        self._running = False
        self._timer.stop()

    def _on_timeout(self) -> None:
        p = min(1.0, self._clock.elapsed() / self._dur_ms)
        self.tick.emit(p)
        if p >= 1.0:
            self._timer.stop()
            self._running = False
            self.finished.emit()


class _ScaleEffect(QGraphicsEffect):
    """以某个角为原点整体缩放 + 透明度。

    QWidget 不能对角地 transform 自己的子控件，而直接改窗口 geometry 又会让
    布局重排 —— 文字被横向压扁，很难看。QGraphicsEffect 的做法是先把整棵
    控件（背景、文字、勾选）渲染成一张 pixmap，再按 transform 画出去，
    于是「整个弹窗」等比缩放，字不会被压变形。

    原点用相对比例给：(1.0, 0.0) 是右上角，(0.0, 0.0) 是左上角。
    档位弹窗贴在「降噪」右侧小角的下方，从右上角向左下长出来，正好是 (1, 0)。
    """

    def __init__(self, origin: tuple = (1.0, 0.0)) -> None:
        super().__init__()
        self._scale = 1.0
        self._opacity = 1.0
        self._ox, self._oy = float(origin[0]), float(origin[1])

    @property
    def scale(self) -> float:
        return self._scale

    @property
    def opacity(self) -> float:
        return self._opacity

    def set_state(self, scale: float, opacity: float) -> None:
        scale = max(0.0, float(scale))
        opacity = min(1.0, max(0.0, float(opacity)))
        if abs(scale - self._scale) < 1e-4 and abs(opacity - self._opacity) < 1e-4:
            return
        self._scale = scale
        self._opacity = opacity
        self.update()

    def reset(self) -> None:
        self._scale = 1.0
        self._opacity = 1.0
        self.update()

    def draw(self, painter: QPainter) -> None:
        off = QPoint()
        pm = self.sourcePixmap(Qt.LogicalCoordinates, off, QGraphicsEffect.NoPad)
        if pm.isNull():
            return
        w, h = pm.width(), pm.height()
        ox, oy = w * self._ox, h * self._oy
        painter.save()
        painter.setOpacity(self._opacity)
        painter.translate(ox, oy)
        painter.scale(self._scale, self._scale)
        painter.translate(-ox, -oy)
        painter.drawPixmap(QPointF(0, 0), pm)
        painter.restore()


# --------------------------------------------------------------------------- #
# 档位小角 + 二级弹窗
# --------------------------------------------------------------------------- #

class LevelButton(QToolButton):
    """降噪档位小角按钮（自绘 chevron，跟随主题，展开时翻转 180°）。

    只在「降噪」被选中且耳机支持分档时显示（由 FlyoutWindow 控制）。
    """

    #: 翻转动画时长（ms）
    SPIN_MS = 160
    #: 画笔缩放（弹窗行内的小角比「降噪」右侧那个小一圈，用它等比缩小）
    CHEV_SCALE = 1.0

    def __init__(self, pal: FluentPalette, parent=None) -> None:
        super().__init__(parent)
        self._pal = pal
        self._hover = False
        self._angle = 0.0          # 0° 向下（未展开）/ 180° 向上（已展开）
        self._angle_from = 0.0
        self._angle_to = 0.0
        self._ease_in = False
        self._spin = Ticker(self)
        self._spin.tick.connect(self._on_spin)
        self.setObjectName("levelChev")
        self.setFixedSize(24, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

    # -- 状态 ---------------------------------------------------------
    @property
    def angle(self) -> float:
        return self._angle

    @property
    def is_open(self) -> bool:
        """是否处于「已翻上去」的展开态（看目标值，避免动画中途抖动）。"""
        return self._angle_to >= 90.0

    def set_open(self, opened: bool, animate: bool = True,
                 duration: Optional[int] = None,
                 ease: str = "out") -> None:
        """展开 / 收回时把 chevron 翻过来：0° 向下，180° 向上。

        `duration` 让收回时的旋转和弹窗的 130ms 收尾动画同步，不会出现
        「箭头已经转回去了、弹窗还挂在那里」。
        """
        target = 180.0 if opened else 0.0
        if abs(target - self._angle_to) < 0.5 and not self._spin.running:
            return
        self._angle_from = self._angle
        self._angle_to = target
        self._ease_in = (ease == "in")
        if not animate or abs(target - self._angle) < 1.0:
            self._spin.stop()
            self._angle = target
            self.update()
            return
        self._spin.start(int(duration) if duration else self.SPIN_MS)

    def _on_spin(self, p: float) -> None:
        # 和弹窗的缩放曲线保持一致：展开 easeOut、收回 easeIn
        e = p ** 3 if self._ease_in else 1.0 - (1.0 - p) ** 3
        self._angle = self._angle_from + (self._angle_to - self._angle_from) * e
        self.update()

    # -- 外观 ---------------------------------------------------------
    def hideEvent(self, e) -> None:      # noqa: N802
        # 窗口被藏起来（通常是即将销毁）时把插值器停掉：Ticker 是 QTimer
        # 驱动的，队列里若还剩一次 timeout，回调里 `self.update()` 会打到
        # 已析构的 C++ 对象，PySide6 直接 Fatal（v3.52 调试时踩到）。
        self._spin.stop()
        super().hideEvent(e)

    def enterEvent(self, e) -> None:
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        # v3.46：挂在「降噪」按钮内部——按钮选中时底色是主题色，
        # 箭头改用 accent_text（白），否则灰箭头压在蓝底上看不清。
        par = self.parent()
        on_accent = isinstance(par, QPushButton) and par.isChecked()
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self._hover and not on_accent:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(parse_color(self._pal.hover)))
            p.drawRoundedRect(rect, 5, 5)
        if on_accent:
            color = QColor(parse_color(self._pal.accent_text))
        else:
            color = QColor(parse_color(
                self._pal.text if self._hover else self._pal.text_sec))
        p.setPen(QPen(color, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        # 向下小角：两条 1.5px 线，宽 10px、高 5.2px；绕自身中心旋转
        path = QPainterPath()
        path.moveTo(-5.0, -2.6)
        path.lineTo(0.0, 2.6)
        path.lineTo(5.0, -2.6)
        p.save()
        p.translate(QPointF(self.rect().center()))
        p.rotate(self._angle)
        if self.CHEV_SCALE != 1.0:
            p.scale(self.CHEV_SCALE, self.CHEV_SCALE)
        p.drawPath(path)
        p.restore()


class RowChevron(LevelButton):
    """弹窗某一行右侧的小角（v3.52）。

    「深度降噪」这一行点主体是直接切档，只有点这个小角才展开细分子菜单 ——
    和「降噪」按钮里那个小角是同一套绘制与翻转动画，只是尺寸小一圈、
    线条细一点，免得在 30px 行里显得臃肿。
    """

    CHEV_SCALE = 0.78

    def __init__(self, pal: FluentPalette, parent=None) -> None:
        super().__init__(pal, parent)
        self.setFixedSize(18, 20)
        self.setToolTip("展开细分档位")


class LevelPopup(QFrame):
    """降噪档位二级弹窗（自绘圆角 + 每行一个按钮 + 缩放动画）。

    与 v3.47 的差别：
      * 不再用 `Qt.Popup`（点外面会瞬间 hide，没法播收回动画），改 `Qt.Tool`
        顶层窗口，点击外部由本类的全局事件过滤器判断，先播动画再收；
      * 展开 / 收回是「以右上角为原点的等比缩放 + 淡入淡出」，11ms 一步（≈90fps）。

    v3.52：支持**行内子菜单**。某一项可以带 `children`，该行右侧出现小角，
    点小角弹出下一层 `LevelPopup`（同样是右上角原点向左下展开），点行主体
    仍然是「直接切这一档」。
    """

    picked = Signal(int)
    closed = Signal()          # 收回动画播完（真正不可见）后发出

    ROW_H = 30
    HEADER_H = 22              # 分组标题行（历史兼容，v3.52 起不再使用）
    WIDTH = 132
    WIDE = 140                 # 带子菜单时的宽度（文字 + 当前子档名 + 小角）
    PAD = 5
    OPEN_MS = 170
    CLOSE_MS = 130
    SCALE_FROM = 0.55          # 起始缩放：从这个小尺寸长到 1.0

    def __init__(self, pal: FluentPalette, items, current=None,
                 parent=None) -> None:
        # WindowDoesNotAcceptFocus：弹窗只是面板的一个「延伸」，绝不能把
        # 焦点从面板抢走 —— 面板的失焦收起逻辑（FlyoutWindow._maybe_hide）
        # 一旦发现 activeWindow 不是自己，就会把整个面板收起来。
        super().__init__(parent,
                         Qt.Tool | Qt.FramelessWindowHint
                         | Qt.NoDropShadowWindowHint
                         | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus)
        self._pal = pal
        self.setObjectName("levelPopup")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        # 子菜单是不带 parent 的顶层窗口（见 _open_sub 的说明），继承不到主
        # 面板的 stylesheet；不自己兜一份的话，行按钮会退回系统默认的白底，
        # 浅色文字压在白底上直接看不见。
        self.setStyleSheet(
            "QPushButton#levelItem { background: transparent; border: none;"
            " border-radius: 6px; text-align: left; }"
            "QPushButton#levelItem:hover { background: %s; }"
            "QPushButton#levelItem:pressed { background: %s; }"
            "QToolButton#levelChev { background: transparent; border: none; }"
            % (pal.hover, pal.pressed))

        # 行规格统一成三元组：(码, 文案, 子项列表)；码 None = 分组标题
        rows: list = []
        for it in items:
            seq = tuple(it)
            if len(seq) >= 3:
                rows.append((seq[0], str(seq[1]), seq[2]))
            else:
                rows.append((seq[0], str(seq[1]), None))
        self._spec = rows
        cur = current if current is not None else -1
        #: 当前档位（子菜单打开时用来标勾）
        self._current = int(cur)

        self.setFixedWidth(self.WIDE if any(r[2] for r in rows) else self.WIDTH)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(self.PAD, self.PAD, self.PAD, self.PAD)
        lay.setSpacing(1)
        total_h = self.PAD * 2
        #: 带子菜单的行：{码: 小角}，收回时把箭头转回去
        self._chevrons: dict = {}
        #: 行控件 {码: 按钮}（测试与定位用）
        self._row_widgets: dict = {}
        for idx, text, kids in rows:
            if idx is None:
                # 分组标题：只做视觉分组，不可选中（v3.52 起 vivo 改用子菜单，
                # 这里保留给以后可能的分组需求）
                lay.addWidget(self._header(text))
                total_h += self.HEADER_H
            else:
                # 当前档位落在子菜单里时，父行也算「选中」，否则「深度降噪 ·
                # 地铁」会出现父行灰着、子项打勾的割裂感。
                hit = int(idx) == cur or any(
                    int(c) == cur for c, _ in (kids or ()))
                row = self._row(int(idx), text, hit, kids)
                self._row_widgets[int(idx)] = row
                lay.addWidget(row)
                total_h += self.ROW_H
        self.setFixedHeight(total_h + max(0, len(rows) - 1))

        #: 动画状态：idle / in / open / out
        self._mode = "idle"
        self._fx = _ScaleEffect((1.0, 0.0))
        self._fx.set_state(self.SCALE_FROM, 0.0)
        self.setGraphicsEffect(self._fx)
        self._anim = Ticker(self)
        self._anim.tick.connect(self._on_anim)
        self._anim.finished.connect(self._on_anim_done)
        #: 触发按钮（小角）：点它不算「点外面」，交给按钮自己 toggle
        self._trigger: Optional[QWidget] = None
        #: 锚点控件与偏移（dx 相对按钮右边缘、dy 相对按钮下边缘）
        self._anchor: Optional[tuple] = None
        #: 下一层子菜单
        self._sub: Optional["LevelPopup"] = None
        #: 子菜单的触发小角（收回时把箭头转回去）
        self._sub_chev: Optional["RowChevron"] = None
        #: 已收起的子菜单（保引用，避免 effect 在析构途中被重入绘制）
        self._retired: list = []
        #: 上一层面板（子菜单用：点回父面板只收自己，别把父也带走）
        self._owner: Optional["LevelPopup"] = None

    # -- 外部接口 -----------------------------------------------------
    @property
    def is_open(self) -> bool:
        """入场中或已展开都算「开着」；收回中算「关了」，避免重复打开。"""
        return self._mode in ("in", "open")

    @property
    def scale(self) -> float:
        return self._fx.scale

    @property
    def opacity(self) -> float:
        return self._fx.opacity

    def set_trigger(self, widget: Optional[QWidget]) -> None:
        self._trigger = widget

    def set_anchor(self, widget: QWidget, dx: int = 6, dy: int = 4) -> None:
        """弹窗右上角对齐 widget 的右边缘 + dx、下边缘 + dy。"""
        self._anchor = (widget, int(dx), int(dy))

    def reposition(self) -> None:
        """按锚点重算位置 —— 父面板滑动 / 拖动时弹窗跟着走，不会滞留在原地。"""
        if self._anchor is None:
            return
        w, dx, dy = self._anchor
        try:
            base = w.mapToGlobal(QPoint(0, 0))
        except Exception:
            return
        x = base.x() + w.width() + dx - self.width()
        y = base.y() + w.height() + dy
        scr = QGuiApplication.screenAt(QPoint(x, y)) or QGuiApplication.primaryScreen()
        if scr is not None:
            g = scr.availableGeometry()
            x = max(g.left() + 6, min(x, g.right() - self.width() - 6))
            y = min(y, g.bottom() - self.height() - 6)
        self.move(x, y)
        self.reposition_sub()

    def start_open(self) -> None:
        """显示并播入场动画（从右上角缩放展开 + 淡入）。"""
        self._mode = "in"
        self._fx.set_state(self.SCALE_FROM, 0.0)
        # 缩放中窗口还是最终尺寸，边缘区域是透明的；穿透掉，别挡下面的控件
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.show()
        self.raise_()
        self._anim.start(self.OPEN_MS)

    def dismiss(self) -> None:
        """播收回动画；已在收起中就忽略。"""
        self._close_sub()
        if self._mode not in ("in", "open"):
            return
        self._mode = "out"
        # 收回过程中让鼠标穿透，避免半透明的窗口挡住下面的控件
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._anim.start(self.CLOSE_MS)

    def close(self) -> bool:      # noqa: A003 - 覆盖 QWidget.close
        """立即关闭（不走动画）。测试与窗口销毁走这条。"""
        self._close_sub()
        self._anim.stop()
        # 子树里的小角各有自己的 Ticker，一并停掉再隐藏，否则销毁后仍会
        # 有一次 timeout 回调打到已删除的 widget 上（PySide6 会 Fatal）。
        for t in self.findChildren(Ticker):
            t.stop()
        self._mode = "idle"
        self._fx.set_state(self.SCALE_FROM, 0.0)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        return super().close()

    # -- 子菜单（v3.52） ------------------------------------------------
    @property
    def submenu(self) -> Optional["LevelPopup"]:
        """当前真正可见的子菜单（收起动画期间也算 None，方便调用方判断）。"""
        sub = self._sub
        if sub is None or not sub.isVisible():
            return None
        return sub

    def row_for(self, code: int):
        """返回该档位码对应的行控件（不存在返回 None）。"""
        return self._row_widgets.get(int(code))

    def chevron_for(self, code: int):
        """返回该行右侧的小角（无子菜单的行返回 None）。"""
        return self._chevrons.get(int(code))

    def _toggle_sub(self, row: QWidget, chev: RowChevron, code: int,
                    kids) -> None:
        """点行内小角：已展开就收回，否则弹出下一层。"""
        if self._sub is not None and self._sub.is_open and self._sub_chev is chev:
            self._sub.dismiss()
            chev.set_open(False, duration=self.CLOSE_MS, ease="in")
            return
        self._open_sub(row, chev, code, kids)

    def _open_sub(self, row: QWidget, chev: RowChevron, code: int,
                  kids) -> None:
        self._close_sub()
        # 子菜单**不设 parent**：Qt 里 top-level 窗口挂 parent 会在 parent
        # 销毁时被连带删除，而它的 QGraphicsEffect 仍可能有一帧绘制排队，
        # PySide6 会在 effect.draw → widget.paintEvent 的重入里崩。
        # 生命周期由本类的 _sub / _retired 显式管理（close 时才删）。
        sub = LevelPopup(self._pal, kids, self._current, None)
        sub._owner = self
        sub.set_trigger(chev)
        sub.picked.connect(self._on_sub_picked)
        sub.closed.connect(lambda: chev.set_open(False))
        sub.adjustSize()
        # 右上角对齐父弹窗右边缘 —— 和父弹窗展开时的原点一致，
        # 视觉上是「从这一行的小角下方，自右上向左下」长出来。
        sub.set_anchor(row, self.PAD, 2)
        sub.reposition()
        self._sub = sub
        self._sub_chev = chev
        sub.start_open()
        chev.set_open(True)

    def _on_sub_picked(self, idx: int) -> None:
        # 选了具体档位：整条链路都收掉，勾选等耳机回包再刷新
        self.picked.emit(int(idx))
        self.dismiss()

    def _close_sub(self) -> None:
        sub = self._sub
        chev = getattr(self, "_sub_chev", None)
        self._sub = None
        self._sub_chev = None
        if sub is not None:
            # 先 hide（停 Ticker、摘事件过滤器），再延迟销毁。紧跟着的
            # deleteLater 已经排到空闲时，但保险起见给一帧的余量。
            try:
                sub.close()
                sub.setGraphicsEffect(None)
            except Exception:
                pass
            self._retired.append(sub)
            # 兜底：一次菜单生命周期里最多挂 8 个，超出的顺手删掉（此时它们
            # 早就不在绘制队列里了）
            while len(self._retired) > 8:
                old = self._retired.pop(0)
                try:
                    old.setGraphicsEffect(None)
                    old.deleteLater()
                except Exception:
                    pass
        if chev is not None:
            try:
                chev.set_open(False, animate=False)
            except Exception:
                pass

    def reposition_sub(self) -> None:
        """父弹窗移动时把子菜单带上。"""
        if self._sub is not None and self._sub.isVisible():
            self._sub.reposition()

    # -- 动画 ---------------------------------------------------------
    def _on_anim(self, p: float) -> None:
        if self._mode == "in":
            e = 1.0 - (1.0 - p) ** 3                 # easeOutCubic
            s = self.SCALE_FROM + (1.0 - self.SCALE_FROM) * e
            op = min(1.0, p * 1.8)                   # 透明度早一点到位
            self._fx.set_state(s, op)
        elif self._mode == "out":
            e = p ** 3                                # easeInCubic
            s = 1.0 - (1.0 - self.SCALE_FROM) * e
            op = max(0.0, 1.0 - p * 1.6)
            self._fx.set_state(s, op)

    def _on_anim_done(self) -> None:
        if self._mode == "in":
            self._mode = "open"
            self._fx.set_state(1.0, 1.0)
            self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        elif self._mode == "out":
            self._mode = "idle"
            self.hide()
            self.closed.emit()

    # -- 行 / 点击 -----------------------------------------------------
    def _header(self, text: str) -> QLabel:
        """分组标题行：小字、次要色、不接收鼠标。"""
        lab = QLabel(text)
        lab.setFixedHeight(self.HEADER_H)
        lab.setContentsMargins(11, 4, 10, 0)
        lab.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lab.setStyleSheet(
            f"color: {self._pal.text_sec}; background: transparent;"
            " border: none; font-size: 11px;")
        return lab

    def _row(self, idx: int, text: str, checked: bool,
             kids=None) -> QPushButton:
        b = QPushButton()
        b.setObjectName("levelItem")
        b.setCursor(Qt.PointingHandCursor)
        b.setFixedHeight(self.ROW_H)
        b.setFocusPolicy(Qt.NoFocus)
        lay = QHBoxLayout(b)
        lay.setContentsMargins(11, 0, 10, 0)
        lay.setSpacing(6)
        lab = QLabel(text)
        lab.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lab.setStyleSheet(
            f"color: {self._pal.accent if checked else self._pal.text};"
            " background: transparent; border: none;")
        lay.addWidget(lab)
        lay.addStretch(1)
        if kids:
            # 带子菜单的行：右侧是「当前子档名 + 小角」，不画 ✓（位置留给小角）。
            # 当前档位落在子档里时，父行文字变 accent 色 + 这里显示子档名，
            # 用户一眼就知道「深度降噪」下面现在选的是「地铁」。
            sub_text = ""
            for code, name in kids:
                # 02 这一项就是父行本身（「深度降噪」），不用再复述一遍；
                # 只有当前落在飞机/地铁/公交时才补一个子档名。
                if int(code) == self._current and int(code) != int(idx):
                    sub_text = str(name)
                    break
            if sub_text:
                tag = QLabel(sub_text)
                tag.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                tag.setStyleSheet(
                    f"color: {self._pal.text_sec}; background: transparent;"
                    " border: none; font-size: 11px;")
                lay.addWidget(tag)
            chev = RowChevron(self._pal, b)
            chev.clicked.connect(
                lambda _=False, w=b, c=chev, k=kids: self._toggle_sub(w, c, idx, k))
            lay.addWidget(chev)
            self._chevrons[int(idx)] = chev
            b.clicked.connect(lambda _=False, i=idx: self._pick(i))
            return b
        tick = QLabel("\u2713" if checked else "")
        tick.setFixedWidth(12)
        tick.setAlignment(Qt.AlignCenter)
        tick.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        tick.setStyleSheet(
            f"color: {self._pal.accent}; background: transparent;"
            " border: none; font-size: 12px;")
        lay.addWidget(tick)
        b.clicked.connect(lambda _=False, i=idx: self._pick(i))
        return b

    def _pick(self, idx: int) -> None:
        self.picked.emit(int(idx))
        self.dismiss()

    # -- 点外部关闭 -----------------------------------------------------
    def showEvent(self, e) -> None:
        super().showEvent(e)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def hideEvent(self, e) -> None:
        app = QApplication.instance()
        if app is not None:
            try:
                app.removeEventFilter(self)
            except Exception:
                pass
        self._mode = "idle"
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        super().hideEvent(e)

    def _on_trigger(self, global_pos: QPoint) -> bool:
        w = self._trigger
        if w is None or not w.isVisible():
            return False
        try:
            r = QRect(w.mapToGlobal(QPoint(0, 0)), w.size())
        except Exception:
            return False
        return r.contains(global_pos)

    def eventFilter(self, obj, event) -> bool:   # noqa: N802
        if event.type() == QEvent.MouseButtonPress and self.isVisible():
            try:
                gp = event.globalPosition().toPoint()
            except AttributeError:
                gp = event.globalPos()
            # 点在弹窗内 → 放行（行自己处理）
            if self.frameGeometry().contains(gp):
                return super().eventFilter(obj, event)
            # 点在触发按钮上 → 交给它 toggle
            if self._on_trigger(gp):
                return super().eventFilter(obj, event)
            # 点在已展开的子菜单里 → 子菜单的过滤器自己处理
            if (self._sub is not None and self._sub.isVisible()
                    and self._sub.frameGeometry().contains(gp)):
                return super().eventFilter(obj, event)
            # 子菜单：点回上一层面板只收自己，父弹窗照旧（v3.52）
            if (self._owner is not None and self._owner.isVisible()
                    and self._owner.frameGeometry().contains(gp)):
                self.dismiss()
                return super().eventFilter(obj, event)
            self.dismiss()
        return super().eventFilter(obj, event)

    # -- 绘制 ---------------------------------------------------------
    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(parse_color(self._pal.stroke)), 1))
        p.setBrush(QColor(parse_color(self._pal.popup)))
        p.drawRoundedRect(rect, 10, 10)


# --------------------------------------------------------------------------- #
# 控制行（图标 + 标题 + 副标题 + 角标 + 右侧控件）
# --------------------------------------------------------------------------- #

class ControlRow(QFrame):
    def __init__(self, pal: FluentPalette, icon_name: str, title: str,
                 subtitle: str = "", badge: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self._pal = pal
        self.setFixedHeight(48)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(10)

        self.glyph = Glyph(icon_name, pal, 18)
        lay.addWidget(self.glyph)

        col = QVBoxLayout()
        col.setSpacing(0)
        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        self.title_lab = QLabel(title)
        f = QFont()
        f.setWeight(QFont.DemiBold)
        self.title_lab.setFont(f)
        title_row.addWidget(self.title_lab)
        if badge:
            self.badge = QLabel(badge)
            self.badge.setObjectName("badge")
            title_row.addWidget(self.badge)
        title_row.addStretch(1)
        col.addLayout(title_row)
        if subtitle:
            self.sub_lab = QLabel(subtitle)
            self.sub_lab.setObjectName("subtitle")
            col.addWidget(self.sub_lab)
        else:
            col.addStretch(1)
        lay.addLayout(col, 1)
        self.right_holder = QHBoxLayout()
        self.right_holder.setSpacing(6)
        lay.addLayout(self.right_holder)

    def add_right(self, w: QWidget) -> None:
        self.right_holder.addWidget(w)


# --------------------------------------------------------------------------- #
# 可视化电池图标（任务 3：15 档填充）
# --------------------------------------------------------------------------- #

BATTERY_LEVELS = 15        # 固定 15 档
BATTERY_LOW_PCT = 20       # 低于此百分比用警示色

# 电池图标尺寸（任务 2：横向，旋转 90°，且**必须比百分比字号小**）。
# 展开态百分比字号 16px（#batteryValue），电池高 11px → 明显更小；
# 折叠态百分比字号 13.5px（#batteryValueC），电池高 9px。
BATTERY_W, BATTERY_H = 34, 12          # 展开态：横向（宽 > 高），含右侧端子
BATTERY_W_C, BATTERY_H_C = 28, 10      # 折叠态
# 展开态内核宽约 30px，够 15 档每档约 2px，肉眼可分辨；高 12 < 字号 16。
# 断言用：电池高必须严格小于对应百分比字号（避免以后改字号时又反超）。
BATTERY_VALUE_FONT_PX = 16.0           # 对应 #batteryValue
BATTERY_VALUE_FONT_PX_C = 13.5         # 对应 #batteryValueC


def quantize_battery(percent) -> int:
    """把 0..100 量化到 15 档（0..15）。-1 / None 视为 0 档（空填充）。

    采用「四舍五入到最近的 1/15」：step = int(pct*15/100 + 0.5)。
    同一百分比必然得到同一 step，且 step 随 pct 单调不减——保证
    「同一百分比两次渲染像素完全一致」与「档位单调递增」。
    """
    if percent is None or percent < 0:
        return 0
    pct = max(0, min(100, int(percent)))
    return int(pct * BATTERY_LEVELS / 100 + 0.5)


def battery_pixmap(percent, pal: FluentPalette, w: int = BATTERY_W,
                   h: int = BATTERY_H, dpr: float = 1.0) -> QPixmap:
    """自绘**横向**电池图标（任务 2：旋转 90°）：外壳描边（圆角矩形 + **右侧**
    小凸起端子，端子垂直居中），内部填充随电量变化、固定在 15 档。
    按 dpr 渲染物理像素，高 DPI 不发糊。

    - 填充方向：**从左往右**（横向），fill_w = inner_w * step/15；
    - 正常电量：主题强调色；低电量（<20%）：警示色 pal.warn；
    - 未知（-1）：空填充/占位态（外壳仍描边）。
    """
    w = int(w); h = int(h)
    dpr = float(dpr) if dpr and dpr > 0 else 1.0
    pw = max(1, int(round(w * dpr)))
    ph = max(1, int(round(h * dpr)))
    pm = QPixmap(pw, ph)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)

    nub_w = max(1.0, 0.10 * pw)          # 端子宽（横向）
    gap = max(1.0, 0.04 * pw)            # 端子与外壳间距
    body_w = max(1.0, pw - nub_w - gap)  # 外壳宽（占大头）
    body_h = float(ph)                   # 外壳高（矮）
    pen_w = max(1.0, 0.06 * pw)          # 描边宽（设备像素）
    margin = pen_w / 2.0 + 0.5 * dpr     # 内缩，避免描边被裁
    radius = max(1.0, 0.20 * body_h)

    # 1) 外壳（圆角矩形，描边、不填充）
    shell_pen = QPen(QColor(parse_color(pal.text_sec)))
    shell_pen.setWidthF(pen_w)
    p.setPen(shell_pen)
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(
        QRectF(margin, margin, body_w - 2.0 * margin,
               body_h - 2.0 * margin),
        radius, radius)

    # 2) 端子（右侧小凸起，垂直居中）
    nub_h = max(1.5, 0.32 * body_h)
    nub_y = (body_h - nub_h) / 2.0
    p.setBrush(QColor(parse_color(pal.text_sec)))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(
        QRectF(body_w + gap, nub_y, nub_w, nub_h),
        min(1.0, nub_w / 2.0), min(1.0, nub_w / 2.0))

    # 3) 内部填充（15 档；从左往右长）
    step = quantize_battery(percent)
    if step > 0:
        inner_l = margin + pen_w / 2.0
        inner_t = margin + pen_w / 2.0
        inner_w = max(1.0, body_w - 2.0 * inner_l)
        inner_h = max(1.0, body_h - 2.0 * inner_t)
        fill_w = inner_w * (step / float(BATTERY_LEVELS))
        pct_ok = percent is not None and percent >= 0
        low = pct_ok and int(percent) < BATTERY_LOW_PCT
        p.setBrush(QColor(pal.warn if low else pal.accent))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(
            QRectF(inner_l, inner_t, fill_w, inner_h),
            max(0.5, radius - pen_w / 2.0), max(0.5, radius - pen_w / 2.0))

    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


# --------------------------------------------------------------------------- #
# 耳机剪影位图（保留：供托盘「成对剪影」图标复用；任务 A 已从电量行撤下）
# --------------------------------------------------------------------------- #

EARBUD_W, EARBUD_H = 13, 12            # 展开态（与电池图标同高，保证三格对齐）
EARBUD_W_C, EARBUD_H_C = 11, 10        # 折叠态
BATTERY_ROW_H = 22                     # 对齐行高度（图形 + 百分比，三格一致）


def earbud_pixmap(percent, pal: FluentPalette, w: int = EARBUD_W,
                  h: int = EARBUD_H, mirrored: bool = False,
                  dpr: float = 1.0) -> QPixmap:
    """自绘耳机剪影：腔体 + 耳机柄；mirrored=True 时水平镜像（右耳）。

    任务 A（v3.10）：已不再用于电量行（左/右耳改回电池图标），本函数保留，
    供**托盘图标**的「成对剪影」复用（见 ui/taskbar_icon.pods_pair_pixmap）。

    颜色语义与电池一致：正常=主题强调色，低电量（<20%）=警示色 pal.warn，
    未知（-1）=仅描边（空态）。按 dpr 渲染物理像素，高 DPI 不发糊。
    """
    w = int(w); h = int(h)
    dpr = float(dpr) if dpr and dpr > 0 else 1.0
    pw = max(1, int(round(w * dpr)))
    ph = max(1, int(round(h * dpr)))
    pm = QPixmap(pw, ph)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    pen_w = max(1.0, 0.10 * pw)
    stroke = QColor(parse_color(pal.text_sec))
    pct_ok = percent is not None and percent >= 0
    low = pct_ok and int(percent) < BATTERY_LOW_PCT

    ch_r = 0.34 * pw                    # 腔体半径
    ch = QRectF(0.6 * pen_w, 0.6 * pen_w, 2.0 * ch_r, 2.0 * ch_r)
    stem_w = 0.30 * pw                  # 耳机柄宽
    stem_x = 0.6 * pen_w + 1.05 * ch_r
    stem_y = ch.bottom() - 0.25 * ch_r
    stem_h = max(1.0, ph - stem_y - 0.6 * pen_w)
    path = QPainterPath()
    path.addEllipse(ch)
    path.addRoundedRect(QRectF(stem_x, stem_y, stem_w, stem_h),
                        stem_w * 0.5, stem_w * 0.5)
    path = path.simplified()

    p.setPen(QPen(stroke, pen_w))
    p.setBrush(QBrush(QColor(pal.warn if low else pal.accent)) if pct_ok
               else Qt.NoBrush)
    p.drawPath(path)
    p.end()
    if mirrored:
        # 右耳 = 左耳的水平**逐像素**镜像（QImage 整数翻转，零重采样）。
        # 不用 painter.scale(-1,1) / QPixmap.transformed：二者都会引入
        # 抗锯齿舍入，导致「右耳 == 左耳镜像」在逐像素比较下差几个色阶。
        pm = QPixmap.fromImage(pm.toImage().mirrored(True, False))
    pm.setDevicePixelRatio(dpr)
    return pm


class BatteryIcon(QWidget):
    """自绘电池图标控件（任务 3）：承载 battery_pixmap，跟随主题与高 DPI。"""

    def __init__(self, pal: FluentPalette, w: int = BATTERY_W, h: int = BATTERY_H,
                 parent=None) -> None:
        super().__init__(parent)
        self._pal = pal
        self._w = int(w)
        self._h = int(h)
        self._percent = -1
        self.setFixedSize(self._w, self._h)

    def set_percent(self, percent) -> None:
        value = -1 if percent is None else int(percent)
        if value == self._percent:
            return          # 数值没变就不重绘（电量轮询很频繁）
        self._percent = value
        self.update()

    def set_icon_size(self, w: int, h: int) -> None:
        self._w = int(w)
        self._h = int(h)
        self.setFixedSize(self._w, self._h)
        self.update()

    def recolor(self, pal: FluentPalette) -> None:
        self._pal = pal
        self.update()

    def pixmap(self, dpr: float = 1.0) -> QPixmap:
        """按给定 dpr 渲染当前电量对应的电池位图（供测试/复用）。"""
        return battery_pixmap(self._percent, self._pal, self._w, self._h, dpr)

    def paintEvent(self, event) -> None:
        dpr = float(self.devicePixelRatioF()) or 1.0
        pm = self.pixmap(dpr)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawPixmap(
            QRectF(0, 0, self._w, self._h), pm,
            QRectF(0, 0, pm.width(), pm.height()))


# --------------------------------------------------------------------------- #
# 电量胶囊（任务 3：上下两行、水平居中 —— 上=电池图标，下=百分比）
# --------------------------------------------------------------------------- #

class BatteryPill(QFrame):
    """电量胶囊（任务 1 + 任务 4）。

    结构（自上而下）：
      1) 名称行（左耳 / 右耳 / 充电盒）
      2) **对齐行**：[图形][百分比]（水平排列；三格的该行 y 必须完全一致）
      3) 可选小字行（仅充电盒的「上次更新 …」）

    任务 1：小字行位于对齐行**之后**，且对齐行各子控件均为固定高度、
    胶囊内追加尾部 stretch，因此小字的有无 / 显隐**不会**挤动图形与百分比。
    任务 A（v3.10）：左耳 / 右耳**改回电池图标**（撤掉 v3.8 的耳机剪影）；
    三格统一为 [电池图标][百分比] 横向排布，百分比在图标**右侧**。
    """

    def __init__(self, pal: FluentPalette, label: str, kind: str = "case",
                 parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self._pal = pal
        self._kind = kind            # "bud_left" / "bud_right" / "case"
        self._compact = False
        self._percent = -1
        self._sig = None             # 上次应用的 (百分比, 充电, 陈旧, 占位文案)
        self._last_args = None
        self.setFixedHeight(66)
        self.setMinimumWidth(96)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(2)
        self._lay = lay

        # 1) 名称行：[文字 闪电]，两侧 stretch 夹住，整体始终居中。
        #    不充电时闪电隐藏，文字单独居中；充电时「文字 + 闪电」整体居中。
        self.name_row = QWidget()
        nh = QHBoxLayout(self.name_row)
        nh.setContentsMargins(0, 0, 0, 0)
        nh.setSpacing(3)
        nh.addStretch(1)
        self.lab = QLabel(label)
        self.lab.setObjectName("batteryLabel")
        self.lab.setAlignment(Qt.AlignCenter)
        nh.addWidget(self.lab)
        # 充电闪电：耳机回仓充电时显示在「左耳/右耳」右侧，Win11 主题淡蓝
        self.bolt = Glyph("bolt", pal, 10, color=pal.accent)
        self.bolt.setVisible(False)
        nh.addWidget(self.bolt)
        nh.addStretch(1)
        self.name_row.setFixedHeight(14)
        lay.addWidget(self.name_row)

        # 2) 对齐行：[图形][百分比]（固定高度 → 三格图形 / 百分比 y 完全一致）
        self.row = QWidget()
        rh = QHBoxLayout(self.row)
        rh.setContentsMargins(0, 0, 0, 0)
        rh.setSpacing(5)
        rh.addStretch(1)
        # 任务 A（v3.10）：左耳 / 右耳**改回电池图标**，与充电盒同形态。
        # kind 仅用于文案/兼容，不再区分图形。
        self.icon = BatteryIcon(pal, BATTERY_W, BATTERY_H)
        rh.addWidget(self.icon)
        self.value = QLabel("—")
        self.value.setObjectName("batteryValue")
        self.value.setAlignment(Qt.AlignCenter)
        rh.addWidget(self.value)
        rh.addStretch(1)
        self.row.setFixedHeight(BATTERY_ROW_H)
        lay.addWidget(self.row)

        # 3) 小字行（仅充电盒；在**对齐行之后**，不影响对齐）
        self.caption = QLabel("")
        self.caption.setObjectName("batteryCaption")
        self.caption.setAlignment(Qt.AlignCenter)
        self.caption.setFixedHeight(13)
        self.caption.setVisible(False)
        lay.addWidget(self.caption)

        # 尾部 stretch：把上面所有内容顶到顶部，保证对齐行 y 恒定
        lay.addStretch(1)

    def set_compact(self, compact: bool) -> None:
        """折叠态紧凑模式：更矮的胶囊 + 更小的字号 / 图形。"""
        compact = bool(compact)
        if compact == self._compact:
            return
        self._compact = compact
        self._lay.setContentsMargins(*(8, 4, 8, 4) if compact else (8, 6, 8, 6))
        self.lab.setFixedHeight(13 if compact else 14)
        self.name_row.setFixedHeight(13 if compact else 14)
        self.bolt.set_size(9 if compact else 10)
        self.setFixedHeight(48 if compact else 66)
        self.setMinimumWidth(78 if compact else 96)
        self.icon.set_icon_size(*((BATTERY_W_C, BATTERY_H_C) if compact
                                  else (BATTERY_W, BATTERY_H)))
        self.lab.setObjectName("batteryLabelC" if compact else "batteryLabel")
        self.value.setObjectName("batteryValueC" if compact else "batteryValue")
        self.caption.setObjectName("batteryCaptionC" if compact else "batteryCaption")
        # 折叠态隐藏「上次更新」小字（保证一屏放下）
        self.caption.setVisible(bool(self.caption.text()) and not compact)
        for w in (self.lab, self.value, self.caption):
            w.style().unpolish(w)
            w.style().polish(w)

    def set_caption(self, text: str) -> None:
        """设置小字（如「上次更新 12:34」）；空串则隐藏。

        折叠态下一律隐藏；位于对齐行之后，不影响图形 / 百分比对齐（任务 1）。
        """
        self.caption.setText(text or "")
        self.caption.setVisible(bool(text) and not self._compact)

    def set_value(self, percent: int, charging: bool, stale: bool,
                  unknown_text: str = "—") -> None:
        # 电量每 30s 一次、华为还会因状态变化重发；相同值直接返回，
        # 省掉 QLabel 文本 + 样式表 + 图标重绘
        sig = (int(percent), bool(charging), bool(stale), unknown_text)
        self._last_args = (int(percent), bool(charging), bool(stale), unknown_text)
        if sig == self._sig:
            return
        self._sig = sig
        self._percent = int(percent)
        if percent < 0:
            self.value.setText(unknown_text)
        else:
            self.value.setText(f"{percent}%")
        self.bolt.setVisible(charging)
        color = self._pal.text_dis if stale else self._pal.text
        self.value.setStyleSheet(f"color: {color};")
        self.icon.set_percent(self._percent)

    def recolor(self, pal: FluentPalette) -> None:
        self._pal = pal
        self.bolt.recolor(pal, pal.accent)
        self.icon.recolor(pal)
        # 主题切换后百分比颜色也要跟着变（旧值缓存失效 → 重放一次）
        self._sig = None
        if self._last_args is not None:
            self.set_value(*self._last_args)
        self.update()


# --------------------------------------------------------------------------- #
# 卡片标题
# --------------------------------------------------------------------------- #

def section_label(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("section")
    return lab


# --------------------------------------------------------------------------- #
# FlowLayout（自动换行，用于 EQ chip 等横向排不下的控件）
# --------------------------------------------------------------------------- #

from PySide6.QtWidgets import QLayout


class FlowLayout(QLayout):
    def __init__(self, parent=None, margin=0, hspace=6, vspace=6) -> None:
        super().__init__(parent)
        self._items: list = []
        self._hspace = hspace
        self._vspace = vspace
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item) -> None:
        self._items.append(item)

    def horizontalSpacing(self) -> int:
        return self._hspace

    def verticalSpacing(self) -> int:
        return self._vspace

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientations(Qt.Orientation(0))

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        m = self.contentsMargins()
        effective = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y = effective.x(), effective.y()
        line_height = 0
        for item in self._items:
            w = item.sizeHint().width()
            h = item.sizeHint().height()
            next_x = x + w + self._hspace
            if next_x - self._hspace > effective.right() and line_height > 0:
                x = effective.x()
                y = y + line_height + self._vspace
                next_x = x + w + self._hspace
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), item.sizeHint()))
            x = next_x
            line_height = max(line_height, h)
        return y + line_height - rect.y() + m.bottom()
