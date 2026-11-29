"""
v3.42 验证：未连接页的「已配对设备」列表（像 Win11 控制中心那样一点就连）。

需求原文：
  「控制界面没有连接设备的时候，可以展现当前已经配对过的受支持的蓝牙音频
    设备，然后在那个页面可以快捷连接」

本脚本覆盖（Linux 可跑，Qt offscreen；蓝牙数据全部用内存里的假数据）：
  1. 数据层 `pods/paired.py`：MAC 归一化、按 MAC 合并连接状态、去重、
     已连接排前、缺 MAC/缺名字的脏数据、异常降级
  2. 列表组件 `ui/pairlist.py`：行数上限、折叠提示、四种状态的文案、
     连接状态同步、空表隐藏
  3. 浮窗接线：有列表 → 大按钮退位、次要入口出现；无列表 → 恢复原样
  4. 点击流程：已连接直接接管；未连接先建链再轮询；超时标红
  5. 版本号与文档

运行：python3 tests/verify_v342.py
"""

from __future__ import annotations

import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import appmeta  # noqa: E402
from pods import btdevices  # noqa: E402
from pods.hub import PodsHub  # noqa: E402
from pods.paired import PairedItem, connected_macs, collect, merge, norm_mac  # noqa: E402
from ui import flyout as flyout_mod  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402
from ui.pairlist import MAX_ROWS, PairedList, _PairRow  # noqa: E402

TOTAL = 0
FAILED = 0


def check(ok, label, detail="") -> None:
    global TOTAL, FAILED
    TOTAL += 1
    if ok:
        print(f"[ OK ] {label}")
    else:
        FAILED += 1
        print(f"[FAIL] {label}" + (f"  → {detail}" if detail else ""))


def read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


app = QApplication.instance() or QApplication([])


class Inf:
    """假的 hub.discover() 条目。"""

    def __init__(self, name, mac, vendor=""):
        self.name = name
        self.mac = mac
        self.vendor = vendor
        self.is_demo = False


def bt(name, mac, connected=False):
    return btdevices.BtDevice(name=name, mac=mac, connected=connected)


print("== 1. 数据层 ==")
check(norm_mac("aa-bb-cc-dd-ee-ff") == "AA:BB:CC:DD:EE:FF", "MAC 归一化（短横线→冒号、大写）")
check(norm_mac("") == "", "空 MAC 归一化为空")

infos = [
    Inf("vivo TWS 5", "AA:BB:CC:00:00:01", "vivo"),
    Inf("OPPO Enco X4", "AA:BB:CC:00:00:02", "oppo"),
    Inf("HUAWEI FreeBuds Pro 5", "AA:BB:CC:00:00:03", "huawei"),
]
live = [bt("vivo TWS 5", "aa-bb-cc-00-00-01"),
        bt("OPPO Enco X4", "AA:BB:CC:00:00:02", True)]
items = merge(infos, live)
check(len(items) == 3, "三台设备全部保留", str(len(items)))
check(items[0].name == "OPPO Enco X4" and items[0].connected,
      "已连接的排最前", items[0].name)
check(all(not it.connected for it in items[1:]), "其余为未连接")
check(items[1].name == "HUAWEI FreeBuds Pro 5", "未连接的按名字排序", items[1].name)

# 不在 bt 列表里（耳机已从系统里删除配对，注册表残留）→ 不能显示已连接
only = merge([Inf("vivo TWS 5", "11:22:33:44:55:66", "vivo")], [])
check(only and only[0].connected is False, "系统里查不到 → 判为未连接")

dup = merge([Inf("vivo TWS 5", "AA:BB:CC:00:00:01", "vivo"),
             Inf("vivo TWS 5 (L)", "aa-bb-cc-00-00-01", "vivo")], [])
check(len(dup) == 1, "同一 MAC 只留一条", str(len(dup)))

dirty = merge([Inf("", "AA:BB:CC:00:00:09"), Inf("无名", "", "vivo")], [])
check(dirty == [], "缺名字 / 缺 MAC 的脏数据被丢弃", str(dirty))

auto = merge([Inf("OPPO Enco X4", "AA:BB:CC:00:00:02")], [])
check(auto[0].vendor == "oppo", "vendor 缺失时按名字补品牌", auto[0].vendor)

check(PairedItem("x", "aa:bb", "vivo", False).key == "AA:BB", "PairedItem.key 大写")
check(PairedItem("x", "aa:bb", "vivo", True).subtitle == "已连接到这台电脑",
      "已连接副标题")
check(PairedItem("x", "aa:bb", "vivo", False).subtitle == "已配对", "未连接副标题")


def _boom(*a, **k):
    raise RuntimeError("bluetooth service down")


import pods.paired as paired_mod
_orig_list = paired_mod.btdevices.list_bt_devices
paired_mod.btdevices.list_bt_devices = _boom
check(collect() == [], "系统接口抛异常 → 空列表（不打崩浮窗）")
paired_mod.btdevices.list_bt_devices = _orig_list
check(connected_macs() == set() or isinstance(connected_macs(), set),
      "connected_macs 始终返回 set")


print()
print("== 2. 列表组件 ==")
items = [
    PairedItem("OPPO Enco X4", "AA:00:00:00:00:01", "oppo", True),
    PairedItem("HUAWEI FreeBuds Pro 5", "AA:00:00:00:00:02", "huawei", False),
    PairedItem("vivo TWS 5", "AA:00:00:00:00:03", "vivo", False),
    PairedItem("iQOO TWS 1e", "AA:00:00:00:00:04", "vivo", False),
    PairedItem("realme Buds Air 7", "AA:00:00:00:00:05", "oppo", False),
]
lst = PairedList(flyout_mod.DARK)
lst.apply(items)
check(len(lst.rows()) == MAX_ROWS, f"最多渲染 {MAX_ROWS} 行", str(len(lst.rows())))
check(lst.isVisible(), "有数据时列表可见")
check(lst._more is not None and "还有 2 台" in lst._more.text(),
      "多出来的折成「还有 N 台」", lst._more.text() if lst._more else "None")

row = lst.rows()["AA:00:00:00:00:01"]
check(isinstance(row, _PairRow), "行对象按 MAC 索引")
check(row.go.text() == "接管", "已连接行按钮为「接管」", row.go.text())
check("已连接" in row.sub_lab.text(), "已连接行副标题说明状态", row.sub_lab.text())
row2 = lst.rows()["AA:00:00:00:00:02"]
check(row2.go.text() == "连接", "未连接行按钮为「连接」", row2.go.text())
check(row2.sub_lab.text() == "已配对", "未连接行副标题为「已配对」", row2.sub_lab.text())

lst.set_state("aa:00:00:00:00:02", "busy")
check(row2.go.text() == "连接中" and not row2.go.isEnabled(),
      "busy 态：文案「连接中」且禁用")
lst.set_state("AA:00:00:00:00:02", "error")
check(row2.go.text() == "重试" and row2.go.isEnabled(), "error 态：可重试")
check("失败" in row2.sub_lab.text(), "error 态副标题说明失败", row2.sub_lab.text())
lst.set_state("AA:00:00:00:00:02", "idle")
check(row2.go.text() == "连接" and row2.sub_lab.text() == "已配对", "idle 态复位")

lst.update_live({"AA:00:00:00:00:02"})
check(lst.rows()["AA:00:00:00:00:02"].go.text() == "接管", "轻量同步：设备连上 → 接管")
lst.update_live(set())
check(lst.rows()["AA:00:00:00:00:02"].go.text() == "连接", "轻量同步：又断开 → 连接")

lst.apply([])
check(not lst.isVisible() and not lst.rows(), "空表隐藏且无残留行")


print()
print("== 3. 浮窗接线 ==")


def make_win(dark=True, items=None):
    st = QSettings(os.path.join(tempfile.gettempdir(), "v342_test.ini"),
                   QSettings.IniFormat)
    st.clear()
    st.setValue("dark", dark)
    flyout_mod.paired_mod.collect = lambda *a: list(items or [])
    flyout_mod.paired_mod.connected_macs = lambda: {
        i.key for i in (items or []) if i.connected}
    return FlyoutWindow(PodsHub(), st)


win = make_win(items=items[:3])
win.refresh_pairs(True)
# 窗口本身没 show，isVisible() 恒为 False；用 isHidden() 判断「被本地隐藏」
check(not win.pair_list.isHidden() and not win.pair_header.isHidden(),
      "有列表 → 显示分区")
check(win.connect_btn.isHidden(), "有列表 → 大按钮退位")
check(not win.manual_btn.isHidden(), "有列表 → 「扫描其他设备…」出现")
check(win.pair_count.text() == "3 台", "标题右侧显示台数", win.pair_count.text())

win2 = make_win(items=[])
win2.refresh_pairs(True)
check(win2.pair_list.isHidden(), "空列表 → 隐藏分区")
check(not win2.connect_btn.isHidden(), "空列表 → 保留原大按钮")
check(win2.manual_btn.isHidden(), "空列表 → 不显示次要入口")

# 连接态下刷新应当直接返回，不动列表
win2._connected = True
win2.refresh_pairs(True)
check(win2.pair_list.isHidden(), "已连接时不再刷新列表")
win2._connected = False


print()
print("== 4. 点击流程 ==")
# make_win 会重设全局 collect，这里把 win 的数据源装回去
flyout_mod.paired_mod.collect = lambda *a: list(items[:3])
calls = []
win.ctrl.connect_device = lambda info: calls.append((info.name, info.mac, info.vendor))

# 4.1 已连接 → 直接接管，不建链
started = []
win._pair_linker.start = lambda mac: started.append(mac) or True
win.refresh_pairs(True)
win._pair_connect(win.pair_list.items()[0])
check(not started, "已连接设备不重复建链")
check(calls and calls[-1][0] == "OPPO Enco X4", "已连接设备直接交给控制器接管", str(calls))
check(calls[-1][2] == "oppo", "接管时带上品牌（路由用）", str(calls[-1]))

# 4.2 未连接 → 先建链，再轮询
calls.clear()
win.refresh_pairs(True)
target = [it for it in win.pair_list.items() if not it.connected][0]
win._pair_connect(target)
check(started and started[-1] == target.mac, "未连接设备先调系统接口建链",
      str(started))
check(win._pair_poll.isActive(), "建链期间启动轮询")
check(win.pair_list.rows()[target.key].go.text() == "连接中", "按钮进入「连接中」")

# 4.3 建链成功但链路还没起来 → 继续等
win._pair_tries = 1
win._pair_poll_tick()
check(not calls, "链路未就绪时不接管")

# 4.4 链路就绪 → 接管
flyout_mod.paired_mod.connected_macs = lambda: {target.key}
win._pair_poll_tick()
check(calls and calls[-1][0] == target.name, "链路就绪后接管", str(calls))
check(not win._pair_poll.isActive(), "接管后停止轮询")

# 4.5 超时 → 标红
calls.clear()
flyout_mod.paired_mod.connected_macs = lambda: set()
win.refresh_pairs(True)
t2 = [it for it in win.pair_list.items() if not it.connected][0]
win._pair_connect(t2)
win._pair_tries = 19
win._pair_poll_tick()
check(not win._pair_poll.isActive(), "超时后停止轮询")
check(not calls, "超时不接管")
check(win.pair_list.rows()[t2.key].go.text() == "重试", "超时标成「重试」",
      win.pair_list.rows()[t2.key].go.text())

# 4.6 建链接口直接报错
# v3.45 起不再直接判死：系统建链失败会改走品牌控制器直连（手动选择走的就是
# 这条路），行仍显示「连接中」，8 秒兜底超时才标「重试」。
calls.clear()
win._pair_connect(t2)
win._on_pair_link_done(t2.mac, False, "ERROR_ACCESS_DENIED")
check(win.pair_list.rows()[t2.key].go.text() == "连接中",
      "建链失败后转入直连重试（不再立刻报错）",
      win.pair_list.rows()[t2.key].go.text())
check(win._pair_poll.isActive(), "直连期间继续盯轮询")
check(len(calls) == 1, "建链失败后真的让控制器直连了一次", str(calls))
for _ in range(21):
    win._pair_poll_tick()
check(win.pair_list.rows()[t2.key].go.text() == "重试",
      "直连也没连上 → 8 秒后标「重试」")
check(not win._pair_poll.isActive(), "超时后停止轮询")


print()
print("== 5. 版本与文档 ==")
check(appmeta.APP_VERSION == "11.46.41", "显示版本 V11.46.41", appmeta.APP_VERSION)
vfile = read("VERSION.txt")
check("V11.46.41" in vfile, "VERSION.txt 显示版本")
check("v3.50" in vfile, "VERSION.txt 包标记 v3.50")
readme = read("README.md")
check("### v3.42" in readme.split("### v3.41")[0], "README 保留 v3.42 条目")
check("已配对设备" in readme.split("### v3.42")[1].split("### v3.41")[0],
      "v3.42 段写明已配对列表")

print()
if FAILED:
    print(f"{FAILED} 项失败（共 {TOTAL} 项）")
    sys.exit(1)
print(f"全部通过（{TOTAL} 项）")
