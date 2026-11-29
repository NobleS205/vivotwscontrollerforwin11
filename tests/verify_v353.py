"""v3.53 验证：OPPO「自适应」下发到机型真实叶子（Air4 Pro 是 7，不是 11）。

背景（真机 + 公开抓包）：
  * Enco X4 / Free4 的模式树里有 11（自适应），12/13/14 是它的环境子档；
  * Enco Air4 Pro 只有 3/4/5/6/7/8（关闭 / 深 / 中 / 轻 / 智能 / 通透），
    没有 11。v3.52 之前菜单里点「自适应」固定发 11（掩码 `00 08`），
    Air4 Pro 不报错，但会落到通透 —— 用户实测到的「切自适应变成通透」；
  * v3.53：菜单码仍是 11，下发前映射到机型叶子（Air4 Pro → 7）；
    表外型号按回包自学；仍发错并回读成通透时，自动改用 7 重试一次。

运行：`python3 tests/verify_v353.py`
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer                 # noqa: E402
from PySide6.QtWidgets import QApplication                    # noqa: E402

import appmeta                                                # noqa: E402
from oppo import oppo_protocol as op                          # noqa: E402
from oppo import oppo_models as om                            # noqa: E402
from oppo.controller import DeviceInfo, EarbudController      # noqa: E402
from oppo.demo_transport import DemoTransport                 # noqa: E402

TOTAL = 0
FAILED = 0


def check(cond, name, extra: str = "") -> None:
    global TOTAL, FAILED
    TOTAL += 1
    if cond:
        print(f"[PASS] {name}" + (f"  ({extra})" if extra else ""))
    else:
        FAILED += 1
        print(f"[FAIL] {name}" + (f"  ({extra})" if extra else ""))


app = QApplication.instance() or QApplication(sys.argv)


def pump(sec: float) -> None:
    loop = QEventLoop()
    QTimer.singleShot(int(sec * 1000), loop.quit)
    loop.exec()


class RecordingDemo(DemoTransport):
    """记录所有下发帧，便于断言「到底发了哪个 index」。"""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.tx = []

    def send(self, data: bytes) -> None:
        self.tx.append(bytes(data))
        super().send(data)

    def sent_levels(self) -> list:
        out = []
        dec = op.Decoder()
        for blob in self.tx:
            for fr in dec.offer(blob):
                if fr.cmd == op.CMD_NOISE_SET and len(fr.payload) > 2:
                    mask = int.from_bytes(fr.payload[2:], "little")
                    out.append((mask & -mask).bit_length() - 1 if mask else -1)
        return out


def connect(name: str):
    c = EarbudController()
    logs, modes, levels = [], [], []
    c.log.connect(logs.append)
    c.noise_mode.connect(modes.append)
    c.noise_level.connect(levels.append)
    t = RecordingDemo(name)
    c._start(t, DeviceInfo(name, "DEMO"))
    pump(2.0)
    return c, t, logs, modes, levels


print("== 1. 型号表：自适应叶子按机型区分 ==")
check(om.adaptive_leaf("OPPO Enco Air4 Pro") == 7,
      "Air4 Pro 的自适应叶子是 7（模式树里没有 11）")
check(om.adaptive_leaf("Enco Air4 Pro") == 7, "裸名同样能查（广播名常不带 OPPO）")
check(om.adaptive_leaf("OPPO Enco Air4 Pro（演示）") == 7, "演示后缀不影响匹配")
check(om.adaptive_leaf("OPPO Enco X4") == 11, "X4 有 11，继续发 11")
check(om.adaptive_leaf("OPPO Enco Free4") == 11, "Free4 抓包确认 11 可用")
for name in ("OPPO Enco Air3 Pro", "OPPO Enco Air5 Pro", "OPPO Enco X2",
             "OPPO Enco X3", "OnePlus Buds Pro 3", "realme Buds Air 6 Pro"):
    check(om.adaptive_leaf(name) == 7, f"{name} 的智能动态 = 7")
check(om.adaptive_leaf("OPPO Enco Free3") == 11, "表外型号默认猜 11（随后按回包学）")
check(om.has_adaptive_hint("OPPO Enco Air4 Pro"), "Air4 Pro 的表里写了叶子")
check(not om.has_adaptive_hint("OPPO Enco Free3"), "表外型号没有叶子提示")
check(om.noise_levels("OPPO Enco Air4 Pro") == (6, 5, 4, 11),
      "菜单码不变：仍是 轻/中/深/自适应")

print()
print("== 2. 协议帧：7 与 11 的掩码 ==")
check(op.NOISE_LEVEL_TRANSPARENT == 8, "通透叶子 = 8（读回 bit8）")
check(op.cmd_noise_set_level(7).hex().endswith("010180"),
      "index 7 → 单字节掩码 0x80", op.cmd_noise_set_level(7).hex()[-8:])
check(op.cmd_noise_set_level(11).hex().endswith("01010008"),
      "index 11 → 两字节掩码 0x0800", op.cmd_noise_set_level(11).hex()[-10:])
check(op.parse_noise(bytes([0, 1, 1, 0x00, 0x01])) == 2,
      "回读 bit8 → 通透（纠错判定用它）")
check(op.level_of(7) == 11 and op.level_of(11) == 11,
      "7 / 11 在界面里都归成「自适应」这一项")

print()
print("== 3. Air4 Pro 演示：点自适应只发 7，不再掉进通透 ==")
c, t, logs, modes, levels = connect("OPPO Enco Air4 Pro（演示）")
check(c._adaptive_leaf == 7, "连接后叶子取型号表 = 7", str(c._adaptive_leaf))
c.set_noise(0)
pump(0.6)
c.set_noise_level(11)
pump(1.6)
check(t._noise == 7, "下发 11 实际发的是 7，耳机停在智能档", str(t._noise))
check(t._noise != op.NOISE_LEVEL_TRANSPARENT, "没有落到通透（用户报的现象已消失）")
check(7 in t.sent_levels(), "0x0404 帧里出现 index 7", str(t.sent_levels()))
check(11 not in t.sent_levels(), "从没发过 11", str(t.sent_levels()))
check(any("自适应 → index 7" in s for s in logs), "日志说明了映射")
check(levels and levels[-1] == 11, "界面档位信号仍是 11（勾在「自适应」）",
      str(levels[-3:]))
check(2 not in modes, "整个过程没有回读成通透", str(modes))
c.set_noise_level(4)
pump(0.6)
check(t._noise == 4, "之后切深度照常发 4", str(t._noise))
c.disconnect()

print()
print("== 4. X4 演示：叶子是 11，行为不变 ==")
c, t, logs, modes, levels = connect("OPPO Enco X4（演示）")
check(c._adaptive_leaf == 11, "X4 的叶子仍为 11")
c.set_noise(0)
pump(0.6)
c.set_noise_level(11)
pump(1.2)
check(t._noise == 11, "X4 收到 11 并停在自适应", str(t._noise))
check(not any("没有 11" in s for s in logs), "X4 不触发映射日志")
check(not any("回读成通透" in s for s in logs), "X4 不触发纠错")
c.disconnect()

print()
print("== 5. 表外型号：按回包自学叶子 ==")
c = EarbudController()
logs = []
c.log.connect(logs.append)
c._adaptive_leaf = 11
c._adaptive_hint_fixed = False
c._handle_noise(bytes([0, 1, 1, 0x80]))          # 回读 index 7
check(c._adaptive_leaf == 7, "报出 7 → 记住 7", str(c._adaptive_leaf))
check(any("按回包修正为 index 7" in s for s in logs), "日志说明自学结果")

c2 = EarbudController()
c2._adaptive_leaf = 11
c2._adaptive_hint_fixed = True                    # 表里写死的型号不被改写
c2._handle_noise(bytes([0, 1, 1, 0x80]))
check(c2._adaptive_leaf == 11, "有型号表的型号不被回包改写（X4 仍发 11）")

print()
print("== 6. 兜底纠错：猜 11 却回读成通透 → 自动改 7 重试一次 ==")
c, t, logs, modes, levels = connect("OPPO Enco Air4 Pro（演示）")
# 模拟「表外型号，还不知道叶子」：强行把叶子改回 11 并允许被学
c._adaptive_hint_fixed = False
c._adaptive_leaf = 11
c.set_noise(0)
pump(0.6)
t.tx.clear()
c.set_noise_level(11)
pump(1.8)
check(2 in modes, "确实先回读到通透（复刻用户现象）", str(modes))
check(any("回读成通透" in s for s in logs), "日志明确提示纠正")
check(t._noise == 7, "自动重试后停在 7", str(t._noise))
check(t.sent_levels().count(7) == 1 and t.sent_levels().count(11) == 1,
      "只重试一次（先 11 后 7）", str(t.sent_levels()))
check(c._pending_adaptive is None, "观察窗口已清空")
c.disconnect()

print()
print("== 7. 单档型号完全不受影响 ==")
c, t, logs, modes, levels = connect("OPPO Enco Free3（演示）")
check(c.noise_levels == (), "单档型号没有档位菜单", str(c.noise_levels))
check(c._adaptive_leaf == 11, "叶子保持默认值")
c.set_noise(0)
pump(0.5)
check(t._noise == op.NOISE_ANC, "仍只切顶层「降噪」", str(t._noise))
c.disconnect()

print()
print("== 8. 不误伤：用户主动切通透，不会被当成「发错叶子」==")


class Sink:
    """没有真实链路的最小 transport：只记录下发帧。"""

    connected = True

    def __init__(self) -> None:
        self.tx = []

    def send(self, data: bytes) -> None:
        self.tx.append(bytes(data))

    def recv(self, timeout: float = 0.0) -> bytes:
        return b""

    def connect(self) -> None:
        pass

    def close(self) -> None:
        pass

    def level_frames(self) -> list:
        out = []
        dec = op.Decoder()
        for blob in self.tx:
            for fr in dec.offer(blob):
                if fr.cmd == op.CMD_NOISE_SET and len(fr.payload) > 2:
                    mask = int.from_bytes(fr.payload[2:], "little")
                    out.append((mask & -mask).bit_length() - 1 if mask else -1)
        return out


def wired():
    c = EarbudController()
    logs = []
    c.log.connect(logs.append)
    sink = Sink()
    c.transport = sink
    c._is_connected = True
    c._adaptive_hint_fixed = False
    c._adaptive_leaf = 11
    c._levels = (6, 5, 4, 11)
    return c, sink, logs


c, sink, logs = wired()
c.set_noise_level(11)
check(c._pending_adaptive is not None, "发完 11 有 2 秒观察窗口")
c.set_noise(2)                                   # 用户主动切通透
check(c._pending_adaptive is None, "切模式会撤掉观察窗口")
before = len(sink.level_frames())
c._handle_noise(bytes([0, 1, 1, 0x00, 0x01]))    # 通透回读
check(len(sink.level_frames()) == before, "不会偷偷补发档位帧")
check(not any("回读成通透" in s for s in logs), "不会误报纠错")

c, sink, logs = wired()
c.set_noise_level(11)
c._handle_noise(bytes([0, 1, 1, 0x00, 0x08]))    # 耳机确认 11
check(c._pending_adaptive is None, "回读确认 11 → 窗口关闭")
check(c._adaptive_leaf == 11, "叶子保持 11")
c.set_noise(2)
c._handle_noise(bytes([0, 1, 1, 0x00, 0x01]))
check(not any("回读成通透" in s for s in logs), "之后的通透回读不触发纠错")

print()
print("== 9. 版本号 ==")
check(appmeta.APP_VERSION == "11.46.41", "显示版本 11.46.41", appmeta.APP_VERSION)
check(appmeta.version_text() == "软件版本 V11.46.41", "关于页文案一致")

print()
print("-" * 60)
print(f"共 {TOTAL} 项，失败 {FAILED} 项")
if FAILED:
    print("有失败项")
else:
    print("全部通过")
sys.stdout.flush()
os._exit(1 if FAILED else 0)
