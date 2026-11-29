"""
Windows 11 控制中心风格的耳机快捷浮窗：

- 无边框、圆角、亚克力背景、置顶、不占任务栏；
- 锚定在屏幕右下角（Win+A 控制中心的位置），并可在系统控制中心弹出后
  重新置顶，视觉上叠加在控制中心上方；
- 淡入 / 上滑动画（点击托盘图标时从下往上滑入），失焦自动收起（可 pin 固定）。
"""

from __future__ import annotations

import ctypes
import os
import re
import sys
import time
from datetime import datetime
from typing import Optional

from PySide6.QtCore import (
    QEasingCurve, QEvent, QPoint, QPropertyAnimation, QRect, Qt,
    QTimer,
)
from PySide6.QtGui import (
    QAction, QActionGroup, QFont, QGuiApplication,
)
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QFrame, QGraphicsOpacityEffect, QHBoxLayout,
    QLabel, QMenu, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from .acrylic import apply_acrylic, force_topmost
from . import zorder
from .taskbar import log, log_panel_event
from .taskbar_icon import build_taskbar_icon, write_ico
from appmeta import APP_NAME, author_text, version_text
from .theme import DARK, LIGHT, FluentPalette, qss
from .pairlist import PairLinker, PairedList
from .widgets import (
    LEVEL_TEXT, AppIconPhoto, BatteryPill, ControlRow, ElideLabel, FlowLayout,
    Glyph, IconButton, LevelButton, LevelPopup, PodsPhoto, Segmented,
    ToggleSwitch, section_label,
)
from vivo import vivo_protocol as vp
# v3.17：控制器换成「多品牌统一外观」pods.PodsHub（vivo / 华为按型号自动路由）。
# 本文件的信号与方法调用与旧版逐字一致，因此动画、折叠两态、z-order 逻辑全不变。
from pods.hub import DeviceInfo, OPPO_DEMO_MODELS, UNKNOWN
from pods import paired as paired_mod

IS_WINDOWS = sys.platform == "win32"
PANEL_WIDTH = 372
PANEL_HEIGHT = 540            # 展开态面板高度
COLLAPSED_MIN_HEIGHT = 180    # 折叠态最小高度
WIDGET_MAX_H = 16777215       # Qt 的 QWIDGETSIZE_MAX
SLIDE_MS = 300                # 仿 Win11 控制中心：面板从任务栏边界升起/沉回
COLLAPSE_MS = 200             # 折叠/展开高度收放动画
# 面板底边最终停在任务栏边界线上方 8px；起/止边界本身由屏幕可用区给出
EDGE_GAP = 8

# v3.18：滑入/滑出的刷新间隔。8ms ≈ 125Hz —— 60Hz 屏每 16.7ms 取一帧、
# 90/120Hz 屏能吃满；Qt 自带动画计时器固定 16ms，遇到长帧会累积成 30fps 的观感。
SLIDE_TICK_MS = 8
# v3.18：自动识别弹出的面板，5 秒内无人点击就自动收回（需求：弹窗时间限制）
AUTO_HIDE_MS = 5000


class FlyoutWindow(QWidget):
    def __init__(self, controller, settings, parent=None) -> None:
        super().__init__(parent)
        self.ctrl = controller
        self.settings = settings
        self.dark = self.settings.value("dark", True, type=bool)
        self.pal: FluentPalette = DARK if self.dark else LIGHT
        self.pinned = False
        # 跟随 Win+A 叠加时不随失焦收起（系统控制中心会成为前台）
        self._overlay_mode = False
        # 跟随系统控制中心：控制中心关闭时同步收起（用户点过浮窗后不再跟随）
        self._cc_follow = False
        # UI 两态：折叠态只显示电量 + 紧凑降噪快捷切换（多设备列表在展开态）
        self.collapsed = bool(self.settings.value("collapsed", False, type=bool))
        self._multi_rows: list[QWidget] = []
        self.quit_callback = None
        # v3.29：降噪分区是否「被耳机亲口确认过」。
        #   型号能力矩阵来自官方 App 的 tws_config.json，只认名字；一旦蓝牙名
        #   带后缀 / 被用户改过名（如「vivo TWS 3e (L)」），就会退化成「未知型号」。
        #   未知型号本来乐观全开，所以这里再补一层：只要耳机真的回了 0x8230 /
        #   0x8130（有效 mode），就认为它有降噪，不靠名字猜。断开时清空。
        self._noise_seen = False

        # 充电盒电量「记忆 + 上次更新时间」（任务 C / v3.1 简化语义）：
        #   - 不再依赖 WEAR 状态机（TWS 5 无 WEAR 能力、0x820D 只在变化时上报，
        #     时机极易错过，实测导致“不记忆”）；
        #   - 只要收到有效仓电量读数就刷新快照并持久化到 QSettings；
        #   - 耳机出仓后读不到（-1）就一直显示记住的值，绝不清空；
        #   - 从未收到过任何有效读数则明确显示“未获取”，绝不编造。
        self._case_last_valid = self._load_int_setting(
            "case_battery_snapshot", UNKNOWN)   # 最近一次有效读数
        self._case_snapshot = self._case_last_valid   # 对外显示的“上次”值
        self._case_charging = False
        # v3.27：vivo「在盒充电」推导所需的两路最新原始状态。
        #   0x8207 的耳机充电位（p[4] bit0/bit1）在「放回仓 + 开盖」时
        #   由固件保持 0（只有仓的 bit2 置位），但 0x820D 的「在盒」位
        #   是可靠的 —— 在盒且未充满，物理上必然在充电，据此补出图标。
        #   两条报文到达顺序不定，所以都先缓存，再统一重算显示。
        self._buds_bat = (UNKNOWN, False, UNKNOWN, False)   # l, lc, r, rc
        self._buds_wear = ("unknown", "unknown")            # left, right
        self._case_updated_at = self.settings.value(
            "case_battery_updated_at", "", type=str) or ""
        # 任务 C：按「入仓事件」刷新时间戳的状态机
        #   _case_valid_streak：连续有效读数次数（0=出仓/未上报状态）
        #   _case_gap        ：连续无有效读数次数（>=2 才判出仓，去抖）
        self._case_valid_streak = 0
        self._case_gap = 0

        self.setWindowTitle(APP_NAME)

        # v3.42：未连接页的「已配对设备」列表 + 后台建链器。
        # 放在 _build_ui() 之前：_set_connected_ui(False) 会先排一次刷新。
        self._pairs: list = []
        self._pair_wait: Optional[object] = None    # 正在等链路的 PairedItem
        self._pair_tries = 0
        # v3.45：降噪强度（OPPO 系）。_noise_mode 是当前出声模式，
        # _noise_level 是当前档位 index，_level_popup 持有弹窗引用防被回收。
        self._noise_mode: Optional[int] = None
        self._noise_level = UNKNOWN
        self._level_popup = None
        # v3.44：系统建链失败后是否已改走「品牌控制器直连」这条路。
        # 直连成功时只需更新行状态，不能再调一次 connect_device。
        self._pair_fallback = False
        self._pair_linker = PairLinker(self)
        self._pair_linker.done.connect(self._on_pair_link_done)
        self._pair_poll = QTimer(self)
        self._pair_poll.setInterval(400)
        self._pair_poll.timeout.connect(self._pair_poll_tick)
        # 列表可见时每 2.5s 只同步「连接状态」（只读系统缓存，不重新枚举型号）
        self._pair_live = QTimer(self)
        self._pair_live.setInterval(2500)
        self._pair_live.timeout.connect(self._pair_live_tick)
        self._pair_live.start()
        # 任务 C（v3.11）：**面板窗口不再有自己的任务栏按钮**。
        # v3.9 曾为「让窗口进任务栏」加过 WS_EX_APPWINDOW / EXSTYLE 提升；
        # 现在入口统一到托盘图标，窗口按钮只会造成混淆、也是潜在误触发来源，
        # 故改回**工具窗口类标志**（Qt.Tool → WS_EX_TOOLWINDOW，不进任务栏，
        self._apply_window_flags()
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.resize(PANEL_WIDTH, PANEL_HEIGHT)

        self._opacity = QGraphicsOpacityEffect(self)
        self._opacity.setOpacity(0.0)
        # v3.18：淡入/淡出改为**窗口级** windowOpacity（DWM 合成，几乎零成本）。
        # 旧版把 QGraphicsOpacityEffect 当成数值容器，从未 setGraphicsEffect 装上，
        # 等于没有淡入；若真装上，又会每帧离屏重绘整个面板 → 滑入只有 ~30fps。
        # `_opacity` 现仅作数值镜像保留（zorder.log / 旧测试仍读它）。
        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setDuration(SLIDE_MS)
        self._anim.setEasingCurve(QEasingCurve.OutQuart)
        self._anim.valueChanged.connect(self._mirror_opacity)
        self._hiding = False
        # 淡出结束才真正 hide；淡入结束不做任何事（用状态位区分，避免反复
        # connect/disconnect 同一个信号）
        self._anim.finished.connect(self._on_fade_finished)
        # 任务 B（v3.11）：点击托盘图标 → 面板从下往上滑入（几何动画）。
        # `_geo_anim` 仍用于折叠态高度收放；滑入/滑出改由 `_slide_timer` 驱动。
        self._geo_anim = QPropertyAnimation(self, b"geometry", self)
        self._geo_anim.setDuration(SLIDE_MS)
        # WinUI 的弹出曲线是先快后慢的强减速，OutQuart 比 OutCubic 更接近
        self._geo_anim.setEasingCurve(QEasingCurve.OutQuart)

        # v3.18：滑入 / 滑出用自建 8ms 精确计时器（≈120Hz），每帧只 move()，
        # 不重排、不重绘；Qt 自带动画计时器固定 16ms(60Hz)，一遇长帧就掉到 30fps。
        self._slide_timer = QTimer(self)
        self._slide_timer.setTimerType(Qt.PreciseTimer)
        self._slide_timer.setInterval(SLIDE_TICK_MS)
        self._slide_timer.timeout.connect(self._slide_tick)
        self._slide_state: Optional[dict] = None

        # v3.20：折叠/展开的几何动画加一道「到点强制落位」保险。
        # 真机反馈过「折叠动画卡在半空」：动画被后续的 _fit_window 反复
        # 重启（每次 OutQuart 从当前值重算，尾部几乎不动）或被系统节流时，
        # 窗口会停在中间高度/中间位置。到点直接 setGeometry 到目标即可。
        self._geo_target: Optional[QRect] = None
        self._fit_snap_timer = QTimer(self)
        self._fit_snap_timer.setSingleShot(True)
        self._fit_snap_timer.timeout.connect(self._snap_to_target)

        # v3.18：自动弹出的面板如果在 5s 内没有被点击，自动收回
        self._auto_hide_timer = QTimer(self)
        self._auto_hide_timer.setSingleShot(True)
        self._auto_hide_timer.setInterval(AUTO_HIDE_MS)
        self._auto_hide_timer.timeout.connect(self._auto_hide_fire)
        self._auto_hide_armed = False
        # 自动弹出的面板在 5s 计时期间**不允许被失焦收起**：
        # 耳机一连上，前台窗口通常还是浏览器，ActivationChange 会让
        # _maybe_hide 在 220ms 后把面板收掉 —— 用户看到的就是
        # 「有时候完全不弹出 / 闪一下就没」。
        self._auto_shown_hold = False

        # v3.20：点面板以外的任何地方（别的窗口 / 桌面 / 托盘）→ 自动收回。
        # 用 80ms 轮询 GetAsyncKeyState（不装全局鼠标钩子，零依赖、无钩子
        # 生命周期问题）；QMenu / 托盘菜单等 popup 打开时跳过，避免「点菜单
        # 项时先把面板收掉」。
        self._last_outside_hide = 0.0
        self._last_cursor_pos = None
        self._outside_timer = QTimer(self)
        self._outside_timer.setInterval(80)
        self._outside_timer.timeout.connect(self._check_outside_click)

        self._build_ui()
        self.apply_theme()

        # 任务 3：任务栏 / 窗口图标取自 Win11 自带蓝牙耳机字形（运行时生成）。
        self._apply_taskbar_icon()

        # 任务 C（v3.11）：**已删除全部悬停 / 启发式自动弹出**（TaskbarWatcher）。
        # 唯一自动触发入口 = 点击托盘图标（见 ui/tray.py `_on_activated`）；
        # Ctrl+Alt+V 热键为显式人工操作。每次 show/hide 由 log_panel_event
        # 记录触发来源（%LOCALAPPDATA%\VivoPodsCC\taskbar.log）。

        # 失焦自动隐藏
        self._defer_timer = QTimer(self)
        self._defer_timer.setSingleShot(True)
        self._defer_timer.setInterval(220)
        self._defer_timer.timeout.connect(self._maybe_hide)

        # 查找耳机响铃自动停止
        self._find_timer = QTimer(self)
        self._find_timer.setSingleShot(True)
        self._find_timer.setInterval(20_000)
        self._find_timer.timeout.connect(lambda: self._stop_find())

        # 状态
        self._connected = False
        self._set_connected_ui(False)
        self._refresh_case_display()   # 重启后仍显示上次记忆值 + 更新时间

        self._wire_controller()

    # ------------------------------------------------------------------ #
    # UI 构建
    # ------------------------------------------------------------------ #
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        self.root = QFrame()
        self.root.setObjectName("root")
        outer.addWidget(self.root)

        root_lay = QVBoxLayout(self.root)
        root_lay.setContentsMargins(12, 10, 12, 12)
        root_lay.setSpacing(8)

        # ---- 标题栏 ----
        title = QHBoxLayout()
        title.setSpacing(8)
        self._title_lay = title
        # 关于页要让「关于」在面板内**真正居中**：常态是 [图标][标题/状态]
        # [4 个按钮]，进入关于页后图标与两行状态隐藏、按钮只剩 ✕，此时单纯
        # 把文字居中会因右侧按钮宽度而整体偏左。这里塞一个与 ✕ 等宽的透明
        # 占位（常态宽度 0、隐藏），返回主页面时再收回去。
        self._about_pad = QWidget(self.root)
        self._about_pad.setFixedWidth(0)
        self._about_pad.hide()
        title.addWidget(self._about_pad)
        self.head_glyph = PodsPhoto(self.pal, 20)
        title.addWidget(self.head_glyph)
        title_col = QVBoxLayout()
        title_col.setSpacing(0)
        # v3.18：标题 / 状态用 ElideLabel —— 蓝牙名可能很长（「world唯一的20_Pura
        # 70 Pro」等），普通 QLabel 的 minimumSizeHint 等于全文宽度，会把面板顶宽
        # 标题：放不下时先剥掉 "HUAWEI " / "HONOR " 前缀（→ "FreeBuds Pro 5"），
        # 还放不下才省略。这样 372 宽度下单行就能显示完整型号，标题栏高度固定，
        # 不会因为华为长型号名多占一行而挤掉多设备列表。
        self.name_lab = ElideLabel(
            "耳机", mode=Qt.ElideRight,
            short_prefixes=("HUAWEI ", "HONOR ", "Huawei ", "Honor ",
                            "OPPO ", "OnePlus ", "realme "))
        self.name_lab.setObjectName("title")
        title_col.addWidget(self.name_lab)
        # 佩戴状态：移到标题下方（任务 B），折叠 / 展开态都可见
        self.wear_lab = ElideLabel("佩戴状态未知")
        self.wear_lab.setObjectName("footnote")
        title_col.addWidget(self.wear_lab)
        self.fw_lab = ElideLabel("未连接")
        self.fw_lab.setObjectName("subtitle")
        title_col.addWidget(self.fw_lab)
        title.addLayout(title_col, 1)

        self.expand_btn = IconButton("chevron_up", self.pal, "收起面板")
        self.expand_btn.clicked.connect(self.toggle_collapsed)
        self.pin_btn = IconButton("pin", self.pal, "固定浮窗（不随失焦收起）")
        self.pin_btn.setCheckable(True)
        self.pin_btn.clicked.connect(self._toggle_pin)
        self.menu_btn = IconButton("settings", self.pal, "设置")
        self.menu_btn.clicked.connect(self._show_menu)
        self.close_btn = IconButton("close", self.pal, "收起")
        self.close_btn.clicked.connect(self._on_close_clicked)
        title.addWidget(self.expand_btn)
        title.addWidget(self.pin_btn)
        title.addWidget(self.menu_btn)
        title.addWidget(self.close_btn)
        root_lay.addLayout(title)

        # ---- 未连接卡片 ----
        self.disconnect_card = QFrame()
        self.disconnect_card.setObjectName("card")
        dl = QVBoxLayout(self.disconnect_card)
        dl.setContentsMargins(14, 16, 14, 14)
        dl.setSpacing(8)
        # v3.42：不再给整个 layout 设 AlignCenter —— 已配对列表要通栏拉满；
        # 图片 / 按钮各自用 alignment 居中，视觉与原版一致。
        # 首尾 stretch：卡片占满面板剩余高度，内容整体垂直居中（不再堆在顶部）。
        dl.addStretch(1)
        # 任务 B（v3.10）：PodsPhoto 内部已按 PODS_PHOTO_SCALE(1.2) 放大，
        # 此处不再硬设尺寸，避免把放大后的按钮又压回去。
        self.disconnect_photo = PodsPhoto(self.pal, 44)
        dl.addWidget(self.disconnect_photo, alignment=Qt.AlignCenter)
        tip = QLabel("未连接到耳机")
        tip.setAlignment(Qt.AlignCenter)
        f = QFont(); f.setPointSize(11); f.setWeight(QFont.DemiBold)
        tip.setFont(f)
        dl.addWidget(tip)

        # ---- 已配对设备（v3.42）：像 Win11 控制中心那样列出来，一点就连 ----
        self.pair_header = QWidget(self.disconnect_card)
        ph = QHBoxLayout(self.pair_header)
        ph.setContentsMargins(2, 4, 2, 0)
        ph.setSpacing(4)
        self.pair_title = section_label("已配对设备")
        ph.addWidget(self.pair_title, 1)
        self.pair_count = QLabel("")
        self.pair_count.setObjectName("footnote")
        ph.addWidget(self.pair_count)
        self.pair_refresh = IconButton("refresh", self.pal, "重新扫描已配对设备",
                                       size=22)
        self.pair_refresh.clicked.connect(lambda: self.refresh_pairs(True))
        ph.addWidget(self.pair_refresh)
        dl.addWidget(self.pair_header)

        self.pair_list = PairedList(self.pal, self.disconnect_card)
        self.pair_list.connect_requested.connect(self._pair_connect)
        dl.addWidget(self.pair_list)

        self.connect_btn = QPushButton("选择耳机（vivo / 华为 / OPPO）")
        self.connect_btn.setObjectName("accent")
        self.connect_btn.setCursor(Qt.PointingHandCursor)
        self.connect_btn.clicked.connect(self._choose_device)
        dl.addWidget(self.connect_btn, alignment=Qt.AlignHCenter)
        # 列表非空时它退居次要位置：主操作已经是列表里的「连接」，
        # 这个按钮只负责「列表里没有的那台」和演示模式入口。
        self.manual_btn = QPushButton("扫描其他设备…")
        self.manual_btn.setObjectName("devAction")
        self.manual_btn.setCursor(Qt.PointingHandCursor)
        self.manual_btn.clicked.connect(self._choose_device)
        self.manual_btn.setVisible(False)
        dl.addWidget(self.manual_btn, alignment=Qt.AlignHCenter)
        # 自动识别提示（v3.17）：耳机已连上电脑但还没接管时，直接告诉用户
        self.detect_lab = QLabel("")
        self.detect_lab.setObjectName("footnote")
        self.detect_lab.setWordWrap(True)
        # 防止超长设备名把未连接卡片（进而整个面板）顶宽
        self.detect_lab.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.detect_lab.setAlignment(Qt.AlignCenter)
        self.detect_lab.setVisible(False)
        dl.addWidget(self.detect_lab)
        self.error_lab = QLabel("")
        self.error_lab.setObjectName("subtitle")
        self.error_lab.setWordWrap(True)
        self.error_lab.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.error_lab.setAlignment(Qt.AlignCenter)
        dl.addWidget(self.error_lab)
        dl.addStretch(1)
        root_lay.addWidget(self.disconnect_card)

        # ---- 连接后内容（可滚动） ----
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        body = QWidget()
        self.body_lay = QVBoxLayout(body)
        self.body_lay.setContentsMargins(0, 0, 0, 0)
        self.body_lay.setSpacing(8)

        # 电量
        self.batt_label = section_label("电量")
        self.body_lay.addWidget(self.batt_label)
        batt = QHBoxLayout()
        batt.setSpacing(8)
        # 任务 4：左耳 / 右耳用耳机剪影（右耳镜像），充电盒用电池图标；
        # 任务 1：三格均带「对齐行」，小字行（上次更新）在对齐行之后。
        self.bt_l = BatteryPill(self.pal, "左耳", kind="bud_left")
        self.bt_r = BatteryPill(self.pal, "右耳", kind="bud_right")
        self.bt_c = BatteryPill(self.pal, "充电盒", kind="case")
        for b in (self.bt_l, self.bt_r, self.bt_c):
            batt.addWidget(b)
        self.body_lay.addLayout(batt)

        # ---- 折叠态专用：紧凑版三档降噪快捷切换（任务 5）----
        self.collapsed_noise_seg = Segmented(self.pal, [
            (int(vp.NoiseMode.ANC), "anc", "降噪"),
            (int(vp.NoiseMode.OFF), "off", "关闭"),
            (int(vp.NoiseMode.TRANSPARENCY), "trans", "通透"),
        ], compact=True)
        self.collapsed_noise_seg.changed.connect(self.ctrl.set_noise)
        self.collapsed_noise_seg.setVisible(False)
        self.body_lay.addWidget(self.collapsed_noise_seg)

        # 出声模式（任务 2：与「多设备连接」位置对换，现排在前面）
        self.noise_label = section_label("出声模式")
        self.body_lay.addWidget(self.noise_label)
        self.noise_seg = Segmented(self.pal, [
            (int(vp.NoiseMode.ANC), "anc", "降噪"),
            (int(vp.NoiseMode.OFF), "off", "关闭"),
            (int(vp.NoiseMode.TRANSPARENCY), "trans", "通透"),
        ])
        self.noise_seg.changed.connect(self.ctrl.set_noise)
        # 降噪强度小角 —— 只有选中「降噪」且耳机确实支持分档时出现。
        # v3.46：挂进「降噪」段按钮内部右端（v3.45 挂整排右侧，看着像
        # 「整个出声模式」的箭头，位置不对）。
        self.level_btn = LevelButton(self.pal)
        self.level_btn.setVisible(False)
        self.level_btn.setToolTip("降噪档位")
        self.level_btn.clicked.connect(self._show_level_menu)
        self.noise_seg.set_inner_widget(int(vp.NoiseMode.ANC), self.level_btn)
        self.body_lay.addWidget(self.noise_seg)

        # 多设备连接（双连主机）：仅在展开态显示（任务 5 把它从折叠态移除）
        # 任务 D：标题右侧加区级「实验」角标；行内按钮不再带「·实验」
        # 任务 2：已与「出声模式」位置对换，现排在出声模式之后
        self.multi_label = QWidget()
        mh = QHBoxLayout(self.multi_label)
        mh.setContentsMargins(0, 0, 0, 0)
        mh.setSpacing(6)
        mh.addWidget(section_label("多设备连接"))
        self.multi_badge = QLabel("实验")
        self.multi_badge.setObjectName("badge")
        mh.addWidget(self.multi_badge)
        mh.addStretch(1)
        self.body_lay.addWidget(self.multi_label)
        self.multi_box = QWidget()
        self.multi_lay = QVBoxLayout(self.multi_box)
        self.multi_lay.setContentsMargins(0, 0, 0, 0)
        self.multi_lay.setSpacing(4)
        self.multi_empty = QLabel("等待耳机上报…")
        self.multi_empty.setObjectName("subtitle")
        self.multi_lay.addWidget(self.multi_empty)
        self.body_lay.addWidget(self.multi_box)

        # 空间音频
        self.spatial_row = ControlRow(
            self.pal, "spatial", "空间音频", "3D 全景声（头部固定）", badge="实验"
        )
        self.spatial_switch = ToggleSwitch(self.pal)
        self.spatial_switch.toggled.connect(self._on_spatial)
        self.spatial_row.add_right(self.spatial_switch)
        self.body_lay.addWidget(self.spatial_row)

        # 低延迟游戏
        self.game_row = ControlRow(
            self.pal, "game", "低延迟游戏", "缩短音频延迟", badge="实验"
        )
        self.game_switch = ToggleSwitch(self.pal)
        self.game_switch.toggled.connect(self.ctrl.set_game)
        self.game_row.add_right(self.game_switch)
        self.body_lay.addWidget(self.game_row)

        # EQ（FlowLayout 自动换行）
        # v3.17：chip 不再写死 vivo 的 5 档 —— 华为各型号内置预设不同
        # （FreeBuds Pro 5 / FreeClip 2 的编号与名称都不一样），连接后按
        # `ctrl.eq_options` 重建（见 _rebuild_eq_chips）。
        self.eq_label = section_label("音效（EQ）")
        self.body_lay.addWidget(self.eq_label)
        eq_box = QWidget()
        self.eq_box = eq_box
        self.eq_flow = FlowLayout(eq_box, margin=0, hspace=6, vspace=6)
        self.eq_group = QButtonGroup(self)
        self.eq_group.setExclusive(True)
        self.eq_buttons: list[QPushButton] = []
        self._eq_signature: tuple = ()
        self._rebuild_eq_chips(self._eq_options(), force=True)
        self.body_lay.addWidget(eq_box)

        # 查找耳机
        self.find_btn = QPushButton("查找耳机（响铃）")
        self.find_btn.setObjectName("ghost")
        self.find_btn.setCheckable(True)
        self.find_btn.setCursor(Qt.PointingHandCursor)
        self.find_btn.toggled.connect(self._on_find)
        self.body_lay.addWidget(self.find_btn)

        self.body_lay.addStretch(1)
        self.scroll.setWidget(body)
        root_lay.addWidget(self.scroll, 1)
        self.scroll.hide()

        # ---- 底部信息行（固件版本；佩戴状态已移到标题下方，任务 B） ----
        self.footer = QWidget()
        fl = QHBoxLayout(self.footer)
        fl.setContentsMargins(2, 0, 2, 0)
        fl.setSpacing(8)
        self.fw_version_lab = ElideLabel("", mode=Qt.ElideMiddle)
        self.fw_version_lab.setObjectName("footnote")
        self.fw_version_lab.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        # 注意：ElideLabel 的水平策略是 Ignored（不参与撑宽），必须给它
        # stretch=1 才会拿到剩余宽度；若用 addStretch + addWidget，它会被压成 0 宽。
        fl.addWidget(self.fw_version_lab, 1)
        root_lay.addWidget(self.footer)
        self.footer.hide()

        # ---- 轻提示（v3.18）----
        # 放在**底部状态条**（scroll 与 footer 之间）：
        #  * 早期版本写进标题栏 fw_lab，一句「已下发双连命令…」就把 header 的
        #    minimumSizeHint 从 347 顶到 436，Qt 只能把整窗撑到 476 且不再缩回
        #    → 表现就是「点一下连接，整个 UI 突然变大」；
        #  * 纯浮层（绝对定位）虽然不撑宽，但会盖住多设备列表最后一行。
        # 状态条占布局、显示时挤压 scroll 高度，不遮挡任何内容。
        self.toast_lab = QLabel("", self.root)
        self.toast_lab.setObjectName("toast")
        self.toast_lab.setWordWrap(True)
        self.toast_lab.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.toast_lab.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.toast_lab.hide()
        # 插在 footer **之前**（footer 始终是面板最底一行）
        root_lay.insertWidget(root_lay.indexOf(self.footer), self.toast_lab)
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.setInterval(2600)
        self._toast_timer.timeout.connect(self._hide_toast)

        # ---- 「关于」二级页面（v3.19）----
        self.about_page = self._build_about_page()
        root_lay.addWidget(self.about_page, 1)
        self.about_page.hide()
        self._about_open = False

    # ------------------------------------------------------------------ #
    # 「关于」二级页面（v3.19）
    # ------------------------------------------------------------------ #
    def _build_about_page(self) -> QWidget:
        """面板内的第二级页面（不是弹窗）：显示软件版本与作者。

        为什么不用 QDialog：浮窗在失去激活时会自动收起（`_maybe_hide`），
        一个独立对话框一拿焦点，面板就没了。做成面板内页面既能避免这个问题，
        也和 Win11 控制中心的「页面切换」观感一致。
        """
        page = QWidget()
        page.setObjectName("aboutPage")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(6)
        self.about_back_btn = QPushButton("← 返回")
        self.about_back_btn.setObjectName("ghost")
        self.about_back_btn.setCursor(Qt.PointingHandCursor)
        self.about_back_btn.clicked.connect(self.hide_about)
        top.addWidget(self.about_back_btn)
        top.addStretch(1)
        lay.addLayout(top)

        lay.addStretch(1)
        # 用矢量耳机图标（跟随主题色）：pods.png 是白底照片，放大到 56px
        # 会在深色面板上出现一块白方块
        self.about_icon = AppIconPhoto(self.pal, 128)
        lay.addWidget(self.about_icon, alignment=Qt.AlignCenter)

        name = QLabel(APP_NAME)
        name.setObjectName("aboutTitle")
        name.setAlignment(Qt.AlignCenter)
        lay.addWidget(name)

        lay.addSpacing(6)
        # 第一行 / 第二行：按需求原样显示
        self.about_version_lab = QLabel(version_text())
        self.about_version_lab.setObjectName("subtitle")
        self.about_version_lab.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.about_version_lab)

        self.about_author_lab = QLabel(author_text())
        self.about_author_lab.setObjectName("subtitle")
        self.about_author_lab.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.about_author_lab)
        lay.addStretch(1)
        return page

    def show_about(self) -> None:
        """切到「关于」页面（隐藏电量 / 多设备等内容，只留标题栏 + 返回）。"""
        if getattr(self, "_about_open", False):
            return
        if self.collapsed:
            self._apply_collapsed(False)
        self._about_open = True
        self._hide_toast()
        self.disconnect_card.setVisible(False)
        self.scroll.setVisible(False)
        self.footer.setVisible(False)
        self.about_page.setVisible(True)
        self.name_lab.setText("关于")
        # 关于页只保留「关于」两个字：图标与「佩戴状态 / 连接状态」两行都隐藏
        # （**只改可见性、不改文案**，返回时原样显示，不会出现 v3.19 的残留问题）
        self.head_glyph.setVisible(False)
        self.wear_lab.setVisible(False)
        self.fw_lab.setVisible(False)
        # 居中：标题列撑满可用宽度 + 文本居中，再用左侧占位抵消右侧 ✕ 的宽度
        self.name_lab.setAlignment(Qt.AlignCenter)
        pad = self.close_btn.sizeHint().width() + self._title_lay.spacing()
        self._about_pad.setFixedWidth(max(0, pad))
        self._about_pad.setVisible(True)
        self._center_about_title()
        QTimer.singleShot(0, self._center_about_title)
        # 关于页不需要「折叠 / 固定 / 设置」这三个按钮，避免出现非法状态
        for btn in (self.expand_btn, self.pin_btn, self.menu_btn):
            btn.setVisible(False)
        self._fit_window(animate=False)

    def _center_about_title(self) -> None:
        """把「关于」精确摆到面板水平中央。

        为什么不用固定像素：左侧占位若按 `✕` 的 `sizeHint` 算，会和它的实际
        几何差几个像素（实测 6px），高 DPI 缩放下差得更多。这里直接按当前
        几何迭代校正：标题中心偏离目标就调整占位宽度，最多 4 轮、亚像素收敛。
        """
        if not getattr(self, "_about_open", False) or not self.isVisible():
            return
        target = self.root.width() / 2.0
        for _ in range(4):
            top_left = self.name_lab.mapTo(
                self.root, self.name_lab.rect().topLeft())
            center = top_left.x() + self.name_lab.width() / 2.0
            delta = target - center
            if abs(delta) < 0.6:
                break
            self._about_pad.setFixedWidth(
                max(0, self._about_pad.width() + int(round(2 * delta))))
            self._title_lay.activate()

    def hide_about(self) -> None:
        """从「关于」返回主页面（按当前连接状态恢复）。"""
        if not getattr(self, "_about_open", False):
            return
        self._about_open = False
        self.about_page.setVisible(False)
        # 先把标题区恢复成主页面形态（图标 + 两行状态 + 左对齐），
        # 再让 _set_connected_ui / 状态信号去填文案
        self._about_pad.setFixedWidth(0)
        self._about_pad.setVisible(False)
        self.head_glyph.setVisible(True)
        self.wear_lab.setVisible(True)
        self.fw_lab.setVisible(True)
        self.name_lab.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.pin_btn.setVisible(True)
        self.menu_btn.setVisible(True)
        self._set_connected_ui(self._connected)
        if self._connected and self.ctrl.device:
            self.name_lab.setText(self.ctrl.device.name)
            self._apply_feature_visibility()
        self._fit_window(animate=False)

    # ------------------------------------------------------------------ #
    # 主题
    # ------------------------------------------------------------------ #
    def apply_theme(self) -> None:
        self.pal = DARK if self.dark else LIGHT
        self.setStyleSheet(qss(self.pal))
        for w in self.findChildren(Glyph):
            w.recolor(self.pal)
        for w in self.findChildren(AppIconPhoto):
            w.recolor(self.pal)
        for w in self.findChildren(PodsPhoto):
            w.recolor(self.pal)
        for w in self.findChildren(IconButton):
            w.recolor(self.pal)
        # 任务 5：暗色下标题栏右侧 4 个操作按钮图标置白（浅色保持现状）
        title_btn_color = "#FFFFFF" if self.dark else None
        for b in (self.expand_btn, self.pin_btn, self.menu_btn,
                  self.close_btn):
            b.set_icon_color(title_btn_color)
        for b in (self.bt_l, self.bt_r, self.bt_c):
            b.recolor(self.pal)
        self.spatial_switch.palette_changed(self.pal)
        self.game_switch.palette_changed(self.pal)
        # 任务 C2：主题切换时同步托盘成对剪影颜色
        cb = getattr(self, "tray_icon_callback", None)
        if callable(cb):
            try:
                cb(self.dark)
            except Exception:
                pass
        if IS_WINDOWS and self.isVisible():
            apply_acrylic(self, self.dark)
        self.settings.setValue("dark", self.dark)

    def toggle_theme(self) -> None:
        self.dark = not self.dark
        self.apply_theme()

    # ------------------------------------------------------------------ #
    # 任务栏常驻（任务 2）
    # ------------------------------------------------------------------ #
    def _apply_window_flags(self) -> None:
        """设置窗口标志（v3.11：**不进任务栏**）。

        任务 C 要求面板窗口不要有自己的任务栏按钮：`Qt.Tool` 映射成
        `WS_EX_TOOLWINDOW`，Windows 便不会给它任务栏按钮 → 任务栏 / Alt-Tab
        都看不到它，只剩**托盘图标**这一个入口。无边框 + 置顶保持不变。

        ⚠️ 已**移除** v3.9 的 `WS_EX_APPWINDOW` / EXSTYLE 提升：那条现在与
        「不要窗口按钮」的新要求相反。`apply_taskbar_exstyle` 仍保留在
        `ui/taskbar.py`（供需要时手动调用），但本窗口默认**不再调用**。
        """
        flags = (Qt.Window | Qt.FramelessWindowHint
                 | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setWindowFlags(flags)

    def moveEvent(self, e) -> None:
        """面板被拖动 / 滑入滑出时，档位弹窗跟着锚点走。

        弹窗是独立顶层窗口（Qt.Tool），不会自动跟随父窗口；面板的展开动画
        就是逐帧 `move()`，所以这里必须重算位置，否则弹窗会滞留原地。
        """
        pop = getattr(self, "_level_popup", None)
        if pop is not None and pop.isVisible() and pop.is_open:
            pop.reposition()
        super().moveEvent(e)

    def hideEvent(self, e) -> None:
        self._dismiss_level_popup()
        super().hideEvent(e)

    def _dismiss_level_popup(self) -> None:
        pop = getattr(self, "_level_popup", None)
        if pop is not None and pop.isVisible():
            pop.close()
        btn = getattr(self, "level_btn", None)
        if btn is not None:
            btn.set_open(False, animate=False)

    def _apply_taskbar_icon(self) -> None:
        """任务 3：运行时生成任务栏 / 窗口图标（Win11 自带蓝牙耳机字形）。

        - 优先系统字形（Segoe Fluent Icons / Segoe MDL2 Assets），
          字体缺失时回退工程内矢量图标，绝不空白；
        - 尽量把 .ico 写到 assets/pods.ico（失败忽略）；
        - 浅色主题用深色图标，深色主题用白色图标。
        """
        try:
            color = "#1A1A1A" if not self.dark else "#FFFFFF"
            icon = build_taskbar_icon(color)
            self.setWindowIcon(icon)
            if IS_WINDOWS:
                write_ico(os.path.join(os.path.dirname(os.path.dirname(__file__)),
                                       "assets", "app.ico"), color)
        except Exception:
            pass  # 图标失败不影响主流程


    # ------------------------------------------------------------------ #
    # 控制器信号
    # ------------------------------------------------------------------ #
    def _wire_controller(self) -> None:
        c = self.ctrl
        c.connected.connect(self._on_connected)
        c.status.connect(self._on_status)
        c.battery.connect(self._on_battery)
        c.noise_mode.connect(self._on_noise_mode)
        _lv = getattr(c, "noise_level", None)
        if _lv is not None:
            _lv.connect(self._on_noise_level)
        c.spatial.connect(self._on_spatial_state)
        c.game_mode.connect(self._on_game_state)
        c.eq_mode.connect(self._on_eq_state)
        c.wear.connect(self._on_wear)
        c.firmware.connect(self._on_firmware)
        c.multipoint.connect(self._on_multipoint)
        c.error.connect(self._on_error)

    def _on_status(self, text: str) -> None:
        """状态栏文案。

        控制器的 `已连接 · <型号>` 会把型号重复一遍（标题栏已有），而标题列
        宽度有限（右侧有 4 个图标按钮），长型号会被省略成
        「已连接 · HUAWEI Free…」。这里直接收敛成「已连接」。
        """
        t = (text or "").strip()
        if t.startswith("已连接"):
            t = "已连接"
        self.fw_lab.setText(t)

    #: 型号 → 实物照片（assets 相对路径）；未列出的用默认 pods.png
    #: v3.41：新增 OPPO Enco X4 与华为 FreeBuds 5 Pro 的实拍图。只认这两款，
    #: 别的型号（含同系列 X4 Ultra / FreeBuds Pro 5）一律回落到默认图，
    #: 避免拿错型号的图误导用户。
    DEVICE_PHOTOS = {
        "huawei freeclip 2": "assets/freeclip2.png",
        "freeclip 2": "assets/freeclip2.png",
        "oppo enco x4": "assets/oppo_enco_x4.png",
        # 华为这一款官方名是 FreeBuds Pro 5，用户常写作 FreeBuds 5 Pro；
        # 两种写法都指向同一张图，免得设备名差一个词序就不换图。
        "freebuds pro 5": "assets/freebuds5pro.png",
        "freebuds 5 pro": "assets/freebuds5pro.png",
        # v3.43：vivo TWS 5 官方产品图（白底），vivo 全系都用它顶掉默认图。
        "vivo tws 5": "assets/vivo_tws5.png",
    }

    #: 品牌 → 照片：型号表没命中时按品牌回落。
    #: vivo 与 iQOO 同属一家、TWS 造型与配色统一（3 / 4 / 5 代同模），
    #: 两个品牌名都指向 TWS 5 这张官方图 —— 用户要求「iQOO、vivo 都用」。
    BRAND_PHOTOS = {
        "vivo": "assets/vivo_tws5.png",
        "iqoo": "assets/vivo_tws5.png",
    }

    @staticmethod
    def _hit(name: str, key: str) -> bool:
        """key 以「独立词」形式出现在 name 里才算命中。

        品牌词只做 `in` 判断会把 "forvivo" / "vivoix" 这类含子串的杂名
        也算成 vivo 设备，所以前后都得是非字母数字。
        """
        idx = 0
        while True:
            i = name.find(key, idx)
            if i < 0:
                return False
            before = name[i - 1] if i > 0 else " "
            j = i + len(key)
            after = name[j] if j < len(name) else " "
            if not (before.isalnum() or before in "-_") and \
                    not (after.isalnum() or after in "-_"):
                return True
            idx = i + 1

    @classmethod
    def photo_for(cls, name: str) -> Optional[str]:
        n = (name or "").strip().lower()
        # 演示模式的设备名带「（演示）」后缀，不影响型号判定
        for tail in ("（演示）", "(演示)", "（demo）", "(demo)"):
            if n.endswith(tail):
                n = n[: -len(tail)].strip()
        # 左右耳后缀（"OPPO Enco X4 (L)"）不影响型号判定
        for suffix in ("(l)", "(r)", "(left)", "(right)"):
            if n.endswith(suffix):
                n = n[: -len(suffix)].strip()
                break
        # 连写（"TWS5"）拆成词，否则型号表里的空格写法命中不了。
        # 只拆「字母+数字」，不拆「数字+字母」——后者会把 TWS 5i 拆成
        # "tws 5 i"，反而误命中 TWS 5。
        forms = [n]
        split = re.sub(r"([a-z])(\d)", r"\1 \2", n)
        if split != n:
            forms.append(split)
        # 型号表沿用 v3.41 的严格语义（整名相等或以型号结尾）：
        # "OPPO Enco X4 Ultra" 不能因为开头含 "OPPO Enco X4" 就被套上 X4 的图。
        for form in forms:
            for key, rel in cls.DEVICE_PHOTOS.items():
                if form == key or form.endswith(key):
                    return rel
        # 品牌表才按「独立词」匹配：vivo 出现在名字里就算 vivo 的设备，
        # "vivo TWS 5 Hi-Fi" 这种带配置后缀的写法也能命中。
        for form in forms:
            for brand, rel in cls.BRAND_PHOTOS.items():
                if cls._hit(form, brand):
                    return rel
        return None

    def _apply_device_photo(self, name: Optional[str]) -> None:
        """按当前型号切换实物照片（FreeClip 2 用自己的图，其它用默认）。"""
        rel = self.photo_for(name or "")
        try:
            self.head_glyph.set_photo(rel)
            self.disconnect_photo.set_photo(rel)
        except Exception:
            pass

    def _on_connected(self, ok: bool) -> None:
        if getattr(self, "_about_open", False):
            if not ok:
                self.hide_about()   # 断开时退回主页面（否则会停在关于页）
            return
        self._connected = ok
        self._set_connected_ui(ok)
        if ok and self.ctrl.device:
            self.name_lab.setText(self.ctrl.device.name)
            # v3.29：下面每一步都各自兜异常。以前任何一步抛错（换图失败、
            # 重建 EQ chip 失败…）都会把 `_apply_feature_visibility()` 一起
            # 跳过，结果是「已连接、电量正常，但出声模式 / 空间音频 / 多设备
            # 全都不出现」，看起来就像该型号不支持 —— 而且 v3.28 起异常被
            # excepthook 吞掉，只写日志不退出，极难发现。
            for step in (
                lambda: self._apply_device_photo(self.ctrl.device.name),
                # 不同品牌 / 型号的 EQ 预设不同：连上后再按当前设备重建 chip
                lambda: self._rebuild_eq_chips(self._eq_options()),
                self._apply_feature_visibility,
                self._refresh_case_display,
            ):
                try:
                    step()
                except Exception as exc:  # noqa: BLE001 - UI 局部失败不拖垮整块
                    self._log_ui_failure(exc)
        else:
            # 断开：这一台的降噪「亲口确认」不能带到下一台
            self._noise_seen = False
            # 恢复默认照片（下次连接时再按型号切换）
            self._apply_device_photo("")
            # 清掉推导用的缓存，避免下次连上别的耳机时沿用旧的在盒状态
            self._buds_bat = (UNKNOWN, False, UNKNOWN, False)
            self._buds_wear = ("unknown", "unknown")

    @staticmethod
    def _log_ui_failure(exc: BaseException) -> None:
        """把 UI 局部失败写进 runtime.log（不打扰用户，但事后可查）。"""
        FlyoutWindow._log_ui_failure_note(f"面板刷新失败：{type(exc).__name__}: {exc}")

    @staticmethod
    def _log_ui_failure_note(text: str) -> None:
        try:
            from .keepalive import log_runtime
            log_runtime(text)
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    # 音效（EQ）选项：按当前设备动态生成
    # ------------------------------------------------------------------ #
    def _eq_options(self) -> list:
        """当前设备可用的 (code, 名称)。

        `PodsHub` 会按品牌给出（vivo 5 档 / 华为 4 档）；如果传入的是裸的
        vivo 控制器（老测试 / 兼容路径），退回协议里的固定表。
        """
        opts = getattr(self.ctrl, "eq_options", None)
        if opts is not None:
            try:
                return list(opts)
            except TypeError:
                return []
        return sorted(vp.AUDIO_EFFECT_CODES.items())

    def _rebuild_eq_chips(self, options: list, force: bool = False) -> None:
        """重建 EQ chip（只在实际选项变化时动，避免每次连接都闪一下）。"""
        signature = tuple(options)
        if not force and signature == self._eq_signature:
            return
        self._eq_signature = signature

        while self.eq_flow.count():
            item = self.eq_flow.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        for btn in list(self.eq_group.buttons()):
            self.eq_group.removeButton(btn)
        self.eq_buttons = []

        for code, name in options:
            chip = QPushButton(name)
            chip.setObjectName("chip")
            chip.setCheckable(True)
            chip.setCursor(Qt.PointingHandCursor)
            chip.clicked.connect(lambda _=False, c=code: self.ctrl.set_eq(c))
            self.eq_group.addButton(chip, int(code))
            self.eq_buttons.append(chip)
            self.eq_flow.addWidget(chip)
        self.eq_box.setVisible(bool(options) and not self.collapsed)
        self.eq_label.setVisible(bool(options) and not self.collapsed)

    def _apply_feature_visibility(self) -> None:
        """按型号能力矩阵 + 当前折叠状态决定各分区显隐。

        v3.17：能力矩阵来自当前品牌（vivo 用 tws_config 矩阵、华为用上游
        handler 推导），因此这里不写死任何「vivo 才有」的假设：
          * 华为 FreeClip 2 没有 ANC → `noise` 不成立 → 降噪分段自动隐藏；
          * 华为侧没有查找耳机 handler → `find` 不成立 → 查找按钮隐藏；
          * 无空间音频 → `spatial` 不成立 → 整行隐藏。

        v3.29：矩阵只是「按名字」的预判，两处改为以实测为准 / 更严格：
          * 降噪 —— 只要耳机回报过 0x8230（`_noise_seen`），即使矩阵说没有
            也显示（vivo TWS 3e 名字带后缀、被改名时矩阵会认不出）；
          * 多设备 —— 用 `visible("dual")` 而不是 `has("dual")`，型号把双连
            标成「强制常开」（TWS 3e）时不显示这个永远填不满的分区。
        """
        fs = self.ctrl.features
        expanded = not self.collapsed
        has_eq = bool(self._eq_options())
        # v3.29：矩阵说没有、但耳机回报过 mode ⇒ 以耳机为准（TWS 3e 这类
        # 名字匹配不上的情况不再被矩阵挡掉）。只对 vivo 链路做这个兜底：
        # 华为的 ANC 能力来自驱动 handler 表，演示 / 未知型号也可能吐出
        # 一条默认 mode，按它补分区会把 FreeClip 2 这类无 ANC 的机型带错。
        has_noise = fs.visible("noise") or self._noise_confirmed()
        # v3.29：双连「强制常开」的型号（TWS 3e）不显示多设备分区 ——
        # 耳机不实现 0x0249 / 0x014C，面板只会永远停在一句「等待耳机上报…」
        has_dual = fs.visible("dual")
        # 折叠态：电量胶囊改紧凑，并隐掉「电量」分区标题以省空间（任务 B）
        for pill in (self.bt_l, self.bt_r, self.bt_c):
            pill.set_compact(not expanded)
        self.batt_label.setVisible(expanded)
        # 折叠态让内容与窗口底边留一点呼吸空间
        self.body_lay.setContentsMargins(0, 0, 0, 0 if expanded else 4)
        # 展开态：原有布局
        # 分区标题跟随能力位：没有 ANC 的型号（华为 FreeClip 2 等）连标题一起隐藏，
        # 否则会留下一个空标题
        self.noise_label.setVisible(expanded and has_noise)
        self.noise_seg.setVisible(expanded and has_noise)
        self._sync_level_btn()
        self.spatial_row.setVisible(expanded and fs.visible("spatial"))
        self.game_row.setVisible(expanded and fs.visible("game"))
        self.eq_label.setVisible(expanded and has_eq)
        self.eq_box.setVisible(expanded and has_eq)
        self.find_btn.setVisible(expanded and fs.has("find"))
        # 多设备列表：移到展开态（任务 5）；折叠态不再显示
        self.multi_label.setVisible(expanded and has_dual)
        self.multi_box.setVisible(expanded and has_dual)
        # 华为的双连是上游正式能力，不是实验命令 → 不显示「实验」角标
        self.multi_badge.setVisible(
            bool(getattr(self.ctrl, "multipoint_experimental", True)))
        # 折叠态：只保留电量 + 紧凑降噪切换（保留 fs.visible("noise") 门控）
        self.collapsed_noise_seg.setVisible(
            (not expanded) and has_noise)
        self.footer.setVisible(expanded)

    def _set_connected_ui(self, ok: bool) -> None:
        self.disconnect_card.setVisible(not ok)
        self.scroll.setVisible(ok)
        self.expand_btn.setVisible(ok)
        if not ok:
            self.name_lab.setText("耳机")
            self.fw_lab.setText("未连接")
            self._clear_multipoint()
            # v3.42：断开后刷新「已配对设备」列表（延后一拍，避免在信号
            # 回调里同步枚举蓝牙设备 —— 华为侧首次还会拉起 vendored 驱动）
            QTimer.singleShot(0, self.refresh_pairs)
        try:
            self.detect_lab.setVisible(bool(self.detect_lab.text()) and not ok)
        except Exception:
            pass
        self._apply_collapsed(self.collapsed)

    # ------------------------------------------------------------------ #
    # 已配对设备列表（v3.42）
    # ------------------------------------------------------------------ #
    def refresh_pairs(self, deep: bool = True) -> None:
        """重扫已配对设备；`deep=False` 时只同步「现在连没连」。

        列表内容是「已配对 + 受支持」的交集（见 `pods/paired.py`），
        所以这里列出来的每一台，点下去都真的能控 —— 不会出现手机、鼠标。
        """
        if self._connected:
            return
        if not deep:
            self.pair_list.update_live(paired_mod.connected_macs())
            return
        try:
            self._pairs = paired_mod.collect(self.ctrl)
        except Exception as exc:
            self._pairs = []
            try:
                log(f"已配对设备枚举失败：{exc}")
            except Exception:
                pass
        self.pair_list.apply(self._pairs)
        have = bool(self._pairs)
        self.pair_header.setVisible(have)
        self.pair_list.setVisible(have)
        self.manual_btn.setVisible(have)
        # 有列表时主操作是行内「连接」，原来的大按钮退位成次要入口
        self.connect_btn.setVisible(not have)
        self.pair_count.setText(f"{len(self._pairs)} 台" if have else "")
        if self.collapsed:
            self._fit_window(animate=False)

    def _pair_connect(self, item) -> None:
        """点某一行的「连接」：先建链路，再交给对应品牌控制器接管。"""
        if item is None:
            return
        if getattr(item, "connected", False):
            self._pair_takeover(item)
            return
        self._pair_wait = item
        self._pair_tries = 0
        self._pair_fallback = False
        self.pair_list.set_state(item.key, "busy")
        # BluetoothSetServiceState 在建链完成前不返回，必须丢线程
        self._pair_linker.start(item.mac)
        self._pair_poll.start()

    def _pair_poll_tick(self) -> None:
        item = self._pair_wait
        if item is None:
            self._pair_poll.stop()
            return
        self._pair_tries += 1
        if item.key in paired_mod.connected_macs():
            self.pair_list.set_connected(item.key, True)
            if self._pair_fallback:
                # 直连路径已经替我们连上了，别再接管一次
                self._pair_poll.stop()
                self._pair_wait = None
                self._pair_fallback = False
            else:
                self._pair_takeover(item)
            return
        if self._pair_tries >= 20:          # 400ms × 20 = 8s
            self._pair_poll.stop()
            self._pair_wait = None
            self._pair_fallback = False
            self.pair_list.set_state(item.key, "error")
            self._toast("没能连上。请确认耳机在范围内、没有连在手机上。")

    def _pair_takeover(self, item) -> None:
        """链路已就绪 → 让对应品牌控制器接管（RFCOMM 会话）。"""
        self._pair_poll.stop()
        self._pair_wait = None
        self._pair_fallback = False
        try:
            self.ctrl.connect_device(
                DeviceInfo(item.name, item.mac, False, item.vendor))
        except Exception as exc:
            self._toast(f"接管失败：{exc}")

    def _on_pair_link_done(self, mac: str, ok: bool, detail: str) -> None:
        if ok:
            return                  # 链路已通，交给 _pair_poll_tick 继续
        item = self._pair_wait
        if item is not None:
            # v3.44：系统「启用音频服务」这条路失败，不代表连不上 ——
            # 手动「扫描其他设备…」走的是品牌控制器 RFCOMM，实测能连。
            # 所以这里不再直接判死，改让控制器直连试一次，仍由
            # _pair_poll 盯 8 秒超时。
            self._pair_fallback = True
            self._pair_tries = 0
            self.pair_list.set_state(mac, "busy")
            try:
                self.ctrl.connect_device(
                    DeviceInfo(item.name, item.mac, False, item.vendor))
            except Exception as exc:
                log(f"pair fallback connect failed: {exc}")
            log(f"pair link failed ({detail}), fallback to direct connect")
            return
        self._pair_poll.stop()
        self._pair_wait = None
        self._pair_fallback = False
        self.pair_list.set_state(mac, "error")
        self._toast(f"连接失败：{detail or '系统拒绝'}")

    def _pair_live_tick(self) -> None:
        """列表可见时轻量同步连接状态（不重新枚举型号）。"""
        if not self._pairs or self._connected or not self.isVisible():
            return
        if self._pair_wait is not None:
            return                  # 正在建链，别让轮询把「连接中」打回原样
        self.refresh_pairs(deep=False)

    # ------------------------------------------------------------------ #
    # 佩戴 / 电量（含充电盒电量记忆，任务 2）
    # ------------------------------------------------------------------ #
    def _on_wear(self, left: str, right: str) -> None:
        """佩戴状态仅用于底部文案。

        v3.1 起，充电盒电量记忆不再依赖 wear 状态机（见 _on_battery），
        因此这里不再触发任何快照逻辑。

        v3.17：华为上游只上报「双耳是否在耳」一个布尔（没有左右之分），
        文案改为「佩戴中 / 未佩戴」，不谎报「双耳」。

        v3.27：同时缓存左右耳的原始状态并重算电量区 —— vivo 在盒时的
        「充电中」图标就是靠这里的 in_case 推导出来的。
        """
        self._buds_wear = (left, right)
        self._refresh_buds_display()
        if bool(getattr(self.ctrl, "wear_aggregate", False)):
            # 华为：FreeClip 2 等打补丁的型号会带左右耳分立标志
            #（v3.23），能区分「左耳摘下」还是「右耳摘下」；老型号
            # 左右两值相同，落到「佩戴中 / 未佩戴」。
            if left == "unknown" or right == "unknown":
                self.wear_lab.setText("佩戴状态未知")
            elif left == "worn" and right == "worn":
                self.wear_lab.setText("双耳佩戴中")
            elif left == "worn":
                self.wear_lab.setText("右耳未佩戴")
            elif right == "worn":
                self.wear_lab.setText("左耳未佩戴")
            else:
                self.wear_lab.setText("未佩戴")
            return
        if left == "worn" and right == "worn":
            text = "双耳佩戴中"
        elif left == "worn":
            text = "仅左耳佩戴"
        elif right == "worn":
            text = "仅右耳佩戴"
        elif left == "in_case" and right == "in_case":
            text = "双耳在充电盒中"
        elif left == "in_case" or right == "in_case":
            text = "单耳在充电盒中"
        else:
            text = "未佩戴"
        self.wear_lab.setText(text)

    def _stamp_case_time(self) -> None:
        """把当前仓电量 + 时间戳持久化到 QSettings（键名与读取一致）。"""
        now = datetime.now()
        self._case_updated_at = now.strftime("%Y-%m-%d %H:%M")
        try:
            self.settings.setValue("case_battery_snapshot",
                                   int(self._case_snapshot))
            self.settings.setValue("case_battery_updated_at",
                                   self._case_updated_at)
            self.settings.sync()
        except Exception:
            pass
        self._refresh_case_caption()

    def _fmt_case_time(self, raw: str) -> str:
        """把持久化的时间戳格式化为「12:34」（当天）/「10-24 12:34」（跨天）。"""
        if not raw:
            return ""
        try:
            dt = datetime.strptime(raw, "%Y-%m-%d %H:%M")
        except Exception:
            return ""
        if dt.date() == datetime.now().date():
            return dt.strftime("%H:%M")
        return dt.strftime("%m-%d %H:%M")

    def _refresh_case_caption(self) -> None:
        shown = self._fmt_case_time(self._case_updated_at)
        if shown:
            self.bt_c.set_caption(f"上次更新 {shown}")
        elif self._case_snapshot == UNKNOWN:
            self.bt_c.set_caption("尚未获取到读数")
        else:
            self.bt_c.set_caption("")

    def _load_int_setting(self, key: str, default: int) -> int:
        try:
            return int(self.settings.value(key, default))
        except Exception:
            return default

    def _on_firmware(self, ver: str) -> None:
        self.fw_version_lab.setText(f"固件 {ver}")

    def _on_battery(self, l, lc, r, rc, case, cc) -> None:
        # 左右耳始终实时显示（绝不被仓电量快照影响）
        self._buds_bat = (l, lc, r, rc)
        self._refresh_buds_display()
        # 任务 A（v3.11）：托盘图标右侧电量 = min(左, 右)，实时刷新。
        cb = getattr(self, "tray_battery_callback", None)
        if callable(cb):
            try:
                cb(l, r, case)
            except Exception:
                pass
        cb2 = getattr(self, "bud_battery_callback", None)
        if callable(cb2):
            try:
                cb2(l, r)
            except Exception:
                pass
        # 任务 C：仓电量按「入仓事件」刷新时间戳（不再按值变化/每帧刷新）：
        #   - 上一轮无有效读数 → 本轮有 = 入仓（放回仓）事件：
        #     无论数值是否变化，都刷新「值 + 时间戳」；
        #   - 持续在仓且数值未变：时间戳不动（避免每 30s 轮询把时间戳刷新）；
        #   - 数值变化（如出仓后重新入仓、电量变化）：刷新值 + 时间戳；
        #   - 无有效读数（出仓/未上报）：连续 2 次才判定「出仓」，去抖。
        if case >= 0:
            was_in = self._case_valid_streak > 0
            self._case_valid_streak += 1
            self._case_gap = 0
            value_changed = (case != self._case_snapshot)
            if (not was_in) or value_changed:
                # 入仓事件 或 值确实变化 → 刷新记忆值 + 时间戳
                self._case_last_valid = case
                self._case_snapshot = case
                self._case_charging = bool(cc)
                self._stamp_case_time()      # 持久化（含 sync）
            # 持续在仓且值未变：什么都不做，时间戳保持
        else:
            # 无有效读数：累计 gap，连续 2 次才判定出仓
            self._case_gap += 1
            if self._case_gap >= 2 and self._case_valid_streak > 0:
                self._case_valid_streak = 0   # 出仓；记忆值保留、不再刷时间戳
        self._refresh_case_display()

    def _refresh_buds_display(self) -> None:
        """重算左右耳电量与充电图标（含 vivo「在盒」推导）。

        `BatteryPill.set_value` 对完全相同的参数直接 return，因此这里可以
        在「电量帧」「佩戴帧」两种时机各调一次，不会产生多余重绘。
        """
        l, lc, r, rc = self._buds_bat
        self.bt_l.set_value(l, self._charging_shown(l, lc, self._buds_wear[0]), l < 0)
        self.bt_r.set_value(r, self._charging_shown(r, rc, self._buds_wear[1]), r < 0)

    def _charging_shown(self, percent: int, hw_charging: bool, wear: str) -> bool:
        """该耳是否显示充电图标。

        1) 固件置位 → 直接采信（出仓单独充电、仓体自充都是这种情况）；
        2) vivo 特例：在盒 + 电量有效且未充满 → 视为充电。vivo 在「放回仓 +
           开盖」时只置仓的位（p[4] bit2），耳机的 bit0/bit1 保持 0，但耳机
           在盒里确实由仓供电。用 0x820D 的「在盒」位把它补出来；
        3) 华为不走推导：`is_charging` 来自驱动，语义明确，且它没有 in_case
           状态（只有 worn / removed），天然不会命中这一分支。
        """
        if hw_charging:
            return True
        if wear != "in_case" or percent < 0 or percent >= 100:
            return False
        return self._can_derive_case_charging()

    def _noise_confirmed(self) -> bool:
        """耳机是否「亲口」回报过降噪模式（vivo / OPPO 链路）。

        型号矩阵是「按名字猜」，名字带后缀 / 被改名就会认不出；而 0x8230 /
        0x8130 是耳机自己的回答，比名字可靠。华为侧不走这条兜底（见
        `_apply_feature_visibility` 里的说明）。
        """
        if not self._noise_seen:
            return False
        if getattr(self.ctrl, "wear_aggregate", False):
            return False
        # OPPO 也走「以回包为准」：型号表不猜能力，0x810C 回报了降噪 / 通透
        # 才补出分区，避免 Air3 这类无 ANC 型号凭空多出三档按钮。
        return getattr(self.ctrl, "vendor", "") in ("", "vivo", "oppo")

    def _can_derive_case_charging(self) -> bool:
        """vivo / OPPO 做「在盒 ⇒ 充电」推导；华为 / 未知品牌一律不推导。

        `ctrl.vendor` 为空表示调用方直接传了裸的 vivo 控制器（老测试 / 兼容
        路径），同样按 vivo 处理；华为走的是 `wear_aggregate` + 驱动电量，
        两条判断任一命中就不推导。

        OPPO 的 wear 标志同样能报出「在盒」（bit0），而固件在放回仓时常常
        只置盒的充电位，因此和 vivo 用同一条物理推断。
        """
        if getattr(self.ctrl, "wear_aggregate", False):
            return False
        return getattr(self.ctrl, "vendor", "") in ("", "vivo", "oppo")

    def _refresh_case_display(self) -> None:
        """刷新盒电量显示：始终显示最近一次有效读数（记忆值）；
        从未收到过有效读数则明确显示「未获取」，绝不编造数值。"""
        shown = self._case_snapshot
        if shown == UNKNOWN:
            shown = self._case_last_valid
        if shown == UNKNOWN:
            self.bt_c.set_value(UNKNOWN, False, True, unknown_text="未获取")
        else:
            self.bt_c.set_value(int(shown), bool(self._case_charging), False)
        self._refresh_case_caption()

    def _on_noise_mode(self, mode: int) -> None:
        """降噪模式变化：同步展开态分段控件与折叠态紧凑控件的选中态。

        v3.29：能收到这条回报，说明耳机确实支持降噪（0x8130 / 0x8230）。
        型号矩阵若因名字匹配不上而判定「无降噪」，这里以耳机为准补出分区。
        v3.30：只认「降噪 / 通透」这两种模式 —— 无 ANC 的型号即使回了
        0x8230，内容也只会是「关闭」，不能据此补出降噪控件（否则 TWS Air /
        5i 这类非降噪型号会凭空多出三档按钮）。
        """
        if not self._noise_seen and int(mode) in (
                int(vp.NoiseMode.ANC), int(vp.NoiseMode.TRANSPARENCY)):
            self._noise_seen = True
            try:
                # 两种「矩阵没写、耳机亲口说了」的情况都要补分区：
                #   * 型号没认出来（vivo 名字带后缀）；
                #   * OPPO 按回包补能力（连接后才 grant noise，此时矩阵已声明，
                #     但分区还没被重算过）。
                if self._noise_confirmed() and not self.noise_seg.isVisible():
                    self._apply_feature_visibility()
                    if not self.ctrl.features.visible("noise"):
                        self._log_ui_failure_note(
                            f"耳机回报降噪模式 {mode}，能力矩阵未声明 noise，"
                            f"已按实测补出「出声模式」分区")
            except Exception:
                pass
        self._noise_mode = int(mode)
        self.noise_seg.set_selected(mode)
        self.collapsed_noise_seg.set_selected(mode)
        self._sync_level_btn()

    # ---- v3.45：降噪强度分档（OPPO Enco X2 / X3 / X4 等） ---- #

    def _level_options(self) -> tuple:
        """当前耳机可选的档位 index（弱→强）；单档 / 未知返回空。"""
        try:
            return tuple(getattr(self.ctrl, "noise_levels", ()) or ())
        except Exception:
            return ()

    def _level_label(self, index: int) -> str:
        """档位码 → 文案。先问控制器（vivo 有 3/1/0/2/5/6/7 的专名），
        问不到再回落到 OPPO 的 `LEVEL_TEXT`。"""
        try:
            fn = getattr(self.ctrl, "noise_level_label", None)
            text = str(fn(int(index)) or "") if fn is not None else ""
        except Exception:
            text = ""
        return text or LEVEL_TEXT.get(int(index), str(index))

    def _level_items(self) -> list:
        """档位弹窗的行：`[(码, 文案, 子项|None)]`；`码=None` 是分组标题。

        v3.52 起可以直接带第三项（子菜单），由 `LevelPopup` 在行右侧
        画小角；OPPO 仍返回二元组，弹窗按「无子菜单」处理。
        """
        try:
            fn = getattr(self.ctrl, "noise_level_choices", None)
            got = list(fn()) if fn is not None else []
        except Exception:
            got = []
        if got:
            return got
        return [(i, self._level_label(i)) for i in self._level_options()]

    def _sync_level_btn(self) -> None:
        """只在「降噪」被选中、耳机支持分档、且处于展开态时显示小角。"""
        levels = self._level_options()
        has_noise = False
        try:
            has_noise = (self.ctrl.features.visible("noise")
                         or self._noise_confirmed())
        except Exception:
            pass
        mode = self._noise_mode
        if mode is None:
            mode = self.noise_seg.checked_key()
        show = (bool(levels) and not self.collapsed and has_noise
                and mode == int(vp.NoiseMode.ANC))
        self.level_btn.setVisible(show)
        if not show:
            # v3.49：切到「关闭 / 通透」或面板折叠时，弹窗还开着就一并收掉
            pop = getattr(self, "_level_popup", None)
            if pop is not None and pop.isVisible():
                pop.close()
            self.level_btn.set_open(False, animate=False)
            return
        text = self._level_label(self._noise_level) if self._noise_level != UNKNOWN else ""
        self.level_btn.setToolTip(f"降噪档位：{text}" if text else "降噪档位")

    def _on_noise_level(self, level: int) -> None:
        self._noise_level = int(level)
        self._sync_level_btn()

    def _show_level_menu(self) -> None:
        """点击小角 → 展开 / 再点一次收回档位弹窗。

        v3.49：从「每次点击都新开一个」改成 toggle。小角跟着翻转 180°，
        收回时播完缩放 / 淡出动画再隐藏。
        """
        old = getattr(self, "_level_popup", None)
        if old is not None and old.is_open:
            old.dismiss()
            # 用户刚点了箭头，箭头立刻回正，时长和弹窗的收尾动画一致
            self.level_btn.set_open(False, duration=LevelPopup.CLOSE_MS,
                                    ease="in")
            return
        if old is not None:
            old.close()
            try:
                old.setGraphicsEffect(None)     # 先摘 effect 再删，见 LevelPopup._close_sub
            except Exception:
                pass
            old.deleteLater()
            self._level_popup = None

        levels = self._level_options()
        if not levels:
            self.level_btn.set_open(False)
            return
        items = self._level_items()
        if not items:
            self.level_btn.set_open(False)
            return
        pop = LevelPopup(self.pal, items, int(self._noise_level), self)
        pop.set_trigger(self.level_btn)
        pop.picked.connect(self._apply_noise_level)
        pop.closed.connect(lambda: self.level_btn.set_open(False))
        pop.adjustSize()
        # 从「降噪」段按钮下方展开，右边缘对齐按钮右侧（小角在里面）。
        # 弹窗的右上角 = 锚点，缩放动画就以这个角为原点向左下长出来。
        seg_btn = self.noise_seg.button_for(int(vp.NoiseMode.ANC))
        base = seg_btn or self.level_btn
        pop.set_anchor(base, 6, 4)
        pop.reposition()
        self._level_popup = pop
        pop.start_open()
        self.level_btn.set_open(True)

    def _apply_noise_level(self, index: int) -> None:
        """下发档位。界面复选框等耳机回包再变 —— 不替耳机猜结果。"""
        fn = getattr(self.ctrl, "set_noise_level", None)
        if fn is None:
            return
        try:
            fn(int(index))
        except Exception as exc:
            self._toast(f"档位切换失败：{exc}")

    def _on_spatial_state(self, v: int) -> None:
        self.spatial_switch.sync_state(v == 1)
        # OPPO 的空间音频是「回包才确认」的能力：首次收到 0x812A 时
        # features 才补上 spatial，这里顺手重算一次显隐（否则开关已能收到
        # 状态、整行却还是 hidden）。
        self._reveal_if_granted("spatial", self.spatial_row, v)

    def _on_game_state(self, v: int) -> None:
        self.game_switch.sync_state(v == 1)
        self._reveal_if_granted("game", self.game_row, v)

    def _reveal_if_granted(self, feature: str, row, value: int) -> None:
        try:
            if value != UNKNOWN and self.ctrl.features.visible(feature) \
                    and row.isHidden() and not self.collapsed:
                self._apply_feature_visibility()
        except Exception:
            pass

    def _on_eq_state(self, code: int) -> None:
        btn = self.eq_group.button(code)
        if btn:
            btn.setChecked(True)

    def _on_spatial(self, on: bool) -> None:
        self.ctrl.set_spatial(on)

    def _on_error(self, text: str) -> None:
        self.error_lab.setText(text)
        self.fw_lab.setText(text)

    # ------------------------------------------------------------------ #
    # 查找耳机
    # ------------------------------------------------------------------ #
    def _on_find(self, on: bool) -> None:
        # 华为侧没有「查找耳机」handler，能力矩阵 has("find")=False 时该按钮
        # 本身已隐藏（见 _apply_feature_visibility），这里再兜一层防误触。
        if not self.ctrl.features.has("find"):
            self.find_btn.setChecked(False)
            return
        self.ctrl.find(on)
        self.find_btn.setText("停止响铃" if on else "查找耳机（响铃）")
        if on:
            self._find_timer.start()
        else:
            self._find_timer.stop()

    def _stop_find(self) -> None:
        self.find_btn.setChecked(False)

    # ------------------------------------------------------------------ #
    # 折叠 / 展开（两态 UI）
    # ------------------------------------------------------------------ #
    def toggle_collapsed(self) -> None:
        self._apply_collapsed(not self.collapsed)

    def _apply_collapsed(self, collapsed: bool) -> None:
        self.collapsed = bool(collapsed)
        try:
            self.settings.setValue("collapsed", self.collapsed)
        except Exception:
            pass
        self.expand_btn.set_icon_name(
            "chevron_down" if self.collapsed else "chevron_up"
        )
        self.expand_btn.setToolTip("展开面板" if self.collapsed else "收起面板")
        if self._connected:
            self._apply_feature_visibility()
        else:
            for w in (self.noise_label, self.noise_seg,
                      self.spatial_row,
                      self.game_row, self.eq_label, self.eq_box,
                      self.find_btn, self.multi_label, self.multi_box,
                      self.collapsed_noise_seg):
                w.setVisible(False)
            self.footer.setVisible(False)
        self._fit_window()

    def _fit_window(self, animate: bool = True, reposition: bool = True) -> None:
        """折叠态：窗口高度 = 内容实际高度，且关掉纵向滚动条（一屏放下）；
        展开态：回到固定高度、内容超出时可滚动。

        reposition=False 时只收敛高度、不移动窗口（用于 show 前/后，
        避免打断正在进行的滑入动画）。
        可见时用一段 OutQuart 几何动画做「底边锚定」的高度收放，
        避免与滑入/滑出动画打架导致窗口卡在半空。"""
        if self.collapsed:
            # 折叠态不允许出现任何滚动（任务 B）
            self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.scroll.setMinimumHeight(0)
            self.scroll.setMaximumHeight(WIDGET_MAX_H)
            if self._connected:
                inner = self.scroll.widget()
                inner.adjustSize()
                self.scroll.setFixedHeight(inner.sizeHint().height())
            self.layout().activate()
            # v3.20：不再用 `_connected and collapsed` 做门控 —— 断线状态下
            # 折叠会掉进 else 分支拿到 540 的展开高度（面板变成一大块空白且
            # 停在中途不贴底，用户看到的就是「卡在半空」）
            target_h = self.sizeHint().height()
        else:
            self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            self.scroll.setMinimumHeight(0)
            self.scroll.setMaximumHeight(16777215)  # 展开态允许滚动
            self.layout().activate()
            target_h = PANEL_HEIGHT
        target_h = max(COLLAPSED_MIN_HEIGHT, min(WIDGET_MAX_H, target_h))
        if not reposition:
            self.resize(PANEL_WIDTH, target_h)
            return
        target_geo = self._anchor_geometry(target_h)
        if not self.isVisible():
            self.resize(PANEL_WIDTH, target_h)
            self.setGeometry(target_geo)
            return
        if animate:
            # 目标没变且动画正在跑：不要重新起（每次重启都会用 OutQuart 从
            # 当前值重算，尾部几乎不动，连续重启看起来就是「卡住」）
            if (self._geo_anim.state() == QPropertyAnimation.Running
                    and self._geo_target == target_geo):
                return
            # 与滑入/滑出共用一个动画对象，先停掉再重定向，避免互相覆盖
            self._slide_timer.stop()
            self._slide_state = None
            self._geo_anim.stop()
            self._geo_target = target_geo
            self._geo_anim.setDuration(COLLAPSE_MS)
            self._geo_anim.setEasingCurve(QEasingCurve.OutQuart)
            self._geo_anim.setStartValue(self.geometry())
            self._geo_anim.setEndValue(target_geo)
            self._geo_anim.start()
            # 兜底：COLLAPSE_MS + 180ms 后无论如何落到目标几何
            self._fit_snap_timer.start(COLLAPSE_MS + 180)
        else:
            self._fit_snap_timer.stop()
            self._geo_target = target_geo
            self.setGeometry(target_geo)

    def _check_outside_click(self) -> None:
        """轮询：面板可见期间，点击面板以外的地方就收起。"""
        if not self.isVisible() or self.pinned:
            return
        try:
            # 自己的右键菜单 / 托盘菜单打开时不要误判（它们都是独立 popup 窗口）
            if QApplication.activePopupWidget() is not None:
                return
            pos = QCursor_pos()
            prev = self._last_cursor_pos
            self._last_cursor_pos = pos
            if not _mouse_pressed_since_last():
                return
            if self.frameGeometry().contains(pos):
                return
            # 上一次采样时光标还在面板里 → 这一次「按下」是点面板内部。
            # 典型场景：点 ⌄ 折叠后窗口向下收缩，光标落到了新矩形之外，
            # 不能把刚才那一下当成「点外面」。
            if prev is not None and self.frameGeometry().contains(prev):
                return
            self._last_outside_hide = time.monotonic()
            log_panel_event("dismiss", "click-outside")
            self.hide_flyout(source="click-outside")
        except Exception:
            pass

    def _snap_to_target(self) -> None:
        """折叠/展开动画的最终落位（防止卡在中间高度）。"""
        target = self._geo_target
        if target is None or not self.isVisible():
            return
        if self.geometry() != target:
            self._geo_anim.stop()
            self.setGeometry(target)
            log(f"ANIM[snap] -> {target.x()},{target.y()} {target.width()}x{target.height()}")

    def showEvent(self, event) -> None:
        """窗口显示后布局才最终确定，再校正一次折叠态高度（避免预显示时
        sizeHint 尚未收敛导致底部留白）。只收敛高度，不移动窗口，以免打断
        正在进行的滑入动画。"""
        super().showEvent(event)
        # 正在滑入时只收敛高度（不动窗口，别打断滑入）；否则连位置一起锚定，
        # 避免出现「高度变了但底边没贴住任务栏」的半空状态
        QTimer.singleShot(0, lambda: self._fit_window(
            animate=False, reposition=self._slide_state is None))

    # ------------------------------------------------------------------ #
    # 多设备连接（双连主机）
    # ------------------------------------------------------------------ #
    def _clear_multipoint(self) -> None:
        for row in self._multi_rows:
            self.multi_lay.removeWidget(row)
            # 先 hide() 再脱离父窗口：setParent(None) 会把控件变成独立顶层窗口，
            # 不隐藏的话它会继续在原来位置绘制（切换设备时出现两行叠在一起）
            row.hide()
            row.setParent(None)
            row.deleteLater()
        self._multi_rows.clear()
        self.multi_empty.setVisible(True)

    def _on_multipoint(self, devices: list) -> None:
        self._clear_multipoint()
        if not devices:
            self.multi_empty.setText("耳机未上报多设备信息")
            self.multi_empty.setVisible(True)
            self._fit_window()
            return
        self.multi_empty.setVisible(False)
        for info in devices:
            row = self._make_device_row(info)
            self.multi_lay.addWidget(row)
            self._multi_rows.append(row)
        self._fit_window()

    def _make_device_row(self, info: dict) -> QWidget:
        status = int(info.get("status", 0))
        mac = str(info.get("mac") or "")
        active = bool(info.get("active", status == int(vp.MC_CONNECTED_ACTIVE)))
        if status == int(vp.MC_DISCONNECTED):
            text, color, icon = "未连接", self.pal.text_dis, "dot"
        elif active:
            text, color, icon = "使用中", self.pal.accent, "check"
        else:
            text, color, icon = "已连接", self.pal.text_sec, "dot"
        row = QFrame()
        row.setObjectName("card")
        row.setFixedHeight(38)
        lay = QHBoxLayout(row)
        lay.setContentsMargins(10, 3, 10, 3)
        lay.setSpacing(8)
        lay.addWidget(Glyph(icon, self.pal, 14, color=color))
        # 设备名可能非常长（蓝牙名可到 248 字节），必须用可省略标签，
        # 否则行宽会把面板顶宽（v3.18 修复）
        name = ElideLabel(str(info.get("name") or "未知设备"))
        lay.addWidget(name, 1)
        chip = QLabel(text)
        chip.setObjectName("badge")
        chip.setStyleSheet(f"color: {color};")
        lay.addWidget(chip)
        # ---- 断开 / 连接按钮（任务 3）----
        connected = status != int(vp.MC_DISCONNECTED)
        is_local = self._is_local_row(info)
        experimental = bool(getattr(self.ctrl, "multipoint_experimental", True))
        btn = QPushButton("断开" if connected else "连接")
        btn.setCursor(Qt.PointingHandCursor)
        if is_local:
            btn.setObjectName("devAction")
            btn.setToolTip("使用 Windows 标准蓝牙接口操作本机连接"
                           "（需在真机确认一次）")
            btn.clicked.connect(
                lambda _=False, m=mac, c=connected: self._on_local_action(m, c))
        else:
            btn.setObjectName("devActionExp" if experimental else "devAction")
            btn.setText("断开" if connected else "连接")
            btn.setToolTip(
                "实验功能：使用私有命令 0x014A 下发，未在真机验证、可能不生效。"
                if experimental else
                "通过耳机侧双连命令断开 / 连接该设备（华为官方驱动实现）。")
            btn.clicked.connect(
                lambda _=False, m=mac, c=connected: self._on_remote_action(m, c))
        lay.addWidget(btn)
        return row

    def _is_local_row(self, info: dict) -> bool:
        try:
            return bool(self.ctrl.is_local_device(
                str(info.get("name") or ""), str(info.get("mac") or "")))
        except Exception:
            return False

    def _on_local_action(self, mac: str, was_connected: bool) -> None:
        """本机行：走 Windows 标准接口断开 / 连接（非私有协议）。"""
        if not mac:
            self._toast("缺少设备 MAC，无法操作。")
            return
        if was_connected:
            self.ctrl.local_disconnect(mac)
        else:
            self.ctrl.local_connect(mac)
        self._toast("已下发本机%s请求（需在真机确认）。"
                    % ("断开" if was_connected else "连接"))

    def _on_remote_action(self, mac: str, was_connected: bool) -> None:
        """其它设备行：vivo 走实验性 0x014A；华为走官方双连命令。"""
        if not mac:
            self._toast("缺少设备 MAC，无法操作。")
            return
        self.ctrl.set_multi_connect_status(mac, connect=not was_connected)
        if bool(getattr(self.ctrl, "multipoint_experimental", True)):
            self._toast("已下发实验命令，2 秒后回查；命令可能未生效。")
        else:
            self._toast("已下发双连命令，耳机会重新枚举设备列表。")

    def _hide_toast(self) -> None:
        """收起底部状态条（折叠态需要重新收敛窗口高度）。"""
        self._toast_timer.stop()
        if self.toast_lab.isVisible():
            self.toast_lab.hide()
            self._fit_window(animate=False)

    def _toast(self, text: str) -> None:
        """轻提示：浮层显示在面板底部（v3.18）。

        关键：**不写进标题栏**。旧实现 `self.fw_lab.setText(text)` 会让长句
        顶宽整个窗口（387 → 476），这也是「点连接后 UI 被拉大」的直接原因。
        """
        text = (text or "").strip()
        if not text:
            self._hide_toast()
            return
        self.toast_lab.setText(text)
        self.toast_lab.show()
        self._toast_timer.start()
        self._fit_window(animate=False)


    # ------------------------------------------------------------------ #
    # 关闭行为（最小化到托盘 / 直接退出）
    # ------------------------------------------------------------------ #
    def _on_close_clicked(self) -> None:
        if self.settings.value("close_action", "tray", type=str) == "exit":
            self._quit_app()
        else:
            self.hide_flyout()

    def closeEvent(self, event) -> None:
        if self.settings.value("close_action", "tray", type=str) == "exit":
            event.accept()
            self._quit_app()
        else:
            event.ignore()
            self.hide_flyout()

    def set_close_action(self, key: str) -> None:
        self.settings.setValue(
            "close_action", "exit" if key == "exit" else "tray"
        )

    def _quit_app(self) -> None:
        # 记一笔「是谁要退出」：v3.28 之后 runtime.log 里能直接区分
        # 「用户主动退出」和「被系统 / 安全软件结束」，不用再猜
        try:
            from . import keepalive
            keepalive.log_runtime("用户从浮窗菜单点了退出")
        except Exception:
            pass
        cb = getattr(self, "quit_callback", None)
        if callable(cb):
            cb()
        else:
            QApplication.quit()

    # ------------------------------------------------------------------ #
    # 跟随系统控制中心（Win11 快速设置）
    # ------------------------------------------------------------------ #
    def set_follow_control_center(self, on: bool) -> None:
        self.settings.setValue("follow_control_center", bool(on))
        cb = getattr(self, "cc_watch_callback", None)
        if callable(cb):
            cb(bool(on))

    def _toggle_cc_log(self, on: bool) -> None:
        """控制中心检测日志开关（默认开）。"""
        self.settings.setValue("ccwatch_log", bool(on))
        cb = getattr(self, "cc_log_callback", None)
        if callable(cb):
            cb(bool(on))

    def show_for_control_center(self, rect=None) -> None:
        """系统控制中心打开：叠加到它正上方，并在其关闭时同步收起。

        任务 C（v3.11）：该跟随**默认关闭**（设置键 `follow_control_center`
        默认 False），需在托盘菜单里手动开启；开启后每次触发都会记
        `source=win-a-follow` 日志。
        """
        log_panel_event("show", "win-a-follow")
        self._cc_follow = True
        self._overlay_mode = True
        if rect:
            self._anchor_above(rect)
        else:
            self.setGeometry(self._anchor_geometry())
        if not self.isVisible():
            self.show()
            if IS_WINDOWS:
                apply_acrylic(self, self.dark)
        self.raise_()
        self._popup_topmost()
        self._anim.stop()
        self._anim.setStartValue(self._alpha())
        self._anim.setEndValue(1.0)
        self._anim.start()
        QTimer.singleShot(120, self._popup_topmost)

    def hide_for_control_center(self) -> None:
        """系统控制中心关闭：同步收起浮窗（用户已在操作浮窗时不跟随）。"""
        if self._cc_follow and self.isVisible():
            self.hide_flyout(source="win-a-follow")

    def _anchor_above(self, rect) -> None:
        """把浮窗放到控制中心面板正上方的右侧，并夹在屏幕可视区内。"""
        try:
            _left, top, right, _bottom = (int(v) for v in rect)
        except Exception:
            self.setGeometry(self._anchor_geometry())
            return
        screen = QGuiApplication.screenAt(QPoint(right - 1, top))
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        geo = screen.availableGeometry()
        w, h = self.size().width(), self.size().height()
        x = max(geo.left() + 8, min(right - w, geo.right() - w - 8))
        y = max(geo.top() + 8, min(top - h - 8, geo.bottom() - h - 8))
        self.setGeometry(QRect(x, y, w, h))

    # ------------------------------------------------------------------ #
    # 设备选择 / 菜单
    # ------------------------------------------------------------------ #
    def _choose_device(self) -> None:
        self.error_lab.setText("正在扫描已配对设备…")
        QApplication.processEvents()
        devices = self.ctrl.discover()
        menu = QMenu(self)
        if devices:
            from pods.detect import vendor_label as _vendor_label
            for d in devices:
                vendor = getattr(d, "vendor", "")
                text = d.name + (f"　·　{_vendor_label(vendor)}" if vendor else "")
                act = QAction(text, self)
                act.triggered.connect(lambda _=False, info=d: self.ctrl.connect_device(info))
                menu.addAction(act)
        else:
            none = QAction("未发现已配对的耳机（vivo / iQOO / 华为）", self)
            none.setEnabled(False)
            menu.addAction(none)
        menu.addSeparator()
        demo_menu = menu.addMenu("演示模式")
        demo_vivo = QAction("vivo TWS（无需耳机）", demo_menu)
        demo_vivo.triggered.connect(lambda: self.ctrl.connect_demo("vivo"))
        demo_menu.addAction(demo_vivo)
        demo_hw = QAction("华为 FreeBuds Pro 5", demo_menu)
        demo_hw.triggered.connect(lambda: self.ctrl.connect_demo("huawei"))
        demo_menu.addAction(demo_hw)
        demo_op = demo_menu.addMenu("OPPO / 一加 / realme")
        for _label, _model in OPPO_DEMO_MODELS:
            _act = QAction(_label, demo_op)
            _act.triggered.connect(
                lambda _=False, m=_model: self.ctrl.connect_demo("oppo", m))
            demo_op.addAction(_act)
        menu.exec(self.connect_btn.mapToGlobal(QPoint(0, self.connect_btn.height() + 6)))

    def set_detect_hint(self, text: str) -> None:
        """自动识别提示（未连接卡片里那行小字）。"""
        try:
            text = text or ""
            if text == self.detect_lab.text():
                return          # 每 3s 一次轮询，内容没变就别触发重排版
            self.detect_lab.setText(text)
            self.detect_lab.setVisible(bool(text) and not self._connected)
        except Exception:
            pass

    def _show_menu(self) -> None:
        menu = self._build_menu()
        menu.exec(self.menu_btn.mapToGlobal(QPoint(0, self.menu_btn.height() + 6)))

    def show_link_info(self) -> None:
        """「音频链路信息」小面板（v3.39）。

        单独一个窗口而不是塞进浮窗：浮窗高度是算死的（折叠/展开动画、锚点
        计算都依赖它），多一块内容会连带影响贴边定位，得不偿失。
        """
        try:
            from . import linkinfo
            self._link_dlg = linkinfo.show_link_info(None, dark=self.dark)
        except Exception as exc:
            try:
                from ui import keepalive
                keepalive.log_runtime(f"打开音频链路面板失败：{exc}")
            except Exception:
                pass
    def _build_menu(self) -> QMenu:
        """构建设置菜单（单独拆出来，便于离线测试检查菜单项）。"""
        menu = QMenu(self)
        reconnect = QAction("重新连接当前设备", self)
        reconnect.triggered.connect(self._reconnect)
        menu.addAction(reconnect)
        choose = QAction("选择其他设备…", self)
        choose.triggered.connect(self._choose_device)
        menu.addAction(choose)
        # v3.39：本机音频链路（协议 / 编码 / 标称码率 / 端点格式）
        link_act = QAction("音频链路信息…", self)
        link_act.triggered.connect(self.show_link_info)
        menu.addAction(link_act)
        # 演示模式：三个品牌合成一个二级入口
        demo_menu = menu.addMenu("演示模式")
        demo_vivo = QAction("vivo TWS（演示）", demo_menu)
        demo_vivo.triggered.connect(lambda: self.ctrl.connect_demo("vivo"))
        demo_menu.addAction(demo_vivo)
        demo_hw = QAction("华为 FreeBuds Pro 5（演示）", demo_menu)
        demo_hw.triggered.connect(lambda: self.ctrl.connect_demo("huawei"))
        demo_menu.addAction(demo_hw)
        # v3.46：演示可指定型号，用来直观对比「几档」——型号表决定角标菜单
        demo_op = demo_menu.addMenu("OPPO / 一加 / realme（演示）")
        for _label, _model in OPPO_DEMO_MODELS:
            _act = QAction(_label, demo_op)
            _act.triggered.connect(
                lambda _=False, m=_model: self.ctrl.connect_demo("oppo", m))
            demo_op.addAction(_act)
        menu.addSeparator()
        auto_act = QAction("自动识别并连接耳机", self, checkable=True)
        auto_act.setChecked(self.settings.value("auto_detect", True, type=bool))
        auto_act.triggered.connect(self._toggle_auto_detect)
        menu.addAction(auto_act)
        auto_show_act = QAction("识别到耳机后自动弹出面板", self, checkable=True)
        auto_show_act.setChecked(self.settings.value("auto_show", True, type=bool))
        auto_show_act.triggered.connect(self._toggle_auto_show)
        menu.addAction(auto_show_act)
        menu.addSeparator()
        theme_act = QAction("深色模式", self, checkable=True)
        theme_act.setChecked(self.dark)
        theme_act.triggered.connect(self.toggle_theme)
        menu.addAction(theme_act)
        # v3.19：按需求移除了「跟随 Win+A 弹出」「跟随系统控制中心弹出 / 关闭」
        # 两个开关（功能仍在，托盘右键菜单里还能切换）
        # v3.41：按需求移除「记录控制中心检测日志」菜单项。日志本身仍按设置项
        # `ccwatch_log`（默认开）工作，`_toggle_cc_log` 保留给托盘 / 调试调用。
        close_menu = menu.addMenu("关闭按钮行为")
        close_grp = QActionGroup(close_menu)
        close_grp.setExclusive(True)
        current = self.settings.value("close_action", "tray", type=str)
        for key, text in (("tray", "最小化到托盘（后台常驻）"),
                          ("exit", "直接退出程序")):
            act = QAction(text, close_menu, checkable=True)
            act.setChecked(current == key)
            act.triggered.connect(lambda _=False, k=key: self.set_close_action(k))
            close_grp.addAction(act)
            close_menu.addAction(act)

        auto_hide_act = QAction("自动弹出 5 秒后自动收回", self, checkable=True)
        auto_hide_act.setChecked(self.settings.value("auto_hide", True, type=bool))
        auto_hide_act.triggered.connect(self._toggle_auto_hide)
        menu.addAction(auto_hide_act)
        menu.addSeparator()
        quit_act = QAction("退出", self)
        quit_act.triggered.connect(self._quit_app)
        menu.addAction(quit_act)
        # v3.19：「关于」放在二级菜单最下方
        menu.addSeparator()
        about_act = QAction("关于", self)
        about_act.triggered.connect(self.show_about)
        menu.addAction(about_act)
        return menu

    def _reconnect(self) -> None:
        last = self.settings.value("last_device_mac", "")
        name = self.settings.value("last_device_name", "")
        vendor = self.settings.value("last_device_vendor", "", type=str)
        if last and name:
            self.ctrl.connect_device(DeviceInfo(name, last, vendor=vendor))
        else:
            self._choose_device()

    def _toggle_follow(self, on: bool) -> None:
        self.settings.setValue("follow_win_a", on)
        if hasattr(self, "hotkeys"):
            self.hotkeys.set_follow_win_a(on)

    def _toggle_auto_detect(self, on: bool) -> None:
        self.settings.setValue("auto_detect", bool(on))
        cb = getattr(self, "auto_detect_callback", None)
        if callable(cb):
            cb(bool(on))

    def _toggle_auto_show(self, on: bool) -> None:
        self.settings.setValue("auto_show", bool(on))
        cb = getattr(self, "auto_show_callback", None)
        if callable(cb):
            cb(bool(on))

    def _toggle_pin(self) -> None:
        self.pinned = not self.pinned
        self.pin_btn.setChecked(self.pinned)
        self.pin_btn.setToolTip("取消固定" if self.pinned else "固定浮窗（不随失焦收起）")
        if self.pinned:
            # 固定后不再自动收回
            self._cancel_auto_hide("pinned")

    def _toggle_auto_hide(self, on: bool) -> None:
        """「自动弹出 5 秒后自动收回」开关（v3.18）。"""
        self.settings.setValue("auto_hide", bool(on))
        if not on:
            self._cancel_auto_hide("disabled")

    # ------------------------------------------------------------------ #
    # 显示 / 隐藏 / 定位
    # ------------------------------------------------------------------ #
    def _anchor_geometry(self, height: Optional[int] = None) -> QRect:
        screen = QGuiApplication.screenAt(QCursor_pos()) or QGuiApplication.primaryScreen()
        geo = screen.availableGeometry()
        w = self.size().width()
        h = height if height is not None else self.size().height()
        x = geo.right() - w - EDGE_GAP
        y = geo.bottom() - h - EDGE_GAP
        return QRect(x, y, w, h)

    def _screen_bottom(self) -> int:
        screen = QGuiApplication.screenAt(QCursor_pos()) or QGuiApplication.primaryScreen()
        # availableGeometry 已排除任务栏：bottom() 即任务栏边界线
        return screen.availableGeometry().bottom()

    def show_flyout(self, overlay: bool = False, source: str = "other") -> None:
        """弹出面板。

        overlay=True 表示跟随 Win+A：弹出后再置顶一次，盖在系统控制中心上。
        source: 触发来源（tray-click / hotkey / startup / win-a-follow / other），
                仅用于写日志（任务 C5），以便排查「漏网的自动弹出」。
        """
        self._overlay_mode = overlay
        self._cc_follow = bool(overlay)
        was_visible = self.isVisible()
        # v3.42：每次弹出都重扫一次已配对设备（耳机可能刚在系统里配对好）
        if not self._connected:
            QTimer.singleShot(0, self.refresh_pairs)
        # 先按折叠/展开态收敛高度（不移动窗口），保证锚定几何用的是最终高度
        self._fit_window(animate=False, reposition=False)
        target = self._anchor_geometry()
        if not was_visible:
            # 先把面板放到任务栏边界线（屏幕外）再 show，避免首帧闪在目标位
            self.setGeometry(QRect(target.x(), self._screen_bottom(),
                                   target.width(), target.height()))
            # 窗口级淡入：从 0 开始（旧版从未真正装过 QGraphicsOpacityEffect，
            # 所以「淡入」其实一直没有生效）
            self._set_alpha(0.0)
            self.show()
            if IS_WINDOWS:
                apply_acrylic(self, self.dark)
            self._slide_in(target)
            fade_from = 0.0
        else:
            # 已经可见（例如自动刷新再次弹出）：不要从 0 重淡，避免闪一下
            self._slide_in(target)
            fade_from = self._alpha()
        log_panel_event("show", source)
        self.raise_()
        # 弹出阶段（v3.15）：临时置顶，可见于其它窗口之上；
        # 面板几何停在任务栏边界线以上，不与该矩形重叠，故不盖住任务栏。
        self._popup_topmost()
        self._hiding = False
        self._anim.stop()
        self._anim.setStartValue(fade_from)
        self._anim.setEndValue(1.0)
        self._anim.start()
        # v3.18：自动识别弹出的面板 5s 无人操作自动收回；手动/热键弹出则取消该计时
        if source == "auto":
            self._auto_shown_hold = True
            self._arm_auto_hide()
        else:
            self._auto_shown_hold = False
            self._cancel_auto_hide("manual-show")
        if overlay:
            QTimer.singleShot(120, self._popup_topmost)
        if IS_WINDOWS:
            self._last_cursor_pos = None
            self._outside_timer.start()

    def hide_flyout(self, source: str = "other") -> None:
        log_panel_event("hide", source)
        try:
            self._outside_timer.stop()
        except Exception:
            pass
        self._cancel_auto_hide("hide")
        # 关于页是一个「子页面」：收起面板时先退回主页面，下次弹出直接是主界面
        if getattr(self, "_about_open", False):
            self.hide_about()
        # 任务（v3.16）：收起序列 = sink → 淡出 → hide() → 任务栏补置顶，
        # **全程不再把面板提到任务栏之上**（v3.15 的 restore 已彻底移除）。
        self._log_zstate("HIDE-BEGIN", source=source)
        self._sink_below_taskbar()
        self._hiding = True
        self._anim.stop()
        self._anim.setStartValue(self._alpha())
        self._anim.setEndValue(0.0)
        self._anim.start()
        self._slide_out()                    # 反向滑出
        # 兜底：动画信号在个别平台缺失时仍能收起
        QTimer.singleShot(SLIDE_MS + 60, self._safe_hide)

    def _on_fade_finished(self) -> None:
        """淡出动画结束 → 真正 hide（淡入结束不做任何事）。"""
        if self._hiding:
            self._safe_hide()

    def _safe_hide(self) -> None:
        """淡出动画结束，真正收起面板（v3.16）。

        关键修复：**不再**调用 restore_panel_topmost（旧版会在收起时把面板
        重新设为 HWND_TOPMOST，插到同为 topmost 的任务栏之上 → 收回时又把
        任务栏压下去）。现在收起序列全程不提升面板 z-order：
          1) sink（淡出前，已在 hide_flyout 里做）
          2) hide() 真正隐藏窗口（否则留下 topmost 空窗压住任务栏 / 拦截托盘悬停）
          3) 复位 opacity = 1（否则下次弹出不可见）
          4) hide() 之后对任务栏补一次 HWND_TOPMOST，确保任务栏在最前
        """
        if not self.isVisible():
            self._log_zstate("HIDE-SKIP", reason="not-visible")
            return
        if self._alpha() <= 0.02:
            # 任务 C（v3.11）：任务栏常驻已移除，收起即正常 hide。
            try:
                self._slide_timer.stop()
            except Exception:
                pass
            self._fit_snap_timer.stop()
            self.hide()
            hidden = not self.isVisible()
            # 复位透明度，避免下次弹出整面板透明（需求 4）
            self._opacity.setOpacity(1.0)
            try:
                self.setWindowOpacity(1.0)
            except Exception:
                pass
            # hide() 之后补一次任务栏置顶（需求 5）
            self._raise_tray_topmost()
            self._log_zstate("HIDE-DONE", hidden=hidden, opacity="1.0")
        else:
            self._log_zstate("HIDE-DEFER", opacity=self._alpha())

    def toggle_flyout(self, source: str = "other") -> None:
        """切换显示。source 仅用于日志（tray-click / hotkey / ...）。"""
        # 点托盘图标时：这次「按下」可能已经被 click-outside 判成外部点击并
        # 收起了面板，紧接着的 Trigger 又会把它弹回来 —— 直接忽略这次 toggle
        if (source == "tray_click" and not self.isVisible()
                and (time.monotonic() - self._last_outside_hide) < 0.45):
            return
        if self.isVisible() and self._alpha() > 0.5:
            self.hide_flyout(source=source)
        else:
            self.show_flyout(source=source)

    # ---- z-order：弹出置顶 / 退出沉到任务栏之下（v3.15）----
    def _panel_hwnd(self) -> int:
        """取面板原生窗口句柄（失败返回 0）。"""
        try:
            return int(self.winId())
        except Exception:
            return 0

    def _popup_topmost(self) -> None:
        """弹出阶段：面板临时置顶（可见于其它窗口之上，不盖任务栏）。

        ⚠️ 沙箱为 Linux：z-order 行为无法离线验证，真机见 zorder.log。
        """
        if not IS_WINDOWS:
            return
        try:
            zorder.panel_popup_topmost(self._panel_hwnd())
        except Exception:
            try:
                force_topmost(self)
            except Exception:
                pass

    def _sink_below_taskbar(self) -> None:
        """退出/淡出阶段：面板降到任务栏之下（关 topmost + 插到任务栏之后）。

        ⚠️ 需 Windows 真机确认；日志：%LOCALAPPDATA%\\VivoPodsCC\\zorder.log
        """
        if not IS_WINDOWS:
            return
        try:
            zorder.sink_below_taskbar(self._panel_hwnd())
        except Exception:
            pass

    def _raise_tray_topmost(self) -> None:
        """`hide()` 之后补一次任务栏置顶（v3.16 需求 5）。

        只动任务栏，不动面板 —— 保证收起结束后任务栏在最前。
        """
        if not IS_WINDOWS:
            return
        try:
            zorder.raise_tray_topmost()
        except Exception:
            pass

    def _log_zstate(self, tag: str, **fields) -> None:
        """记录一次 z-order 状态（需求 7）：调用时机 / 可见性 / opacity /
        是否 topmost / hide 是否执行。非 Windows 也记（便于桩验证）。"""
        try:
            extra = {}
            try:
                extra["visible"] = self.isVisible()
            except Exception:
                pass
            try:
                extra["opacity"] = round(float(self._alpha()), 3)
            except Exception:
                pass
            if IS_WINDOWS:
                try:
                    extra["topmost"] = zorder.panel_is_topmost(self._panel_hwnd())
                except Exception:
                    pass
            extra.update(fields)
            zorder.log_state(tag, self._panel_hwnd() if IS_WINDOWS else 0, **extra)
        except Exception:
            pass

    # ---- 仿 Win11 控制中心：面板从任务栏边界线升起 / 沉回边界 ----
    def _mirror_opacity(self, value) -> None:
        """把 windowOpacity 的当前值镜像到 `_opacity`（旧日志 / 测试仍读它）。"""
        try:
            self._opacity.setOpacity(float(value))
        except Exception:
            pass

    def _alpha(self) -> float:
        """当前可见透明度。

        取 windowOpacity 与镜像值中的较小者：镜像值在旧路径（测试直接
        `_opacity.setOpacity(0)`）里是唯一可信来源，两者在正常动画中始终相等。
        """
        try:
            wo = float(self.windowOpacity())
        except Exception:
            wo = 1.0
        try:
            mirror = float(self._opacity.opacity())
        except Exception:
            mirror = wo
        return min(wo, mirror)

    def _set_alpha(self, value: float) -> None:
        """同时设置窗口级透明度与镜像值。"""
        v = max(0.0, min(1.0, float(value)))
        try:
            self.setWindowOpacity(v)
        except Exception:
            pass
        try:
            self._opacity.setOpacity(v)
        except Exception:
            pass

    def _slide_in(self, target: QRect) -> None:
        """起始：面板顶边压在任务栏边界线上（整面板沉入屏幕下方）；
        结束：面板底边停在任务栏边界上方 8px。配合淡入，像从边界线浮起。"""
        bottom = self._screen_bottom()
        start = QRect(target.x(), bottom, target.width(), target.height())
        # 仍写入 `_geo_anim`（v3.11 的动画契约 / 兼容测试），实际位移由
        # `_slide_timer` 以 8ms 间隔驱动（见 _slide_begin）。
        self._geo_anim.stop()
        self._geo_anim.setDuration(SLIDE_MS)
        self._geo_anim.setEasingCurve(QEasingCurve.OutQuart)
        self._geo_anim.setStartValue(start)
        self._geo_anim.setEndValue(target)
        self._slide_begin(start, target, "in")

    def _slide_out(self) -> None:
        """整面板向下沉，直到顶边越过任务栏边界线（完全消失）。"""
        cur = self.geometry()
        bottom = self._screen_bottom()
        end = QRect(cur.x(), bottom, cur.width(), cur.height())
        self._geo_anim.stop()
        self._geo_anim.setDuration(SLIDE_MS)
        self._geo_anim.setEasingCurve(QEasingCurve.OutQuart)
        self._geo_anim.setStartValue(cur)
        self._geo_anim.setEndValue(end)
        self._slide_begin(cur, end, "out")

    # ---- v3.18：高频滑入 / 滑出驱动 ---------------------------------- #
    def _slide_begin(self, start: QRect, end: QRect, tag: str) -> None:
        """只 move()，不改尺寸 / 不触发重排 —— 每帧成本最低的位移方式。"""
        self._slide_timer.stop()
        self.setGeometry(start)
        self._slide_state = {
            "start": start,
            "end": end,
            "tag": tag,
            "t0": time.perf_counter(),
            "last_y": start.y(),
            "frames": 0,
            "ticks": 0,
        }
        self._slide_timer.start()

    def _slide_tick(self) -> None:
        st = self._slide_state
        if st is None:
            self._slide_timer.stop()
            return
        elapsed_ms = (time.perf_counter() - st["t0"]) * 1000.0
        t = min(1.0, elapsed_ms / max(1.0, float(SLIDE_MS)))
        eased = 1.0 - (1.0 - t) ** 4          # OutQuart，与 _geo_anim 一致
        y = int(round(st["start"].y() + (st["end"].y() - st["start"].y()) * eased))
        st["ticks"] += 1
        if y != st["last_y"]:
            st["last_y"] = y
            st["frames"] += 1
            self.move(st["start"].x(), y)     # 仅位移，尺寸不变
        if t >= 1.0:
            self._slide_timer.stop()
            self.setGeometry(st["end"])
            self._log_anim(st)
            self._slide_state = None

    def _log_anim(self, st: dict) -> None:
        """把一次滑动的真实帧率写进 taskbar.log，便于真机核对 60/90fps。"""
        try:
            total = max(1e-6, time.perf_counter() - st["t0"])
            fps = st["frames"] / total
            log(f"ANIM[{st['tag']}] frames={st['frames']} "
                f"ticks={st['ticks']} ms={total * 1000:.0f} fps={fps:.1f}")
        except Exception:
            pass

    # ---- v3.18：自动弹出 5s 无人操作 → 自动收回 ---------------------- #
    def _arm_auto_hide(self) -> None:
        if self.pinned or not self.settings.value("auto_hide", True, type=bool):
            self._cancel_auto_hide("disabled")
            return
        self._auto_hide_armed = True
        self._auto_hide_timer.start()
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def _cancel_auto_hide(self, reason: str = "") -> None:
        was = self._auto_hide_armed
        self._auto_hide_armed = False
        # 用户一旦操作（点面板 / 手动弹出 / 收起），恢复正常的失焦收起
        if reason in ("user-input", "manual-show", "hide", "pinned", "disabled"):
            self._auto_shown_hold = False
        if self._auto_hide_timer.isActive():
            self._auto_hide_timer.stop()
        app = QApplication.instance()
        if app is not None:
            try:
                app.removeEventFilter(self)
            except Exception:
                pass
        if was and reason:
            log(f"AUTO_HIDE[cancel] reason={reason}")

    def _auto_hide_fire(self) -> None:
        self._auto_hide_armed = False
        self._auto_shown_hold = False
        app = QApplication.instance()
        if app is not None:
            try:
                app.removeEventFilter(self)
            except Exception:
                pass
        if not self.isVisible() or self.pinned:
            return
        log(f"AUTO_HIDE[fire] {AUTO_HIDE_MS}ms 内无操作，自动收回")
        self.hide_flyout(source="auto_timeout")

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        """自动弹出期间：用户一旦点击 / 滚轮 / 按键，就取消 5s 自动收回。"""
        if self._auto_hide_armed and event.type() in (
                QEvent.MouseButtonPress, QEvent.MouseButtonDblClick,
                QEvent.Wheel, QEvent.KeyPress):
            try:
                w = obj if isinstance(obj, QWidget) else None
                if w is not None and (w is self or self.isAncestorOf(w)):
                    self._cancel_auto_hide("user-input")
            except Exception:
                pass
        return super().eventFilter(obj, event)

    def show_after_win_a(self) -> None:
        """系统控制中心已弹出（Win+A），在它上方叠加浮窗；
        再次按 Win+A 关闭控制中心时同步收起浮窗。"""
        if self._overlay_mode and self.isVisible() and self._alpha() > 0.5:
            self.hide_flyout()
        else:
            self._cc_follow = True
            self.show_flyout(overlay=True)

    # ------------------------------------------------------------------ #
    # 事件
    # ------------------------------------------------------------------ #
    def event(self, e: QEvent) -> bool:
        if e.type() == QEvent.ActivationChange:
            if self.isActiveWindow():
                # 任务 C（v3.11）：**已删除**「任务栏按钮点击」推断路径。
                # 旧逻辑在「窗口从屏幕外停放态被激活」时 toggle 面板，曾被
                # 其它程序抢焦点 / 置顶操作**误触发**（面板自己弹出来）。
                # 现在面板不再有自己的任务栏按钮，也无需从激活推断。
                # 用户点击了浮窗：退出叠加模式，恢复正常失焦收起，
                # 同时不再跟随系统控制中心的关闭
                self._overlay_mode = False
                self._cc_follow = False
                self._auto_shown_hold = False   # 用户点了面板：恢复失焦收起
            else:
                self._defer_timer.start()
        return super().event(e)

    def _maybe_hide(self) -> None:
        # v3.49：档位弹窗是面板的延伸（独立顶层窗口 Qt.Tool）。它一显示，
        # activeWindow 就变成弹窗，这里会误判「面板失焦」把整个面板收起来。
        # 弹窗可见时直接跳过 —— 真正的收起等弹窗关掉后的下一轮判定。
        pop_ui = getattr(self, "_level_popup", None)
        if pop_ui is not None and pop_ui.isVisible():
            return
        if (self.pinned or self._overlay_mode or self._auto_shown_hold
                or not self.isVisible()):
            return
        aw = QApplication.activeWindow()
        pop = QApplication.activePopupWidget()
        if aw is not self and pop is None:
            self.hide_flyout()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and event.position().y() <= 42:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if hasattr(self, "_drag_pos") and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def nativeEvent(self, eventType, message):
        if IS_WINDOWS and eventType == b"windows_generic_MSG":
            msg = wintypes_MSG(message)
            if msg.message == 0x0312:  # WM_HOTKEY
                self.toggle_flyout()
                return True, 0
        return super().nativeEvent(eventType, message)


def _mouse_pressed_since_last() -> bool:
    """自上次调用以来是否按下过鼠标左/右键。

    用 `GetAsyncKeyState` 的**低位**（0x0001 = 自上次查询后被按过），
    比读高位更可靠：80ms 轮询一次也不会漏掉一次快速点击。
    非 Windows 恒为 False（走原有的失焦收起逻辑）。
    """
    if not IS_WINDOWS:
        return False
    try:
        u = ctypes.windll.user32
        return bool(u.GetAsyncKeyState(0x01) & 0x0001) or \
            bool(u.GetAsyncKeyState(0x02) & 0x0001)
    except Exception:
        return False


def QCursor_pos() -> QPoint:
    from PySide6.QtGui import QCursor
    return QCursor.pos()


def wintypes_MSG(message):
    """把 PySide6 传入的 MSG 指针转为 ctypes 结构。"""
    from ctypes import wintypes
    return wintypes.MSG.from_address(int(message))
