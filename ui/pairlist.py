"""
「已配对设备」列表（v3.42）：未连接时直接列出来，像 Win11 控制中心的蓝牙
面板那样一点就连。

三个组件：
  * `PairLinker` —— 后台调用 Windows 标准蓝牙接口建链路。`BluetoothSetService
    State` 会同步等驱动把 A2DP/HFP/AVRCP 服务拉起来，实测几百毫秒到几秒，
    放 UI 线程会把浮窗动画卡住；
  * `_PairRow` —— 一行：耳机图标 + 名称/状态 + 右侧「连接」按钮；
  * `PairedList` —— 卡片容器，最多显示 `max_rows` 行，多出来的折成一行提示。

状态只用四个值（`connected` / `idle` / `busy` / `error`），避免 UI 里到处
判断布尔值的组合。行内副标题永远说人话：「已连接到这台电脑」/「已配对」。
"""

from __future__ import annotations

import threading
from typing import List, Optional, Sequence

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from .theme import FluentPalette
from .widgets import ElideLabel, Glyph
from pods.paired import PairedItem

#: 未连接卡片里最多列几行。第 4 台起折成「还有 N 台…」——
#: 展开态面板固定 540 高，再长会把底部按钮挤出可视区。
MAX_ROWS = 3


class PairLinker(QObject):
    """后台触发「让 Windows 连上这台已配对设备」。"""

    #: mac, 是否成功, 说明（失败时是给日志看的原文）
    done = Signal(str, bool, str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._busy: set = set()

    def start(self, mac: str) -> bool:
        key = (mac or "").upper()
        if not key or key in self._busy:
            return False
        self._busy.add(key)

        def work() -> None:
            ok, detail = False, ""
            try:
                from vivo import bt_local
                res = bt_local.connect_local(mac)
                ok, detail = bool(res.ok), str(res.detail)
            except Exception as exc:
                ok, detail = False, str(exc)
            finally:
                self._busy.discard(key)
            self.done.emit(mac, ok, detail)

        threading.Thread(target=work, name="pair-link", daemon=True).start()
        return True


class _PairRow(QFrame):
    """一行已配对设备。"""

    action = Signal(object)          # PairedItem

    def __init__(self, item: PairedItem, pal: FluentPalette,
                 parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("pairRow")
        self.item = item
        self._pal = pal
        self.setFixedHeight(46)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 0, 4, 0)
        lay.setSpacing(9)

        self.glyph = Glyph("headphone", pal, 15, color=pal.text_sec)
        lay.addWidget(self.glyph, alignment=Qt.AlignVCenter)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        col.setAlignment(Qt.AlignVCenter)
        self.name_lab = ElideLabel(item.name)
        self.name_lab.setObjectName("pairName")
        col.addWidget(self.name_lab)
        self.sub_lab = ElideLabel(item.subtitle)
        self.sub_lab.setObjectName("pairSub")
        col.addWidget(self.sub_lab)
        lay.addLayout(col, 1)

        # 右侧只有一个按钮，四种状态换文案 —— 已连接的设备也要能点：
        # 蓝牙链路连着但程序还没接管（开机时耳机先连上、或自动识别被关掉）
        # 是常见情况，此时唯一要做的就是「接管」，不能只显示一个死标签。
        self.go = QPushButton("连接")
        self.go.setObjectName("devAction")
        self.go.setCursor(Qt.PointingHandCursor)
        self.go.setFixedWidth(60)
        self.go.clicked.connect(lambda: self.action.emit(self.item))
        lay.addWidget(self.go)

        self.set_state("connected" if item.connected else "idle")

    # ------------------------------------------------------------------ #
    def set_state(self, state: str) -> None:
        """connected / idle / busy / error"""
        if state == "busy":
            self.go.setText("连接中")
            self.go.setEnabled(False)
            self.sub_lab.setText("正在建立蓝牙连接…")
            self.sub_lab.setObjectName("pairSubOn")
        elif state == "error":
            self.go.setText("重试")
            self.go.setEnabled(True)
            self.sub_lab.setText("连接失败 · 点击重试")
            self.sub_lab.setObjectName("pairSubErr")
        elif state == "connected":
            self.go.setText("接管")
            self.go.setEnabled(True)
            self.sub_lab.setText("已连接 · 点击接管")
            self.sub_lab.setObjectName("pairSubOn")
        else:
            self.go.setText("连接")
            self.go.setEnabled(True)
            self.sub_lab.setText(self.item.subtitle)
            self.sub_lab.setObjectName("pairSub")
        # objectName 变了要重新匹配一次 QSS
        self.sub_lab.style().unpolish(self.sub_lab)
        self.sub_lab.style().polish(self.sub_lab)

    def set_connected(self, on: bool) -> None:
        if on == self.item.connected:
            return
        self.item = PairedItem(self.item.name, self.item.mac,
                               self.item.vendor, on, self.item.is_demo)
        self.set_state("connected" if on else "idle")



class PairedList(QWidget):
    """已配对设备卡片。空列表时整体隐藏，由调用方决定空态文案。"""

    connect_requested = Signal(object)     # PairedItem

    def __init__(self, pal: FluentPalette, parent=None) -> None:
        super().__init__(parent)
        self._pal = pal
        self._items: List[PairedItem] = []
        self._rows: dict = {}
        self._more: Optional[QLabel] = None
        self._frame = QFrame(self)
        self._frame.setObjectName("card")
        self._lay = QVBoxLayout(self._frame)
        self._lay.setContentsMargins(4, 4, 4, 4)
        self._lay.setSpacing(0)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._frame)
        # 高度跟内容走：否则 QVBoxLayout 会把多出来的空间给列表，
        # 卡片底部拖出一块空白（未连接卡片本来就短）
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.setVisible(False)

    # ------------------------------------------------------------------ #
    def items(self) -> List[PairedItem]:
        return list(self._items)

    def rows(self) -> dict:
        """mac(大写) → _PairRow，给测试与状态更新用。"""
        return dict(self._rows)

    def apply(self, items: Sequence[PairedItem]) -> None:
        """整表重建（最多 MAX_ROWS 行 + 一行「还有 N 台」）。"""
        self._items = list(items)
        self._clear()
        if not self._items:
            self.setVisible(False)
            return

        for idx, item in enumerate(self._items[:MAX_ROWS]):
            if idx:
                self._lay.addWidget(self._separator())
            row = _PairRow(item, self._pal)
            row.action.connect(self.connect_requested)
            self._lay.addWidget(row)
            self._rows[item.key] = row

        rest = len(self._items) - MAX_ROWS
        if rest > 0:
            self._more = QLabel(f"还有 {rest} 台已配对设备，点「扫描其他设备」查看")
            self._more.setObjectName("pairMore")
            self._more.setWordWrap(True)
            self._lay.addWidget(self._more)
        self.setVisible(True)

    def set_state(self, mac: str, state: str) -> None:
        row = self._rows.get((mac or "").upper())
        if row is not None:
            row.set_state(state)

    def set_connected(self, mac: str, on: bool) -> None:
        row = self._rows.get((mac or "").upper())
        if row is not None:
            row.set_connected(on)

    def update_live(self, live: set) -> None:
        """只同步连接状态（不发枚举，供 2.5s 轮询用）。"""
        for key, row in self._rows.items():
            row.set_connected(key in live)


    def _separator(self) -> QFrame:
        line = QFrame(self._frame)
        line.setObjectName("pairSep")
        line.setFixedHeight(1)
        line.setContentsMargins(0, 0, 0, 0)
        return line

    # ------------------------------------------------------------------ #
    def _clear(self) -> None:
        self._rows.clear()
        self._more = None
        while self._lay.count():
            item = self._lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
