"""
OPPO / 一加 / realme 耳机型号识别（**只负责名字，不负责能力**）。

为什么要单独一张表：
  * 蓝牙名可能是 `OPPO Enco X4`、`OnePlus Buds Pro 3`、`realme Buds Air 6 Pro`，
    需要统一成规范名显示在标题栏；
  * 自动识别 / 手动列表要能把手机、手表、笔记本挡在外面（`OPPO Find X8`、
    `OnePlus 13`、`realme GT7` 都不是耳机）。

**能力不写死在这张表里**：OPPO 的 ANC / 空间音频是否可用，连接后由
`0x010C`（降噪模式）与 `0x012A`（空间音频）的实际回包决定（见
`oppo/controller.py` 的能力发现）。型号表只解决「认不认识这个名字」。

型号清单参考 2026 年官方在售型号，覆盖 OPPO Enco / 一加 Buds / realme Buds
三条产品线；未列出的新型号只要名字属于这三个家族，仍会按家族放行。
"""

from __future__ import annotations

import re
from typing import Dict, Optional

#: 规范名（按产品线分组；仅用于显示与日志）
MODELS = (
    # ---- OPPO Enco ----
    "OPPO Enco X4", "OPPO Enco X3", "OPPO Enco X2", "OPPO Enco X",
    "OPPO Enco Free4", "OPPO Enco Free3", "OPPO Enco Free2", "OPPO Enco Free2i",
    "OPPO Enco Free",
    "OPPO Enco Air5 Pro", "OPPO Enco Air5s", "OPPO Enco Air5",
    "OPPO Enco Air4 Pro", "OPPO Enco Air4", "OPPO Enco Air3 Pro", "OPPO Enco Air3",
    "OPPO Enco Air2 Pro", "OPPO Enco Air2s", "OPPO Enco Air2", "OPPO Enco Air",
    "OPPO Enco Buds3 Pro", "OPPO Enco Buds3", "OPPO Enco Buds2", "OPPO Enco Buds",
    "OPPO Enco R3", "OPPO Enco R2",
    "OPPO Enco W51", "OPPO Enco W31",
    "OPPO Enco M32", "OPPO Enco M31",
    # ---- 一加 ----
    "OnePlus Buds Pro 3", "OnePlus Buds Pro 2", "OnePlus Buds Pro",
    "OnePlus Buds 4", "OnePlus Buds 3", "OnePlus Buds",
    "OnePlus Nord Buds 3 Pro", "OnePlus Nord Buds 3", "OnePlus Nord Buds 2r",
    "OnePlus Nord Buds 2", "OnePlus Nord Buds", "OnePlus Buds N",
    "OnePlus Buds Z2", "OnePlus Buds Z",
    # ---- realme ----
    "realme Buds Air 7 Pro", "realme Buds Air 6 Pro", "realme Buds Air 6",
    "realme Buds Air 5 Pro", "realme Buds Air 5", "realme Buds Air 4 Pro",
    "realme Buds Air 4", "realme Buds Air 3 Pro", "realme Buds Air 3",
    "realme Buds Air 2 Pro", "realme Buds Air 2", "realme Buds Air",
    "realme Buds T300", "realme Buds T110", "realme Buds T100",
    "realme Buds Q2s",
)

#: 家族前缀（小写）。命中即认为「这是一只 OPPO 系耳机」。
FAMILY_PREFIXES = (
    "oppo enco",
    "oneplus buds",
    "oneplus nord buds",
    "realme buds",
)

# ---- 降噪强度分档（v3.46）----
#: 型号 → 可选的降噪档位（protocolIndex，按 UI 顺序由弱到强）。
#:
#: 依据厂商官网「商品参数 / 降噪模式」逐条核对过的型号（v3.46 补齐）：
#:   * Enco X4 / X3 / X2 —— 深度 / 中度 / 轻度 + 自适应（智能动态降噪）；
#:   * Enco Free4 —— 官网参数列「智能切换、自适应、深度、中度、轻度、通透」；
#:   * Enco Air5 Pro —— 官网参数列「智能动态、深度、中度、轻度、通透」；
#:   * Enco Air4 Pro —— 官网 / 百科列「智能动态、深度、中度、轻度」+ 个性化；
#:   * Enco Air3 Pro —— 官网列 Smart / Max / Moderate / Mild 四模式；
#:   * OnePlus Buds Pro 3 —— Smart / Max / Moderate / Mild；
#:   * realme Buds Air 6 Pro —— 智能 / 深度 / 中度 / 轻度 + 个性化；
#:   * Enco X（初代）—— 只有强降噪 / 弱降噪两档（无中度），对应 4 / 6。
#:
#: 表只是「提前给」：表里没有的型号（其余 Air / Free / 一加 / realme 型号，
#: 以及以后的新型号）连接后只要耳机回报过 4/5/6/7/11 任一子档，控制器就会
#: 动态放开多档，不会被这张表挡住。反过来，表里的型号若回包只有「降噪」
#: 一项，UI 也不会强行显示档位（以小角是否出现为准）。
#:
#: 判定原则：只收「厂商明确写出三个强度档」的型号。只提「智能 / 自适应」
#: 而不给强度档的（如 Enco Air3 Pro 以外的纯自适应型号），宁可不写——
#: 写了但耳机不认，用户点是没反应的；不写则由回包自动放开，更保险。
MULTI_LEVEL_MODELS: Dict[str, tuple] = {
    # ---- Enco X 系（旗舰）----
    "OPPO Enco X4": (6, 5, 4, 11),
    "OPPO Enco X3": (6, 5, 4, 11),
    "OPPO Enco X2": (6, 5, 4, 11),
    "OPPO Enco X": (6, 4),
    # ---- Enco Free 系 ----
    "OPPO Enco Free4": (6, 5, 4, 11),
    # ---- Enco Air 系 ----
    "OPPO Enco Air5 Pro": (6, 5, 4, 11),
    "OPPO Enco Air4 Pro": (6, 5, 4, 11),
    "OPPO Enco Air3 Pro": (6, 5, 4, 11),
    # ---- 一加 / realme ----
    "OnePlus Buds Pro 3": (6, 5, 4, 11),
    "realme Buds Air 6 Pro": (6, 5, 4, 11),
}

#: 「自适应 / 智能动态」这一档在耳机模式树里的**真实叶子 index**（v3.53）
#:
#: 菜单里统一叫「自适应」（菜单码 11），但下发必须用这只耳机认的那个叶子：
#:   * X4 / Free4 有 11（自适应，12/13/14 是它的环境子档），真机抓包已确认
#:     Free4：下发 11 → 回读 `00 08` → 11 智能自适应；
#:   * Air4 Pro 的模式树只有 3/4/5/6/7/8（关闭 / 深 / 中 / 轻 / 智能 / 通透），
#:     **没有 11**。它的「智能动态」就是 7。给它发 11 时，固件不认这个叶子，
#:     实测会落到通透（听起来像开了通透），这就是 v3.52 及以前的问题；
#:   * Air3 Pro / Air5 Pro / X2 / X3 / 一加 / realme 的官方文案都是
#:     「智能 / 智能动态」，同样落在 7。
#:
#: 表外型号不写死：连接后若回包报出 7 或 11，控制器会记住真实叶子；万一
#: 仍发错并回读成通透，控制器会自动改用 7 重试一次（见 controller 的
#: `_maybe_heal_adaptive`）。
ADAPTIVE_LEAF_MODELS: Dict[str, int] = {
    "OPPO Enco X4": 11,
    "OPPO Enco Free4": 11,
    # 以下型号没有 11，智能动态 = 7
    "OPPO Enco X3": 7,
    "OPPO Enco X2": 7,
    "OPPO Enco Air5 Pro": 7,
    "OPPO Enco Air4 Pro": 7,
    "OPPO Enco Air3 Pro": 7,
    "OnePlus Buds Pro 3": 7,
    "realme Buds Air 6 Pro": 7,
}

#: 叶子的字面值（不从协议模块导入，避免 models ↔ protocol 循环依赖）
_LEAF_SMART = 7
_LEAF_ADAPTIVE = 11

#: 归一化时去掉的厂商前缀（便于 `Enco X4` 这种简写也能匹配）
_VENDOR_PREFIXES = ("oppo ", "oneplus ", "realme ")

#: 型号名后面常见的固件 / 位置后缀
_SUFFIX_RE = re.compile(
    r"\s*(?:\([^)]*\)|\[[^\]]*\]|（[^）]*）|"
    r"\b(?:l|r|left|right|le|ble|audio)\b)\s*$",
    re.IGNORECASE,
)

_NORM_TO_CANON: Dict[str, str] = {m.lower(): m for m in MODELS}

#: 去厂商前缀后的裸名 → 规范名（`Enco X2` → `OPPO Enco X2`）。
#: 只给档位表用：`find_model` 的显示语义保持原样（裸名仍返回 None，
#: 避免影响标题栏既有行为与测试）。
_BARE_TO_CANON: Dict[str, str] = {}
for _m in MODELS:
    _bare = _m.lower()
    for _p in _VENDOR_PREFIXES:
        if _bare.startswith(_p):
            _bare = _bare[len(_p):]
            break
    _BARE_TO_CANON.setdefault(_bare, _m)
del _m, _bare



def normalize(name: Optional[str]) -> str:
    n = (name or "").strip().lower().replace("_", " ")
    n = re.sub(r"\s+", " ", n)
    return n


def _strip_vendor(name: str) -> str:
    for p in _VENDOR_PREFIXES:
        if name.startswith(p):
            return name[len(p):]
    return name


def _strip_suffix(name: str) -> str:
    prev = None
    while prev != name:
        prev = name
        name = _SUFFIX_RE.sub("", name).strip()
    return name


def find_model(device_name: Optional[str]) -> Optional[str]:
    """精确 / 去后缀匹配型号表；认不出返回 None。"""
    n = normalize(device_name)
    if not n:
        return None
    candidates = {n, _strip_suffix(n)}
    bare = _strip_vendor(n)
    candidates.add(bare)
    candidates.add(_strip_suffix(bare))
    for c in candidates:
        hit = _NORM_TO_CANON.get(c)
        if hit:
            return hit
    # 不做「前缀模糊匹配」：`OPPO Enco X4 Ultra` 是另一款型号，
    # 硬套成 X4 会显示错误的型号名；这类新型号交给家族兜底（协议相同）。
    return None


def _canonical(name: Optional[str]) -> Optional[str]:
    """型号名 → 规范名（含裸名补前缀）；认不出返回 None。"""
    exact = find_model(name)
    if exact:
        return exact
    n = normalize(name)
    if not n:
        return None
    return _BARE_TO_CANON.get(_strip_suffix(n)) or _BARE_TO_CANON.get(n)


def noise_levels(device_name: Optional[str]) -> tuple:
    """型号 → 可用的降噪档位 index（弱→强）；不支持分档返回空元组。

    只认精确型号：`OPPO Enco X4 Ultra` 这类未收录型号不会被当成 X4
    （同 `find_model` 的语义），它的多档能力留给回包动态发现。
    裸名（广播名叫 `Enco X2`）会先补上厂商前缀再查表。
    """
    exact = _canonical(device_name)
    if not exact:
        return ()
    return MULTI_LEVEL_MODELS.get(exact, ())


def adaptive_leaf(device_name: Optional[str]) -> int:
    """「自适应」实际要下发的叶子 index。

    表里没有的型号给 11（真·自适应）；收到回包后控制器会按实测改写。
    """
    exact = _canonical(device_name)
    return ADAPTIVE_LEAF_MODELS.get(exact, _LEAF_ADAPTIVE)


def has_adaptive_hint(device_name: Optional[str]) -> bool:
    """型号表里是否明确写过这只耳机的自适应叶子（写过就不再被回包改写）。"""
    exact = _canonical(device_name)
    return bool(exact) and exact in ADAPTIVE_LEAF_MODELS


def is_family_name(device_name: Optional[str]) -> bool:
    n = normalize(device_name)
    if not n:
        return False
    return any(n.startswith(p) for p in FAMILY_PREFIXES)


def display_name(device_name: Optional[str]) -> str:
    exact = find_model(device_name)
    if exact:
        return exact
    if is_family_name(device_name):
        return "OPPO / 一加 / realme 耳机（家族兼容）"
    return device_name or "未知设备"


def brand_of(device_name: Optional[str]) -> str:
    """产品线标签（仅用于日志与标题，不参与能力判断）。"""
    n = normalize(device_name)
    if n.startswith("oneplus"):
        return "OnePlus"
    if n.startswith("realme"):
        return "realme"
    return "OPPO"
