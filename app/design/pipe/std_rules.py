"""壁厚负偏差、许用规则与牌号映射的纯计算(不碰运行期全局状态)。"""

from __future__ import annotations

import re

from .std_tables import (
    _GRADE_SHAPE,  # noqa: F401
    CAST_IRON_CATEGORY,
    DEFAULT_WALL_TOL_GRADE,
    GRADE_ALIASES,
    HEAT_RESISTANT_GRADE_RULES,
    MATERIAL_CODE_BY_GRADE,
    MATERIAL_CODE_RULES,
    MIN_WALL_BY_DN,
    PLATE_NEG_DEV_TABLE,
    STD_FILES,
    WALL_TOLERANCE_T8,
    WALL_TOLERANCE_T9,
    WELDED_WALL_SERIES,
    WELDED_WALL_SERIES_BY_OD,
)


def _ratio(d_mm: float, s_mm: float) -> float:
    """S/D。d_mm 为公称外径,不允许为 0。"""
    if d_mm <= 0:
        raise ValueError(f"公称外径必须为正数: {d_mm!r}")
    return s_mm / d_mm


def _pick_rule(bands, ratio: float):
    """从 ((上限, 规则), ...) 里挑出命中的规则。"""
    for upper, rule in bands:
        if upper is None or ratio <= upper:
            return rule
    return None


def negative_deviation(
    d_mm: float,
    s_mm: float,
    grade: str = DEFAULT_WALL_TOL_GRADE,
    table: str = "T8",
) -> float:
    """返回**壁厚负偏差的绝对值**(mm),也就是公式里的 C1。

    参数
    ----
    d_mm : 公称外径,mm
    s_mm : 公称壁厚,mm(圆整**之后**的标准壁厚)
    grade : 表 8 的偏差等级(`S2-B` 等)或表 9 的(`NS1` 等)
    table : `"T8"` 标准化壁厚偏差、`"T9"` 非标准化壁厚偏差

    说明
    ----
    * 表 8 的 ±X 是"±pct·S 或 ±abs_mm 取较大值",所以负偏差 = max(pct·S, abs);
    * 表 8 的 S2-B / S3-C 只规定下偏差,负偏差 = pct·S;
    * 表 8 没有空白格;某档为 None 只可能是抄漏,函数会返回 0.0 并暴露出来,不要当成"无要求";
    * 非标准化表(表 9)直接给上下偏差百分比,负偏差 = |下偏差| · S。
    """
    if table.upper() == "T9":
        if grade not in WALL_TOLERANCE_T9:
            raise KeyError(f"表 9 没有偏差等级 {grade!r};可选:{sorted(WALL_TOLERANCE_T9)}")
        _up, down = WALL_TOLERANCE_T9[grade]
        return abs(down) * s_mm

    if grade not in WALL_TOLERANCE_T8:
        raise KeyError(f"表 8 没有偏差等级 {grade!r};可选:{sorted(WALL_TOLERANCE_T8)}")
    rule = _pick_rule(WALL_TOLERANCE_T8[grade], _ratio(d_mm, s_mm))
    if rule is None:
        return 0.0
    if rule[0] == "sym":
        _kind, pct, abs_mm = rule
        return max(pct * s_mm, abs_mm)
    if rule[0] == "lower":
        return rule[1] * s_mm
    raise ValueError(f"未知的偏差规则:{rule!r}")


def plate_negative_deviation(tn_mm: float) -> float:
    """焊接管用钢板负偏差 C1(mm):按名义壁厚 t_n 落档(GB/T 709)。

    t_n ≤ 5 → 0.3;5 < t_n ≤ 8 → 0.4;8 < t_n ≤ 15 → 0.5;15 < t_n ≤ 25 → 0.6;
    t_n > 25 → 0.8。非正厚度按最小档 0.3 处理,不返回负值。
    """
    t = float(tn_mm)
    for upper, value in PLATE_NEG_DEV_TABLE:
        if t <= upper + 1e-9:
            return float(value)
    return 0.8


def min_wall_for_negative_deviation(
    t_required_mm: float, grade: str = DEFAULT_WALL_TOL_GRADE
) -> float:
    """负偏差只往下做时,反解"至少要选多厚",使 t_required ≤ S·(1 − pct)。

    只处理表 9 / 表 8 里"百分比负偏差"的情形(表 8 的 S2-B、S3-C、表 9 全部);
    表 8 里带 `或 ±abs` 的等级不能这样反解(要按 S 迭代),那种情况直接调
    `negative_deviation()` 逐档试算。
    """
    if grade in WALL_TOLERANCE_T9:
        pct = abs(WALL_TOLERANCE_T9[grade][1])
    else:
        rules = WALL_TOLERANCE_T8.get(grade)
        if not rules or len(rules) != 1 or rules[0][1] is None or rules[0][1][0] != "lower":
            raise ValueError(
                f"{grade!r} 不是纯百分比负偏差等级(带 或 ±abs 的要按 S 逐档试算,不能反解)"
            )
        pct = rules[0][1][1]
    return t_required_mm / (1.0 - pct)


def welded_wall_series(od_mm: float | None) -> tuple[float, ...]:
    """大口径焊接管按外径取 Ia 系列采购壁厚档;未知外径回退通用 Ia 序列。"""
    if od_mm is None:
        return WELDED_WALL_SERIES
    return WELDED_WALL_SERIES_BY_OD.get(round(float(od_mm), 1), WELDED_WALL_SERIES)


def minimum_wall(dn: int | None) -> float | None:
    """DN → 最小壁厚下限 mm;`None` 表示不设限。"""
    if dn is None:
        return None
    for upper in sorted(MIN_WALL_BY_DN):
        if dn <= upper:
            return float(MIN_WALL_BY_DN[upper])
    return None


def project_grade(raw: str) -> str:
    """表 B.1 里的牌号写法 → 本项目的牌号叫法(查 `GRADE_ALIASES`,不认识就原样)。

    比对时忽略空格:全表里写的是「06Cr19Ni10 (304)」,别名表写的是
    「06Cr19Ni10(304)」,只差括号前一个空格,不能因此漏掉归一。
    """
    text = str(raw or "").strip()
    squeezed = text.replace(" ", "")
    for alias, name in GRADE_ALIASES.items():
        target = alias.replace(" ", "")
        if squeezed == target or squeezed.startswith(target):
            return name
    return text


def material_code_for(grade: str) -> tuple[str | None, str]:
    """牌号 → (HG/T 20519.6 材质类别代号, 来源)。

    来源四种:`explicit`(已确认映射,表 B.1 的 104 个牌号都在这里)、
    `prefix`(表外牌号按前缀推断)、`heat_resistant`(表外铬钼耐热钢,类别未确认)、
    `unknown`(判不出来)。判不出来时调用方按 E 暂记并告警,不在这里替用户拍板。
    """
    text = str(grade or "").strip()
    if not text:
        return None, "unknown"
    code = MATERIAL_CODE_BY_GRADE.get(text)
    if code:
        return code, "explicit"
    for pattern in HEAT_RESISTANT_GRADE_RULES:
        if pattern.match(text):
            return None, "heat_resistant"
    for pattern, code in MATERIAL_CODE_RULES:
        if pattern.match(text):
            return code, "prefix"
    return None, "unknown"


def looks_like_grade(text: str) -> bool:
    """牌号写法是否像个牌号(形状判断,不判断牌号真假)。"""
    value = str(text or "").strip()
    return bool(value) and len(value) <= 24 and bool(_GRADE_SHAPE.search(value))


def _category_sort_key(cat: str) -> tuple[int, int, str]:
    """Fe-2 排在 Fe-11A 前面;铸铁/非钢管永远垫底。"""
    if cat == CAST_IRON_CATEGORY:
        return (1, 0, "")
    m = re.match(r"Fe-(\d+)(.*)", cat)
    if m:
        return (0, int(m.group(1)), m.group(2))
    return (0, 999, cat)


def std_file_spec(name: str) -> dict | None:
    """文件名 → 规格;不在白名单里返回 None。"""
    for spec in STD_FILES:
        if spec["name"] == name:
            return spec
    return None
