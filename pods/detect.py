"""
品牌 / 型号识别：判断一只耳机属于 vivo/iQOO、华为 / HONOR 还是
OPPO / 一加 / realme。

这是「小米加步枪式」的多品牌入口：每个品牌各有自己的型号表
（`vivo/vivo_models.py`、`huawei/huawei_models.py`、`oppo/oppo_models.py`），
本模块只负责「名字 → 品牌」，不复制任何型号数据，避免和各方漂移。
"""

from __future__ import annotations

from typing import Optional

VIVO = "vivo"
HUAWEI = "huawei"
OPPO = "oppo"

VENDOR_LABELS = {
    VIVO: "vivo / iQOO",
    HUAWEI: "华为 / HONOR",
    OPPO: "OPPO / 一加 / realme",
}

#: 华为侧型号表里认得出的名字（延迟导入，vendor 树异常也不影响 vivo）
_HUAWEI_READY: Optional[bool] = None


def _huawei_models():
    """延迟导入 huawei.huawei_models（首次会拉起 vendored 上游驱动表）。"""
    global _HUAWEI_READY
    try:
        from huawei import huawei_models
        _HUAWEI_READY = True
        return huawei_models
    except Exception:
        _HUAWEI_READY = False
        return None


def vendor_for(device_name: Optional[str]) -> str:
    """按蓝牙名称判断品牌；认不出返回空字符串。

    顺序很重要：先问华为型号表（它能精确匹配 `FreeBuds Pro 5` 这类
    **不带品牌前缀**的名字），再退回按家族关键字判断 vivo。

    v3.34：不再把「名字里带 vivo / iqoo / honor」一律当成耳机 ——
    `vivo X100`、`iQOO 12`、`HONOR MagicBook` 都会被误判，进而弹面板。
    现在只认「注册表型号」与耳机家族词（freebuds / freeclip / freelace /
    earbuds），vivo 侧则要求 `vivo TWS` / `iQOO TWS` 前缀。
    """
    name = (device_name or "").strip()
    if not name:
        return ""

    models = _huawei_models()
    if models is not None:
        try:
            if models.find_model(name):
                return HUAWEI
        except Exception:
            pass

    lowered = name.lower()
    if any(k in lowered for k in ("freebuds", "freeclip", "freelace", "earbuds")):
        # 华为家族关键字兜底（型号表没收录的新型号，例如 FreeBuds 7）
        return HUAWEI

    # OPPO 系：只认三条产品线前缀，避免把 OPPO 手机 / 手表 / 一加手机误判
    from oppo.oppo_models import is_family_name as is_oppo_name
    if is_oppo_name(name):
        return OPPO

    from vivo.vivo_models import is_family_name as is_vivo_name
    if is_vivo_name(name):
        return VIVO
    return ""


def is_supported_device(device_name: Optional[str]) -> bool:
    """是否是本程序**明确支持**的型号（自动弹窗 / 自动连接的唯一门槛）。

    与 `vendor_for` 的区别：
      * `vendor_for` 只回答「是什么品牌」（未适配的 FreeBuds 7 也算华为）；
      * 本函数要求型号能落到能力 / 驱动表里：
          - 华为：必须命中上游 `DEVICE_TO_DRIVER_MAP`（找不到驱动就没法控）；
          - vivo：命中 41 个型号表，或 `vivo TWS` / `iQOO TWS` 家族
            （协议族通用，新型号仍可按家族默认档连接）；
          - OPPO：命中型号表，或 `OPPO Enco` / `OnePlus Buds` / `realme Buds`
            家族（协议族通用，能力由连接后的回包决定）。

    这样 `HUAWEI FreeBuds 7`（上游未适配）、`HUAWEI MateBook`、
    `HONOR MagicBook`、`vivo X100` 都不会再触发任何弹窗。
    """
    name = (device_name or "").strip()
    if not name:
        return False

    models = _huawei_models()
    if models is not None:
        try:
            if models.find_model(name):
                return True
        except Exception:
            pass

    from vivo.vivo_models import find_model as vivo_find
    from vivo.vivo_models import is_family_name as vivo_family

    if vivo_find(name) or vivo_family(name):
        return True

    # OPPO / 一加 / realme：型号表命中或三条产品线家族名。
    # 能力（ANC / 空间音频）连接后由协议回包决定，不在这里猜。
    from oppo.oppo_models import find_model as oppo_find
    from oppo.oppo_models import is_family_name as oppo_family

    return bool(oppo_find(name)) or oppo_family(name)


def is_earbud_name(device_name: Optional[str]) -> bool:
    """是否是本程序支持的耳机名（用于自动识别时过滤蓝牙列表）。

    v3.34：改为严格判定。旧实现只要名字像耳机就通过，导致未适配的
    `HUAWEI FreeBuds 7`、甚至 `HUAWEI MateBook` 都会触发弹窗。
    """
    return is_supported_device(device_name)


def vendor_label(vendor: str) -> str:
    return VENDOR_LABELS.get(vendor, "耳机")
