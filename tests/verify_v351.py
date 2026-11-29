"""
v3.51 验证：vivo 分档降噪（七档 + 深度场景分组）。

用户 2026-11-24 真机确认的循环顺序（也是本次唯一的数据来源）：
    自动调节 → 轻度 → 常规 → 通用深度 → 飞机 → 地铁 → 公交 → 回到自动

对到协议字节上是：03 → 01 → 00 → 02 → 05 → 06 → 07，
位置在回包 `0x8230` / `0x8130` 的第 3 字节，SET `0x0130` 同位置下发。

覆盖点：
  1. 档位码表 / 顺序 / 场景分组；
  2. 型号白名单（含 AIR3 Pro 不进表 —— 它的后缀是 04 00，不是这套编码）；
  3. 帧编码逐字节对照真机日志；
  4. 回包解析（4 字节才认档位）；
  5. 控制器：预置、回包发现、跨模式保持、单档型号不受影响；
  6. hub 代理 / 弹窗分组标题 / OPPO 与 vivo 同码不同名不串味；
  7. 版本与文档。

运行：python3 tests/verify_v351.py
"""

from __future__ import annotations

import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

import appmeta  # noqa: E402
from pods.hub import OPPO, PodsHub  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402
from ui.widgets import LEVEL_TEXT, LevelPopup  # noqa: E402
from vivo import vivo_models as vm  # noqa: E402
from vivo import vivo_protocol as vp  # noqa: E402
from vivo.controller import UNKNOWN, DeviceInfo, EarbudController  # noqa: E402
from vivo.demo_transport import DemoTransport  # noqa: E402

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


def pump(sec: float) -> None:
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)


# --------------------------------------------------------------------- #
print("== 1. 档位表：顺序就是用户确认的循环 ==")
check(vm.NOISE_LEVEL_ORDER == (3, 1, 0, 2, 5, 6, 7),
      "顺序 03→01→00→02→05→06→07", str(vm.NOISE_LEVEL_ORDER))
expect = [(3, "自动调节"), (1, "轻度"), (0, "常规"),
          (2, "深度降噪"), (5, "飞机"), (6, "地铁"), (7, "公交")]
check([(k, vm.NOISE_LEVEL_TEXT[k]) for k in vm.NOISE_LEVEL_ORDER] == expect,
      "七个档位文案与顺序逐项吻合（02 在 v3.52 起叫「深度降噪」）")
check(vm.NOISE_DEEP_TEXT == "通用深度", "子菜单里 02 这个名字叫「通用深度」")
check(vm.NOISE_SCENE_LEVELS == (5, 6, 7), "飞机/地铁/公交算深度场景档")
check(vm.NOISE_LEVEL_TEXT.get(4) is None, "04 不在表里（AIR3 Pro 的后缀值）")
check(vm.order_levels([7, 1, 9, 2]) == (1, 2, 7, 9),
      "未知码排到末尾，不破坏已知顺序", str(vm.order_levels([7, 1, 9, 2])))

# --------------------------------------------------------------------- #
print("== 2. 型号白名单与演示后缀 ==")
check(vm.noise_levels("vivo TWS 5 Pro") == vm.NOISE_LEVEL_ORDER, "TWS 5 Pro 预置七档")
check(vm.noise_levels("vivo TWS 5 Pro（演示）") == vm.NOISE_LEVEL_ORDER,
      "带「（演示）」后缀照样认得出型号")
check(vm.find_model("vivo TWS 4（演示）") == "vivo TWS 4", "演示后缀不影响型号识别")
check(vm.noise_levels("vivo TWS Air3 Pro") == (),
      "Air3 Pro 不进白名单（SET 后缀 04 00 不是这套编码）")
check(vm.noise_levels("vivo TWS 3") == (), "老型号默认不摆七档菜单")
check(vm.noise_levels("从没见过的耳机") == (), "未知设备不猜")

# --------------------------------------------------------------------- #
print("== 3. 帧编码：逐字节对照真机日志 ==")
prof = vp.FAMILY_DEFAULT_V4
raw = vp.encode_set_noise(vp.NoiseMode.ANC, prof, 5)
check(raw == bytes.fromhex("FF 04 00 03 00 1B 01 30 00 05 01"),
      "SET 降噪+飞机 = 00 05 01 结尾", raw.hex(" ").upper())
raw_def = vp.encode_set_noise(vp.NoiseMode.ANC, prof)
check(raw_def == bytes.fromhex("FF 04 00 03 00 1B 01 30 00 03 01"),
      "不带 level 时保持旧行为（03 01）")
log_line = "FF 04 00 03 00 1B 01 30 00 03 01"
check(raw_def.hex(" ").upper() == log_line, "与日志里 77.7s 的 SET 帧完全一致")

raw_off = vp.encode_set_noise(vp.NoiseMode.TRANSPARENCY, prof, 2)
check(raw_off[-3:] == bytes([2, 2, 1]), "通透模式也带 level（日志里同样带 03）")

raw3e = vp.encode_set_noise(vp.NoiseMode.ANC, vp.TWS_3E_V3, 1)
check(raw3e[-2:] == bytes([0, 1]), "TWS 3e 单字节后缀：level 替换首字节")
raw3e_def = vp.encode_set_noise(vp.NoiseMode.ANC, vp.TWS_3E_V3)
check(raw3e_def[-2:] == bytes([0, 3]), "TWS 3e 不带 level 时仍是 00 03")

raw_air = vp.encode_set_noise(vp.NoiseMode.ANC, vp.AIR3_PRO_CAPTURED)
check(raw_air[-3:] == bytes([0, 4, 0]), "AIR3 Pro 后缀 04 00 原样保留")

# --------------------------------------------------------------------- #
print("== 4. 回包解析 ==")


def frame_of(payload: bytes, cmd: int = vp.REPORT_NOISE_MODE) -> vp.Frame:
    return vp.Frame(4, 0, vp.VIVO_VENDOR, cmd, payload, b"")


st = vp.parse_noise_state(frame_of(bytes.fromhex("00 00 05 01")))
check(st is not None and st.mode == vp.NoiseMode.ANC and st.level == 5,
      "4 字节回包解析出 mode=降噪 / level=05")
st_ack = vp.parse_noise_state(frame_of(bytes.fromhex("00 01 03 01"), vp.ACK_NOISE_MODE))
check(st_ack is not None and st_ack.mode == vp.NoiseMode.OFF and st_ack.level == 3,
      "0x8130 ACK 同样解析")
st3 = vp.parse_noise_state(frame_of(bytes.fromhex("00 00 01")))
check(st3 is not None and st3.level is None,
      "3 字节回包不认档位（第 3 字节多半是尾字节）")
st2 = vp.parse_noise_state(frame_of(bytes.fromhex("00 02")))
check(st2 is not None and st2.level is None, "2 字节回包只有模式")
check(vp.parse_noise_state(frame_of(bytes.fromhex("00 09 03 01"))) is None,
      "非法 mode 返回 None")
check(vp.parse_noise(frame_of(bytes.fromhex("00 02 03 01"))) == vp.NoiseMode.TRANSPARENCY,
      "旧接口 parse_noise 行为不变")
check(vp.parse_noise_state(frame_of(bytes.fromhex("00 00 05 01"), vp.SET_NOISE_MODE)) is None,
      "SET 帧不会被当成回包解析")

# --------------------------------------------------------------------- #
print("== 5. 控制器：预置 / 保持 / 单档不受伤 ==")


def new_ctrl(name: str, demo: bool = True):
    c = EarbudController()
    seen = {"mode": [], "level": []}
    c.noise_mode.connect(lambda m: seen["mode"].append(m))
    c.noise_level.connect(lambda l: seen["level"].append(l))
    t = DemoTransport(name)
    c._start(t, DeviceInfo(name, "DEMO:00:00", demo))
    pump(1.1)
    return c, t, seen


c, t, seen = new_ctrl("vivo TWS 5 Pro（演示）")
check(c.noise_levels == vm.NOISE_LEVEL_ORDER, "演示连上即拿到七档")
check(seen["level"] and seen["level"][0] == UNKNOWN, "连接时先发 -1 复位界面")
check(seen["level"][-1] == 3, "回包 03 → 界面勾在「自动调节」", str(seen["level"][-1]))

c.set_noise(0)
pump(0.5)
c.set_noise_level(7)
pump(0.6)
check(t._level == 7 and seen["level"][-1] == 7, "点「公交」下发 07 并回读")

c.set_noise(2)                     # 切通透
pump(0.5)
check(t._noise == vp.NoiseMode.TRANSPARENCY and t._level == 7,
      "切通透不会把档位重置成 03")
c.set_noise(0)                     # 切回降噪
pump(0.5)
check(t._noise == vp.NoiseMode.ANC and t._level == 7,
      "切回降噪仍是「公交」，不被重置")

c.set_noise_level(4)               # 表里没有的码
pump(0.3)
check(t._level == 7, "未知档位码被忽略（不乱发）")
c.disconnect()

# 单档型号：不摆菜单，下发仍用 profile 常量
c2, t2, seen2 = new_ctrl("vivo TWS 3")
check(c2.noise_levels == (), "TWS 3 不摆七档菜单")
c2.set_noise(0)
pump(0.5)
check(t2._level == 3, "单档型号下发仍是 03（没被 level 逻辑改写）")
c2.disconnect()

# 表外型号 + 场景档回包 → 动态放开
c3 = EarbudController()
caps = []
c3.noise_levels_before = None
t3 = DemoTransport("vivo TWS 2（演示）")
c3._start(t3, DeviceInfo("vivo TWS 2（演示）", "DEMO:00:00"))
pump(0.6)
check(c3.noise_levels == (), "TWS 2 初始没有档位")
st = vp.parse_noise_state(frame_of(bytes.fromhex("00 00 06 01")))
c3._consider_level(st)
check(c3.noise_levels == vm.NOISE_LEVEL_ORDER,
      "回包出现「地铁」→ 判定支持分档，放开整表")
c3.disconnect()

c4 = EarbudController()
t4 = DemoTransport("vivo TWS 2（演示二）")
c4._start(t4, DeviceInfo("vivo TWS 2（演示二）", "DEMO:00:00"))
pump(0.5)
c4._consider_level(vp.parse_noise_state(frame_of(bytes.fromhex("00 00 00 01"))))
check(c4.noise_levels == (), "只回报 00 不足以放开（单档耳机也会回 0）")
c4.disconnect()

# --------------------------------------------------------------------- #
print("== 6. hub 代理 / 弹窗分组 / 不串味 ==")
s = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC", "v351_ui")
s.setValue("dark", True)
s.setValue("collapsed", False)
hub = PodsHub()
# 与真实启动顺序一致：先建窗口再连设备，否则连接瞬间的信号没人接
win = FlyoutWindow(hub, s)
win.resize(372, 540)
win.show()
pump(0.3)
hub.connect_demo("vivo")
pump(1.4)
choices = hub.noise_level_choices()
check(len(choices) == 4, "主菜单 4 项（v3.52 起改成两级）", str(len(choices)))
check([c[0] for c in choices] == [3, 1, 0, 2], "主菜单顺序 自动/轻度/常规/深度",
      str([c[0] for c in choices]))
check(choices[3][2] == [(2, "通用深度"), (5, "飞机"), (6, "地铁"), (7, "公交")],
      "深度降噪挂四个子项", str(choices[3][2]))
check(all(c[2] is None for c in choices[:3]), "前三项没有子菜单")
check(hub.noise_level_label(6) == "地铁", "hub 能给出 vivo 档位名")
check(hub.noise_level_label(4) == "", "表外码返回空串，交给 UI 兜底")

hub.set_noise(0)
pump(0.6)
check(win.level_btn.isVisible(), "降噪态下小角可见")
check(win._level_label(5) == "飞机", "vivo 的 05 = 飞机")
check(LEVEL_TEXT.get(5) == "中度", "OPPO 的老文案没被改动（05 仍是中度）")

win._show_level_menu()
pump(0.35)
pop = win._level_popup
check(isinstance(pop, LevelPopup) and pop.is_open, "弹窗展开")
rows = [b for b in pop.findChildren(QPushButton)]
check(len(rows) == 4, "主菜单 4 个按钮", str(len(rows)))
expect_h = LevelPopup.PAD * 2 + 4 * LevelPopup.ROW_H + 3
check(pop.height() == expect_h, "高度 = 4 行", f"{pop.height()} vs {expect_h}")
check(pop.chevron_for(2) is not None, "「深度降噪」这行有小角")
check(pop.chevron_for(3) is None, "「自动调节」这行没有小角")

# 勾选行数：当前档位 03 应只有一行打勾
ticks = 0
for b in rows:
    for lab in b.findChildren(__import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel):
        if lab.text() == "\u2713":
            ticks += 1
check(ticks == 1, "只有当前档位一行打勾", str(ticks))
win._show_level_menu()          # 再点一次 → 收回
pump(0.5)
check(pop is not None and not pop.isVisible(), "再点一次小角收回弹窗")

# OPPO 侧不受影响：同样的码 5 在 OPPO 是「中度」
hub2 = PodsHub()
hub2.connect_demo(OPPO, "OPPO Enco Air4 Pro")
pump(1.2)
check(hub2.noise_level_choices() == [], "OPPO 没有分组菜单（走老 LEVEL_TEXT）")
check(hub2.noise_level_label(5) == "", "OPPO 不提供 vivo 档位名")

# --------------------------------------------------------------------- #
print("== 7. 版本与文档 ==")
check(appmeta.APP_VERSION.startswith("11.46"), "appmeta 版本号仍在 11.46 线", appmeta.APP_VERSION)
ver = read("VERSION.txt")
check("v3.51" in ver, "VERSION.txt 记录 v3.51")
check("0x8230" in ver or "vivo" in ver.lower(), "VERSION.txt 提到本次改动")
readme = read("README.md")
check("v3.51" in readme, "README 记录 v3.51")
check("自动调节" in readme and "地铁" in readme, "README 写明七档名称")
check("vivo" in readme and ("分档" in readme or "档位" in readme),
      "README 说明 vivo 分档降噪")
probe = read("tools/noise_probe.py")
check("0x8230" in probe, "探针脚本仍以 0x8230 为观测命令")

# --------------------------------------------------------------------- #
print("-" * 60)
print(f"共 {TOTAL} 项，失败 {FAILED} 项")
if FAILED:
    print("有失败项")
    raise SystemExit(1)
print("全部通过")
