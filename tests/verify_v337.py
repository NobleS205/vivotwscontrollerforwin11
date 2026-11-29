"""
v3.37 验证：新增 OPPO / 一加 / realme 支持，且原有品牌行为不变。

背景：
  - OPPO 系耳机的控制通道同样是经典蓝牙 RFCOMM，但帧格式（0xAA + 变长长度、
    CMD/SEQ/PLEN）和命令字与 vivo GAIA、华为 0x5A 完全不同；
  - OPPO 没有公开的按型号能力表，ANC / 空间音频只能以「耳机回包」为准。

本脚本覆盖（Linux 可跑，Qt offscreen）：
  1. 版本号三处一致（V11.46.41 / v3.38）
  2. 型号识别：三条产品线放行，OPPO 手机 / 手表 / 一加手机不误判
  3. 协议：X4 实测帧逐字节对齐、半包/粘包、电量、降噪、空间音频、功能开关、固件
  4. ANC 判定：只回「关闭」不算支持；回降噪 / 通透才补分区
  5. 控制器演示链路：电量 / 佩戴 / 固件 / 降噪 / 空间音频 / 游戏模式
  6. hub 路由与面板显隐：OPPO 走同一套「出声模式」与「空间音频」控件
  7. 切回 vivo 演示：原品牌功能不受影响
  8. 自动识别：OPPO 耳机弹窗，OPPO 手机不弹
  9. app / tray 接线（--demo=oppo、托盘演示菜单）

运行：python3 tests/verify_v337.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

_qt = QApplication.instance() or QApplication([])

import appmeta  # noqa: E402
from oppo import oppo_protocol as op  # noqa: E402
from oppo.controller import EarbudController as OppoController  # noqa: E402
from oppo.oppo_models import display_name, find_model, is_family_name  # noqa: E402
from pods import autoconnect, btdevices  # noqa: E402
from pods.detect import OPPO, VIVO, is_supported_device, vendor_for  # noqa: E402
from pods.hub import PodsHub  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402

FAILS: list[str] = []


def check(cond, desc: str, extra: str = "") -> None:
    print(("[PASS] " if cond else "[FAIL] ") + desc + (f"  ({extra})" if extra else ""))
    if not cond:
        FAILS.append(desc)


def read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def pump(seconds: float, until=None) -> None:
    end = time.time() + seconds
    while time.time() < end:
        _qt.processEvents()
        if until is not None and until():
            return
        time.sleep(0.02)


# --------------------------------------------------------------------------- #
# 1. 版本号
# --------------------------------------------------------------------------- #
print("== 1. 版本 ==")
check(appmeta.APP_VERSION == "11.46.41", "显示版本 11.46.41", appmeta.APP_VERSION)
check("V11.46.41" in read("README.md"), "README 记录 V11.46.41")
check("v3.38" in read("VERSION.txt"), "VERSION.txt 包标记 v3.38")


# --------------------------------------------------------------------------- #
# 2. 型号识别
# --------------------------------------------------------------------------- #
print("== 2. 型号识别 ==")
for name in ("OPPO Enco X4", "OPPO Enco Air3", "OPPO Enco Free4",
             "OnePlus Buds Pro 3", "OnePlus Nord Buds 3",
             "realme Buds Air 6 Pro"):
    check(vendor_for(name) == OPPO and is_supported_device(name),
          f"识别 OPPO 系：{name}", vendor_for(name))

for name in ("OPPO Find X8", "OPPO Watch 4 Pro", "OPPO Pad 3",
             "OnePlus 13", "realme GT7"):
    check(vendor_for(name) == "" and not is_supported_device(name),
          f"不误判非耳机：{name}", vendor_for(name))

check(find_model("OPPO Enco X4 (L)") == "OPPO Enco X4", "带 (L) 后缀仍能匹配")
check(find_model("OPPO Enco X4 Ultra") is None, "未列出的型号不硬套")
check(is_family_name("OPPO Enco X4 Ultra"), "新型号按家族放行")
check(display_name("OnePlus Buds Pro 3") == "OnePlus Buds Pro 3", "规范名显示")
check(vendor_for("HUAWEI FreeBuds Pro 5") == "huawei", "华为识别不受影响")
check(vendor_for("vivo TWS 4") == "vivo", "vivo 识别不受影响")


# --------------------------------------------------------------------------- #
# 3. 协议层
# --------------------------------------------------------------------------- #
print("== 3. 协议 ==")
check(op.cmd_battery().hex(" ") == "aa 07 00 00 06 01 f0 00 00",
      "电量查询帧与 X4 实测一致", op.cmd_battery().hex(" "))

blob = (op.frame(0x8106, 0xF0, bytes([0, 3, 1, 0xC6, 2, 0xC6, 3, 0x46]))
        + op.frame(0x812A, 0x06, b"\x00\x01"))
dec = op.Decoder()
part1 = dec.offer(blob[:7])
part2 = dec.offer(blob[7:])
frames = part1 + part2
check(len(frames) == 2 and frames[0].cmd == 0x8106 and frames[1].cmd == 0x812A,
      "分片 + 粘包重组", str([hex(f.cmd) for f in frames]))

bat = op.parse_battery(frames[0].payload)
check(bat and bat.left == 70 and bat.left_charging and bat.case == 70
      and not bat.case_charging, "电量解析（bit7=充电）")

for idx, ui in ((1, 0), (0, 1), (2, 2), (7, 0), (8, 2), (4, 0)):
    payload = bytes([0, 1, 1]) + (1 << idx).to_bytes(idx // 8 + 1, "little")
    check(op.parse_noise(payload) == ui, f"降噪档位 {idx} → UI {ui}")

check(op.cmd_noise_set(0).hex(" ").endswith("01 01 02"), "降噪（开）掩码 = 0x02")
check(op.cmd_noise_set(1).hex(" ").endswith("01 01 01"), "关闭掩码 = 0x01")
check(op.cmd_noise_set(2).hex(" ").endswith("01 01 04"), "通透掩码 = 0x04")

check(op.parse_spatial(b"\x00\x02") == 2, "空间音频（头部跟踪）解析")
check(op.cmd_spatial_set(1) == op.frame(0x0422, 0x07, b"\x01")
      and op.cmd_spatial_set(0) == op.frame(0x0422, 0x07, b"\x00"),
      "空间音频写入帧（开/关）")

sw = op.parse_switch_values(bytes([0, 5, 4, 1, 6, 0, 17, 1, 27, 1, 59, 0]))
check(sw and sw[op.SWITCH_GAME] == 0 and sw[op.SWITCH_SPATIAL_V1] == 1,
      "功能开关解析", str(sw))

check(op.parse_firmware(b"\x00\x17" + b"1,2,116,2,2,116,3,2,100") == "116 / 116 / 100",
      "固件 CSV 解析")


# --------------------------------------------------------------------------- #
# 4. ANC 判定（只回关闭不算）
# --------------------------------------------------------------------------- #
print("== 4. ANC 判定 ==")
off_only = OppoController()
off_only._handle_noise(bytes([0x00, 0x01, 0x01, 0x01]))   # bit0 = 关闭
check(not off_only.features.has("noise"), "仅回报「关闭」不补降噪分区")
anc = OppoController()
anc._handle_noise(bytes([0x00, 0x01, 0x01, 0x02]))        # bit1 = 降噪
check(anc.features.has("noise"), "回报降噪后补出分区")

# 面板联动：能力是在连接后补的，不能等空间音频信号才顺带刷出来
from oppo import oppo_features as of  # noqa: E402
panel_ctrl = OppoController()
panel = FlyoutWindow(panel_ctrl, QSettings(
    os.path.join(tempfile.gettempdir(), "v337_oppo_panel.ini"),
    QSettings.IniFormat))
panel._connected = True
panel._apply_feature_visibility()
check(panel.noise_seg.isHidden(), "初始（未回包）不显示降噪")
panel_ctrl._grant(of.NOISE)
panel_ctrl.noise_mode.emit(0)
pump(0.2)
check(not panel.noise_seg.isHidden(), "降噪回包后面板立即补出分区")
panel.close()


# --------------------------------------------------------------------------- #
# 5. 控制器演示链路
# --------------------------------------------------------------------------- #
print("== 5. 控制器演示 ==")
c = OppoController()
seen = {"battery": None, "wear": None, "fw": None, "eq": None,
        "noise": [], "spatial": [], "game": []}
c.battery.connect(lambda *a: seen.__setitem__("battery", a))
c.wear.connect(lambda l, r: seen.__setitem__("wear", (l, r)))
c.firmware.connect(lambda v: seen.__setitem__("fw", v))
c.eq_mode.connect(lambda v: seen.__setitem__("eq", v))
c.noise_mode.connect(lambda v: seen["noise"].append(v))
c.spatial.connect(lambda v: seen["spatial"].append(v))
c.game_mode.connect(lambda v: seen["game"].append(v))
c.connect_demo()
pump(6.0, until=lambda: {"noise", "spatial", "game"} <= set(c.features.supported))

check(seen["battery"] == (78, True, 76, True, 64, False), "电量信号", str(seen["battery"]))
check(seen["wear"] == ("worn", "worn"), "佩戴信号", str(seen["wear"]))
check(seen["fw"] == "116 / 116 / 100", "固件信号", str(seen["fw"]))
check(seen["eq"] == 0, "EQ 回读", str(seen["eq"]))
check({"noise", "spatial", "game"} <= set(c.features.supported),
      "能力按回包补齐", str(sorted(c.features.supported)))
check(len(c.eq_options) == 5, "EQ 预设列表", str(len(c.eq_options)))

c.set_noise(2)
c.set_spatial(True)
c.set_game(True)
pump(1.5, until=lambda: (seen["noise"][-1:] == [2]
                         and seen["spatial"][-1:] == [1]
                         and seen["game"][-1:] == [1]))
check(seen["noise"][-1:] == [2], "切换通透生效", str(seen["noise"][-3:]))
check(seen["spatial"][-1:] == [1], "空间音频开启生效", str(seen["spatial"][-3:]))
check(seen["game"][-1:] == [1], "游戏模式生效", str(seen["game"][-3:]))
c.disconnect()
pump(0.2)


# --------------------------------------------------------------------------- #
# 6. hub 路由 + 面板
# --------------------------------------------------------------------------- #
print("== 6. hub 与面板 ==")
hub = PodsHub()
settings = QSettings(os.path.join(tempfile.gettempdir(), "v337_oppo.ini"),
                     QSettings.IniFormat)
win = FlyoutWindow(hub, settings)
win.show()
hub.connect_demo(OPPO)
pump(6.0, until=lambda: (win.noise_seg.isVisible()
                         and win.spatial_row.isVisible()
                         and win.game_row.isVisible()))

check(hub.vendor == OPPO, "hub.vendor == oppo", hub.vendor)
check(hub.info is not None and hub.info.vendor == OPPO, "设备信息带品牌")
check(win.noise_seg.isVisible(), "面板出现「出声模式」")
check(win.spatial_row.isVisible(), "面板出现「空间音频」")
check(win.game_row.isVisible(), "面板出现「游戏模式」")
check(len(win.eq_buttons) == 5, "面板出现 5 个 EQ 预设")
check(win.find_btn.isVisible(), "查找耳机按钮可见")
check(win.name_lab.text().startswith("Enco X4"), "标题去掉 OPPO 前缀",
      win.name_lab.text())

# 切回 vivo：原品牌行为必须不变
hub.connect_demo(VIVO)
pump(4.0, until=lambda: hub.vendor == VIVO and win.noise_seg.isVisible())
check(hub.vendor == VIVO, "可切回 vivo", hub.vendor)
check(win.noise_seg.isVisible(), "vivo 降噪分区仍在")
win.close()
hub.disconnect()
pump(0.2)


# --------------------------------------------------------------------------- #
# 7. 自动识别
# --------------------------------------------------------------------------- #
print("== 7. 自动识别 ==")


class _S:
    def __init__(self):
        self.d = {}

    def value(self, k, default=None, type=None):
        return self.d.get(k, default)

    def setValue(self, k, v):
        self.d[k] = v


class _Hub:
    def __init__(self):
        self.info = None
        self.is_connected = False
        self.calls = []

    def connect_device(self, info):
        self.calls.append((info.name, info.vendor))


class _Dev:
    def __init__(self, n, m):
        self.name, self.mac, self.key = n, m, m.upper()


devs = [_Dev("OPPO Enco X4", "AA:00:00:00:00:31"),
        _Dev("OPPO Find X8", "AA:00:00:00:00:32")]
btdevices.connected_devices_matching = lambda pred: [d for d in devs if pred(d.name)]
fake = _Hub()
mgr = autoconnect.AutoConnectManager(fake, _S(), poll_ms=999999)
pops = []
mgr.auto_connected.connect(lambda i: pops.append((i.name, i.vendor)))
mgr.poll()
check(pops == [("OPPO Enco X4", OPPO)], "OPPO 耳机触发一次弹窗", str(pops))
mgr._first_poll = False
mgr.poll()
check(len(pops) == 1, "保持连接期间不重复弹")
devs[:] = [_Dev("OPPO Find X8", "AA:00:00:00:00:32")]
mgr._seen.clear()
mgr.poll()
check(len(pops) == 1, "OPPO 手机不弹窗", str(pops))


# --------------------------------------------------------------------------- #
# 8. 入口接线
# --------------------------------------------------------------------------- #
print("== 8. 入口 ==")
app_src = read("app.py")
check('elif value in ("oppo", "enco", "oneplus", "realme")' in app_src,
      "app 解析 --demo=oppo")
check("--demo=oppo" in app_src, "app 文档写明 --demo=oppo")
check("OPPO" in app_src and "_model_label" in app_src, "app 型号标签支持 OPPO")
tray_src = read("ui/tray.py")
check("OPPO_DEMO_MODELS" in tray_src, "托盘演示菜单含 OPPO（v3.50 起为子菜单）")
check(read("ui/flyout.py").count('connect_demo("oppo"') == 2,
      "浮窗两处演示菜单都含 OPPO")
check("--demo=oppo" in read("README.md"), "README 写明 OPPO 演示入口")
check("OPPO" in read("pods/hub.py"), "hub 注册 OPPO 控制器")
check("OPPO" in read("pods/detect.py"), "detect 注册 OPPO 品牌")


# --------------------------------------------------------------------------- #
print()
if FAILS:
    print(f"{len(FAILS)} 项失败：")
    for f in FAILS:
        print(" -", f)
    sys.exit(1)
print("全部通过（v3.37 OPPO / 一加 / realme 支持）")
