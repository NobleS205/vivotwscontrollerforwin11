"""音频链路小面板（v3.39，v3.40 修正数据口径）：profile、编码、标称码率与端点格式。

设计取舍：
- **不用 QMessageBox**：要放码率刻度条，而且要跟主面板同一套深/浅色。
- **数据永远标注来源**：`audiolink.probe()` 拿不到（非 Windows / 没有活跃蓝牙
  端点）时退回示例值，标题旁挂一个「示例」角标，绝不让假数据看起来像实测。
- **码率只在刻度条上标一个点**：A2DP 是恒定码率，画曲线是假的；一条 0~990
  kbps 的横向刻度 + 常见编码参考位，能一眼看出「你现在处在什么档」。
- **不写「实时」**（v3.40）：A2DP 码率是恒定的，写「实时」会让人以为它该跳。
  角标改成采样时刻；面板可见时每 3 秒真的重探一次，协议变了（A2DP ↔ HFP）
  才刷新 —— 这才是这个面板配得上「实时」的那部分。
"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from pods import audiolink

#: 刻度条上限（LDAC 990 是消费级 A2DP 的天花板；LE Audio 也在这个范围内）
SCALE_MAX = 990

#: 刻度上的参考点：编码名 + 码率。
#: 只留彼此拉得开的档位 —— SBC 328 与 AAC 256 只隔 25px，两个标签会挤成
#: 「AAC 328」，反而误导；SBC 的当前值在大数字和编码 chip 里已经有了。
_MARKS = [
    ("AAC", 256),
    ("aptX HD", 576),
    ("LDAC", 990),
]


def _now() -> str:
    return datetime.now().strftime("%H:%M:%S")


class BitrateRuler(QWidget):
    """0~990 kbps 的横向刻度条 + 当前码率指针。"""

    def __init__(self, dark: bool = True, parent=None) -> None:
        super().__init__(parent)
        self.dark = dark
        self.kbps = 0
        self.codec = ""
        self.setMinimumHeight(84)
        self.setMaximumHeight(84)

    def set_value(self, kbps: int, codec: str = "") -> None:
        self.kbps = max(0, min(int(kbps or 0), SCALE_MAX))
        self.codec = codec or ""
        self.update()

    # ------------------------------------------------------------------ #
    def paintEvent(self, ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        pad = 12
        track_y = 16
        track_h = 6
        usable = w - 2 * pad

        ink = QColor("#FFFFFF") if self.dark else QColor("#1A1A1A")
        dim = QColor(ink)
        dim.setAlphaF(0.55 if self.dark else 0.60)
        track = QColor("#FFFFFF") if self.dark else QColor("#000000")
        track.setAlphaF(0.14 if self.dark else 0.10)
        accent = QColor("#4CC2FF") if self.dark else QColor("#0F6CBD")

        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(pad, track_y, usable, track_h),
                          track_h / 2, track_h / 2)

        if self.kbps:
            ratio = self.kbps / SCALE_MAX
            p.setBrush(accent)
            p.drawRoundedRect(
                QRectF(pad, track_y, max(track_h, usable * ratio), track_h),
                track_h / 2, track_h / 2)

        small = QFont(self.font())
        small.setPointSizeF(max(7.0, self.font().pointSizeF() - 1.5))
        p.setFont(small)

        for name, value in _MARKS:
            x = pad + usable * value / SCALE_MAX
            p.setPen(QPen(track, 1))
            p.drawLine(int(x), track_y - 4, int(x), track_y + track_h + 3)

            hit = bool(self.codec) and name.split()[0].lower() in \
                self.codec.lower()
            p.setPen(QPen(accent if hit else dim, 1))
            lx, align = x - 30, Qt.AlignHCenter
            if lx < 0:
                lx, align = 0, Qt.AlignLeft
            elif lx + 60 > w:
                lx, align = w - 60, Qt.AlignRight
            p.drawText(QRectF(lx, track_y + 9, 60, 12),
                       int(align | Qt.AlignVCenter), str(value))
            p.drawText(QRectF(lx, track_y + 22, 60, 12),
                       int(align | Qt.AlignVCenter), name)

        # 当前指针
        if self.kbps:
            x = pad + usable * self.kbps / SCALE_MAX
            p.setPen(Qt.NoPen)
            p.setBrush(accent)
            p.drawEllipse(QRectF(x - 4.5, track_y + track_h / 2 - 4.5, 9, 9))
            p.setPen(QPen(QColor("#FFFFFF"), 1.6))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QRectF(x - 4.5, track_y + track_h / 2 - 4.5, 9, 9))
        p.end()


class LinkInfoDialog(QDialog):
    """「音频链路」面板。"""

    def __init__(self, dark: bool = True, parent=None) -> None:
        super().__init__(parent)
        self.dark = dark
        self.setWindowTitle("音频链路")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setFixedWidth(392)
        self._info: audiolink.LinkInfo | None = None
        self._real = False
        self._build()
        self.reload()

    # ------------------------------------------------------------------ #
    def _build(self) -> None:
        text = "#FFFFFF" if self.dark else "#1A1A1A"
        sec = "rgba(255,255,255,0.62)" if self.dark else "rgba(0,0,0,0.58)"
        card = ("rgba(255,255,255,0.05)" if self.dark
                else "rgba(0,0,0,0.035)")
        stroke = ("rgba(255,255,255,0.08)" if self.dark
                  else "rgba(0,0,0,0.08)")
        accent = "#4CC2FF" if self.dark else "#0F6CBD"
        bg = "#202020" if self.dark else "#F3F3F3"

        self.setStyleSheet(f"""
            QDialog {{ background: {bg}; }}
            QLabel {{ color: {text}; }}
            QLabel#sec {{ color: {sec}; }}
            QLabel#big {{ font-size: 26px; font-weight: 600; }}
            QLabel#unit {{ color: {sec}; font-size: 12px; }}
            QLabel#proto {{
                color: {accent}; border: 1px solid {accent};
                border-radius: 9px; padding: 1px 9px; font-size: 11px;
                font-weight: 600;
            }}
            QLabel#chip {{
                color: {sec}; background: {card};
                border: 1px solid {stroke}; border-radius: 9px;
                padding: 1px 8px; font-size: 11px;
            }}
            QFrame#card, QWidget#card {{
                background: {card}; border: 1px solid {stroke};
                border-radius: 10px;
            }}
            QPushButton {{
                color: {text}; background: {card};
                border: 1px solid {stroke}; border-radius: 6px;
                padding: 5px 14px;
            }}
            QPushButton:hover {{ border-color: {accent}; }}
        """)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        # 标题行
        head = QHBoxLayout()
        title = QLabel("音频链路")
        f = QFont(title.font())
        f.setPointSizeF(f.pointSizeF() + 2)
        f.setWeight(QFont.DemiBold)
        title.setFont(f)
        head.addWidget(title)
        self.src_chip = QLabel("")
        self.src_chip.setObjectName("chip")
        head.addWidget(self.src_chip, 0, Qt.AlignVCenter)
        head.addStretch(1)
        root.addLayout(head)

        # 设备 + 协议
        dev_row = QHBoxLayout()
        self.dev_lab = QLabel("—")
        f2 = QFont(self.dev_lab.font())
        f2.setPointSizeF(f2.pointSizeF() + 0.5)
        self.dev_lab.setFont(f2)
        dev_row.addWidget(self.dev_lab, 1)
        self.proto_lab = QLabel("—")
        self.proto_lab.setObjectName("proto")
        dev_row.addWidget(self.proto_lab, 0, Qt.AlignVCenter)
        root.addLayout(dev_row)

        # 码率主数字
        rate_row = QHBoxLayout()
        rate_row.setSpacing(6)
        self.kbps_lab = QLabel("—")
        self.kbps_lab.setObjectName("big")
        rate_row.addWidget(self.kbps_lab)
        self.kbps_unit = QLabel("kbps 标称")
        self.kbps_unit.setObjectName("unit")
        rate_row.addWidget(self.kbps_unit, 0, Qt.AlignBottom)
        rate_row.addStretch(1)
        self.codec_chip = QLabel("—")
        self.codec_chip.setObjectName("chip")
        rate_row.addWidget(self.codec_chip, 0, Qt.AlignVCenter)
        root.addLayout(rate_row)

        # 刻度条
        self.ruler = BitrateRuler(dark=self.dark)
        root.addWidget(self.ruler)

        # 三个小格：采样率 / 位深 / 声道
        cells = QHBoxLayout()
        cells.setSpacing(8)
        self.rate_val, rate_box = self._cell(cells, "采样率")
        self.bits_val, bits_box = self._cell(cells, "位深")
        self.ch_val, ch_box = self._cell(cells, "声道")
        self.bits_cap = bits_box._cap
        root.addLayout(cells)

        # 说明
        self.note_lab = QLabel("")
        self.note_lab.setObjectName("sec")
        self.note_lab.setWordWrap(True)
        root.addWidget(self.note_lab)

        # 底部按钮
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.refresh_btn = QPushButton("重新检测")
        self.refresh_btn.clicked.connect(self.reload)
        bottom.addWidget(self.refresh_btn)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.close)
        bottom.addWidget(close_btn)
        root.addLayout(bottom)

        # 面板可见时每 3 秒重探一次：profile / 端点真的变了才刷新界面
        self._timer = QTimer(self)
        self._timer.setInterval(3000)
        self._timer.timeout.connect(self._tick)

    def _cell(self, parent_layout, caption: str):
        box = QWidget()
        box.setObjectName("card")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(2)
        value = QLabel("—")
        f = QFont(value.font())
        f.setPointSizeF(f.pointSizeF() + 1.2)
        f.setWeight(QFont.DemiBold)
        value.setFont(f)
        cap = QLabel(caption)
        cap.setObjectName("sec")
        small = QFont(cap.font())
        small.setPointSizeF(max(7.5, small.pointSizeF() - 0.5))
        cap.setFont(small)
        lay.addWidget(value)
        lay.addWidget(cap)
        box._cap = cap
        parent_layout.addWidget(box, 1)
        return value, box

    # ------------------------------------------------------------------ #
    def reload(self) -> None:
        """手动重新检测。数据确实没变时，角标会直说「无变化」。"""
        prev = self._sig(self._info)
        info, real = audiolink.snapshot()
        self.apply(info, real)
        if real and prev and self._sig(info) == prev:
            self.src_chip.setText(f"{info.sampled_at or _now()} · 无变化")

    def apply(self, info: audiolink.LinkInfo, real: bool = True) -> None:
        """把一次采样结果画到界面上（测试与截图都走这里）。"""
        self._info = info
        self._real = real
        self.dev_lab.setText(info.device or "未检测到蓝牙音频")
        self.proto_lab.setText(info.profile or "—")
        self.proto_lab.setVisible(bool(info.profile))
        if info.kbps:
            # 推算值加 ≈：这是查表的标称值，不是量出来的
            self.kbps_lab.setText(f"≈{info.kbps}" if info.estimated
                                  else str(info.kbps))
        else:
            self.kbps_lab.setText("—")
        self.kbps_unit.setText("kbps 推算" if info.estimated else "kbps 标称")
        self.codec_chip.setText(info.codec_text)
        self.rate_val.setText(info.rate_text)
        self.bits_val.setText(info.bits_text)
        self.bits_cap.setText("位深（混音）" if info.bits_kind == "mix"
                              else "位深")
        self.ch_val.setText(info.channel_text)
        self.ruler.set_value(info.kbps, info.codec_text)
        self.src_chip.setText(f"快照 {info.sampled_at or _now()}" if real
                              else "示例")
        note = info.note or ""
        if not real:
            note = ("当前系统读不到蓝牙音频端点，以下是示例数据。"
                    + ("　" + note if note else ""))
        self.note_lab.setText(note)
        self.adjustSize()

    # ------------------------------------------------------------------ #
    @staticmethod
    def _sig(info) -> tuple:
        """判断「数据有没有变」的指纹（忽略采样时刻）。"""
        if info is None:
            return ()
        return (info.device, info.profile, info.codec, info.kbps,
                info.sample_rate, info.bits, info.channels)

    def _tick(self) -> None:
        """面板可见时的自动重探：只有真的变了才动界面。"""
        if not self.isVisible() or not self._real:
            return
        info, real = audiolink.snapshot()
        if not real or self._sig(info) == self._sig(self._info):
            return
        self.apply(info, real)
        self.src_chip.setText(f"{info.sampled_at or _now()} · 已更新")

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        self._timer.start()

    def hideEvent(self, ev) -> None:  # noqa: N802
        super().hideEvent(ev)
        self._timer.stop()


def show_link_info(parent=None, dark: bool = True) -> LinkInfoDialog:
    """打开（非模态）音频链路面板。"""
    dlg = LinkInfoDialog(dark=dark, parent=parent)
    dlg.setWindowFlag(Qt.WindowStaysOnTopHint, True)
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    return dlg
