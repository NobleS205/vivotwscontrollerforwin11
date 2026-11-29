"""
v3.50 验证：降噪探针日志分析器 tools/noise_log_analyze.py。

为什么要这个工具
----------------
探针跑一次会输出几百行，真正能用的只有两类：「★ 变化行」和「payload 去重表」。
肉眼在几百行里数「哪个字节有几种取值」很容易数错，数错就会把档位映射写反
（轻度写成深度那种）。所以让脚本去数。

覆盖点：
  1. 日志行解析（含 ☆ 标记行、· 首帧行、★ 变化行）；
  2. 首帧变化要跟「该命令上一次的 payload」比，不能打成一串 (无)→XX；
  3. 去重计数与排序；
  4. 变化位置识别（含长度不一致的情况）；
  5. 判读三分支：噪声回包 / 配置层 / 一无所获；
  6. 噪音命令（电量、佩戴）不能被误判成档位；
  7. 「有变化」和「能映射」是两件事 —— 只有 2 种取值时不许说「3 档吻合」。

运行：python3 tests/verify_v350.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import noise_log_analyze as nla  # noqa: E402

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


# --------------------------------------------------------------------- #
print("== 1. 日志行解析 ==")
# 格式照抄 noise_probe.py 的 emit：`{el:6.1f} {star} << 0x{cmd:04X} {name:16s} {tag} {body}`
LOG = """日志：tools/noise_probe_20261124_001233.log

已连接：vivo TWS 5 Pro  AA:BB:CC:DD:EE:FF

   0.4   << 0x8230 REPORT_NOISE_MODE  · payload=00 00 03 01 | mode=0(降噪) | 尾缀=03 01
                ↳ 基线 00 00 03 01
   3.1   << 0x8207 REPORT_BATTERY     ★ payload=50 50 4F 04
                ↳ 差异 [2] 50→4F
   6.2 ☆ << 0x8230 REPORT_NOISE_MODE  ★ payload=00 00 03 02 | mode=0(降噪) | 尾缀=03 02
                ↳ 差异 [3] 01→02
   7.0   >>  QUERY 0x0230  00 00 02 30
   9.8 ☆ << 0x8230 REPORT_NOISE_MODE  ★ payload=00 00 03 04 | mode=0(降噪) | 尾缀=03 04
                ↳ 差异 [3] 02→04
  10.1   << 0x810C SET_CONFIG_ACK     · payload=01 00 08
                ↳ 基线 01 00 08
"""

events = nla.parse_log(LOG)
check(len(events) == 5, "解析出 5 帧（>> 发送行与 ↳ 行不算）", str(len(events)))
check([e.cmd for e in events] == [0x8230, 0x8207, 0x8230, 0x8230, 0x810C],
      "命令顺序正确", " ".join(hex(e.cmd) for e in events))
check(events[2].mark == "☆" and events[2].changed, "☆ 标记行既认标记也认变化")
check(events[0].tag == "·" and not events[0].changed, "· 是首帧不是变化")
check(events[2].payload == bytes([0x00, 0x00, 0x03, 0x02]), "payload 解析正确")
check(events[2].name == "REPORT_NOISE_MODE", "命令名解析正确", events[2].name)
check(abs(events[2].t - 6.2) < 0.001, "时间戳解析正确", str(events[2].t))

# 缺 payload 的行、乱码行要跳过，不能抛异常
junk = "  1.0   << 0x0100 GAIA_CMD  · 没有 payload\n随意一行\n  2.0   << 0xZZZZ X  · payload=00\n"
check(nla.parse_log(junk) == [], "无 payload / 非法命令号的行被忽略")

# --------------------------------------------------------------------- #
print("== 2. 首帧变化要有对比基线 ==")
text = nla.render(events, ["fake.log"])
check("00 00 03 01 → 00 00 03 02" in text, "第一次变化与上一帧比，不是 (无)→")
check(text.count("(无基线)") == 1,
      "只有真的缺基线那条才标 (无基线)（这里只有 0x8207 首帧是变化）",
      str(text.count("(无基线)")))
check("[3] 01→02" in text, "差异指出第 [3] 字节 01→02")

first_ever = nla.render(
    nla.parse_log("  1.0   << 0x8230 REPORT_NOISE_MODE  ★ payload=00 00 03 02\n"), ["x"])
check("该命令首次出现" in first_ever, "真的没有基线时明确标注，不假装有对比")

# --------------------------------------------------------------------- #
print("== 3. 去重计数与排序 ==")
tbl = nla.census(events)
check(set(tbl) == {0x8230, 0x8207, 0x810C}, "三个命令都进表",
      " ".join(hex(c) for c in tbl))
check(len(tbl[0x8230]) == 3, "0x8230 有 3 种 payload", str(len(tbl[0x8230])))
check([n for _p, n in tbl[0x8230]] == [1, 1, 1], "各出现 1 次")
many = nla.census(nla.parse_log("\n".join(
    ["  1.0   << 0x8230 N  ★ payload=00 00 03 02"] * 3
    + ["  2.0   << 0x8230 N  ★ payload=00 00 03 04"])))
check(many[0x8230][0] == (bytes([0, 0, 3, 2]), 3), "出现次数多的排前面")

# --------------------------------------------------------------------- #
print("== 4. 变化位置识别 ==")
pos = nla.varying_positions([bytes([0, 0, 3, 1]), bytes([0, 0, 3, 2]), bytes([0, 0, 3, 4])])
check(pos == [(3, [1, 2, 4])], "只报第 [3] 字节", str(pos))
check(nla.varying_positions([b"\x01\x02"]) == [], "单一 payload 无候选")
check(nla.length_varies([b"\x01\x02", b"\x01\x02\x03"]), "长度不一致能被发现")
check(nla.varying_positions([b"\x01\x02", b"\x01\x02\x03"]) == [],
      "长度不一致时只比公共前缀，不越界")

# --------------------------------------------------------------------- #
print("== 5. 判读三分支 ==")
v_noise = "\n".join(nla.verdict(events, tbl))
check("0x8230" in v_noise and "噪声模式回包里" in v_noise,
      "噪声回包 → 档位与 mode 同层")
check("3 种取值" in v_noise and "01 / 02 / 04" in v_noise,
      "列出三种取值供人工对照", v_noise.splitlines()[2] if len(v_noise.splitlines()) > 2 else "")

cfg = nla.parse_log("""  1.0   << 0x810C SET_CONFIG_ACK  · payload=01 00 08
   2.0   << 0x810C SET_CONFIG_ACK  ★ payload=01 00 10
""")
v_cfg = "\n".join(nla.verdict(cfg, nla.census(cfg)))
check("配置层" in v_cfg and "0x010C" in v_cfg, "只有配置层变化 → 判为配置层")
check("下发要另做一条 0x010C" in v_cfg or "0x010C" in v_cfg, "给出下一步：另发 0x010C")

empty = nla.parse_log("""  1.0   << 0x8230 REPORT_NOISE_MODE  · payload=00 00 03 01
""")
v_empty = "\n".join(nla.verdict(empty, nla.census(empty)))
check("--poll 2" in v_empty and "--all" in v_empty,
      "没变化时提示重跑参数，而不是硬编一个结论")

# --------------------------------------------------------------------- #
print("== 6. 噪音命令不许冒充档位 ==")
bat = nla.parse_log("""  1.0   << 0x8207 REPORT_BATTERY  · payload=50 50 50 04
   2.0   << 0x8207 REPORT_BATTERY  ★ payload=50 50 4F 04
   3.0   << 0x8207 REPORT_BATTERY  ★ payload=50 50 4E 04
""")
cands = nla.candidates(nla.census(bat))
check(bool(cands) and cands[0][0] == 0x8207, "候选里仍能列出它（但要排在后面）")
v_bat = "\n".join(nla.verdict(bat, nla.census(bat)))
check("最可能的档位字段：0x8207" not in v_bat, "不会把电量报成档位字段")

mix = nla.parse_log("""  1.0   << 0x8207 REPORT_BATTERY     · payload=50 50 50 04
   1.5   << 0x8230 REPORT_NOISE_MODE  · payload=00 00 03 01
   2.0   << 0x8207 REPORT_BATTERY     ★ payload=50 50 4F 04
   2.5   << 0x8230 REPORT_NOISE_MODE  ★ payload=00 00 03 02
""")
v_mix = "\n".join(nla.verdict(mix, nla.census(mix)))
check("最可能的档位字段：0x8230" in v_mix, "有噪声回包时优先选它")

# --------------------------------------------------------------------- #
print("== 7. 「有变化」≠「能映射」 ==")
two = nla.parse_log("""  1.0   << 0x8230 REPORT_NOISE_MODE  · payload=00 00 03 01
   2.0   << 0x8230 REPORT_NOISE_MODE  ★ payload=00 00 03 02
""")
v_two = "\n".join(nla.verdict(two, nla.census(two)))
check("2 种取值" in v_two, "如实报 2 种取值")
check("2 档" in v_two, "两种取值时说 2 档，不套 3 档的话术")
check("3 档" not in v_two, "不许把 2 种取值说成 3 档")

four = nla.parse_log("""  1.0   << 0x8230 REPORT_NOISE_MODE  · payload=00 00 03 01
   2.0   << 0x8230 REPORT_NOISE_MODE  ★ payload=00 00 03 02
   3.0   << 0x8230 REPORT_NOISE_MODE  ★ payload=00 00 03 04
   4.0   << 0x8230 REPORT_NOISE_MODE  ★ payload=00 00 03 08
""")
v_four = "\n".join(nla.verdict(four, nla.census(four)))
check("4 种取值" in v_four and "4 档" in v_four, "四种取值 → 四档")

# --------------------------------------------------------------------- #
print("== 8. CLI ==")
with tempfile.TemporaryDirectory() as td:
    p = os.path.join(td, "noise_probe_20260101_000000.log")
    with open(p, "w", encoding="utf-8") as f:
        f.write(LOG)
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "noise_log_analyze.py"), p],
                       capture_output=True, text=True, timeout=60)
    check(r.returncode == 0, "传日志路径 → 退出码 0", r.stderr.strip()[:80])
    check("降噪探针日志分析" in r.stdout, "有标题输出")
    check("最可能的档位字段" in r.stdout, "有判读结论")

    r2 = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "noise_log_analyze.py"),
                         os.path.join(td, "不存在.log")],
                        capture_output=True, text=True, timeout=60)
    check(r2.returncode == 1, "文件不存在 → 退出码 1", str(r2.returncode))
    check("读不了" in r2.stdout, "并说明原因")

r3 = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "noise_log_analyze.py"), "--help"],
                    capture_output=True, text=True, timeout=60)
check(r3.returncode == 0 and "用法" in r3.stdout, "--help 打印用法")

# --------------------------------------------------------------------- #
print("== 9. 与探针字段一致 ==")
probe = read("tools/noise_probe.py")
check("CONFIG_CMD = 0x010C" in probe, "探针里的配置命令仍是 0x010C")
check(0x010C in nla.CONFIG_CMDS and 0x810C in nla.CONFIG_CMDS,
      "分析器的配置层命令与探针一致")
check(nla.NOISE_CMDS >= {0x0230, 0x8230}, "分析器把噪声查询 / 回包都算噪声相关")
check("payload=" in probe and "尾缀=" in probe,
      "探针输出含 payload= / 尾缀=，分析器按此解析")

# --------------------------------------------------------------------- #
print("-" * 60)
print(f"共 {TOTAL} 项，失败 {FAILED} 项")
if FAILED:
    print("有失败项")
    raise SystemExit(1)
print("全部通过")
