"""
系统托盘：常驻图标、左键唤出浮窗、右键快捷菜单（设备、演示、主题、自启、退出）。
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from appmeta import APP_NAME
from pods.hub import OPPO_DEMO_MODELS
from . import autostart
from .theme import ICONS
from .widgets import svg_icon
from PySide6.QtCore import QRectF
from .taskbar import (TrayPromoter, apply_tray_promotion,
                      current_exe_path, promo_tooltip)
from .taskbar_icon import build_tray_icon

IS_WINDOWS = sys.platform == "win32"


def _shell_tray_hwnd() -> int:
    """当前 Explorer 任务栏窗口句柄（0 = 取不到）。

    Explorer 重启后这个句柄会变，而 Qt 的托盘图标（Shell_NotifyIcon 注册项）
    有时不会自动恢复 —— 用户看到的现象就是「程序好像被杀了，托盘图标没了」。
    """
    if not IS_WINDOWS:
        return 0
    try:
        import ctypes

        u = ctypes.WinDLL("user32.dll")
        u.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        u.FindWindowW.restype = ctypes.c_void_p
        h = u.FindWindowW("Shell_TrayWnd", None)
        return int(h or 0)
    except Exception:
        return 0


def build_app_icon() -> QIcon:
    """应用图标（耳机实物图的多尺寸 QIcon）；资源缺失时回退矢量字形。"""
    try:
        from .appicon import app_icon
        icon = app_icon(dark=True)
        if not icon.isNull():
            return icon
    except Exception:
        pass
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    svg_icon("headphone", "#FFFFFF", 48).render(p, QRectF(8, 8, 48, 48))
    p.end()
    return QIcon(pm)


class TrayController(QSystemTrayIcon):
    def __init__(self, app, flyout, controller, settings, parent=None) -> None:
        super().__init__(parent)
        self.app = app
        self.flyout = flyout
        self.ctrl = controller
        self.settings = settings
        # 任务 C2（v3.10）：托盘图标改为仿 macOS AirPods 的单色成对剪影，
        # 深色/浅色任务栏都能看清（跟随当前主题）。
        self._pair_color = "#FFFFFF" if settings.value("dark", True, type=bool) \
            else "#1A1A1A"
        self.setIcon(build_tray_icon(self._pair_color))
        self.setToolTip(APP_NAME)
        self.flyout.bud_battery_callback = self._on_buds_battery
        self.activated.connect(self._on_activated)

        # 任务 C（v3.11）：悬停/启发式自动弹出已全部删除，唯一入口 = 托盘点击。

        # 任务 C1（v3.10）：把托盘图标提到任务栏直显（可逆，默认开）。
        self._promoter = None
        if IS_WINDOWS and settings.value("promote_tray", True, type=bool):
            self._start_promotion()

        menu = QMenu()
        show_act = QAction("显示控制面板", menu)
        show_act.triggered.connect(lambda: flyout.show_flyout())
        menu.addAction(show_act)

        self.device_menu = menu.addMenu("连接设备")
        self.devices_note = QAction("点击刷新", menu)
        self.devices_note.triggered.connect(self.refresh_devices)
        self.device_menu.addAction(self.devices_note)
        self.device_menu.aboutToShow.connect(self.refresh_devices)

        # v3.39：本机音频链路（协议 / 编码 / 标称码率 / 端点格式）
        link_act = QAction("音频链路信息…", menu)
        link_act.triggered.connect(self.show_link_info)
        menu.addAction(link_act)

        # 与浮窗菜单保持一致：两个品牌的演示合成一个二级入口
        demo_menu = menu.addMenu("演示模式")
        demo_vivo = QAction("vivo TWS（演示）", demo_menu)
        demo_vivo.triggered.connect(lambda: controller.connect_demo("vivo"))
        demo_menu.addAction(demo_vivo)
        demo_hw = QAction("华为 FreeBuds Pro 5（演示）", demo_menu)
        demo_hw.triggered.connect(lambda: controller.connect_demo("huawei"))
        demo_menu.addAction(demo_hw)
        demo_op = demo_menu.addMenu("OPPO / 一加 / realme（演示）")
        for _label, _model in OPPO_DEMO_MODELS:
            _act = QAction(_label, demo_op)
            _act.triggered.connect(
                lambda _=False, m=_model: controller.connect_demo("oppo", m))
            demo_op.addAction(_act)

        # 注意：这个属性叫 autodetect_act，别和下面「开机自启动」的 auto_act 混了
        self.autodetect_act = QAction("自动识别并连接耳机", menu, checkable=True)
        self.autodetect_act.setChecked(settings.value("auto_detect", True, type=bool))
        self.autodetect_act.triggered.connect(self._toggle_auto_detect)
        menu.addAction(self.autodetect_act)
        menu.addSeparator()

        theme_act = QAction("深色模式", menu, checkable=True)
        theme_act.setChecked(settings.value("dark", True, type=bool))
        theme_act.triggered.connect(flyout.toggle_theme)
        self.theme_act = theme_act
        menu.addAction(theme_act)

        follow_act = QAction("跟随 Win+A 弹出", menu, checkable=True)
        follow_act.setChecked(settings.value("follow_win_a", True, type=bool))
        follow_act.triggered.connect(lambda on: flyout._toggle_follow(on))
        menu.addAction(follow_act)

        cc_act = QAction("跟随系统控制中心弹出 / 关闭", menu, checkable=True)
        cc_act.setChecked(settings.value("follow_control_center", False, type=bool))
        cc_act.triggered.connect(flyout.set_follow_control_center)
        menu.addAction(cc_act)

        close_menu = menu.addMenu("关闭按钮行为")
        close_grp = QActionGroup(menu)
        close_grp.setExclusive(True)
        current = settings.value("close_action", "tray", type=str)
        for key, text in (("tray", "最小化到托盘（后台常驻）"),
                          ("exit", "直接退出程序")):
            act = QAction(text, menu, checkable=True)
            act.setChecked(current == key)
            act.triggered.connect(lambda _=False, k=key: flyout.set_close_action(k))
            close_grp.addAction(act)
            close_menu.addAction(act)

        promote_act = QAction("在任务栏直接显示托盘图标", menu, checkable=True)
        promote_act.setChecked(settings.value("promote_tray", True, type=bool))
        promote_act.triggered.connect(self._toggle_promotion)
        if not IS_WINDOWS:
            promote_act.setEnabled(False)
        self.promote_act = promote_act
        menu.addAction(promote_act)
        # v3.38：勾选与否看「注册表里的命令是否就是当前 exe」，而不是
        # 「有没有这条值」—— 换目录 / 重装后旧值还在，旧实现会照着亮勾，
        # 但那个 exe 已经不在了，于是「勾着却不开机启动」。
        self._autostart_state = autostart.state() if IS_WINDOWS else autostart.STATE_OFF
        startup_act = QAction("开机自启动", menu, checkable=True)
        startup_act.setChecked(self._autostart_state == autostart.STATE_OK)
        startup_act.triggered.connect(self._toggle_autostart)
        if not IS_WINDOWS:
            startup_act.setEnabled(False)
        self.auto_act = startup_act
        menu.addAction(startup_act)
        if self._autostart_state in (autostart.STATE_MOVED,
                                     autostart.STATE_BLOCKED):
            # 只在这两种「看起来开着、其实不会启动」的情况下多一行灰字，
            # 正常时菜单不因此变长
            note = QAction("  · " + autostart.status_text(self._autostart_state),
                           menu)
            note.setEnabled(False)
            menu.addAction(note)

        menu.addSeparator()
        quit_act = QAction("退出", menu)
        quit_act.triggered.connect(self._quit)
        menu.addAction(quit_act)
        self.setContextMenu(menu)

        # ---- 托盘图标自愈（v3.28）----
        # 「挂机一段时间后软件不见了」很常见其实是 Explorer 重启把托盘图标
        # 弄丢了（进程还活着）。每 20 秒核对一次任务栏句柄与图标可见性，
        # 发现异常就重新挂载，用户无需重启程序。
        self._tray_hwnd = _shell_tray_hwnd()
        self._heal_count = 0
        self._heal_timer = QTimer(self)
        self._heal_timer.setInterval(20_000)
        self._heal_timer.timeout.connect(self._self_heal)
        self._heal_timer.start()

    def _self_heal(self) -> None:
        """托盘图标 / 任务栏归属的自愈检查（失败静默，绝不抛到 Qt 里）。"""
        try:
            h = _shell_tray_hwnd()
            explorer_restarted = bool(h and self._tray_hwnd and h != self._tray_hwnd)
            if explorer_restarted:
                self._tray_hwnd = h
                self.remount("Explorer 重启")
                return
            elif h:
                self._tray_hwnd = h
            if not self.isVisible():
                self.remount("图标不可见")
        except Exception as exc:
            try:
                from ui import keepalive
                keepalive.log_runtime(f"托盘自愈异常：{exc}")
            except Exception:
                pass

    def remount(self, reason: str = "") -> None:
        """重新把图标挂到通知区域（v3.34：睡眠唤醒 / 解锁 / Explorer 重启）。

        `hide()` + 延迟 `show()` 会重新走一遍 `Shell_NotifyIcon(NIM_ADD)` ——
        这是 Qt 层面唯一可靠的「重挂」手段。紧接着按设置再提权一次：Windows
        唤醒后常把图标丢进「^」溢出区，只重挂不重申会出现「图标在、但看不见」。
        """
        self._heal_count += 1
        try:
            from ui import keepalive
            keepalive.log_runtime(f"重挂托盘图标（{reason or '手动'}）")
        except Exception:
            pass
        try:
            self.hide()
        except Exception:
            pass
        QTimer.singleShot(400, self._remount_show)

    def _remount_show(self) -> None:
        try:
            self.show()
        except Exception:
            pass
        # 唤醒后 Explorer 可能把图标塞进溢出区 → 再提权一次（写 IsPromoted=1）
        try:
            if not IS_WINDOWS:
                return
            if not self.settings.value("promote_tray", True, type=bool):
                return
            apply_tray_promotion(current_exe_path(), True, promo_tooltip())
        except Exception:
            pass

    def _on_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.Trigger:
            self.flyout.toggle_flyout(source="tray_click")

    # ---- 任务 C1：托盘提权（提到任务栏直显）----
    def _start_promotion(self) -> None:
        """延迟几秒后把托盘图标提到任务栏直显（Explorer 建记录有延迟）。"""
        try:
            exe = current_exe_path()
            self._promoter = TrayPromoter(exe, promo_tooltip(), self)
            self._promoter.start()
        except Exception:
            pass

    def _toggle_promotion(self, on: bool) -> None:
        """托盘菜单切换「在任务栏直接显示」（写入可逆：关掉置 0）。"""
        self.settings.setValue("promote_tray", bool(on))
        if not IS_WINDOWS:
            return
        try:
            info = apply_tray_promotion(current_exe_path(), bool(on),
                                        promo_tooltip())
            from .taskbar import log_tray_state
            log_tray_state("toggle", enable=bool(on), **{
                k: v for k, v in info.items() if k != "exe"})
        except Exception:
            pass
        if on:
            self._start_promotion()


    # v3.13：托盘图标不再含电量数字（仅双耳图形），电量只写进悬停提示
    def _on_buds_battery(self, left: int, right: int) -> None:
        try:
            from .taskbar_icon import tray_tooltip
            self.setToolTip(tray_tooltip(left, right))
        except Exception:
            pass

    def refresh_tray_icon(self, dark: bool) -> None:
        """主题切换后刷新托盘成对剪影颜色（暗色→白，浅色→深）。"""
        self._pair_color = "#FFFFFF" if dark else "#1A1A1A"
        self.setIcon(build_tray_icon(self._pair_color))

    def refresh_devices(self) -> None:
        self.device_menu.clear()
        devices = self.ctrl.discover()
        if devices:
            from pods.detect import vendor_label as _vendor_label
            for d in devices:
                vendor = getattr(d, "vendor", "")
                text = d.name + (f"　·　{_vendor_label(vendor)}" if vendor else "")
                act = QAction(text, self.device_menu)
                act.triggered.connect(lambda _=False, info=d: self.ctrl.connect_device(info))
                self.device_menu.addAction(act)
        else:
            act = QAction("未发现已配对的耳机（vivo / 华为）", self.device_menu)
            act.setEnabled(False)
            self.device_menu.addAction(act)

    def show_link_info(self) -> None:
        """「音频链路信息」小面板（v3.39）：协议 / 编码 / 标称码率 / 端点格式。"""
        try:
            from . import linkinfo
            dark = self.settings.value("dark", True, type=bool)
            self._link_dlg = linkinfo.show_link_info(None, dark=dark)
        except Exception as exc:
            try:
                from ui import keepalive
                keepalive.log_runtime(f"打开音频链路面板失败：{exc}")
            except Exception:
                pass

    def _toggle_auto_detect(self, on: bool) -> None:
        """托盘菜单切换自动识别；实际启停由 app 层的 AutoConnectManager 负责。"""
        self.settings.setValue("auto_detect", bool(on))
        cb = getattr(self, "auto_detect_callback", None)
        if callable(cb):
            cb(bool(on))

    # ------------------------------------------------------------------ #
    # 开机自启动（v3.38，实现见 ui/autostart.py）
    # ------------------------------------------------------------------ #
    def _refresh_autostart_ui(self, st: str) -> None:
        self._autostart_state = st
        try:
            self.auto_act.setChecked(st == autostart.STATE_OK)
        except Exception:
            pass

    def _toggle_autostart(self, on: bool) -> None:
        """勾选 / 取消开机自启。

        v3.38：以前这里写注册表不验结果，`console=False` 时异常连 stderr 都
        没有（指向 devnull），用户只看到一个亮着的勾。现在：
          · 命令行整条加引号 + `--autostart`（路径带空格也不会失效）；
          · 写完立刻回读比对，失败就把勾撤回去并弹提示；
          · 顺手清掉 StartupApproved 的禁用标记（任务管理器里关过一次，
            光重写 Run 键是救不回来的）。
        """
        if not IS_WINDOWS:
            return
        from ui import keepalive
        ok, detail = autostart.enable() if on else autostart.disable()
        self._refresh_autostart_ui(autostart.state())
        if ok:
            keepalive.log_runtime(
                f"开机自启：{'开启' if on else '关闭'}（{detail}）")
            return
        keepalive.log_runtime(f"开机自启设置失败：{detail}")
        try:
            self.showMessage(APP_NAME, f"开机自启动设置失败：{detail}",
                             QSystemTrayIcon.Warning, 6000)
        except Exception:
            pass

    def _quit(self) -> None:
        try:
            from ui import keepalive
            keepalive.log_runtime("用户从托盘菜单点了退出")
        except Exception:
            pass
        cb = getattr(self, "quit_callback", None)
        if callable(cb):
            cb()
        else:
            from PySide6.QtWidgets import QApplication
            QApplication.quit()
