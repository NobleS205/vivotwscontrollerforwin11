"""
v3.44 验证：行内一键连接的「未找到蓝牙 radio」修复 + vivo/iQOO 图标改透明底。

问题原文：
  「耳机未连接的时候，点击那个连接会出现显示未找到本机蓝牙 Radio，
    但是点击下方的扫描其他设备，再选择设备的时候就能正常连接上」

根因：`BluetoothFindFirstRadio` 的第一个参数必须是
`BLUETOOTH_FIND_RADIO_PARAMS`（含 dwSize），旧版传了 NULL，真机上直接被判
ERROR_INVALID_PARAMETER，于是所有「行内连接」在拿到 radio 之前就失败了；
手动选择走 RFCOMM，不碰这个接口，所以那条路一直正常。

本脚本覆盖（Linux 可跑；Windows 专属接口用源码级断言 + 结构体断言）：
  1. 入参结构 / 句柄用法：不再传 NULL，find 句柄与 radio 句柄分开释放
  2. 建链失败的回退：改走品牌控制器直连，8 秒兜底超时
  3. 图标：透明底、浅色主题专用版、透明图不再画空圆角框
  4. 版本与文档

运行：python3 tests/verify_v344.py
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
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import appmeta  # noqa: E402
from pods.paired import PairedItem  # noqa: E402
from ui import flyout as flyout_mod  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402
from ui.theme import DARK, LIGHT  # noqa: E402
from ui.widgets import load_pods_photo, themed_photo_rel  # noqa: E402
from vivo import bt_local  # noqa: E402

TOTAL = 0
FAILED = 0


def check(cond, desc: str, extra: str = "") -> None:
    global TOTAL, FAILED
    TOTAL += 1
    print(("[PASS] " if cond else "[FAIL] ") + desc + (f"  ({extra})" if extra else ""))
    if not cond:
        FAILED += 1


def read(name: str) -> str:
    with open(os.path.join(ROOT, name), "r", encoding="utf-8") as f:
        return f.read()


app = QApplication.instance() or QApplication(sys.argv)
INI = os.path.join(tempfile.gettempdir(), "v344_settings.ini")
SRC_BT = read(os.path.join("vivo", "bt_local.py"))

# --------------------------------------------------------------------- #
print("== 1. BluetoothFindFirstRadio 的入参 ==")
check(hasattr(bt_local, "BLUETOOTH_FIND_RADIO_PARAMS"),
      "定义了 BLUETOOTH_FIND_RADIO_PARAMS 结构")
params = bt_local._find_params()
check(params.dwSize == 4, "dwSize 填的是结构体大小（4 字节）",
      str(params.dwSize))
check(bt_local.BLUETOOTH_FIND_RADIO_PARAMS.dwSize.offset is not None,
      "结构体字段名与 Windows 头文件一致（dwSize）")

check("BluetoothFindFirstRadio(None" not in SRC_BT,
      "不再把 NULL 当第一个参数传（就是这次报错的根因）")
check("ctypes.byref(params), ctypes.byref(h_radio)" in SRC_BT,
      "改成传结构体指针 + 接收 radio 句柄")
check("_bth.BluetoothFindRadioClose(h_find)" in SRC_BT,
      "枚举句柄用 BluetoothFindRadioClose 关")
check("_kernel32.CloseHandle(ctypes.c_void_p(h_radio))" in SRC_BT,
      "radio 句柄改用 CloseHandle（旧版当 find 句柄关，等于漏了）")
check("BluetoothFindNextRadio(h_find" in SRC_BT,
      "FindNextRadio 收枚举句柄（不是第一个 radio 句柄）")

# 非 Windows 上的降级行为
check(bt_local.list_radios() == [], "非 Windows：list_radios 返回空表")
res = bt_local.connect_local("AA:BB:CC:DD:EE:FF")
check(not res.ok and "仅支持 Windows" in res.detail,
      "非 Windows：connect_local 明确说明不支持", res.detail)

# --------------------------------------------------------------------- #
print()
print("== 2. 建链失败 → 改走直连 ==")
s = QSettings(INI, QSettings.IniFormat)
s.setValue("dark", True)
s.setValue("collapsed", False)
ctrl = __import__("vivo.controller", fromlist=["EarbudController"]).EarbudController()
win = FlyoutWindow(ctrl, s)
win.resize(372, 540)
win.show()
time.sleep(0.1)
app.processEvents()

items = [
    PairedItem("vivo TWS 5", "AA:BB:CC:DD:EE:01", "vivo", False),
    PairedItem("HUAWEI FreeClip 2", "AA:BB:CC:DD:EE:02", "huawei", False),
]
flyout_mod.paired_mod.collect = lambda *a: list(items)
flyout_mod.paired_mod.connected_macs = lambda: set()
calls = []
win.ctrl.connect_device = lambda info: calls.append((info.name, info.mac, info.vendor))
started = []
win._pair_linker.start = lambda mac: started.append(mac) or True
win.refresh_pairs(True)

target = win.pair_list.items()[0]
win._pair_connect(target)
check(started and started[-1] == target.mac, "点「连接」先调系统接口建链")
check(win.pair_list.rows()[target.key].go.text() == "连接中", "按钮进入「连接中」")

calls.clear()
win._on_pair_link_done(target.mac, False, "未找到本机蓝牙 radio（WinError 87）")
check(win.pair_list.rows()[target.key].go.text() == "连接中",
      "建链失败不立刻报错，仍在「连接中」",
      win.pair_list.rows()[target.key].go.text())
check(win._pair_poll.isActive(), "继续轮询（8 秒兜底）")
check(len(calls) == 1 and calls[0][0] == target.name,
      "失败后真的让品牌控制器直连了一次", str(calls))
check(win._pair_fallback is True, "标记已走直连路径")

# 直连成功：只更新状态，不再二次接管
flyout_mod.paired_mod.connected_macs = lambda: {target.key}
win._pair_poll_tick()
check(win._pair_poll.isActive() is False, "连上后停止轮询")
check(len(calls) == 1, "直连已连上，不再重复接管", str(calls))
check(win._pair_wait is None, "等待项已清空")

# 直连也失败：8 秒后标「重试」
calls.clear()
win.refresh_pairs(True)
t2 = win.pair_list.items()[1]
win._pair_connect(t2)
win._on_pair_link_done(t2.mac, False, "ERROR_ACCESS_DENIED")
check(win.pair_list.rows()[t2.key].go.text() == "连接中", "第二台同样进入直连")
for _ in range(21):
    win._pair_poll_tick()
check(win.pair_list.rows()[t2.key].go.text() == "重试", "直连失败 → 超时标「重试」",
      win.pair_list.rows()[t2.key].go.text())
check(not win._pair_poll.isActive(), "超时后停止轮询")

# --------------------------------------------------------------------- #
print()
print("== 3. 图标：透明底 + 浅色主题版 ==")
PHOTO = "assets/vivo_tws5.png"
LIGHT_PHOTO = "assets/vivo_tws5_light.png"
for rel in (PHOTO, LIGHT_PHOTO):
    path = os.path.join(ROOT, rel)
    check(os.path.isfile(path), f"{rel} 存在")
    im = QImage(path)
    check((im.width(), im.height()) == (512, 512), f"{rel} 512×512",
          f"{im.width()}x{im.height()}")
    rgba = im.convertToFormat(QImage.Format_RGBA8888)
    corners = [rgba.pixel(0, 0), rgba.pixel(511, 0), rgba.pixel(0, 511),
               rgba.pixel(511, 511)]
    check(all(((c >> 24) & 0xFF) == 0 for c in corners),
          f"{rel} 四角透明（没有铺底）")

check(themed_photo_rel(PHOTO, DARK) == PHOTO, "深色主题用白色原图")
check(themed_photo_rel(PHOTO, LIGHT) == LIGHT_PHOTO,
      "浅色主题自动换压暗版", themed_photo_rel(PHOTO, LIGHT))
check(themed_photo_rel("assets/oppo_enco_x4.png", LIGHT)
      == "assets/oppo_enco_x4.png",
      "没有浅色版的图沿用原图（不影响老资源）")
check(themed_photo_rel(None, LIGHT) == os.path.join("assets", "pods.png"),
      "未指定型号时仍是默认图")

# 透明图不该再被描出一圈空圆角框：画框顶边中点必须是透明的
pm = load_pods_photo(120, DARK, 1.0, PHOTO)
check(pm is not None and not pm.isNull(), "透明图能正常加载")
pm_img = pm.toImage().convertToFormat(QImage.Format_RGBA8888)
top_mid = (pm_img.width() // 2, 1)
check(((pm_img.pixel(*top_mid) >> 24) & 0xFF) == 0,
      "透明图不再画空圆角框（顶边中点是透明的）",
      str(((pm_img.pixel(*top_mid) >> 24) & 0xFF)))

spec = read("VivoPodsCC.spec")
check('"assets/vivo_tws5.png", "assets"' in spec, "spec 收集白色版")
check('"assets/vivo_tws5_light.png", "assets"' in spec, "spec 收集压暗版")

# --------------------------------------------------------------------- #
print()
print("== 4. 版本与文档 ==")
check(appmeta.APP_VERSION == "11.46.41", "appmeta 显示版本 11.46.41",
      appmeta.APP_VERSION)
check(appmeta.version_text() == "软件版本 V11.46.41", "关于页文案一致")
vt = read("VERSION.txt")
check("V11.46.41" in vt, "VERSION.txt 显示版本")
check("v3.50" in vt, "VERSION.txt 包标记 v3.50")
readme = read("README.md")
head = readme.split("### v3.43")[0]
check("### v3.50" in head, "README 顶部有 v3.50 条目")
check("BluetoothFindFirstRadio" in head, "README 写明 radio 根因")
check("透明底" in head, "README 写明图标改透明底")

win.close()
print()
if FAILED:
    print(f"{FAILED} 项失败（共 {TOTAL} 项）")
    sys.exit(1)
print(f"全部通过（{TOTAL} 项）")
