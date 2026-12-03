"""GB 50235-2010 §8.6 试压压力(纯函数,不选型、不读写库)。

范围:地上钢 / 有色金属管道(8.6.4-4 前半句)。埋地、铸铁、夹套管按 8.6.4-7、
8.6.4-10 另有条款,本模块不覆盖 —— 界面与导出统一给"未覆盖"提示,不靠猜字段。

口径(条款号已对 GB 50235-2010 原文,见 `docs/v1-10-implementation-plan.md` §3):

* 液压 ``1.5 × P_d``,温度修正 ``[σ]T/[σ]t``,比值 > 6.5 取 6.5;
* 气压 ``1.15 × P_d``;标准未规定气压温度修正,默认不乘(可选项目保守开关);
* 真空按外压 0.1 MPa 算得 0.15 MPa,取 0.2 MPa 下限(8.6.4-9、8.6.5-1);
* 屈服校核薄壁式 ``σ = P(D − t)/(2t)``,超 ReL 时降到 ``2t·ReL/(D − t)``;
* 最低点 = 最高点 + ρgH,与管道组成件的常温 PN 比(8.6.4-8);
* 气压准入 ``P_d ≤ 0.6 MPa``;脆性材料严禁气压(8.6.1-1、8.6.1-2、8.6.2-2)。

本模块只给结论与码;`validate.py` 把码翻译成 V18–V22 的 finding 与文案。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from . import data as pipe_data
from .step_design import allowable_stress

# 模块名以 `_test.py` 结尾、主函数又叫 `test_pressure`，裸跑 `pytest` 会把本模块
# 当成测试模块收走并因缺夹具报错。真正的用例在 `tests/test_pipe_pressure.py`。
__test__ = False

__all__ = ["evaluate", "test_pressure"]


def _num(value: Any) -> float | None:
    """数值单元格 → float;bool / 非有限数 / 非数字一律 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _positive(value: Any) -> float | None:
    out = _num(value)
    return out if out is not None and out > 0 else None


def _blank() -> dict[str, Any]:
    """所有结论字段先摆 None —— 缺输入时不留半份结果。"""
    return {
        "medium": None,
        "p_test_mpa": None,
        "p_test_unclamped_mpa": None,
        "p_design_mpa": None,
        "ratio": None,
        "ratio_capped": False,
        "sigma_test_mpa": None,
        "rel_mpa": None,
        "p_yield_mpa": None,
        "clamped_by_yield": False,
        "static_head_m": 0.0,
        "p_low_point_mpa": None,
        "leak_test_mpa": None,
        "source": "none",
        "note": "",
        "codes": [],
    }


def _temp_ratio(
    grade: str, design_c: float | None, test_c: float, stress_table: Mapping
) -> float | None:
    """``[σ]T/[σ]t``;任一侧查不到许用应力就返回 None,由调用方退 1.0。"""
    at_test = allowable_stress(grade, test_c, stress_table)
    at_design = allowable_stress(grade, design_c, stress_table)
    if not at_test or not at_design:
        return None
    return float(at_test) / float(at_design)


def test_pressure(
    row: Mapping[str, Any],
    *,
    medium: str = "auto",
    test_temp_c: float | None = None,
    options: Mapping[str, Any] | None = None,
    material_code: str | None = None,
    stress_table: Mapping[str, Mapping[float, float]] | None = None,
    yield_table: Mapping[str, float | None] | None = None,
) -> dict[str, Any]:
    """单条流股的试压结论(GB 50235-2010 §8.6)。

    参数
    ----
    row : 选型行(读 `design_pressure_mpa` / `design_temp_c` / `material` /
        `od_mm` / `wall_mm` / `is_vacuum` / `grade_code` / `high_temp` / `low_temp`)
    medium : `auto`(默认按液压)/ `hydraulic` / `pneumatic`
    test_temp_c : 试验温度 ℃;缺省取 `options["test_temp_c"]`,再缺省 20 ℃
    options : `static_head_m`、`pneumatic_ok`、`pneumatic_temp_correction`、
        `test_pressure_override_mpa`
    material_code : 材质类别代号;缺省按牌号现查(铸铁 A 禁气压)
    stress_table : 许用应力表;缺省取当前快照(与选型同一份)
    yield_table : 牌号 → 常温 ReL(MPa);缺省查表 B.1 的力学性能列。
        自测会注入合成表,避免断言随 `datasets/` 的内置数值调整而漂移。
    """
    opts = options or {}
    stress = stress_table if stress_table is not None else pipe_data.tables_snapshot().stress
    out = _blank()
    codes: list[str] = out["codes"]

    pd = _positive(row.get("design_pressure_mpa"))
    out["p_design_mpa"] = pd
    out["leak_test_mpa"] = pd
    codes.append("TEST_LEAK_MEDIUM_UNKNOWN")  # 8.6.6-1:介质危害等级未知,恒提示

    grade = str(row.get("material") or "").strip()
    if yield_table is not None:
        out["rel_mpa"] = yield_table.get(grade)
    else:
        out["rel_mpa"] = pipe_data.yield_strength(grade)
    mcode = material_code
    if mcode is None and grade:
        mcode = pipe_data.material_code_for(grade)[0]
    vacuum = bool(row.get("is_vacuum", row.get("vacuum")))
    pick = str(medium or "auto").strip().lower()
    if pick not in pipe_data.TEST_MEDIA:
        pick = "auto"
    mode = "hydraulic" if pick == "auto" else pick

    if pd is None:
        out["source"] = "none"
        out["note"] = "缺设计压力，无法给试压压力"
        codes.append("TEST_NO_PD")
        return out

    ratio_cfg = test_temp_c
    if ratio_cfg is None:
        ratio_cfg = _num(opts.get("test_temp_c"))
    if ratio_cfg is None:
        ratio_cfg = pipe_data.TEST_TEMP_C

    # 气压准入:脆性材料任何情况都不许(8.6.1-2);P_d > 0.6 MPa 须设计/建设方确认
    gated = False
    if mode == "pneumatic":
        if mcode in pipe_data.TEST_BRITTLE_MATERIAL_CODES:
            codes.append("TEST_BRITTLE_PNEUMATIC")
            gated = True
        elif (
            not vacuum
            and pd > pipe_data.TEST_PNEUMATIC_MAX_PD_MPA + 1e-9
            and not bool(opts.get("pneumatic_ok"))
        ):
            codes.append("TEST_PNEUMATIC_UNCONFIRMED")
            gated = True

    override = _positive(opts.get("test_pressure_override_mpa"))
    ratio = 1.0
    raw: float | None = None
    if gated:
        out["medium"] = mode
        out["note"] = (
            "脆性材料严禁气体试压（8.6.1-2），不出试压压力"
            if "TEST_BRITTLE_PNEUMATIC" in codes
            else "气压试验仅适用于 P_d ≤ 0.6 MPa，须设计/建设单位确认后出值"
        )
        return out

    if vacuum:
        # 8.6.4-9:按 1.5×设计内外压差且不低于 0.2 MPa;液压/气压同一取值
        raw = pipe_data.TEST_VACUUM_MPA
        out["source"] = "vacuum"
    elif override is not None:
        raw = override
        out["source"] = "manual"
    elif mode == "pneumatic":
        factor = pipe_data.TEST_FACTOR["pneumatic"]
        corr_on = bool(
            opts.get("pneumatic_temp_correction", pipe_data.TEST_PNEUMATIC_TEMP_CORRECTION)
        )
        if corr_on:
            ratio = _temp_ratio(grade, _num(row.get("design_temp_c")), ratio_cfg, stress)
            if ratio is None:
                ratio = 1.0
                codes.append("TEST_NO_STRESS")
            else:
                codes.append("TEST_PNEUMATIC_TEMP_CORR")
            if ratio > pipe_data.TEST_RATIO_CAP:
                ratio = pipe_data.TEST_RATIO_CAP
                out["ratio_capped"] = True
        raw = factor * pd * ratio
        out["source"] = "auto"
    else:
        factor = pipe_data.TEST_FACTOR["hydraulic"]
        ratio = _temp_ratio(grade, _num(row.get("design_temp_c")), ratio_cfg, stress)
        if ratio is None:
            # 牌号不在表 B.1 / 设计温度超表:退 1.0,只能按 1.5×P_d 给,须人工复核
            ratio = 1.0
            codes.append("TEST_NO_STRESS")
        if ratio > pipe_data.TEST_RATIO_CAP:
            ratio = pipe_data.TEST_RATIO_CAP
            out["ratio_capped"] = True
        raw = factor * pd * ratio
        out["source"] = "auto"

    out["medium"] = mode
    out["ratio"] = ratio
    out["p_test_unclamped_mpa"] = raw
    out["p_test_mpa"] = raw

    # 屈服校核:薄壁式 σ = P(D − t)/(2t);超 ReL 时把 P 降到 2t·ReL/(D − t)
    od = _positive(row.get("od_mm"))
    wall = _positive(row.get("wall_mm"))
    if od is not None and wall is not None and od > wall:
        if wall / od > pipe_data.TEST_THICK_WALL_RATIO:
            codes.append("TEST_THICK_WALL")
        rel = out["rel_mpa"]
        if rel is None:
            codes.append("TEST_REL_UNKNOWN")
        else:
            p_yield = 2.0 * wall * rel / (od - wall)
            out["p_yield_mpa"] = p_yield
            if raw > p_yield + 1e-9:
                out["p_test_mpa"] = p_yield
                out["clamped_by_yield"] = True
                codes.append("TEST_YIELD_CLAMPED")
            out["sigma_test_mpa"] = out["p_test_mpa"] * (od - wall) / (2.0 * wall)
    else:
        codes.append("TEST_NO_WALL")

    # 最低点 = 最高点 + ρgH(水试压,8.6.4-8)
    head_m = _num(opts.get("static_head_m")) or 0.0
    if head_m < 0:
        head_m = 0.0
    out["static_head_m"] = head_m
    p = out["p_test_mpa"]
    if p is not None:
        p_low = p + pipe_data.TEST_WATER_DENSITY * 9.80665 * head_m / 1e6
        out["p_low_point_mpa"] = p_low
        code = str(row.get("grade_code") or "").strip()
        pn = pipe_data.PN_CODES.get(code[:1]) if code else None
        if pn is None:
            codes.append("TEST_NO_PN")
        elif p_low > pn + 1e-9:
            codes.append("TEST_LOW_POINT_OVER_PN")

    out["note"] = _note(out, row)
    return out


def evaluate(
    row: Mapping[str, Any],
    options: Mapping[str, Any] | None = None,
    *,
    stress_table: Mapping[str, Mapping[float, float]] | None = None,
) -> dict[str, Any]:
    """按管道页参数跑一次:`selection` 用它把结果摊成行字段。"""
    opts = options or {}
    return test_pressure(
        row,
        medium=str(opts.get("test_medium") or "auto"),
        test_temp_c=_num(opts.get("test_temp_c")),
        options=opts,
        material_code=row.get("material_code"),
        stress_table=stress_table,
    )


def _note(res: dict[str, Any], row: Mapping[str, Any]) -> str:
    """一句话结论:进「校核备注」列与页面 tooltip,按轻重排,分号隔开。"""
    parts: list[str] = []
    p = res["p_test_mpa"]
    if p is not None:
        med = "液压" if res["medium"] == "hydraulic" else "气压"
        head = f"试压 {p:.2f} MPa {med}"
        if res["source"] == "manual":
            head += "（人工指定）"
        elif res["source"] == "vacuum":
            head += "（真空段 8.6.4-9）"
        else:
            factor = pipe_data.TEST_FACTOR[res["medium"]]
            head += f"（{factor:g}×"
            if res["ratio"] and abs(res["ratio"] - 1.0) > 1e-9:
                head += f"，修正 {res['ratio']:.2f}"
            head += "）"
        parts.append(head)
        if res["clamped_by_yield"]:
            parts.append(
                f"屈服控制，由 {res['p_test_unclamped_mpa']:.2f} MPa 降至 {p:.2f} MPa"
                f"（ReL {res['rel_mpa']:g} MPa）"
            )
    if "TEST_THICK_WALL" in res["codes"]:
        parts.append("厚壁管请按 GB/T 150.3 专项校核")
    if "TEST_REL_UNKNOWN" in res["codes"]:
        parts.append("未校核试压应力（8.6.4-5-3），须人工确认")
    if "TEST_PNEUMATIC_TEMP_CORR" in res["codes"]:
        parts.append("气压温度修正为项目保守选择，非标准强制要求")
    if "TEST_LOW_POINT_OVER_PN" in res["codes"] and res["p_low_point_mpa"] is not None:
        parts.append(f"最低点 {res['p_low_point_mpa']:.2f} MPa 超常温 PN，需复核法兰/管件")
    if row.get("high_temp"):
        parts.append("试压后按热态复位支吊架")
    if row.get("low_temp"):
        parts.append("试验介质温度不得低于材料韧性下限（8.6.1-2）")
    return ";".join(parts)
