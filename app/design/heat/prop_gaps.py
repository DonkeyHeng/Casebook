"""物性缺口码:界面、判定与 EDR 导出共用一套说法。

为什么要有这一层
----------------
之前同一件事有四种写法:`side_props.missing` 是 `"cp"`,几何把两个缺项并成
`"cp/λ"`,判定拼成中文句子,EDR 把 `"hot:cp/λ"` 直接倒进「缺失项」。结果是
导出里数不出"几台缺 cp",前端只能按字符串匹配,测试只能断言中文。

这里把缺口收敛成稳定码 + 一句人话 + 一句补法,三处消费同一份:

* 页面:`heat.js` 的 L2 提示条按 `level` 分组渲染,复制清单也用它;
* 判定:`rating` 的「缺数据」文案由缺口短名拼;
* 导出:`heat-edr.xlsx` 的「缺失项」「缺口数」「EDR物性」页都读它。

约定
----
* 只读入参,不做 IO,不碰 Aspen / 数据库;
* 码表是**唯一事实来源**:新增缺口先加码,再改调用方;
* 级别只有三档:`block`(算不出膜系数/面积)、`warn`(能算但要提示)、
  `info`(本期没读,不等于模型里没有)。
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

#: 缺口码 → 元数据。`label` 是给人看的两字短名(也是旧 `missing` 字段的写法),
#: `text` 是结论句,`fix` 是"下一步怎么做"(必须可执行,不写"请检查物性"这种空话)。
GAP_TEXT: dict[str, dict[str, str]] = {
    "CP_MISSING": {
        "level": "block",
        "key": "cp",
        "label": "cp",
        "text": "cp 未取得",
        "fix": "物性组加 CPMX(摩尔基)或 CPMASS(质量基)",
    },
    "CP_MOLAR_NO_MW": {
        "level": "block",
        "key": "cp",
        "label": "cp",
        "text": "cp 只有摩尔基、缺分子量",
        "fix": "补 MW(平均分子量),或改用 CPMASS(质量基)",
    },
    "CP_DERIVED_ONLY": {
        "level": "warn",
        "key": "cp",
        "label": "cp",
        "text": "cp 由 Q/(m·ΔT) 反推,仅作校核值",
        "fix": "要进 EDR 正式输入,请在物性组补 CPMX / CPMASS",
    },
    "K_MISSING": {
        "level": "block",
        "key": "k",
        "label": "λ",
        "text": "λ 未取得",
        "fix": "物性组加 KMX;THK 是物性方法名,不是 Output 结果节点,模型里没有它",
    },
    "K_UNIT_GAP": {
        "level": "block",
        "key": "k",
        "label": "λ",
        "text": "λ 单位认不出",
        "fix": "核对物性组单位制(应为 W/(m·K) 可换算单位);程序不按常见值顶替",
    },
    "MU_MISSING": {
        "level": "block",
        "key": "mu",
        "label": "μ",
        "text": "μ 未取得",
        "fix": "物性组加 MUMX / VISCMX",
    },
    "RHO_MISSING": {
        "level": "warn",
        "key": "rho",
        "label": "密度",
        "text": "密度算不出",
        "fix": "补体积流量或质量流量(ρ = m / V)",
    },
    "VOL_FLOW_MISSING": {
        "level": "warn",
        "key": "vol_flow",
        "label": "体积流量",
        "text": "体积流量未取得",
        "fix": "物性组加 VOLFLMX,或在流股上补体积流量;接管与流速要用它",
    },
    "PROP_NOT_READ": {
        "level": "info",
        "key": "other",
        "label": "表面张力/潜热",
        "text": "本期未读取(不是模型里没有)",
        "fix": "需要时在 EDR 输入里人工补;本工具不猜",
    },
}

#: 旧标签 → 码。只覆盖能用码表达的项;"几何"/"管心距"/"壳程流量"不是物性缺口,
#: 仍留在 `missing` 里由判定照旧处理,不要硬套一个码。
LABEL_CODES: dict[str, str] = {
    "cp": "CP_MISSING",
    "λ": "K_MISSING",
    "μ": "MU_MISSING",
    "密度": "RHO_MISSING",
    "体积流量": "VOL_FLOW_MISSING",
}

#: 三档级别,顺序用于排序(拦截在前,信息在后)
LEVEL_RANK = {"block": 0, "warn": 1, "info": 2}


def make_gap(code: str, side: str | None = None, unit: str | None = None) -> dict[str, Any]:
    """按码生成一条缺口;`unit` 只给 `K_UNIT_GAP` 用,拼进文案。"""
    meta = GAP_TEXT.get(code)
    if meta is None:
        raise KeyError(f"未定义的物性缺口码:{code}")
    text = meta["text"]
    if code == "K_UNIT_GAP" and unit:
        text = f"λ 单位认不出({unit})"
    return {
        "code": code,
        "side": side,
        "key": meta["key"],
        "label": meta["label"],
        "level": meta["level"],
        "text": text,
        "fix": meta["fix"],
    }


def _dedupe(gaps: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """按 (side, code) 去重,并保持 block → warn → info 的稳定顺序。"""
    seen: set[tuple[str | None, str]] = set()
    out: list[dict[str, Any]] = []
    for gap in gaps:
        token = (gap.get("side"), gap.get("code"))
        if token in seen:
            continue
        seen.add(token)
        out.append(dict(gap))
    out.sort(key=lambda g: (LEVEL_RANK.get(str(g.get("level")), 9), str(g.get("code"))))
    return out


def merge_gaps(gaps: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """多条侧的缺口汇总(按侧 + 码去重,拦截在前)。"""
    return _dedupe(gaps)


def parse_units(raw: Any) -> list[str]:
    """库里的 `unit_gaps`(JSON 文本 / 列表)→ 字符串列表;空值与坏值一律当没有。"""
    if not raw:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return []
    try:
        return [str(item) for item in raw if item]
    except TypeError:
        return []


def gaps_from_side(
    side_key: str | None,
    info: Mapping[str, Any] | None,
    unit_gaps: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    """一条侧的缺口。`info` 是 `params.side_props()` 的返回。

    兼容两种入参:新的 `missing_codes`(优先)与旧的 `missing` 标签(没有码时回退)。
    单位缺口把 `CP_MISSING` / `K_MISSING` 细化为"摩尔基缺 MW" / "单位认不出",
    因为这两种的补法完全不同 —— 一个要补 MW,一个要核单位制。
    """
    info = info or {}
    codes = list(info.get("missing_codes") or [])
    if not codes:
        codes = [LABEL_CODES[label] for label in info.get("missing") or [] if label in LABEL_CODES]

    units = [str(u) for u in (unit_gaps or []) if u]
    cp_unit = next((u.split(":", 1)[1] for u in units if u.startswith("cp:")), None)
    k_unit = next((u.split(":", 1)[1] for u in units if u.startswith("k:")), None)

    gaps: list[dict[str, Any]] = []
    for code in codes:
        if code == "CP_MISSING" and cp_unit:
            gaps.append(make_gap("CP_MOLAR_NO_MW", side_key))
            continue
        if code == "K_MISSING" and k_unit:
            gaps.append(make_gap("K_UNIT_GAP", side_key, unit=k_unit))
            continue
        gaps.append(make_gap(code, side_key))
    for _key in info.get("derived_keys") or []:
        gaps.append(make_gap("CP_DERIVED_ONLY", side_key))
    return _dedupe(gaps)


def gaps_from_props(
    payload: Mapping[str, Any] | None,
    unit_gaps: Mapping[str, Iterable[str]] | None = None,
) -> list[dict[str, Any]]:
    """整台设备:`hx_props` payload → 全部缺口(按侧展开)。

    `payload["sides"]` 里没有挂流股的侧(Heater 的公用工程侧)不产缺口 ——
    那不是"缺物性",是这一侧本来就没有流股。
    """
    payload = payload or {}
    units = unit_gaps or {}
    gaps: list[dict[str, Any]] = []
    for side_key, info in (payload.get("sides") or {}).items():
        if not (info or {}).get("stream"):
            continue
        gaps.extend(gaps_from_side(side_key, info, units.get(side_key)))
    return _dedupe(gaps)


def gaps_from_missing(labels: Iterable[str], side: str | None = None) -> list[dict[str, Any]]:
    """几何/判定侧的旧标签(如 `"hot:cp"`)→ 缺口码。

    只映射能用码表达的项;`"几何"`、`"管心距"`、`"壳程流量"` 不是物性缺口,
    直接跳过(它们仍由 `missing` / 判定文案负责)。
    """
    gaps: list[dict[str, Any]] = []
    for raw in labels or []:
        text = str(raw)
        owner = side
        if ":" in text:
            head, _, tail = text.partition(":")
            if head in ("hot", "cold", "process", "utility"):
                owner, text = head, tail
        code = LABEL_CODES.get(text)
        if code:
            gaps.append(make_gap(code, owner))
    return _dedupe(gaps)


def gap_summary(gaps: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """数量与码集合,给页面总账与 EDR「缺口数」列用。"""
    items = list(gaps or [])
    codes = list(dict.fromkeys(str(g.get("code")) for g in items))
    return {
        "blocking": sum(1 for g in items if g.get("level") == "block"),
        "warnings": sum(1 for g in items if g.get("level") == "warn"),
        "codes": codes,
    }


def gap_line(gap: Mapping[str, Any]) -> str:
    """一条缺口的一行文字(清单复制与导出共用)。"""
    side = gap.get("side")
    prefix = f"{side}:" if side else ""
    return f"{prefix}{gap.get('text')} —— {gap.get('fix')}"
