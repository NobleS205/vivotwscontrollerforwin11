"""
v3.34 验证：只对支持型号弹窗 + 睡眠 / 锁屏恢复。

背景：
  - 电脑上还连着 HUAWEI 手机 / 笔记本等设备时，程序一看到名字里带 HUAWEI
    就当成耳机弹面板；连接又必然失败，60 秒兜底重连于是变成「每分钟弹一次」。
  - 电脑开着挂机，夜里睡过一觉后托盘图标消失、蓝牙链路也不再恢复。

本脚本覆盖（Linux 可跑，Qt 用 offscreen）：
  1. 版本号三处一致（V11.46.41 / v3.38）
  2. 型号白名单：手机 / 笔记本 / 未适配型号一律不支持
  3. hub.discover 过滤 + connect_device 拒绝未支持设备
  4. 自动识别：未支持设备不弹窗、不连接；已弹过的设备不重复弹
  5. 兜底重连静默（popup=False）
  6. 睡眠 / 锁屏信号：时钟跳变与解锁各触发一次
  7. app / tray 接线：SessionWatcher、_after_resume、remount

运行：python3 tests/verify_v334.py
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QCoreApplication  # noqa: E402

_qt = QCoreApplication.instance() or QCoreApplication([])

import appmeta  # noqa: E402
from pods import autoconnect, btdevices  # noqa: E402
from pods.detect import is_supported_device, vendor_for  # noqa: E402
from pods.hub import DeviceInfo, PodsHub  # noqa: E402
from ui.power import SLEEP_DRIFT_S, SessionWatcher  # noqa: E402

FAILS: list[str] = []


def check(cond, desc: str, extra: str = "") -> None:
    print(("[PASS] " if cond else "[FAIL] ") + desc + (f"  ({extra})" if extra else ""))
    if not cond:
        FAILS.append(desc)


def read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


# --------------------------------------------------------------------------- #
# 1. 版本号
# --------------------------------------------------------------------------- #
check(appmeta.APP_VERSION == "11.46.41", "appmeta 显示版本为 11.46.41",
      appmeta.APP_VERSION)
check(appmeta.version_text() == "软件版本 V11.46.41", "关于页版本文案一致")

readme = read("README.md")
head = readme.split("### v3.33")[0]
check("### v3.34" in head, "README 顶部是 v3.34 更新要点")
check("弹窗" in head and "睡眠" in head, "README 写明弹窗与睡眠修复")

version_txt = read("VERSION.txt")
check("v3.50" in version_txt and "V11.46.41" in version_txt,
      "VERSION.txt 版本标记一致")

# --------------------------------------------------------------------------- #
# 2. 型号白名单
# --------------------------------------------------------------------------- #
SUPPORTED = [
    "HUAWEI FreeBuds Pro 5", "HUAWEI FreeClip 2", "FreeBuds Pro 5",
    "HONOR Earbuds 2", "HUAWEI FreeBuds Studio",
    "vivo TWS 4", "vivo TWS 3e", "iQOO TWS 2", "vivo TWS 5 Hi-Fi",
]
UNSUPPORTED = [
    "HUAWEI MateBook X Pro", "HONOR MagicBook 14", "HUAWEI P60",
    "HUAWEI Watch GT 4", "HUAWEI Sound Joy", "vivo X100", "iQOO 12",
    "Xiaomi Buds 5", "HUAWEI FreeBuds 7",
]
for _n in SUPPORTED:
    check(is_supported_device(_n), f"支持型号：{_n}")
for _n in UNSUPPORTED:
    check(not is_supported_device(_n), f"拒绝型号：{_n}")

check(vendor_for("HUAWEI MateBook X Pro") == "", "笔记本不再判成华为耳机")
check(vendor_for("HONOR MagicBook 14") == "", "荣耀笔记本不再判成耳机")
check(vendor_for("vivo X100") == "", "vivo 手机不再判成耳机")
check(vendor_for("HUAWEI FreeBuds 7") == "huawei", "未适配的耳机仍判对品牌")

# --------------------------------------------------------------------------- #
# 3. hub 过滤 / 拒绝
# --------------------------------------------------------------------------- #
hub = PodsHub()
hub._vivo.discover = lambda: [  # type: ignore[method-assign]
    DeviceInfo("vivo TWS 4", "AA:00:00:00:00:01"),
    DeviceInfo("vivo X100", "AA:00:00:00:00:02"),
]
hub._ensure_huawei = lambda: None  # type: ignore[method-assign]
names = [d.name for d in hub.discover()]
check(names == ["vivo TWS 4"], "discover 只列支持型号", str(names))

hub2 = PodsHub()
errors: list[str] = []
hub2.error.connect(errors.append)
hub2.connect_device(DeviceInfo("HUAWEI MateBook X Pro", "AA:00:00:00:00:03"))
check(hub2.info is None, "未支持设备不会成为当前设备")
check(any("暂不支持" in e for e in errors), "未支持设备给出明确提示", str(errors))

# --------------------------------------------------------------------------- #
# 4. 自动识别：不弹窗 / 不重复弹
# --------------------------------------------------------------------------- #
class _Settings:
    def __init__(self):
        self.d: dict = {}

    def value(self, key, default=None, type=None):
        return self.d.get(key, default)

    def setValue(self, key, value):
        self.d[key] = value


class _Hub:
    def __init__(self):
        self.info = None
        self.is_connected = False
        self.calls: list[str] = []

    def connect_device(self, info):
        self.info = info
        self.is_connected = False
        self.calls.append(info.name)


class _Dev:
    def __init__(self, name, mac):
        self.name = name
        self.mac = mac

    @property
    def key(self):
        return self.mac.upper()


_devices: list[_Dev] = []
_orig_match = btdevices.connected_devices_matching
btdevices.connected_devices_matching = (
    lambda pred: [d for d in _devices if pred(d.name)])

try:
    fake_hub = _Hub()
    mgr = autoconnect.AutoConnectManager(fake_hub, _Settings(), poll_ms=10 ** 9)
    pops: list[str] = []
    mgr.auto_connected.connect(lambda i: pops.append(i.name))

    # a) 笔记本电脑：不弹、不连
    _devices[:] = [_Dev("HUAWEI MateBook X Pro", "AA:00:00:00:00:11")]
    mgr.poll()
    check(not pops, "未支持设备不弹窗")
    check(not fake_hub.calls, "未支持设备不发起连接")
    check(mgr._seen == set(), "未支持设备不进入已连接快照")

    # b) 支持设备：弹一次
    _devices[:] = [_Dev("HUAWEI FreeBuds Pro 5", "AA:00:00:00:00:12")]
    mgr.poll()
    check(pops == ["HUAWEI FreeBuds Pro 5"], "支持设备弹一次", str(pops))

    # c) 仍连着：不重复弹
    mgr.poll()
    mgr.poll()
    check(len(pops) == 1, "保持连接期间不重复弹窗", str(pops))

    # d) 断开再连：允许再弹一次
    _devices[:] = []
    mgr.poll()
    _devices[:] = [_Dev("HUAWEI FreeBuds Pro 5", "AA:00:00:00:00:12")]
    mgr._last_attempt.clear()
    mgr.poll()
    check(len(pops) == 2, "断开后重连会再弹一次", str(pops))

    # e) 兜底重连：只连不弹
    fake_hub.info = DeviceInfo("HUAWEI FreeBuds Pro 5",
                               "AA:00:00:00:00:12", vendor="huawei")
    fake_hub.is_connected = False
    mgr._last_attempt.clear()
    pops.clear()
    mgr.poll()
    check(not pops, "兜底重连不弹窗")
finally:
    btdevices.connected_devices_matching = _orig_match

# --------------------------------------------------------------------------- #
# 5. 睡眠 / 锁屏
# --------------------------------------------------------------------------- #
_mono = [1000.0]
_wall = [1000.0]
_locked = [False]
watcher = SessionWatcher(clock=lambda: _mono[0], wall=lambda: _wall[0],
                         lock_probe=lambda: _locked[0])
woke: list[float] = []
unlocked: list[bool] = []
watcher.woke.connect(woke.append)
watcher.unlocked.connect(lambda: unlocked.append(True))

_mono[0] += 15
_wall[0] += 15
r = watcher.tick()
check(not woke and r["slept"] == 0.0, "正常轮询不误判睡眠")

_mono[0] += 15
_wall[0] += 7200
r = watcher.tick()
check(len(woke) == 1 and r["slept"] >= SLEEP_DRIFT_S,
      "时钟跳变判定睡眠", str(r))

_locked[0] = True
_mono[0] += 15
_wall[0] += 15
watcher.tick()
_locked[0] = False
_mono[0] += 15
_wall[0] += 15
r = watcher.tick()
check(len(unlocked) == 1 and r["unlocked"], "锁屏→解锁发一次信号")

# --------------------------------------------------------------------------- #
# 6. app / tray 接线
# --------------------------------------------------------------------------- #
app_py = read("app.py")
check("from ui.power import SessionWatcher" in app_py, "app 引入睡眠监控")
check("self.session.woke.connect(self._on_system_woke)" in app_py,
      "接入唤醒信号")
check("self.session.unlocked.connect(self._on_session_unlocked)" in app_py,
      "接入解锁信号")
check("self.tray.remount(reason)" in app_py, "恢复时重挂托盘")
check("self.auto.notify_resume()" in app_py, "恢复时重置自动识别")
check("self.ctrl.disconnect()" in app_py and "_reconnect_after_resume" in app_py,
      "恢复时重置链路并重连")
check("self.session.stop()" in app_py, "退出时停止监控")
check("is_supported_device(last_name)" in app_py, "启动记忆设备也要过白名单")
check("if not is_supported_device(getattr(info" in app_py,
      "自动连接回调再验一次型号")

tray_py = read("ui/tray.py")
check("def remount" in tray_py, "托盘提供重挂方法")
check("QTimer.singleShot(400, self._remount_show)" in tray_py,
      "重挂后延迟 show")

auto_py = read("pods/autoconnect.py")
check("is_supported_device" in auto_py, "自动识别使用严格白名单")
check("popup: bool = True" in auto_py, "连接入口支持静默模式")
check("notify_resume" in auto_py, "自动识别支持唤醒重置")

print()
if FAILS:
    print(f"{len(FAILS)} 项失败：")
    for name in FAILS:
        print("  -", name)
    raise SystemExit(1)
print("全部通过")
