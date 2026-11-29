"""
v3.48 验证：vivo 降噪档位探针（tools/noise_probe.py）。

需求原文：
  「vivo 上游支持多档调节降噪吗」→「可以，然后也给我使用探针的办法。」

背景：vivo 的出声模式只有三层（0/1/2），但手机 App 里「降噪效果」还有
轻度 / 常规 / 深度。这一层走哪条命令、哪个字节，公开资料无人验证：
  * 0x0130 尾缀在各型号是固定值（TWS 4 = 03 01、3e = 03、Air3 Pro = 04 00）；
  * 0x010C 标为「只改配置不出声」，最可能是这一层，但 payload 格式无记录。

盲写字节风险高，所以做只读探针：让耳机在用户手动切档时自己把差异吐出来。

覆盖：
  1. 命令名反射：0x0230/0x8130 有名字，NoiseMode 的 0/1/2 不会被误收
  2. payload_diff：中间字节、长度增减、无差异三种情况
  3. describe_noise：mode 文本 + 尾缀切分
  4. handle：首帧记基线不标 ★、重复帧不打印、变化帧打 ★ + 差异
  5. 噪音帧（电量 / 佩戴）默认折叠，--all 时打印
  6. payload_census：同 payload 合并计数、排序、多值判定
  7. dump_census 的结论分支：尾缀变 → 「在尾缀里」；不变 → 「不在这一层」
  8. 只读保证：源码里没有任何对 0x010C 的自动下发

运行：python3 tests/verify_v348.py
"""

from __future__ import annotations

import io
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

sys.path.insert(0, os.path.join(ROOT, "tools"))

import noise_probe as np  # noqa: E402
from vivo import vivo_protocol as vp  # noqa: E402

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


def mk(cmd: int, payload: bytes, vendor: int = vp.VIVO_VENDOR) -> vp.Frame:
    return vp.Frame(version=4, flags=0, vendor=vendor,
                    command=cmd, payload=payload, raw=b"")


class FakeTr:
    def __init__(self) -> None:
        self.sent = []

    def send(self, data: bytes) -> None:
        self.sent.append(data)

    def recv(self, timeout: float = 0.0) -> bytes:
        return b""

    def close(self) -> None:
        pass


def capture(fn) -> str:
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        fn()
    finally:
        sys.stdout = old
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. 命令名反射
# ---------------------------------------------------------------------------
names = np.command_names()
check(names.get(vp.QUERY_NOISE_MODE) == "QUERY_NOISE_MODE",
      "0x0230 → QUERY_NOISE_MODE", hex(vp.QUERY_NOISE_MODE))
check(names.get(vp.ACK_NOISE_MODE) == "ACK_NOISE_MODE",
      "0x8130 → ACK_NOISE_MODE")
check(names.get(vp.REPORT_NOISE_MODE) == "REPORT_NOISE_MODE",
      "0x8230 → REPORT_NOISE_MODE")
check(names.get(np.CONFIG_CMD) == "SET_CONFIG",
      "0x010C 补名为 SET_CONFIG（协议模块里没这个常量）")
check(names.get(np.CONFIG_ACK) == "ACK_CONFIG", "0x810C 补名为 ACK_CONFIG")
check(0 not in names and 1 not in names and 2 not in names,
      "NoiseMode 的 0/1/2 不被当成命令号")
check(all(v >= 0x0100 for v in names), "所有名字都来自 0x0100 以上的常量")

# ---------------------------------------------------------------------------
# 2. payload_diff
# ---------------------------------------------------------------------------
check(np.payload_diff(b"\x00\x00\x03\x01", b"\x00\x00\x03\x02") == "[3] 01→02",
      "单字节变化定位到 [3]")
check(np.payload_diff(b"\x00\x01\x02", b"\x00\x09\x02") == "[1] 01→09",
      "中间字节变化")
check(np.payload_diff(b"\x00\x00\x03\x01", b"\x00\x00\x03\x01\x07")
      == "[4] (无)→07", "变长时新增字节标 (无)")
check(np.payload_diff(b"\x00\x00\x03\x01\x07", b"\x00\x00\x03\x01")
      == "[4] 07→(无)", "变短时缺失字节标 (无)")
check(np.payload_diff(b"\x00\x00", b"\x00\x00") == "", "相同 payload 无差异文本")

# ---------------------------------------------------------------------------
# 3. describe_noise / describe_config / fmt_hex
# ---------------------------------------------------------------------------
check(np.fmt_hex(b"") == "(空)", "空 payload 显示 (空)")
check(np.fmt_hex(b"\x00\x0a") == "00 0A", "十六进制大写、空格分隔")

d = np.describe_noise(mk(vp.REPORT_NOISE_MODE, b"\x00\x00\x03\x01"))
check("mode=0(降噪)" in d, "describe_noise 认出降噪", d)
check("尾缀=03 01" in d, "describe_noise 切出尾缀 03 01", d)

d = np.describe_noise(mk(vp.ACK_NOISE_MODE, b"\x00\x02"))
check("mode=2(通透)" in d and "尾缀=(无)" in d, "两字节回包 → 通透、无尾缀", d)

d = np.describe_noise(mk(vp.REPORT_NOISE_MODE, b"\x01\x00\x03"))
check("解析失败" in d, "首字节≠0 时明确报解析失败", d)

d = np.describe_config(mk(np.CONFIG_ACK, b"\x01\x02\x03"))
check("payload=01 02 03" in d and "p0=01" in d and "p1=02" in d,
      "describe_config 原样呈现并给可读猜测", d)

# ---------------------------------------------------------------------------
# 4. handle：基线 / 重复 / 变化
# ---------------------------------------------------------------------------
sess = np.Session(FakeTr(), vp.FAMILY_DEFAULT_V4, None)
out = capture(lambda: (
    sess.handle(mk(vp.REPORT_NOISE_MODE, b"\x00\x00\x03\x01"), 1.0),
    sess.handle(mk(vp.REPORT_NOISE_MODE, b"\x00\x00\x03\x01"), 2.0),
    sess.handle(mk(vp.REPORT_NOISE_MODE, b"\x00\x00\x03\x02"), 3.0),
))
lines = [ln for ln in out.splitlines() if "<< 0x8230" in ln]
check(len(lines) == 2, "首帧 + 变化帧各打印一次，重复帧被吞", str(len(lines)))
check("↳ 基线" in out and "00 00 03 01" in out, "首帧打出基线", out.strip()[:60])
check(lines[0].count("★") == 0, "首帧不标 ★（是基线不是变化）")
check("★" in lines[1], "第二帧（尾缀 01→02）标 ★")
check("↳ 差异 [3] 01→02" in out, "差异行指出 [3] 01→02")
check(sess.baseline[vp.REPORT_NOISE_MODE] == b"\x00\x00\x03\x02",
      "基线已更新为最新 payload")

# 4b. 未知命令也要打（那可能正是答案）
out = capture(lambda: sess.handle(mk(0x0157, b"\xaa\xbb"), 4.0))
check("?cmd" in out or "0x0157" in out, "未知命令号照原样打印", out.strip())

# ---------------------------------------------------------------------------
# 5. 噪音帧折叠
# ---------------------------------------------------------------------------
sess = np.Session(FakeTr(), vp.FAMILY_DEFAULT_V4, None)
out = capture(lambda: sess.handle(mk(vp.REPORT_BATTERY, b"\x00\x50\x50\x50\x00"), 1.0))
check(out.strip() == "", "电量帧默认不打印（show_all=False）")
sess.show_all = True
out = capture(lambda: sess.handle(mk(vp.REPORT_BATTERY, b"\x00\x50\x50\x50\x00"), 1.1))
check("0x8207" in out, "--all 时电量帧才打印", out.strip()[:50])

# 5b. 噪音帧即使被折叠，只要 payload 变了也要冒出来
sess = np.Session(FakeTr(), vp.FAMILY_DEFAULT_V4, None)
sess.handle(mk(vp.REPORT_WEAR_STATE, b"\x00\x01"), 1.0)   # 记基线，静默
out = capture(lambda: sess.handle(mk(vp.REPORT_WEAR_STATE, b"\x00\x05"), 1.2))
check("★" in out, "噪音帧变化时不再沉默", out.strip()[:60])

# ---------------------------------------------------------------------------
# 6. payload_census
# ---------------------------------------------------------------------------
seen = {
    vp.REPORT_NOISE_MODE: [b"\x00\x00\x03\x01", b"\x00\x00\x03\x01", b"\x00\x00\x03\x02"],
    0x0157: [b"\x01", b"\x02"],
}
rows = dict(np.payload_census(seen))
check(len(rows) == 2, "两个命令各一行", str(len(rows)))
counts = rows[vp.REPORT_NOISE_MODE]
check(counts[0] == (b"\x00\x00\x03\x01", 2), "重复 payload 合并计数", str(counts))
check(len(counts) == 2, "0x8230 共两种 payload")
check(len(rows[0x0157]) == 2, "0x0157 两种 payload")

# ---------------------------------------------------------------------------
# 7. dump_census 结论分支
# ---------------------------------------------------------------------------
sess = np.Session(FakeTr(), vp.FAMILY_DEFAULT_V4, None)
for p, t in ((b"\x00\x00\x03\x01", 1.0), (b"\x00\x00\x03\x02", 2.0),
             (b"\x00\x00\x03\x03", 3.0)):
    sess.baseline[vp.REPORT_NOISE_MODE] = p
    sess.seen.setdefault(vp.REPORT_NOISE_MODE, []).append(p)
out = capture(sess.dump_census)
check("有 3 种" in out, "census 报出 0x8230 有三种 payload", out[:80].replace("\n", " "))
check("档位很可能就在这个尾缀里" in out, "尾缀有变化 → 结论指向尾缀")

sess = np.Session(FakeTr(), vp.FAMILY_DEFAULT_V4, None)
for t in (1.0, 2.0):
    sess.seen.setdefault(vp.REPORT_NOISE_MODE, []).append(b"\x00\x00\x03\x01")
out = capture(sess.dump_census)
check("只有 1 种" in out, "尾缀不变时报「只有 1 种」", out[:60].replace("\n", " "))
check("档位不在这一层" in out and "0x010C" in out, "尾缀不变 → 结论指向 0x010C")

# ---------------------------------------------------------------------------
# 8. 只读保证 & 文档
# ---------------------------------------------------------------------------
src = read("tools/noise_probe.py")
check("0x010C" in src, "源码里提到 0x010C")
auto_try = [ln for ln in src.splitlines()
            if "CONFIG_CMD" in ln and ("send(" in ln or "encode" in ln)]
check(not auto_try, "没有任何自动下发 0x010C 的代码路径", str(auto_try))
check("MANUAL" in src, "手工下发需显式输入 c 命令（c <cmd> [hex]）")

readme = read("tools/README.md")
check("noise_probe.py" in readme, "tools/README 收录了 noise_probe")

# ---------------------------------------------------------------------------
# 9. handle_command：交互命令解析
# ---------------------------------------------------------------------------
def decode_one(data: bytes):
    fr = vp.Decoder().offer(data)
    return fr[0] if fr else None


tr = FakeTr()
sess = np.Session(tr, vp.FAMILY_DEFAULT_V4, None)

check(np.handle_command(sess, "x", vp.FAMILY_DEFAULT_V4) is False, "x 退出")
check(np.handle_command(sess, "exit", vp.FAMILY_DEFAULT_V4) is False, "exit 退出")

tr.sent.clear()
np.handle_command(sess, "q", vp.FAMILY_DEFAULT_V4)
fr = decode_one(tr.sent[-1]) if tr.sent else None
check(fr is not None and fr.command == vp.QUERY_NOISE_MODE,
      "q 发出 0x0230 查询", hex(fr.command) if fr else "无帧")

tr.sent.clear()
np.handle_command(sess, "0", vp.FAMILY_DEFAULT_V4)
fr = decode_one(tr.sent[-1]) if tr.sent else None
check(fr is not None and fr.command == vp.SET_NOISE_MODE and fr.payload[:1] == b"\x00",
      "0 发出 0x0130 mode=0")
check(fr is not None and fr.payload[1:] == vp.FAMILY_DEFAULT_V4.noise_set_suffix,
      "0 的帧带上型号尾缀 03 01", np.fmt_hex(fr.payload) if fr else "")

tr.sent.clear()
np.handle_command(sess, "2", vp.FAMILY_DEFAULT_V4)
fr = decode_one(tr.sent[-1]) if tr.sent else None
check(fr is not None and fr.payload[:1] == b"\x02", "2 发出 mode=2（通透）")

# c：手工下发（大小写都能认）
tr.sent.clear()
ok = np.handle_command(sess, "c 010c 01 02", vp.FAMILY_DEFAULT_V4)
fr = decode_one(tr.sent[-1]) if tr.sent else None
check(ok is True and fr is not None and fr.command == np.CONFIG_CMD,
      "c 010c 01 02 → 发 0x010C", hex(fr.command) if fr else "无帧")
check(fr is not None and fr.payload == b"\x01\x02", "c 的 payload 正确", 
      np.fmt_hex(fr.payload) if fr else "")
check(fr is not None and vp.Decoder().offer(tr.sent[-1])[0].vendor == vp.VIVO_VENDOR,
      "手工帧的 vendor 是 VIVO")

# c：格式错误不发帧，只提示
for bad, why in (("c", "c 后面没东西"), ("c zz", "命令不是十六进制"),
                 ("c 010C xx", "字节不是十六进制"), ("c 12345 01", "命令超过 4 位")):
    tr.sent.clear()
    out = capture(lambda b=bad: np.handle_command(sess, b, vp.FAMILY_DEFAULT_V4))
    check(not tr.sent and "解析失败" in out or "用法" in out,
          f"{why} 时不发帧，只提示", out.strip()[:40])

# 不认识的命令
out = capture(lambda: np.handle_command(sess, "zzz", vp.FAMILY_DEFAULT_V4))
check("不认识的命令" in out, "无关键 → 提示去看帮助")

# m 标记
sess.mark_until = 0.0
np.handle_command(sess, "m", vp.FAMILY_DEFAULT_V4)
check(sess.mark_until > time.time() + 10, "m 设 15 秒标记窗口")

# ---------------------------------------------------------------------------
print("-" * 60)
print(f"共 {TOTAL} 项，失败 {FAILED} 项")
if FAILED:
    print("有失败项")
    raise SystemExit(1)
print("全部通过")
