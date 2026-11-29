"""
vivo / iQOO 型号能力自查表（离线，不需要耳机）。

数据源是代码里的唯一一份表 `vivo/vivo_models.MODELS`（源自官方 App 的
tws_config.json），所以这张表永远和程序实际行为一致，不会出现「文档写支持、
程序里其实没有」。

用法：
    python tools/vivo_audit.py              # 控制台：全部型号 + 实现状态
    python tools/vivo_audit.py --missing    # 只列「明确不支持某项」的型号
    python tools/vivo_audit.py --md         # 只输出 Markdown 表格
    python tools/vivo_audit.py --doc        # 生成 docs/VIVO_SUPPORT.md
"""

from __future__ import annotations

import os
import sys
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vivo.vivo_features import _FORCED, EXPERIMENTAL, resolve  # noqa: E402
from vivo.vivo_models import MODELS, MODEL_PROFILES, select_profile  # noqa: E402

ORDER = [
    ("noise", "降噪/通透"),
    ("spatial", "空间音频"),
    ("game", "低延迟"),
    ("dual", "双连"),
    ("find", "查找"),
    ("wear", "佩戴"),
]

#: 各项功能的实现状态（写死在这里：它描述的是**代码**，不是型号能力）
IMPLEMENTATION = [
    ("降噪 / 通透", "0x0130 / 0x0230", "已实现：设置 + 查询 + 回包解析",
     "真机实测（TWS 3e / TWS 5）", "低"),
    ("空间音频", "0x0139 / 0x0239", "已实现：设置 + 查询 + 回包解析",
     "仅反编译推断，未真机验证", "中（界面标「实验」）"),
    ("低延迟", "0x0151 / 0x0251", "已实现：设置 + 查询 + 回包解析",
     "反编译推断；TWS 3e 实测查询超时", "中（界面标「实验」）"),
    ("双连", "0x0249 / 0x014A / 0x014C / 0x014D",
     "已实现：列表查询 + 全量列表下发（断开 / 切回）；0x014C 开关与 0x014D 移除未接 UI",
     "TWS 5 真机验证；TWS 3e 三项均超时（强制常开）", "中（界面标「实验」）"),
    ("查找耳机", "0x0120", "已实现：开始 / 停止响铃（该命令无查询）",
     "真机实测", "低"),
    ("佩戴", "0x020D / 0x0103", "已实现：实时状态解析 + 检测开关",
     "真机实测（位段经 APK 交叉确认）", "低"),
    ("音效 EQ", "0x0118 / 0x0218", "已实现：5 档预设切换 + 回包同步",
     "真机实测；官方配置表里没有这一位，故不按型号隐藏", "低"),
    ("固件 / 型号 / 序列号", "0x021C / 0x021B / 0x0215",
     "固件已接入界面；型号 / 序列号仅解析，暂未显示", "真机实测", "低"),
]

#: 官方 APK 里有、但本程序与上游都还没做的命令（列出来免得误以为「支持」）
NOT_IMPLEMENTED = [
    ("抗风噪", "0x015E / 0x025E"),
    ("听力保护", "0x0152 / 0x0252"),
    ("麦克风模式", "0x0104"),
    ("AOV 模式", "0x0105"),
    ("音量调整", "0x0106"),
    ("自动播放", "0x010B / 0x020B"),
    ("高清编解码器", "0x0157 / 0x0257"),
    ("空间音频预览", "0x013E / 0x023E"),
    ("环境光效", "0x017B / 0x027B"),
    ("自定义音效", "0x016A"),
    ("快速语音切换", "0x0145"),
    ("音量自动适配", "0x016C"),
]

RISKS = [
    ("TWS 4 系的协议档位", "上游 PROTOCOL.md 提到「TWS 4 系 / Air3 Pro / TWS 3e 走注册链"
     "（v3）」分支，但上游代码 `MODEL_PROFILES` 里只给了 Air3 Pro 与 TWS 3e，TWS 4 实际"
     "落到家族默认 v4。本程序与上游代码一致；若真机上 TWS 4 不推状态，优先怀疑这里。"),
    ("空间音频命令", "0x0139 / 0x0239 只有反编译依据，没有公开的真机抓包；"
     "TWS 3 Pro / TWS 4 / TWS 5e 的额外声明来自官方产品页，不是 tws_config。"),
    ("头戴实验协议", "vivo Headphones（XE W42）/ iQOO 头戴电竞耳机在上游只有能力表，"
     "没有专门驱动，也没有抓包。本程序按 TWS 5 的 v4 帧层尝试（HEADPHONES_V4），"
     "降噪 / 空间音频 / 双连若有命令超时，优先从这几条开始抓包。"),
    ("低延迟命令", "0x0151 / 0x0251 同样是推断；TWS 3e 实测查询直接超时。"),
    ("双连开关", "0x014C（总开关）与 0x014D（移除配对）未接 UI，因为会改耳机里的配对记录，"
     "误触代价高；目前只做「列表 + 断开 / 切回」。"),
]


# --------------------------------------------------------------------------- #
# 输出辅助（中文字符按 2 列宽对齐）
# --------------------------------------------------------------------------- #
def width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in str(text))


def pad(text: str, cols: int) -> str:
    return str(text) + " " * max(0, cols - width(text))


def cell(name: str, key: str) -> str:
    fs = resolve(name)
    if key in fs.forced:
        return "常开"
    return "✓" if key in fs.supported else "—"


def protocol(name: str) -> str:
    p = select_profile(name)
    return f"v{p.gaia_version}" + ("*" if name in MODEL_PROFILES else "")


def missing_for(key: str) -> list:
    return [n for n in sorted(MODELS) if key not in resolve(n).supported]


# --------------------------------------------------------------------------- #
def print_table() -> None:
    cols = [("型号", 22), ("协议", 6)] + [(t, 11) for _, t in ORDER]
    print("".join(pad(t, w) for t, w in cols))
    print("-" * sum(w for _, w in cols))
    for name in sorted(MODELS):
        line = pad(name, 22) + pad(protocol(name), 6)
        line += "".join(pad(cell(name, k), 11) for k, _ in ORDER)
        print(line)
    print("协议列带 * 的型号使用单独的 wire profile（其余为家族默认 v4）")


def print_missing() -> None:
    for key, title in ORDER:
        names = missing_for(key)
        print(f"\n【不支持{title}】{len(names)} / {len(MODELS)} 个型号")
        print("  " + ("、".join(names) if names else "（无，全部支持）"))


def print_impl() -> None:
    print("\n功能实现状态（描述代码，不是型号能力）")
    for name, cmd, state, source, risk in IMPLEMENTATION:
        print(f"\n· {name}  [{cmd}]")
        print(f"    本程序：{state}")
        print(f"    上游  ：{source}")
        print(f"    风险  ：{risk}")
    print("\n官方协议里有、本程序与上游都尚未实现的功能：")
    print("  " + "；".join(f"{n} {c}" for n, c in NOT_IMPLEMENTED))


def md_table() -> list:
    out = ["| 型号 | 协议 | " + " | ".join(t for _, t in ORDER) + " |",
           "| --- | --- | " + " | ".join("---" for _ in ORDER) + " |"]
    for name in sorted(MODELS):
        out.append(f"| {name} | {protocol(name)} | " +
                   " | ".join(cell(name, k) for k, _ in ORDER) + " |")
    return out


def print_md() -> None:
    print("\n".join(md_table()))


def write_doc() -> str:
    path = os.path.join(ROOT, "docs", "VIVO_SUPPORT.md")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    L: list = []
    L.append("# vivo / iQOO 型号支持自查表\n")
    L.append("> 本文件由 `python tools/vivo_audit.py --doc` 生成，数据直接取自代码里的\n"
             "> `vivo/vivo_models.MODELS`（41 个型号），因此**不会出现文档与程序不一致**。\n"
             "> 能力声明 ≠ 命令字，命令是否可用见文末。\n")
    L.append("> v3.35 有两处按官方规格补正：TWS 5e 增加空间音频（上游漏标 FeatureID 12）；\n"
             "> `vivo 耳机` / `iQOO 耳机` 对应 2026 年头戴新品（系统名 `vivo Headphones` /\n"
             "> `iQOO Headphones`），协议走独立的 `HEADPHONES_V4` 实验分支（套用 TWS 5 v4）。\n")
    L.append("## 1. 全部型号能力表\n")
    L.append("图例：`✓` 支持 / `常开` 硬件常开、无可切换控件 / `—` 明确不支持。\n")
    L.append("协议列带 `*` 的型号使用单独的 wire profile，其余为家族默认 v4。\n")
    L += md_table()
    L.append("\n## 2. 明确不支持的功能（按功能列）\n")
    for key, title in ORDER:
        names = missing_for(key)
        L.append(f"### {title}（{len(names)} / {len(MODELS)} 个型号不支持）\n")
        L.append(("、".join(names) if names else "（无，全部支持）") + "\n")
    L.append("## 3. 功能实现状态\n")
    L.append("| 功能 | 命令 | 本程序 | 上游依据 | 风险 |")
    L.append("| --- | --- | --- | --- | --- |")
    for row in IMPLEMENTATION:
        L.append("| " + " | ".join(row) + " |")
    L.append("\n### 官方协议里有、本程序与上游都尚未实现\n")
    L.append("| 功能 | 命令 |")
    L.append("| --- | --- |")
    for n, c in NOT_IMPLEMENTED:
        L.append(f"| {n} | `{c}` |")
    L.append("\n## 4. 已知风险 / 待真机确认\n")
    for title, detail in RISKS:
        L.append(f"- **{title}**：{detail}")
    L.append("")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    return path


def main(argv: list) -> int:
    if "--doc" in argv:
        print("已生成 " + write_doc())
        return 0
    if "--md" in argv:
        print_md()
        return 0
    if "--missing" in argv:
        print_missing()
        return 0
    print(f"vivo / iQOO 型号能力自查（{len(MODELS)} 个型号，数据源：官方 tws_config.json）")
    print("标记：✓ 支持 / 常开 硬件常开无开关 / — 明确不支持\n")
    print_table()
    print_impl()
    print("\n实验项：" + "、".join(sorted(EXPERIMENTAL)))
    print("强制常开：" + "、".join(f"{k}（{'/'.join(sorted(v))}）" for k, v in _FORCED.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
