#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""vivo 耳机「充电图标」诊断探针（Windows 11，纯标准库 + 本工程协议层）。

目的
----
控制面板里「充电盒」有充电图标、但「左右耳」在仓（开盖连接）时没有图标，
有且只有三种可能，本脚本一次就能分清：

  A. 固件确实没置位      → 0x8207 的 flags 里 bit0/bit1 恒为 0
  B. 整包被我们丢弃      → payload 首字节≠0 或长度<5（app 里 parse_battery 会整包 return None）
  C. UI 显示层吞了标志   → 不会发生（ui/widgets.py 里 bolt.setVisible(charging) 无其它条件）

同时打印 0x820D 的「在盒」位（bit0=左在盒 / bit1=右在盒），
用于确认能否用「在盒 + 电量<100」推导出充电图标。

用法（在工程根目录，Windows 的 python 直接跑，不必装 PySide6）
------------------------------------------------------------------
    python tools\\battery_probe.py
    python tools\\battery_probe.py --mac AA:BB:CC:DD:EE:FF
    python tools\\battery_probe.py --seconds 90 --all

操作步骤
--------
    1) 耳机先正常连上（有声音/能被控制即可）
    2) 跑本脚本，等出现“已连接”
    3) 把两只耳机放回充电仓，**保持开盖**，等 20 秒
    4) 再合盖等 10 秒，然后开盖
    5) 把打印出来的 BAT 行整段贴回来

判读
----
    flags=0x04 且 L/R 的 chg 都是 '-'  → 情况 A（固件不给耳机置位）
    BAT 行在入仓后就中断、或出现 len<5 / p0!=0 → 情况 B
    flags 里出现 0x01/0x02          → 固件有置位，问题在别处（把日志给我）
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from vivo import vivo_protocol as vp          # noqa: E402
from vivo.transport import WindowsRfcommTransport, list_paired_devices  # noqa: E402


def _setup_console() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _hex(b: bytes) -> str:
    return " ".join(f"{x:02X}" for x in b)


def _bits(v: int) -> str:
    return f"0b{v & 0xFF:08b}"


def _chg(flag: bool) -> str:
    return "充电中" if flag else "  -   "


def describe_battery(fr: vp.Frame) -> str:
    p = fr.payload
    out = [f"payload({len(p)})={_hex(p)}"]
    if not p:
        out.append("空 payload → 被丢弃")
        return " | ".join(out)
    if p[0] != 0:
        out.append(f"p[0]=0x{p[0]:02X} ≠ 0 → parse_battery 整包丢弃（情况 B）")
        return " | ".join(out)
    if len(p) < 5:
        out.append("长度<5 → parse_battery 整包丢弃（情况 B）")
        return " | ".join(out)
    st = vp.parse_battery(fr)
    if st is None:
        out.append("parse_battery 返回 None")
        return " | ".join(out)
    fmt = lambda v: "--" if v is None else f"{v:3d}%"   # noqa: E731
    out.append(
        f"L={fmt(st.left)}({_chg(st.left_charging)}) "
        f"R={fmt(st.right)}({_chg(st.right_charging)}) "
        f"C={fmt(st.case)}({_chg(st.case_charging)}) "
        f"flags={_bits(p[4])}"
    )
    extra = p[5:]
    if extra:
        out.append(f"尾部多余字节={_hex(extra)}（协议可能扩展，值得关注）")
    return " | ".join(out)


def describe_wear(fr: vp.Frame) -> str:
    w = vp.parse_wear(fr)
    if w is None:
        return f"payload={_hex(fr.payload)} | 解析失败"
    return (
        f"flags={_bits(w.flags)} "
        f"左={'在盒' if w.flags & vp.WEAR_LEFT_IN_CASE else ('佩戴' if w.flags & vp.WEAR_LEFT_WORN else '离盒未戴')} "
        f"右={'在盒' if w.flags & vp.WEAR_RIGHT_IN_CASE else ('佩戴' if w.flags & vp.WEAR_RIGHT_WORN else '离盒未戴')}"
    )


def main() -> int:
    _setup_console()
    ap = argparse.ArgumentParser(description="vivo 耳机充电状态诊断")
    ap.add_argument("--mac", default=None, help="耳机 MAC；缺省自动选第一台已配对 vivo/iQOO")
    ap.add_argument("--seconds", type=float, default=75.0, help="抓取时长，默认 75 秒")
    ap.add_argument("--all", action="store_true", help="同时打印其它命令帧")
    args = ap.parse_args()

    if sys.platform != "win32":
        print("本脚本需要 Windows（RFCOMM 传输仅 Windows 实现）。")
        return 2

    mac = args.mac
    if not mac:
        devs = list_paired_devices(keywords=("vivo", "iqoo"))
        if not devs:
            print("没有找到已配对的 vivo / iQOO 设备，请先系统蓝牙配对。")
            return 1
        print("已配对的 vivo 设备：")
        for i, (n, m) in enumerate(devs):
            print(f"  [{i}] {n}  {m}")
        name, mac = devs[0]
        print(f"\n自动选择：{name}  {mac}（可用 --mac 指定）")
    else:
        name = args.mac

    tr = WindowsRfcommTransport(mac, vp.FAMILY_DEFAULT_V4)
    print(f"正在连接 {name} …")
    try:
        tr.connect()
    except Exception as exc:
        print(f"连接失败：{exc}")
        print("提示：先在系统『蓝牙和其他设备』里连上耳机，再跑本脚本。")
        return 1

    dec = vp.Decoder()
    t0 = time.time()
    stats = {"frames": 0, "bat": 0, "wear": 0, "chg_seen": 0, "dropped": 0}
    last_query = 0.0

    def send(data: bytes) -> None:
        try:
            tr.send(data)
        except Exception as exc:
            print(f"!! 发送失败：{exc}")

    print("已连接。开始握手 / 注册通知 …\n")
    send(vp.encode_handshake())
    time.sleep(0.3)
    for c in vp.encode_register_notifications():
        send(c)
        time.sleep(0.15)
    send(vp.encode_query_battery())
    send(vp.encode_query_wear(vp.FAMILY_DEFAULT_V4))

    print(f"{'时间':>6}  命令   说明")
    print("-" * 96)
    try:
        while time.time() - t0 < args.seconds:
            chunk = tr.recv(0.4)
            now = time.time()
            if chunk:
                for fr in dec.offer(chunk):
                    stats["frames"] += 1
                    el = now - t0
                    if fr.command == vp.REPORT_BATTERY:
                        stats["bat"] += 1
                        line = describe_battery(fr)
                        if "情况 B" in line or "丢弃" in line:
                            stats["dropped"] += 1
                        elif "flags=" in line:
                            st = vp.parse_battery(fr)
                            if st and (st.left_charging or st.right_charging):
                                stats["chg_seen"] += 1
                        print(f"{el:6.1f}  0x{fr.command:04X} BAT  {line}")
                    elif fr.command == vp.REPORT_WEAR_STATE:
                        stats["wear"] += 1
                        print(f"{el:6.1f}  0x{fr.command:04X} WEAR {describe_wear(fr)}")
                    else:
                        stats["frames"] += 0
                        if args.all:
                            print(f"{el:6.1f}  0x{fr.command:04X} ---- payload={_hex(fr.payload)}")
            # 每 8 秒补一次心跳式查询，制造“仓内应答”
            if now - last_query > 8.0:
                last_query = now
                send(vp.encode_query_battery())
                send(vp.encode_query_wear(vp.FAMILY_DEFAULT_V4))
    except KeyboardInterrupt:
        print("\n手动中断。")
    finally:
        try:
            tr.close()
        except Exception:
            pass

    print("-" * 96)
    print(f"共收帧 {stats['frames']}｜电量帧 {stats['bat']}｜佩戴帧 {stats['wear']}｜"
          f"耳机置充电位 {stats['chg_seen']} 次｜异常丢弃 {stats['dropped']} 次")
    if stats["chg_seen"]:
        print("结论：固件在采样期间**有**给左右耳置充电位 → 问题不在固件，把上面日志给我。")
    elif stats["bat"] == 0:
        print("结论：一帧电量都没收到 → 连接/握手没走通，先确认耳机已被本程序连上。")
    else:
        print("结论：电量帧正常到达，但左右耳充电位始终为 0 → 情况 A（固件不置位），"
              "可用 0x820D 的「在盒」位补偿显示。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
