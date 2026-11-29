"""
任务栏图标（任务 3）：取自 Windows 11 自带的蓝牙耳机字形。

Windows 的耳机图标来自 `Segoe Fluent Icons`（Win11）字体字形；
回退到 `Segoe MDL2 Assets`（Win10 起同名图标）。

⚠️ 关键限制
    Linux 开发沙箱**没有**这些字体，因此**无法预生成 `.ico`**。
    本模块改为**在 Windows 上运行时**用系统字体渲染字形、生成多尺寸
    `QIcon`，供 `setWindowIcon()` 使用；同时尝试写出 `assets/pods.ico`
    以便后续复用（失败忽略）。字体缺失时**回退**到工程内已有的矢量图标，
    绝不空白。

    想确认「哪个码点才是 Win11 自带蓝牙耳机图标」：
    在 Windows 上运行 `python tools/icon_sheet.py`，把生成的
    `icon_sheet.png` 发回，即可据图把下面的 `TASKBAR_ICON_GLYPH` 定死。
"""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap

# 任务栏图标字号（像素，逻辑尺寸）。任务栏按钮实际约 24–32px，
# 生成多尺寸由 Windows 自行挑选。
GLYPH_FONT_PX = 20

# 候选字体（按优先级）。Win11 = Segoe Fluent Icons；Win10 = Segoe MDL2 Assets。
GLYPH_FONTS = ("Segoe Fluent Icons", "Segoe MDL2 Assets")

# 任务栏图标字形码点（当前采用值；如需更换，跑 tools/icon_sheet.py 指认）。
# 候选码点（耳机 / 头戴 / 音频类，均出自 Segoe MDL2 Assets / Segoe Fluent Icons）：
#   0xE7F6  Headphone                （耳机，最像 Win11 蓝牙耳机）
#   0xE95B  Headset                  （头戴式耳机 + 麦克风）
#   0xE836  HeadsetMic               （头戴 + 麦克风，另一写法）
#   0xE7F5  HeadphoneOff / 变体
#   0xE8D6  Audio                    （喇叭，非耳机）
#   0xE93C  MusicNote
#   0xE8F7  Volume
#   0xE720  Bluetooth                （蓝牙标志）
TASKBAR_ICON_GLYPH = 0xE7F6


def _pick_font() -> "QFont | None":
    """选一个系统里真实存在的候选字体；都没有则返回 None。"""
    from PySide6.QtGui import QFontDatabase
    families = set(QFontDatabase.families())
    for name in GLYPH_FONTS:
        if name in families:
            f = QFont(name)
            return f
    return None


def available_glyph_font() -> str:
    """返回实际可用的字形字体名（诊断用）；无则空串。"""
    from PySide6.QtGui import QFontDatabase
    families = set(QFontDatabase.families())
    for name in GLYPH_FONTS:
        if name in families:
            return name
    return ""


def _render_glyph(px: int, color: QColor, dpr: float = 1.0) -> "QPixmap | None":
    """用系统字形渲染一张 px×px 位图；字体缺失返回 None。"""
    font = _pick_font()
    if font is None:
        return None
    phys = max(1, int(round(px * dpr)))
    pm = QPixmap(phys, phys)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.TextAntialiasing)
    font.setPixelSize(max(1, int(round(GLYPH_FONT_PX * dpr))))
    p.setFont(font)
    p.setPen(color)
    p.drawText(QRectF(0, 0, phys, phys), Qt.AlignCenter,
               chr(TASKBAR_ICON_GLYPH))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def _fallback_icon() -> QIcon:
    """字体缺失时的回退：工程内矢量耳机图标（白色），绝不空白。"""
    from .widgets import svg_icon
    icon = QIcon()
    for px in (16, 20, 24, 32, 48, 256):
        pm = QPixmap(px, px)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        pad = max(1, int(px * 0.12))
        svg_icon("headphone", "#FFFFFF", px - 2 * pad).render(
            p, QRectF(pad, pad, px - 2 * pad, px - 2 * pad))
        p.end()
        icon.addPixmap(pm)
    return icon


def build_taskbar_icon(color: str = "#FFFFFF") -> QIcon:
    """窗口 / 任务栏图标：v3.32 起改用耳机实物图。

    深色底配浅灰原图、浅色底配压暗版（白底上浅灰几乎不可见）；
    资源缺失时回退下面的系统字形实现。
    """
    try:
        from .appicon import app_icon, is_dark_background
        icon = app_icon(dark=is_dark_background(color))
        if not icon.isNull():
            return icon
    except Exception:
        pass
    return _glyph_taskbar_icon(color)


def _glyph_taskbar_icon(color: str = "#FFFFFF") -> QIcon:
    """生成任务栏图标：优先用系统字形，字体缺失回退矢量图标。

    返回多尺寸 QIcon（16/20/24/32/48/256，并各带 @2x 高清变体），
    可直接 `setWindowIcon()`。高 DPI 下由 Windows 自行挑选合适位图。

    ⚠️ 只在 Windows 上能拿到系统字形；Linux 沙箱会走回退路径
    （仍产出非空图标，见 `tests/verify_v39.py`）。
    """
    icon = QIcon()
    made = False
    for px in (16, 20, 24, 32, 48, 256):
        for dpr in (1.0, 2.0):          # 1x + 2x，保证高 DPI 不糊
            pm = _render_glyph(px, QColor(color), dpr=dpr)
            if pm is not None:
                icon.addPixmap(pm)
                made = True
    if not made:
        return _fallback_icon()
    return icon


def write_ico(path: str, color: str = "#FFFFFF") -> bool:
    """把图标写到指定 .ico（v3.32：直接复制打包用的 assets/app.ico）。

    失败返回 False，不影响主流程。
    """
    try:
        from .appicon import copy_ico
        if copy_ico(path):
            return True
    except Exception:
        pass
    try:
        pm = _render_glyph(256, QColor(color), dpr=1.0)
        if pm is None:
            return False
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        return bool(pm.save(path, "ICO"))
    except Exception:
        return False


def glyph_sheet(rows: "list[tuple[int, str]]", color: str = "#FFFFFF",
                cell: int = 72) -> "QPixmap":
    """把若干候选字形渲染成一张对照图（供 tools/icon_sheet.py 使用）。

    每格上方/下方标注码点与十六进制值。返回 QPixmap。
    """
    from PySide6.QtGui import QFont as _F
    from PySide6.QtGui import QFontDatabase
    cols = 4
    n = len(rows)
    rows_n = (n + cols - 1) // cols
    header = 46
    label_h = 34
    w = cols * cell
    h = header + rows_n * (cell + label_h) + 8
    pm = QPixmap(w, h)
    pm.fill(QColor("#1E1E1E"))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)

    fam = available_glyph_font()
    head = (f"Segoe Fluent Icons: "
            f"{'YES' if 'Segoe Fluent Icons' in set(QFontDatabase.families()) else 'NO'}"
            f"   | 使用字体: {fam or '(NONE → 回退矢量图标)'}")
    hf = _F("Segoe UI"); hf.setPixelSize(14)
    p.setFont(hf); p.setPen(QColor("#FFFFFF"))
    p.drawText(QRectF(8, 4, w - 16, 20), Qt.AlignLeft | Qt.AlignVCenter, head)
    hf2 = _F("Segoe UI"); hf2.setPixelSize(11)
    p.setFont(hf2); p.setPen(QColor("#AAAAAA"))
    p.drawText(QRectF(8, 24, w - 16, 20), Qt.AlignLeft | Qt.AlignVCenter,
               f"TASKBAR_ICON_GLYPH = 0x{TASKBAR_ICON_GLYPH:04X}（当前采用值）")

    gf = _pick_font()
    lf = _F("Consolas"); lf.setPixelSize(11)
    for i, (code, note) in enumerate(rows):
        r, c = divmod(i, cols)
        x = c * cell
        y = header + r * (cell + label_h)
        # 单元格底
        p.setPen(QColor("#333333")); p.setBrush(QColor("#252526"))
        p.drawRect(QRectF(x + 2, y + 2, cell - 4, cell - 4))
        if gf is not None:
            g2 = _F(gf.family()); g2.setPixelSize(cell - 24)
            p.setFont(g2); p.setPen(QColor(color))
            p.drawText(QRectF(x, y, cell, cell), Qt.AlignCenter, chr(code))
        else:
            p.setFont(lf); p.setPen(QColor("#FF8888"))
            p.drawText(QRectF(x, y, cell, cell), Qt.AlignCenter, "NO FONT")
        p.setFont(lf); p.setPen(QColor("#DDDDDD"))
        p.drawText(QRectF(x, y + cell, cell, 16), Qt.AlignCenter,
                   f"0x{code:04X} ({code})")
        p.setPen(QColor("#888888"))
        p.drawText(QRectF(x, y + cell + 15, cell, 16), Qt.AlignCenter, note)
    p.end()
    return pm


# ═══════════════════════════════════════════════════════════════════════════
# 任务 A（v3.11）：托盘图标 —— AirPods Pro 带耳塞造型 + 右侧电量百分比
# ═══════════════════════════════════════════════════════════════════════════
#
# 与 v3.10 的区别：
#   * 造型：从「普通耳机剪影」改为 **AirPods Pro 在耳式**（腔体 + 硅胶耳塞头
#     + 短柄），单色模板风格，小尺寸仍可辨识；
#   * 合成：把「左图形 + 右数字」画进**一张更宽的位图**（宽约 1.5 倍高），
#     数字 = min(左耳, 右耳)%，任一未知取已知者，双未知显示 `--`；
#   * 按 dpr 渲染物理像素，尽量填满槽位。
#
# ⚠️ 客观限制（务必如实理解，README 亦有说明）：
#   Windows 托盘图标槽位是**小方形**（约 16×16 逻辑像素）。把「图形 + 数字」
#   横排塞进去后，**数字必然很小**；实际可读性取决于用户的显示缩放比例。
#   因此本文件同时提供 `tray_tooltip()`，把完整电量写进**提示气泡**兜底。
#   它**不可能**做得像任务栏时钟那么大。
#
# ⚠️ Linux 沙箱无「Segoe UI」以外的保证，但本图标是 **QPainter 矢量自绘**
#   （不依赖系统字体形状），故可离线渲染验证。

# v3.13：按用户要求去掉电量数字，托盘只保留双耳耳机图标；
# 位图改为 1:1 正方形（贴合 Windows 托盘槽位），图形尽量填满槽位。
TRAY_W_RATIO = 1.0
TRAY_TEXT_FRAC = 0.18

COLOR_GLYPH_FALLBACK = "#FFFFFF"


def _one_bud_path(w: float, h: float, mirrored: bool) -> "QPainterPath":
    """单只基础耳机剪影（腔体 + 耳机柄）。保留供回退 / 测试使用。"""
    from PySide6.QtGui import QPainterPath
    p = QPainterPath()
    ch_d = 0.46 * w
    ch = QRectF(0.06 * w, 0.04 * h, ch_d, ch_d)
    stem_w = 0.30 * w
    stem_x = 0.06 * w + ch_d * 0.52
    stem_y = ch.bottom() - ch_d * 0.30
    stem_h = max(1.0, 0.96 * h - stem_y)
    p.addEllipse(ch)
    p.addRoundedRect(QRectF(stem_x, stem_y, stem_w, stem_h),
                     stem_w * 0.5, stem_w * 0.5)
    p = p.simplified()
    if mirrored:
        from PySide6.QtGui import QTransform
        t = QTransform(); t.translate(w, 0.0); t.scale(-1.0, 1.0)
        p = t.map(p)
    return p


def _one_pro_bud_path(w: float, h: float, mirrored: bool) -> "QPainterPath":
    """单只 **AirPods Pro** 剪影：腔体 + 硅胶耳塞头 + 短柄。

    造型刻意区别于普通耳机：腔体更圆更饱满，**内侧**伸出一枚圆润的耳塞头
    （入耳硅胶套），下方接一段短柄。mirrored=True → 水平镜像（右耳）。
    """
    from PySide6.QtGui import QPainterPath
    p = QPainterPath()
    # 腔体（圆润主体，占上半部）
    body_d = 0.52 * w
    body = QRectF(0.20 * w, 0.02 * h, body_d, body_d * 1.02)
    p.addEllipse(body)
    # 硅胶耳塞头（腔体**内侧**伸出的小圆头，AirPods Pro 的标志）
    tip_w = 0.34 * w
    tip_h = 0.30 * h
    tip = QRectF(0.02 * w, body.top() + body_d * 0.14, tip_w, tip_h)
    p.addEllipse(tip)
    # 短柄（从腔体右下向下延伸）
    stem_w = 0.20 * w
    stem_x = 0.20 * w + body_d * 0.34
    stem_y = body.bottom() - body_d * 0.16
    stem_h = max(1.0, 0.99 * h - stem_y)
    p.addRoundedRect(QRectF(stem_x, stem_y, stem_w, stem_h),
                     stem_w * 0.5, stem_w * 0.5)
    p = p.simplified()
    if mirrored:
        from PySide6.QtGui import QTransform
        t = QTransform(); t.translate(w, 0.0); t.scale(-1.0, 1.0)
        p = t.map(p)
    return p


def tray_battery_percent(left, right):
    """右侧数字的数值 = min(左, 右)。任一未知(-1/None)取已知者；双未知 → None。

    纯函数，便于离线单测。
    """
    vals = []
    for v in (left, right):
        try:
            iv = int(v)
        except (TypeError, ValueError):
            continue
        if iv >= 0:
            vals.append(iv)
    if not vals:
        return None
    return min(vals)


def tray_battery_text(left, right) -> str:
    """右侧电量文字：'79%' 或 '--'（双未知）。"""
    pct = tray_battery_percent(left, right)
    return "--" if pct is None else f"{pct}%"


def pods_pair_pixmap(px: int = 16, color: str = COLOR_GLYPH_FALLBACK,
                     dpr: float = 1.0, left: int = -1, right: int = -1,
                     use_pro: bool = True, with_text: bool = True) -> QPixmap:
    """托盘图标合成位图：**左侧 AirPods Pro 成对剪影 + 右侧电量数字**。

    - 宽 = 高 × TRAY_W_RATIO（「更宽」，左图形右数字）；
    - 左耳剪影 + 右耳镜像并排；
    - 右侧叠加 `min(left,right)%`（双未知 `--`），字号随尺寸缩放；
    - 单色模板填充，按 dpr 渲染物理像素（高 DPI 不发糊）。
    """
    px = max(1, int(px))
    dpr = float(dpr) if dpr and dpr > 0 else 1.0
    phys_h = max(1, int(round(px * dpr)))
    phys_w = max(1, int(round(phys_h * TRAY_W_RATIO)))
    pm = QPixmap(phys_w, phys_h)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    c = QColor(color)
    p.setPen(Qt.NoPen)
    p.setBrush(c)

    text_w = phys_w * TRAY_TEXT_FRAC if with_text else 0.0
    graphic_w = phys_w - text_w
    # 方形无数字时，双耳尽量填满整个槽位
    gap = 0.03 * graphic_w
    bud_w = max(1.0, (graphic_w - 3.0 * gap) / 2.0)
    top = 0.02 * phys_h
    bud_h = max(1.0, phys_h - 2.0 * top)
    bud = _one_pro_bud_path if use_pro else _one_bud_path

    # 左耳
    lp = bud(bud_w, bud_h, False)
    p.save(); p.translate(gap, top); p.drawPath(lp); p.restore()
    # 右耳（镜像）
    rp = bud(bud_w, bud_h, True)
    p.save(); p.translate(gap + bud_w + gap, top); p.drawPath(rp); p.restore()

    # 右侧电量数字：窄幅槽位只放两位数字（% 号由 tooltip 气泡补全）
    if with_text:
        txt = tray_battery_text(left, right).replace("%", "")
        f = QFont("Segoe UI")
        f.setPixelSize(max(3, int(round(0.30 * phys_h))))
        f.setWeight(QFont.Bold)
        p.setFont(f)
        p.setPen(c)
        p.drawText(QRectF(graphic_w, 0, text_w - 1, phys_h),
                   Qt.AlignRight | Qt.AlignVCenter, txt)
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def build_tray_icon(color: str = COLOR_GLYPH_FALLBACK,
                    left: int = -1, right: int = -1) -> QIcon:
    """托盘图标：v3.32 起与窗口图标统一为耳机实物图。

    深色任务栏用浅灰原图、浅色任务栏用压暗版；资源缺失时回退矢量双耳剪影。
    `left/right` 仅为兼容旧调用签名保留，不参与渲染。
    """
    try:
        from .appicon import app_icon, is_dark_background
        icon = app_icon(dark=is_dark_background(color))
        if not icon.isNull():
            return icon
    except Exception:
        pass
    icon = QIcon()
    for px in (16, 20, 24, 32, 48, 64, 256):
        for dpr in (1.0, 1.25, 1.5, 2.0):
            icon.addPixmap(pods_pair_pixmap(px, color, dpr, -1, -1,
                                            use_pro=True, with_text=False))
    return icon


def tray_tooltip(device_name: str, left, right, case) -> str:
    """托盘提示气泡文案（电量兜底，任务 A4b）。

    例：`vivo TWS 5 · 左 79% 右 79% 盒 87%`；未知项显示 `--`。
    """
    def fmt(v):
        try:
            iv = int(v)
        except (TypeError, ValueError):
            return "--"
        return "--" if iv < 0 else f"{iv}%"
    name = (device_name or "vivo 耳机").strip() or "vivo 耳机"
    return f"{name} · 左 {fmt(left)} 右 {fmt(right)} 盒 {fmt(case)}"

