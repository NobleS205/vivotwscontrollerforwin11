"""
vivo / iQOO 型号识别、能力表与 wire Profile 选择。

型号清单与「这个型号支持哪些功能」**只有一份数据**（`MODELS`），
`vivo_features` 直接由它派生，`find_model` / `display_name` 也用它，
避免以前那种「型号名表 23 条、能力表 25 条、两边对不上」的漂移。

数据来源：官方 vivo TWS App 反编译的 `resources/assets/tws_config.json`
（87 条 model 配置，归一化后 41 个型号），移植自
Zhaoyi-ya/TWS-Pods-PC（GPL-3.0-only），并补了 3 条本程序额外声明
（见下表注释）。能力声明 ≠ 命令字，命令字仍需抓包确认。

移植自 Zhaoyi-ya/TWS-Pods-PC（GPL-3.0-only）。
"""

from __future__ import annotations

import re
from typing import Dict, Optional, Tuple

from .vivo_protocol import (AIR3_PRO_CAPTURED, FAMILY_DEFAULT_V4, HEADPHONES_V4,
                            TWS_3E_V3, Profile)

VIVO_TWS_PREFIX = "vivotws"
IQOO_TWS_PREFIX = "iqootws"
#: 头戴式耳机（2026 新品）的系统蓝牙名，归一化后以这两个前缀开头
VIVO_HEADPHONES_PREFIX = "vivoheadphones"
IQOO_HEADPHONES_PREFIX = "iqooheadphones"

# 能力代号（与 vivo_features 里的常量同名，避免两处写错）
N, F, S, D, G, W = "noise", "find", "spatial", "dual", "game", "wear"


def normalize(value: str) -> str:
    return "".join(c for c in value.lower() if c.isalnum())


#: 演示模式后缀（`vivo TWS 4（演示）`）只用于界面提示，不参与型号识别
_DEMO_SUFFIX_RE = re.compile(r"[（(]\s*(?:演示|demo)\s*[)）]", re.IGNORECASE)


def _strip_demo(name: str) -> str:
    return _DEMO_SUFFIX_RE.sub("", name or "").strip()


#: 型号 → 声明支持的能力（官方 tws_config 的 FeatureID 映射）
#:
#: 标注 [本程序额外] 的 3 条在上游 tws_config.json 里没有 spatial，但官方产品页
#: 明确写了 360°/3D 空间音频（TWS 3 Pro 还带头部追踪、TWS 4 系列同样支持），
#: 因此保留声明并在界面继续挂「实验」角标（命令号 0x0139 仍是反编译推断，
#: 未全型号真机验证）。
MODELS: Dict[str, Tuple[str, ...]] = {
    # ---- vivo 手机厂耳机（头戴 / 颈挂）----
    # v3.35：vivo Headphones（XE W42，2026-05 发布）与 iQOO 头戴电竞耳机。
    # 系统蓝牙名是英文 "vivo Headphones" / "iQOO Headphones"，别名见 _ALIASES。
    # 能力来自上游 features 表；协议走 HEADPHONES_V4 实验分支。
    "vivo 耳机": (N, F, S, D, G),
    # ---- vivo TWS 数字系 ----
    "vivo TWS 1": (),
    "vivo TWS 2": (N, F),
    "vivo TWS 2e": (F,),
    "vivo TWS 3": (N, F),
    "vivo TWS 3e": (N, F, W, D),          # 双连为强制常开（见 FORCED）
    "vivo TWS 3i": (F,),
    "vivo TWS 3 Pro": (N, F, S),          # [本程序额外] spatial
    "vivo TWS 4": (N, F, G, S),           # [本程序额外] spatial
    "vivo TWS 4 Hi-Fi": (N, F, G, S),     # [本程序额外] spatial
    "vivo TWS 5": (N, F, S, D, G),
    # v3.35：[本程序补正] 官方规格明确支持空间音频（百度百科 / 官网 / 零售页），
    # 上游 tws_config 漏了 FeatureID 12。命令 0x0139 仍是实验命令。
    "vivo TWS 5e": (N, F, S, D, G),
    "vivo TWS 5 Hi-Fi": (N, F, S, D, G),
    "vivo TWS 5i": (F, D, G),
    "vivo TWS 5 Pro": (N, F, S, D, G),
    # ---- vivo TWS A 系（入门）----
    "vivo TWS A1": (F,),
    "vivo TWS A1 Pro": (N, F),
    "vivo TWS A2": (F,),
    "vivo TWS A3": (F,),
    "vivo TWS A4": (F, G),
    "vivo TWS A5": (F, D, G),
    # ---- vivo TWS Air 系 ----
    "vivo TWS Air": (F,),
    "vivo TWS Air2": (F,),
    "vivo TWS Air3": (F, G),
    "vivo TWS Air3 Pro": (N, F, G),
    "vivo TWS Air Pro": (N, F),
    "vivo TWS Neo": (F,),
    "vivo TWS X1": (N, F),
    # ---- iQOO 数字系 ----
    "iQOO 耳机": (N, F, S, D, G),
    "iQOO TWS 1": (N, F),
    "iQOO TWS 1e": (N, F),
    "iQOO TWS 1i": (F,),
    "iQOO TWS 2": (N, F, G),
    "iQOO TWS 5": (N, F, S, D, G),
    # v3.35：[本程序补正] 官方发布信息写明「升级空间音频算法」，上游同样漏标。
    "iQOO TWS 5e": (N, F, S, D, G),
    "iQOO TWS 5i": (F, D, G),
    # ---- iQOO TWS Air 系 ----
    "iQOO TWS Air": (F,),
    "iQOO TWS Air2": (F,),
    "iQOO TWS Air3": (F, G),
    "iQOO TWS Air3 Pro": (N, F, G),
    "iQOO TWS Air Pro": (N, F),
}

_MODELS = list(MODELS)

# ---------------------------------------------------------------------------- #
# 降噪分档（v3.51）
#
# 依据：2026-11-24 用户对 vivo TWS 5 系真机跑的只读探针日志（tools/noise_probe.py）。
# `0x8230` / `0x8130` 回包 payload = `[00][mode][level][tail]`，档位在**第 3 字节**；
# 长按耳机循环切换时依次出现 03 → 01 → 00 → 02 → 05 → 06 → 07，位置与本表一致：
#
#   03 自动调节（出厂默认）→ 01 轻度 → 00 常规 → 02 通用深度
#   → 05 飞机 → 06 地铁 → 07 公交 → 回到 03
#
# 注意：`level` 只在「降噪」模式下有意义；「关闭 / 通透」时耳机沿用上一次的
# level 值（日志 82 行：mode=1 时仍是 03），所以切换模式不应改动档位记录。
# ---------------------------------------------------------------------------- #

NOISE_LEVEL_TEXT: Dict[int, str] = {
    3: "自动调节",
    1: "轻度",
    0: "常规",
    2: "深度降噪",
    5: "飞机",
    6: "地铁",
    7: "公交",
}

#: 深度降噪主项（点它 = 直接切通用深度）
NOISE_DEEP_LEVEL = 2
#: 深度子菜单里「02」这一项的名字：主菜单叫「深度降噪」，进去后它是「通用深度」
NOISE_DEEP_TEXT = "通用深度"

#: 界面顺序 —— 与耳机长按循环顺序一致，不要按数值排序
NOISE_LEVEL_ORDER: Tuple[int, ...] = (3, 1, 0, 2, 5, 6, 7)

#: 深度降噪下的细分场景档（界面上单独分组，语义上是「深度」的子场景）
NOISE_SCENE_LEVELS: Tuple[int, ...] = (5, 6, 7)

#: 预置「支持分档降噪」的型号。
#:
#: 为什么只有这几款：日志只证实了 TWS 5 这一代（SET 后缀 `03 01`）的码位表，
#: 其余型号是否用同一套码位没有证据。`vivo TWS Air3 Pro` 的 SET 后缀是
#: `04 00`（level=04，本表里没有 04），说明它至少不是这套编码，因此**不列入**。
#: 非白名单型号也不会被一棍子打死：只要耳机报回 3 以外的已知档位码，
#: `EarbudController` 会动态把整表放开（见 `is_known_noise_level`）。
MULTI_LEVEL_MODELS = frozenset({
    "vivo TWS 5",
    "vivo TWS 5 Pro",
    "vivo TWS 5 Hi-Fi",
    "vivo TWS 5e",
    "vivo TWS 4",
    "vivo TWS 4 Hi-Fi",
    "iQOO TWS 5",
    "iQOO TWS 5e",
})


def is_known_noise_level(level: int) -> bool:
    return int(level) in NOISE_LEVEL_TEXT


def noise_level_label(level: int) -> str:
    return NOISE_LEVEL_TEXT.get(int(level), "")


def noise_levels(device_name: Optional[str]) -> Tuple[int, ...]:
    """该型号预置的降噪档位（顺序同耳机循环）；单档 / 未知型号返回空。"""
    if find_model(device_name) in MULTI_LEVEL_MODELS:
        return NOISE_LEVEL_ORDER
    return ()


def order_levels(levels) -> Tuple[int, ...]:
    """把一堆档位码按「耳机循环顺序」排好，未知码排到末尾（升序）。

    动态发现的档位可能来自不同版本固件，不能假设一定在 NOISE_LEVEL_ORDER 里。
    """
    seen = {int(x) for x in levels}
    head = [x for x in NOISE_LEVEL_ORDER if x in seen]
    tail = sorted(seen - set(NOISE_LEVEL_ORDER))
    return tuple(head + tail)

#: 型号别名 → MODELS 里的规范名。
#:
#: 头戴耳机的系统蓝牙名是英文（`vivo Headphones` / `iQOO Headphones`），
#: 而型号表沿用官方配置里的中文名。别名只影响识别，不增加型号数量，
#: 所以审计表仍是 41 个型号。
_ALIASES: Dict[str, str] = {}


def _alias(target: str, *names: str) -> None:
    for alias in names:
        _ALIASES[normalize(alias)] = target


_alias("vivo 耳机",
       "vivo Headphones", "vivo Headphone", "vivo 头戴降噪耳机",
       "vivo 头戴式降噪耳机", "vivo Headphones XE W42")
_alias("iQOO 耳机",
       "iQOO Headphones", "iQOO Headphone", "iQOO 头戴电竞耳机",
       "iQOO 头戴式电竞耳机")

#: 帧层代际（只有这两个型号与家族默认不同）
MODEL_PROFILES = {
    "vivo TWS Air3 Pro": AIR3_PRO_CAPTURED,
    "vivo TWS 3e": TWS_3E_V3,
    # v3.35 头戴实验分支：先套 TWS 5 / 家族默认 v4
    "vivo 耳机": HEADPHONES_V4,
    "iQOO 耳机": HEADPHONES_V4,
}


def is_headphones(device_name: Optional[str]) -> bool:
    """是否是头戴式（实验分支）型号。"""
    return find_model(device_name) in ("vivo 耳机", "iQOO 耳机")


def is_family_name(device_name: Optional[str]) -> bool:
    if not device_name:
        return False
    n = normalize(device_name)
    return (n.startswith(VIVO_TWS_PREFIX)
            or n.startswith(IQOO_TWS_PREFIX)
            or n.startswith(VIVO_HEADPHONES_PREFIX)
            or n.startswith(IQOO_HEADPHONES_PREFIX)
            or n in _ALIASES)


def find_model(device_name: Optional[str]) -> Optional[str]:
    if not device_name:
        return None
    # 演示模式的名字带「（演示）」后缀（`pods/hub.py` 统一加的），
    # 去掉再比对，否则演示里的 TWS 4 会被当成表外型号、拿不到档位表。
    for candidate in (device_name, _strip_demo(device_name)):
        n = normalize(candidate)
        if not n:
            continue
        for canonical in _MODELS:
            if n == normalize(canonical):
                return canonical
        hit = _ALIASES.get(n)
        if hit:
            return hit
    return None


def select_profile(device_name: Optional[str]) -> Profile:
    return MODEL_PROFILES.get(find_model(device_name) or "", FAMILY_DEFAULT_V4)


def display_name(device_name: Optional[str]) -> str:
    exact = find_model(device_name)
    if exact == "vivo 耳机":
        return "vivo Headphones（头戴）"
    if exact == "iQOO 耳机":
        return "iQOO Headphones（头戴）"
    if exact:
        return exact
    n = normalize(device_name or "")
    if n.startswith((VIVO_HEADPHONES_PREFIX, IQOO_HEADPHONES_PREFIX)):
        return "vivo / iQOO 头戴（实验）"
    if is_family_name(device_name):
        return "vivo / iQOO TWS（家族兼容）"
    return device_name or "未知设备"
