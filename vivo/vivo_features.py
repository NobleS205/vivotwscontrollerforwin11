"""
vivo / iQOO 型号能力矩阵（数据源：官方 App 反编译的 tws_config.json，
移植自 Zhaoyi-ya/TWS-Pods-PC，GPL-3.0-only）。

**型号清单与能力只维护一份**：`vivo_models.MODELS`。本模块只做
「归一化名字 → FeatureSet」的派发，不再另抄一份表（v3.30 之前这里 25 条、
`vivo_models` 23 条，两边对不上：有 16 个型号掉进「未知型号」分支被乐观全开，
结果是非降噪型号也显示降噪控件）。

已知型号按声明能力显示控件；未知型号乐观全开，运行期靠耳机回报收敛。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import FrozenSet, Optional

from .vivo_models import MODELS, normalize

NOISE = "noise"
FIND = "find"
SPATIAL = "spatial"
DUAL = "dual"
GAME = "game"
WEAR = "wear"
EQ = "eq"

#: 归一化型号名 → 能力集合（由 `vivo_models.MODELS` 派生）
_KNOWN: dict[str, FrozenSet[str]] = {
    normalize(name): frozenset(caps) for name, caps in MODELS.items()
}

#: 硬件强制开启、无开关的功能（如 TWS 3e 双连常开）
_FORCED: dict[str, FrozenSet[str]] = {
    normalize("vivo TWS 3e"): frozenset({DUAL}),
}

#: 尚未完成全型号真机验证的命令（在 UI 上加「实验」角标）
#: 空间音频 0x0139 / 低延迟 0x0151 目前只有反编译依据，上游标注为「推断」。
EXPERIMENTAL = frozenset({SPATIAL, GAME})

#: 未知型号的兜底能力（含 EQ：vivo 侧 EQ 不受能力位控制，见 README）
_UNKNOWN = frozenset({NOISE, FIND, SPATIAL, DUAL, GAME, WEAR, EQ})


@dataclass
class FeatureSet:
    supported: FrozenSet[str]
    forced: FrozenSet[str]

    def has(self, feature: str) -> bool:
        return feature in self.supported

    def visible(self, feature: str) -> bool:
        """有能力且非强制常开，才显示可操作控件。"""
        return feature in self.supported and feature not in self.forced

    def is_experimental(self, feature: str) -> bool:
        return feature in self.supported and feature in EXPERIMENTAL


def resolve(device_name: Optional[str]) -> FeatureSet:
    key = normalize(device_name or "")
    supported = _KNOWN.get(key)
    if supported is None:
        # 未知型号（新型号 / 名字带后缀）：乐观全开，让运行期回报决定
        supported = _UNKNOWN
    forced = _FORCED.get(key, frozenset())
    return FeatureSet(supported=supported, forced=forced)


def all_models() -> list:
    """全部「认得出」的型号（供审计工具 / 文档使用）。"""
    return sorted(MODELS)
