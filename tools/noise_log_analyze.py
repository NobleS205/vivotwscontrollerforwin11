#!/usr/bin/env python3
"""降噪探针日志分析器 —— 把 noise_probe.py 的日志读成「档位映射建议」。

为什么需要它
------------
探针跑完，日志里有几百行；真正有用的只有两类：

  * `★` 行：这一帧和上一帧不一样（切档位时冒出来的就是它）；
  * 结尾的 payload 去重表：同一个命令出现过几种 payload。

肉眼在几百行里数「哪个字节有几种取值」很容易数错，数错就会把映射写反。
这个脚本把两件事都自动做掉，并给出判读结论。

用法
----
    python tools/noise_log_analyze.py                     # 自动找最新日志
    python tools/noise_log_analyze.py tools/noise_probe_20261124_001233.log
    python tools/noise_log_analyze.py a.log b.log         # 多份合并（多次实验）

输出直接贴给我即可；`判读` 一节是脚本对「档位在哪一层」的判断。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

#: `   6.2 ☆ << 0x8230 REPORT_NOISE_MODE  ★ payload=00 00 03 02 | ...`
LINE_RE = re.compile(
    r"^\s*(?P<t>\d+(?:\.\d+)?)\s+(?P<mark>[☆\s])\s*<<\s*"
    r"0x(?P<cmd>[0-9A-Fa-f]{4})\s+(?P<name>\S+)\s+(?P<tag>[·★\s])\s+(?P<body>.*)$")
PAYLOAD_RE = re.compile(r"payload=((?:[0-9A-Fa-f]{2})(?: [0-9A-Fa-f]{2})*)")

#: 噪声模式相关命令（档位最可能在这两个里）
NOISE_CMDS = {0x0230, 0x0130, 0x8230, 0x8130}
#: 配置层命令
CONFIG_CMDS = {0x010C, 0x810C}
#: 通常与档位无关的噪音命令
NOISY_CMDS = {0x0207, 0x8207, 0x0206, 0x0208}


class Event:
    """一帧日志（只保留有用字段）。"""

    __slots__ = ("t", "cmd", "name", "tag", "mark", "payload")

    def __init__(self, t: float, cmd: int, name: str, tag: str, mark: str,
                 payload: bytes) -> None:
        self.t = t
        self.cmd = cmd
        self.name = name
        self.tag = tag            # "·" 首次 / "★" 变化 / " " 其它
        self.mark = mark          # "☆" 表示在标记窗口内
        self.payload = payload

    @property
    def changed(self) -> bool:
        return self.tag == "★"

    def hex(self) -> str:
        return self.payload.hex(" ").upper()


def parse_log(text: str) -> List[Event]:
    """把日志文本解析成事件列表（保持时间顺序）。"""
    out: List[Event] = []
    for raw in text.splitlines():
        m = LINE_RE.match(raw)
        if not m:
            continue
        pm = PAYLOAD_RE.search(m.group("body"))
        if not pm:
            continue
        try:
            payload = bytes(int(x, 16) for x in pm.group(1).split())
        except ValueError:
            continue
        out.append(Event(
            t=float(m.group("t")),
            cmd=int(m.group("cmd"), 16),
            name=m.group("name"),
            tag=m.group("tag").strip() or " ",
            mark=m.group("mark").strip(),
            payload=payload,
        ))
    return out


def census(events: List[Event]) -> Dict[int, List[Tuple[bytes, int]]]:
    """命令 → [(payload, 次数)]，按次数降序。"""
    table: Dict[int, List[Tuple[bytes, int]]] = {}
    for ev in events:
        rows = table.setdefault(ev.cmd, [])
        for i, (p, n) in enumerate(rows):
            if p == ev.payload:
                rows[i] = (p, n + 1)
                break
        else:
            rows.append((ev.payload, 1))
    for rows in table.values():
        rows.sort(key=lambda t: (-t[1], t[0]))
    return table


def varying_positions(payloads: List[bytes]) -> List[Tuple[int, List[int]]]:
    """找出在多个 payload 之间取值不唯一的位置：[(下标, [取值...])]。

    长度不同的 payload 只看公共前缀 —— 长度本身变化另算（见 `length_varies`）。
    """
    if len(payloads) < 2:
        return []
    n = min(len(p) for p in payloads)
    out: List[Tuple[int, List[int]]] = []
    for i in range(n):
        vals = sorted({p[i] for p in payloads})
        if len(vals) > 1:
            out.append((i, vals))
    return out


def length_varies(payloads: List[bytes]) -> bool:
    return len({len(p) for p in payloads}) > 1


def cmd_name(events: List[Event], cmd: int) -> str:
    for ev in events:
        if ev.cmd == cmd:
            return ev.name
    return "?cmd"


def diff_text(old: bytes, new: bytes) -> str:
    parts = []
    for i in range(max(len(old), len(new))):
        a = old[i] if i < len(old) else None
        b = new[i] if i < len(new) else None
        if a == b:
            continue
        parts.append(f"[{i}] {'(无)' if a is None else f'{a:02X}'}"
                     f"→{'-(删)' if b is None else f'{b:02X}'}")
    return "  ".join(parts) or "长度变化"


def candidates(table: Dict[int, List[Tuple[bytes, int]]]) -> List[Tuple[int, float, int, int]]:
    """候选命令：[(cmd, 分数, 取值种数, 变化位置数)]，分数高者优先。

    评分只用来排序，规则很土但够用：
      * 噪声回包 +3（最可能）；
      * 配置层 +2；
      * 已知噪音命令 -3（电量 / 佩戴，每帧都在跳）；
      * 变化位置越少越像「单一档位字段」，每个位置 -0.2。
    """
    out = []
    for cmd, rows in table.items():
        if len(rows) < 2:
            continue
        payloads = [p for p, _ in rows]
        pos = varying_positions(payloads)
        if not pos:
            continue
        score = 0.0
        if cmd in NOISE_CMDS:
            score += 3
        if cmd in CONFIG_CMDS:
            score += 2
        if cmd in NOISY_CMDS:
            score -= 3
        score -= 0.2 * len(pos)
        out.append((cmd, score, len(rows), len(pos)))
    out.sort(key=lambda t: (-t[1], t[0]))
    return out


RETRY_HINTS = [
    "  1) 切档位时耳机没主动上报 —— 加 --poll 2 重跑；",
    "  2) 变化帧被折叠了 —— 加 --all 重跑（输出会长，但齐全）；",
    "  3) 那次实验其实没切成（App 里显示切了，耳机没收到）。",
]


def verdict(events: List[Event], table: Dict[int, List[Tuple[bytes, int]]]) -> List[str]:
    """给出判读结论（若干行文字）。"""
    all_cands = candidates(table)
    # 电量 / 佩戴这类帧本来就在不停跳（50→4F 只是掉 1%），拿它当档位字段
    # 是纯误导 —— 直接踢出候选。若只剩它们，说明这次没抓到档位线索。
    cands = [c for c in all_cands if c[0] not in NOISY_CMDS]
    if not cands:
        if all_cands:
            noisy = ", ".join(f"0x{c:04X}({k}种)" for c, _s, k, _n in all_cands[:3])
            return [f"只有噪音帧在变（{noisy}）—— 那是电量 / 佩戴，不是档位。"] \
                + RETRY_HINTS
        return ["没找到任何「取值不唯一」的字段。可能是："] + RETRY_HINTS

    lines = []
    top_cmd, _score, kinds, npos = cands[0]
    name = cmd_name(events, top_cmd)
    rows = table[top_cmd]
    payloads = [p for p, _ in rows]
    pos = varying_positions(payloads)

    lines.append(f"最可能的档位字段：0x{top_cmd:04X} {name}，"
                 f"共 {kinds} 种 payload。")
    if top_cmd in NOISE_CMDS:
        lines.append("  它就在噪声模式回包里 —— 档位和 mode 同一层，"
                     "可以直接固化成映射表。")
    elif top_cmd in CONFIG_CMDS:
        lines.append("  它在配置层（0x010C / 0x810C）—— 档位不是靠 mode 字节，"
                     "而是配置字段；下发要另做一条 0x010C 命令。")
    else:
        lines.append("  这是个没见过的命令 —— 先确认它是否只在切档位时出现"
                     "（若是，基本可以确定就是档位通道）。")

    for i, vals in pos:
        joined = " / ".join(f"{v:02X}" for v in vals)
        lines.append(f"  第 [{i}] 字节有 {len(vals)} 种取值：{joined}")
        if len(vals) in (2, 3, 4):
            lines.append(f"    → 与「{len(vals)} 档」吻合，"
                         "请对照手机上切换的顺序确认哪个值对应哪一档。")

    if length_varies(payloads):
        lines.append("  另外 payload 长度不一致 —— 有可能是变长位图"
                     "（类似 OPPO 的 protocolIndex），要注意结尾的补零。")

    if len(cands) > 1:
        others = ", ".join(f"0x{c:04X}({k}种)" for c, _s, k, _n in cands[1:4])
        lines.append(f"  次要候选（可能是别的字段在动，先忽略）：{others}")

    marked = [e for e in events if e.mark == "☆" and e.changed]
    if marked:
        lines.append(f"  标记窗口内共 {len(marked)} 次变化，"
                     "这些行的时间点和你的操作是对得上的。")
    return lines


def render(events: List[Event], sources: List[str]) -> str:
    """把分析结果拼成可直接粘贴的文本。"""
    out: List[str] = []
    out.append("=" * 70)
    out.append("降噪探针日志分析")
    out.append("=" * 70)
    for s in sources:
        out.append(f"  来源：{s}")
    out.append(f"  有效帧：{len(events)}")

    names = {}
    for ev in events:
        names.setdefault(ev.cmd, ev.name)
    if names:
        out.append("  涉及命令：" + ", ".join(
            f"0x{c:04X} {n}" for c, n in sorted(names.items())))
    out.append("")

    table = census(events)
    out.append("---- 每个命令出现过几种 payload ----")
    if not table:
        out.append("（没有任何带 payload 的帧，日志可能只抓到了握手）")
    for cmd in sorted(table):
        rows = table[cmd]
        flag = ""
        if cmd in NOISE_CMDS:
            flag = "  [噪声相关]"
        elif cmd in CONFIG_CMDS:
            flag = "  [配置层]"
        elif cmd in NOISY_CMDS:
            flag = "  [噪音，忽略]"
        out.append(f"  0x{cmd:04X} {names[cmd]:18s} {len(rows)} 种{flag}")
        for p, n in rows:
            out.append(f"      ×{n:<4d} {p.hex(' ').upper()}")
    out.append("")

    changes = [e for e in events if e.changed]
    out.append("---- 变化序列（★，按时间顺序）----")
    if not changes:
        out.append("（一帧都没变 —— 见下面判读里的建议）")
    # 基线要取「该命令上一次出现」的 payload，不能只看 ★ 行 ——
    # 否则第一次变化没有对比对象，会打出一整串「(无)→XX」，看不出改了什么。
    prev: Dict[int, bytes] = {}
    for ev in events:
        if not ev.changed:
            prev[ev.cmd] = ev.payload
            continue
        before = prev.get(ev.cmd)
        star = "☆" if ev.mark == "☆" else " "
        left = before.hex(" ").upper() if before is not None else "(无基线)"
        note = diff_text(before, ev.payload) if before is not None \
            else "该命令首次出现"
        out.append(f"  {star} t={ev.t:6.1f}s  0x{ev.cmd:04X} {ev.name:14s} "
                   f"{left} → {ev.payload.hex(' ').upper()}   {note}")
        prev[ev.cmd] = ev.payload
    out.append("")

    out.append("---- 判读 ----")
    for line in verdict(events, table):
        out.append("  " + line)
    out.append("")
    return "\n".join(out)


def latest_log(folder: Path) -> Optional[Path]:
    logs = sorted(folder.glob("noise_probe_*.log"))
    return logs[-1] if logs else None


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help"):
        print(__doc__)
        return 0

    paths: List[Path] = []
    if args:
        paths = [Path(a) for a in args]
    else:
        found = latest_log(Path(__file__).resolve().parent)
        if found is None:
            print("没找到日志。请把 noise_probe 生成的 log 路径作为参数传进来，"
                  "例如：python tools/noise_log_analyze.py "
                  "tools/noise_probe_20261124_001233.log")
            return 1
        paths = [found]

    events: List[Event] = []
    used: List[str] = []
    for p in paths:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            print(f"读不了 {p}：{exc}")
            continue
        events.extend(parse_log(text))
        used.append(str(p))
    if not events:
        print("这些日志里没有可解析的帧。确认文件是 noise_probe.py 生成的，"
              "且确实连上过耳机。")
        return 1

    events.sort(key=lambda e: e.t)     # 多份合并时按时间对齐
    print(render(events, used))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
