#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""vivo 耳机「降噪强度档位」协议探针（Windows，纯标准库 + 本工程协议层）。

为什么需要它
------------
vivo 的出声模式只有三层（0=降噪 / 1=关闭 / 2=通透），这个已经确认。
但手机 App 里「降噪效果」还能再分轻度 / 常规 / 深度（有的型号还有自适应、
通勤场景）。**这一层到底走哪条命令、哪个字节**，公开资料里没有任何人验证过：

  * 0x0130 的 payload 是 [mode] + 型号尾缀，尾缀在不同型号是固定值
    （TWS 4 是 03 01、TWS 3e 是 03、Air3 Pro 是 04 00），看起来不像会变；
  * 0x010C 被标注为「只改配置、不出声」，很可能就是这一层，但 payload 格式
    没有任何记录。

盲猜字节下发有两个下场：写坏耳机配置，或者发出去没反应——所以本脚本
**默认只读不写**，让耳机自己把答案吐出来。

（v3.51 的答案：档位确实在 `0x0130` 的「尾缀」里，就是 `[00][mode][level][tail]`
的第 3 字节，`0x010C` 全程没动过。所以上面第一条猜测对了，第二条是错的。）

它做什么
--------
1. 连上耳机，握手、注册通知、查一次当前模式，建立「基线」；
2. 之后持续监听，**凡是和上一次不一样的帧**都会用 ★ 标出来，并列出
   逐字节差异（`[3] 01 → 02`）。电量、佩戴这类噪音默认不打印；
3. 结尾把所有出现过的 payload 去重列表打出来——这是判读的关键材料。

怎么用（三步）
--------------
    1) 关掉主程序（它会独占这条 SPP 通道），耳机保持连着
    2) 在工程根目录：  python tools\\noise_probe.py
    3) 看到「请在手机上切换档位」后，在手机 App 里依次切
       轻度 → 常规 → 深度（有自适应、通勤场景也各点一次）

读完把屏幕上 `★` 开头的行、以及最后的「payload 去重」整段贴回来即可。

可选参数
--------
    --mac AA:BB:CC:DD:EE:FF   指定设备（默认自动选第一台已配对 vivo/iQOO）
    --profile v4|3e|air3pro|head   型号族（决定查询 payload 与设置尾缀），默认 v4
    --all                     连电量 / 佩戴等噪音帧也打印
    --poll 3                  每 3 秒主动查一次 0x0230（有些固件切换后不上报）
    --seconds 120             抓 120 秒后自动结束（默认一直跑，Ctrl-C 退出）
    --no-log                  不写日志文件

交互按键（运行中直接按）
------------------------
    0 / 1 / 2   主动下发 降噪 / 关闭 / 通透（等于让耳机自己报一次当前配置）
    q           查询当前模式（0x0230）
    t           跑一轮「三模式对照」：0→1→2→0，每次间隔 1.2s 并各查一次
    m           打一个标记，之后 15 秒内的帧都带 ☆（切档位时按一下好认）
    d           打印当前各命令的基线 payload
    c 010C 01 02   手工下发任意命令（十六进制，空格分隔）
    h           帮助
    x           退出

判读
----
    切档位时 0x8230 的尾缀变了（例如 03 01 → 03 02）
        → 档位就在这一层，映射直接得到，我照 OPPO 那套加小角即可
        （v3.51 就是这么定下来的：第 3 字节 03/01/00/02/05/06/07）
    切档位时一帧都没变化
        → 档位走 0x010C，需要下一步「比对下发」，再跟我要
    出现了从未见过的命令号（显示成 ?cmd）
        → 那多半就是它，把这行原始字节贴回来

只读原则
--------
本脚本不会向 0x010C 写任何东西，也不会枚举未知字节。`c` 命令是你手动
输入才会发，用来做「我已知道要发什么」的最后一步验证。
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from vivo import vivo_protocol as vp          # noqa: E402
from vivo.transport import WindowsRfcommTransport, list_paired_devices  # noqa: E402
from vivo.vivo_models import NOISE_LEVEL_TEXT  # noqa: E402

#: 0x010C —— 上游标注「只改配置不出声」，最可能的档位层，但 payload 未知。
CONFIG_CMD = 0x010C
CONFIG_ACK = 0x810C

#: 重点关注的命令（不论是否变化都打印）
FOCUS_UP = {
    vp.ACK_NOISE_MODE,
    vp.REPORT_NOISE_MODE,
    CONFIG_ACK,
    vp.ACK_LONG_PRESS,
    vp.REPORT_LONG_PRESS,
}
FOCUS_DOWN = {
    vp.SET_NOISE_MODE,
    vp.QUERY_NOISE_MODE,
    CONFIG_CMD,
    vp.SET_LONG_PRESS,
}

#: 已知但默认折叠的噪音帧
NOISE_UP = {vp.REPORT_BATTERY, vp.REPORT_WEAR_STATE, vp.TELEMETRY_REPORT}

PROFILES: Dict[str, vp.Profile] = {
    "v4": vp.FAMILY_DEFAULT_V4,
    "3e": vp.TWS_3E_V3,
    "air3pro": vp.AIR3_PRO_CAPTURED,
    "head": vp.HEADPHONES_V4,
}


# ---------------------------------------------------------------------------
# 纯函数（可单测，不依赖 Windows）
# ---------------------------------------------------------------------------

def command_names() -> Dict[int, str]:
    """从协议模块反射出「命令号 → 常量名」。只收 0x0100 以上的值，
    免得 NoiseMode(0/1/2) 这种小整数被当成命令。"""
    names: Dict[int, str] = {}
    for key, val in vars(vp).items():
        if not key.isupper() or isinstance(val, (tuple, set, dict, str, bytes)):
            continue
        if isinstance(val, int) and 0x0100 <= val <= 0xFFFF:
            names.setdefault(int(val), key)
    names.setdefault(CONFIG_CMD, "SET_CONFIG")
    names.setdefault(CONFIG_ACK, "ACK_CONFIG")
    return names


def fmt_hex(data: bytes) -> str:
    return " ".join(f"{x:02X}" for x in data) if data else "(空)"


def payload_diff(old: bytes, new: bytes) -> str:
    """逐字节列出差异，如 `[3] 01→02  [4] 00→(删)`。"""
    parts: List[str] = []
    for i in range(max(len(old), len(new))):
        a = old[i] if i < len(old) else None
        b = new[i] if i < len(new) else None
        if a == b:
            continue
        sa = "(无)" if a is None else f"{a:02X}"
        sb = "(无)" if b is None else f"{b:02X}"
        parts.append(f"[{i}] {sa}→{sb}")
    if parts:
        return "  ".join(parts)
    return "长度变化" if len(old) != len(new) else ""


MODE_TEXT = {0: "降噪", 1: "关闭", 2: "通透"}


def describe_noise(fr: vp.Frame) -> str:
    """0x8130 / 0x8230 → `mode=0(降噪) 尾缀=03 01`。"""
    p = fr.payload
    out = [f"payload={fmt_hex(p)}"]
    mode = vp.parse_noise(fr)
    if mode is None:
        out.append("解析失败（首字节≠0 或长度<2）")
        return " | ".join(out)
    out.append(f"mode={int(mode)}({MODE_TEXT.get(int(mode), '?')})")
    suffix = p[2:]
    out.append(f"尾缀={fmt_hex(suffix)}" if suffix else "尾缀=(无)")
    # v3.51：TWS 5 系实测档位在 payload 第 3 字节，直接译出来省得手数
    if len(p) >= 4:
        out.append(f"档位={p[2]:02X}({NOISE_LEVEL_TEXT.get(p[2], '未登记')})")
    return " | ".join(out)


def describe_config(fr: vp.Frame) -> str:
    """0x810C：格式未知，只做原始呈现 + 可读猜测。"""
    p = fr.payload
    guess = []
    if len(p) >= 1:
        guess.append(f"p0={p[0]:02X}")
    if len(p) >= 2:
        guess.append(f"p1={p[1]:02X}")
    return f"payload={fmt_hex(p)}" + ("  " + " ".join(guess) if guess else "")


def payload_census(seen: Dict[int, List[bytes]]) -> List[Tuple[int, List[Tuple[bytes, int]]]]:
    """把「命令 → 见过的 payload 列表」整理成「命令 → [(payload, 次数)]」。"""
    rows = []
    for cmd in sorted(seen):
        counts: List[Tuple[bytes, int]] = []
        for p in seen[cmd]:
            for i, (q, n) in enumerate(counts):
                if q == p:
                    counts[i] = (q, n + 1)
                    break
            else:
                counts.append((p, 1))
        counts.sort(key=lambda t: (-t[1], t[0]))
        rows.append((cmd, counts))
    return rows


# ---------------------------------------------------------------------------
# Windows 控制台逐键输入
# ---------------------------------------------------------------------------

class KeyInput:
    """非阻塞读键盘。Windows 用 msvcrt；其它平台退化为「不支持」。"""

    def __init__(self) -> None:
        self.ok = False
        self.buf = ""
        self._m = None
        if sys.platform == "win32":
            try:
                import msvcrt
            except ImportError:       # 极简解释器 / 冻结环境
                return
            self._m = msvcrt
            self.ok = True

    def poll(self) -> List[str]:
        if not self.ok:
            return []
        out: List[str] = []
        m = self._m
        while m.kbhit():
            ch = m.getwch()
            if ch in ("\r", "\n"):
                line = self.buf.strip()
                self.buf = ""
                print()
                if line:
                    out.append(line)
            elif ch == "\x08":
                if self.buf:
                    self.buf = self.buf[:-1]
                    sys.stdout.write("\b \b")
            elif ch == "\x03":
                raise KeyboardInterrupt
            elif ch in ("\x00", "\xe0"):
                m.getwch()          # 方向键 / 功能键的第二个字节
            else:
                self.buf += ch
                sys.stdout.write(ch)
            sys.stdout.flush()
        return out


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

class Session:
    def __init__(self, transport, profile: vp.Profile, log_path: Optional[Path]) -> None:
        self.tr = transport
        self.profile = profile
        self.names = command_names()
        self.baseline: Dict[int, bytes] = {}
        self.seen: Dict[int, List[bytes]] = {}
        self.mark_until = 0.0
        self.show_all = False
        self.log = None
        self.t0 = time.time()
        if log_path is not None:
            try:
                self.log = open(log_path, "w", encoding="utf-8")
                print(f"日志：{log_path}")
            except OSError as exc:
                print(f"（日志打不开，只输出到屏幕：{exc}）")

    # -- 输出 -------------------------------------------------------------
    def emit(self, line: str) -> None:
        print(line)
        if self.log is not None:
            self.log.write(line + "\n")
            self.log.flush()

    def _cmd_name(self, cmd: int) -> str:
        return self.names.get(cmd, "?cmd")

    # -- 收发 -------------------------------------------------------------
    def send(self, data: bytes, note: str) -> None:
        el = time.time() - self.t0
        try:
            self.tr.send(data)
        except Exception as exc:          # noqa: BLE001
            self.emit(f"{el:6.1f}   >>  {note}  发送失败：{exc}")
            return
        self.emit(f"{el:6.1f}   >>  {note}  {fmt_hex(data)}")

    def handle(self, fr: vp.Frame, now: float) -> None:
        el = now - self.t0
        cmd = fr.command
        prev = self.baseline.get(cmd)
        changed = prev is not None and prev != fr.payload
        first = prev is None
        self.baseline[cmd] = fr.payload
        self.seen.setdefault(cmd, []).append(fr.payload)

        focused = cmd in FOCUS_UP or cmd in FOCUS_DOWN or cmd not in self.names
        # 打印规则：--all 全打；变化必打；重点命令只在「首次见到」时打一次。
        # 重点命令若每帧都打，0x8230 会刷屏，反而把真正的变化埋掉。
        if not (self.show_all or changed or (focused and first)):
            return

        tag = "★" if changed else ("·" if first else " ")
        star = "☆" if now < self.mark_until else " "
        name = self._cmd_name(cmd)
        if cmd in (vp.ACK_NOISE_MODE, vp.REPORT_NOISE_MODE):
            body = describe_noise(fr)
        elif cmd in (CONFIG_CMD, CONFIG_ACK):
            body = describe_config(fr)
        else:
            body = f"payload={fmt_hex(fr.payload)}"

        self.emit(f"{el:6.1f} {star} << 0x{cmd:04X} {name:16s} {tag} {body}")

        if first:
            self.emit(f"{'':6s}       ↳ 基线 {fmt_hex(fr.payload)}")
        elif changed:
            diff = payload_diff(prev or b"", fr.payload)
            self.emit(f"{'':6s}       ↳ 差异 {diff}")

    def dump_baseline(self) -> None:
        self.emit("---- 当前基线（每个命令最近一次的 payload）----")
        if not self.baseline:
            self.emit("（还没收到帧）")
            return
        for cmd in sorted(self.baseline):
            self.emit(f"  0x{cmd:04X} {self._cmd_name(cmd):16s} {fmt_hex(self.baseline[cmd])}")

    def dump_census(self) -> None:
        self.emit("")
        self.emit("=" * 78)
        self.emit("payload 去重（同一命令出现过几种不同的 payload —— 这是判读关键）")
        self.emit("=" * 78)
        rows = payload_census(self.seen)
        if not rows:
            self.emit("（一帧都没收到，先确认耳机已连上、通道没被主程序占用）")
            return
        for cmd, counts in rows:
            name = self._cmd_name(cmd)
            fold = "  [默认折叠]" if cmd in NOISE_UP else ""
            if len(counts) == 1:
                p, n = counts[0]
                self.emit(f"  0x{cmd:04X} {name:16s} 只有 1 种 ×{n:3d}  {fmt_hex(p)}{fold}")
            else:
                self.emit(f"  0x{cmd:04X} {name:16s} 有 {len(counts)} 种：{fold}")
                for p, n in counts:
                    self.emit(f"        ×{n:3d}  {fmt_hex(p)}")
        # 针对降噪回包给一句结论
        for cmd in (vp.REPORT_NOISE_MODE, vp.ACK_NOISE_MODE):
            if cmd in self.seen:
                suf = {p[2:] for p in self.seen[cmd] if len(p) > 2}
                self.emit("")
                if len(suf) > 1:
                    self.emit(f"结论：0x{cmd:04X} 的尾缀出现过 {len(suf)} 种 "
                              f"({', '.join(fmt_hex(s) for s in sorted(suf))})。")
                    self.emit("      → 档位很可能就在这个尾缀里，把上面的行贴回来即可。")
                else:
                    self.emit(f"结论：0x{cmd:04X} 的尾缀始终没变 —— 档位不在这一层，"
                              "多半走 0x010C（配置层）。")
                break


def run_matrix(sess: Session) -> None:
    """三模式对照：确认 0x8130 回包格式，同时给用户一个「有反应」的证据。"""
    sess.emit("---- 三模式对照：降噪 → 关闭 → 通透 → 降噪 ----")
    for mode in (vp.NoiseMode.ANC, vp.NoiseMode.OFF,
                 vp.NoiseMode.TRANSPARENCY, vp.NoiseMode.ANC):
        data = vp.encode_set_noise(mode, sess.profile)
        sess.send(data, f"SET 0x0130 mode={int(mode)}({MODE_TEXT[int(mode)]})")
        time.sleep(0.9)
        sess.send(vp.encode_query_noise(sess.profile), "QUERY 0x0230")
        time.sleep(0.5)
    sess.emit("---- 对照结束（耳机此时应回到降噪）----")


def handle_command(sess: Session, line: str, profile: vp.Profile) -> bool:
    """执行一条交互命令。返回 False 表示用户要退出。

    单独抽出来是为了可测：`c` 的十六进制解析最容易输错，这里用纯函数
    覆盖，不必真连耳机。
    """
    low = line.strip().lower()
    if low in ("x", "exit", "quit"):
        return False
    if low in ("h", "help", "?"):
        sess.emit(help_text())
    elif low == "q":
        sess.send(vp.encode_query_noise(profile), "QUERY 0x0230")
    elif low in ("0", "1", "2"):
        mode = vp.NoiseMode(int(low))
        sess.send(vp.encode_set_noise(mode, profile),
                  f"SET 0x0130 mode={int(mode)}({MODE_TEXT[int(mode)]})")
    elif low == "t":
        run_matrix(sess)
    elif low == "m":
        sess.mark_until = time.time() + 15.0
        sess.emit("   ☆ 已标记，接下来 15 秒内的帧带 ☆ —— 现在去手机上切档位")
    elif low == "d":
        sess.dump_baseline()
    elif low == "c" or low.startswith("c "):
        parts = low[2:].split()
        if not parts:
            sess.emit("  用法：c 010C 01 02")
            return True
        try:
            cmd = int(parts[0], 16)
            payload = bytes(int(x, 16) for x in parts[1:])
            if not 0 <= cmd <= 0xFFFF:
                raise ValueError
        except ValueError:
            sess.emit("  解析失败：命令是 1~4 位十六进制，字节是 2 位十六进制")
            return True
        data = vp.frame(profile.gaia_version, vp.VIVO_VENDOR, cmd, payload)
        sess.send(data, f"MANUAL 0x{cmd:04X}")
    else:
        sess.emit(f"  不认识的命令：{line}（按 h 看帮助）")
    return True


def help_text() -> str:
    return (
        "按键：0/1/2 下发降噪/关闭/通透  q 查询  t 三模式对照\n"
        "      m 标记 15 秒  d 基线表  c <cmd> [hex...] 手工下发  h 帮助  x 退出"
    )


def main(argv: Optional[List[str]] = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:                     # noqa: BLE001
        pass

    ap = argparse.ArgumentParser(
        description="vivo 降噪强度档位探针（只读监听，不主动写配置）")
    ap.add_argument("--mac", default=None, help="耳机 MAC；缺省自动选第一台已配对 vivo/iQOO")
    ap.add_argument("--profile", default="v4", choices=sorted(PROFILES),
                    help="型号族，决定查询 payload / 设置尾缀（默认 v4）")
    ap.add_argument("--all", action="store_true", help="连电量、佩戴等噪音帧也打印")
    ap.add_argument("--poll", type=float, default=0.0,
                    help="每隔 N 秒主动查一次 0x0230（默认关闭）")
    ap.add_argument("--seconds", type=float, default=0.0,
                    help="抓 N 秒后自动结束（默认不限，Ctrl-C 退出）")
    ap.add_argument("--log", default=None, help="日志路径（默认写到脚本同目录）")
    ap.add_argument("--no-log", action="store_true", help="不写日志文件")
    args = ap.parse_args(argv)

    if sys.platform != "win32":
        print("本脚本需要 Windows（RFCOMM 传输仅 Windows 实现）。")
        return 2

    profile = PROFILES[args.profile]
    mac = args.mac
    if not mac:
        devs = list_paired_devices(keywords=("vivo", "iqoo"))
        if not devs:
            print("没有找到已配对的 vivo / iQOO 设备，请先在系统蓝牙里配对。")
            return 1
        print("已配对的 vivo 设备：")
        for i, (n, m) in enumerate(devs):
            print(f"  [{i}] {n}  {m}")
        name, mac = devs[0]
        print(f"\n自动选择：{name}  {mac}（可用 --mac 指定）")
    else:
        name = args.mac

    log_path: Optional[Path] = None
    if not args.no_log:
        log_path = Path(args.log) if args.log else (
            Path(__file__).resolve().parent
            / f"noise_probe_{time.strftime('%Y%m%d_%H%M%S')}.log")

    tr = WindowsRfcommTransport(mac, profile)
    print(f"正在连接 {name} …")
    try:
        tr.connect()
    except Exception as exc:              # noqa: BLE001
        print(f"连接失败：{exc}")
        print("提示：先在系统『蓝牙和其他设备』里连上耳机；并确认主程序已关闭"
              "（它会独占这条通道）。")
        return 1

    sess = Session(tr, profile, log_path)
    sess.show_all = args.all
    sess.emit("")
    sess.emit(f"已连接：{name}  {mac}")
    sess.emit(f"profile：{profile.label}   query_payload={fmt_hex(profile.noise_query_payload)}"
              f"   set_suffix={fmt_hex(profile.noise_set_suffix)}")
    sess.emit("")

    sess.send(vp.encode_handshake(), "HANDSHAKE 0x0300")
    time.sleep(0.3)
    for c in vp.encode_register_notifications():
        sess.send(c, "REGISTER 通知注册")
        time.sleep(0.12)
    sess.send(vp.encode_query_noise(profile), "QUERY 0x0230")
    time.sleep(0.3)

    sess.emit("")
    sess.emit("  ↑ 现在请在手机上打开耳机设置，把「降噪效果」依次切到")
    sess.emit("    轻度 → 常规 → 深度（有自适应 / 通勤场景的也各点一次）。")
    sess.emit("    每切一次，屏幕会多出几行；★ 开头 = 和上次不一样的帧，☆ = 标记期内。")
    sess.emit("")
    sess.emit(help_text())
    sess.emit("")
    sess.emit(f"{'时间':>6}      命令                     说明")
    sess.emit("-" * 92)

    dec = vp.Decoder()
    keys = KeyInput()
    if not keys.ok:
        sess.emit("（当前平台不支持按键交互，仅监听）")

    t0 = time.time()
    last_poll = time.time()
    try:
        while args.seconds <= 0 or time.time() - t0 < args.seconds:
            chunk = tr.recv(0.2)
            now = time.time()
            if chunk:
                for fr in dec.offer(chunk):
                    sess.handle(fr, now)
            if args.poll > 0 and now - last_poll >= args.poll:
                last_poll = now
                try:
                    tr.send(vp.encode_query_noise(profile))
                except Exception:         # noqa: BLE001
                    pass
            for line in keys.poll():
                if not handle_command(sess, line, profile):
                    raise KeyboardInterrupt
    except KeyboardInterrupt:
        print("\n手动结束。")
    finally:
        # 退出前把当前出声模式查一次，顺便记录
        try:
            tr.send(vp.encode_query_noise(profile))
            time.sleep(0.4)
            for fr in dec.offer(tr.recv(0.4)):
                sess.handle(fr, time.time())
        except Exception:                 # noqa: BLE001
            pass
        sess.dump_census()
        try:
            tr.close()
        except Exception:                 # noqa: BLE001
            pass
        if sess.log is not None:
            sess.log.close()
            print(f"\n日志已保存：{sess.log.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
