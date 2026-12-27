"""L2 五态判定(方案 §7)。**唯一给结论的地方**,几何与水力的数值只作为输入。

五态
----
* `blocked` —— L1 已拦截(相变/温差退化/温度交叉/多股…),L2 不越界重算;
* `unknown` —— 缺关键数据(物性、流量、负荷、ΔTm、U),或非豁免侧压降/允许压降缺失,
               不给通过结论也不进推荐;
* `fail`    —— 简捷计算明确不过(压降超允许、含裕量面积不足、F_T 不成立);
* `reference` —— 算得出但含假设或封顶告警(公用工程预设、污垢未选档、cp 反推、人工几何、
               流速/ Re 超关联式或建议区间等),只能当参考;
* `pass`    —— 全部输入齐备且无假设,非豁免侧压降与含裕量面积都过。**只有这一态能写"简捷通过"**,
               且必须在台账里同时注明"未做 EDR rating"。

为什么把"假设"顶到 reference
--------------------------
用户最容易被"通过"两个字误导。公用工程温度靠预设、ΔTm 直接取 Aspen、几何是人工
覆盖、Re 已掉出关联式适用区 —— 这些"通过"都不成立,所以只要有一条假设,结论就封顶
在 reference —— 这是 §7.3 的硬约束,不是风格选择。

注意 L1 的 `U_ASSUMED` / `U_AUTO` / `F_UNCOVERED` / `AREA_ASSUMED` **不算** L2 的假设:
L2 的 U 由两侧膜系数算出、F_T 由候选自己的程数算出、面积用标准表的 A_std,
沿用 L1 的假设会让带 Aspen 面积的设备永远到不了 pass。
"""

from __future__ import annotations

from . import geometry, params, standards

VERDICT_TEXT = {
    "blocked": "已拦截",
    "unknown": "缺数据",
    "fail": "简捷未通过",
    "reference": "参考",
    "pass": "简捷通过",
}
VERDICT_RANK = {"pass": 0, "reference": 1, "fail": 2, "unknown": 3, "blocked": 4}

#: 这些 L1 警告说明"输入是假设" → 判定封顶 reference。
#: 只收 L2 仍然在用的假设:L2 的 U 由两侧膜系数算出、F_T 由候选自己的程数算出、
#: 面积用标准表的 A_std,所以 `U_ASSUMED` / `U_AUTO` / `F_UNCOVERED` / `AREA_ASSUMED`
#: 不进来 —— 否则带 Aspen 面积的设备在 L2 永远到不了 pass(方案 §7.3 修订)。
#: `TUBE_FLUID_RULE` 保留在清单里:管/壳程分配决定哪侧物性与流量进管程/壳程公式,
#: 规则建议未经确认时结论封顶 reference,在抽屉确认管程侧后方可进入 pass。
ASSUMPTION_WARNINGS = {
    "UTILITY_PRESET",
    "UTILITY_MANUAL",
    "TUBE_FLUID_RULE",
    "DTLM_FROM_ASPEN",
}

NOTE_TEXT = {
    "AREA_SHORT": "标准公称面积小于 L1 需求面积(仅对照:该面积按经验 U 估)",
    "AREA_LARGE": "标准公称面积比需求面积大 30% 以上,偏保守",
    "AREA_NEED": "按本次算出的 U,这条几何的真实需求面积超过了它的公称面积",
    "AREA_TIGHT": "公称面积仅比需求面积大不到 5%:没有裕量,污垢增长后即不足",
    "DP_TUBE": "管程压降超过允许值",
    "DP_SHELL": "壳程压降超过允许值",
    "DP_UNKNOWN": "缺流量/密度/物性,压降算不出",
    "ASSUMED_INPUT": "含假设输入(见 warnings),结论只能是参考",
    "OVERSIZE_PASS": "压降与面积都过,但含假设输入",
    "F_UNDEFINED": "多管程 F_T 无解(R·S ≥ 1 或 S 越界):该程数不成立",
    "F_BELOW_MIN": "多管程 F_T 低于 0.75:温差推动力被程数抵消,不宜采用",
    "LOW_RE": "Re 低于关联式适用下限:膜系数为简捷估计,结论封顶参考",
    "UTILITY_ISOTHERMAL_L2": (
        "公用工程侧为等温相变(饱和蒸汽 / 制冷剂):单相 Dittus-Boelter / Kern 不适用,"
        "该侧膜系数需按冷凝/沸腾关联式由 EDR 计算"
    ),
    "U_BASIS": "缺管内径 / 壁厚:U 未按 d_o/d_i 折算,量级可能偏差 20% 以上",
    "DP_ALLOW_UNKNOWN": "允许压降未确定(缺操作压力或未填允许压降):压降校核未完成",
    "SHELL_PASSES": "壳体非单壳程(E):F_T 与 Kern 壳程关联式仅按单壳程粗算",
    "TUBE_VELOCITY": "管程流速超出建议区间 0.5–1.5 m/s(可能冲蚀或偏流)",
    "H_OUT_OF_RANGE": "膜系数超出 20–20000 W/(m²·K)合理区间:物性或流量可能异常",
    "U_MISMATCH": "反算 U 与几何计算 U 偏差超过 30%:仅作参考",
}

#: 不判 fail、但把「简捷通过」封顶为 reference 的候选告警码
CAP_WARNINGS = (
    "LOW_RE",
    "U_BASIS",
    "TUBE_VELOCITY",
    "H_OUT_OF_RANGE",
    "SHELL_PASSES",
)

#: 面积比阈值:低于这个算不足(仅对照),高于这个算偏保守(方案 §7.2)
AREA_SHORT_RATIO = 0.98
AREA_LARGE_RATIO = 1.30
#: 真实需求面积 / 公称面积 的允许上限:>1.0 就是面积不够,不留 5% 的"负裕量"
AREA_NEED_LIMIT = 1.0
#: 需求面积/公称面积 高于这个 → 提示"没有裕量"
AREA_TIGHT_RATIO = 0.95
#: 多管程 F_T 下限(与 `params.FT_MIN` 同源,判定层单独取一份便于阅读)
FT_MIN = params.FT_MIN


def _num(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _reason(
    notes: list[str],
    reasons: list[dict],
    code: str,
    text: str,
    level: str = "info",
    detail: str = "",
) -> None:
    """记一条判定依据。

    `notes` 是旧口径的纯文本(导出与测试仍在读);`reasons` 带码、等级与实值,
    界面悬停据此分「未通过原因 / 结论封顶 / 其它提示」三段。同一句话只记一次,
    避免管壳两侧都缺同一项时重复。
    """
    if any(item["text"] == text for item in reasons):
        return
    notes.append(text)
    reasons.append({"code": code, "text": text, "level": level, "detail": detail})


def assumptions_for(
    case: dict, side_props: dict | None = None, std_state: str = "ok", geom_source=None
) -> list[str]:
    """列出这台设备身上的"假设输入"。空列表 = 全部实测。"""
    out: list[str] = []
    for code in case.get("warnings") or []:
        if code in ASSUMPTION_WARNINGS and params.WARNING_TEXT.get(code, code) not in out:
            out.append(params.WARNING_TEXT.get(code, code))
    for key, info in (side_props or {}).items():
        sources = (info or {}).get("source") or {}
        if sources.get("cp") == "derived":
            label = f"{key} 侧 cp 由 Q/(m·ΔT) 反推"
            if label not in out:
                out.append(label)
        if sources.get("cp") == "utility_dh":
            label = "公用工程 cp 由实测 Δh/ΔT 反推"
            if label not in out:
                out.append(label)
        if sources.get("cp") == "builtin" or sources.get("k") == "builtin":
            label = "公用工程 λ/μ 取自内置水物性表(按温度插值)"
            if label not in out:
                out.append(label)
    if any((info or {}).get("condensing") for info in (side_props or {}).values()):
        label = "蒸汽侧膜系数按 Nusselt 冷凝估算(壁温取工艺侧平均温度)"
        if label not in out:
            out.append(label)
    if std_state in ("partial", "missing", "invalid"):
        out.append("标准表不是完整 ok 状态")
    if geom_source == "manual":
        out.append("几何为人工覆盖")
    if "fouling" in case:
        f = case.get("fouling") or {}
        if f.get("tube") is None or f.get("shell") is None:
            label = "管/壳程污垢热阻未选档:当前按未计污垢估算,选定污垢档后方可判简捷通过"
            if label not in out:
                out.append(label)
    sides = case.get("sides") or {}
    for key in ("hot", "cold", "process"):
        side = sides.get(key)
        if side and (side.get("vap_in") is None or side.get("vap_out") is None):
            label = f"{key} 侧汽化率未取得:按单相估算膜系数"
            if label not in out:
                out.append(label)
    return out


def judge(
    case: dict,
    cand: dict,
    assumptions: list[str] | None = None,
    case_blocked: bool | None = None,
) -> dict:
    """判一条候选。返回 {verdict, notes, reasons, checks, warnings}。

    `notes` 是纯文本(导出/测试在用);`reasons` 同源但带码、等级与实值,
    界面悬停按「未通过原因 / 结论封顶 / 其它提示」分段展示。
    `case_blocked` 缺省看 `case["verdict"] == "blocked"` —— L2 遇到 L1 拦截就不重算。
    """
    checks: dict = {}
    notes: list[str] = []
    reasons: list[dict] = []
    warnings: list[str] = list(cand.get("warnings") or [])
    warnings.extend((cand.get("tube") or {}).get("warnings") or [])
    warnings.extend((cand.get("shell") or {}).get("warnings") or [])

    blocked = (case.get("verdict") == "blocked") if case_blocked is None else case_blocked
    if blocked:
        text = "L1 已拦截,不做 L2 几何判定"
        return {
            "verdict": "blocked",
            "text": VERDICT_TEXT["blocked"],
            "notes": [text],
            "reasons": [{"code": "L1_BLOCKED", "text": text, "level": "block", "detail": ""}],
            "checks": checks,
            "warnings": [],
        }

    if _num(case.get("duty_kw")) is None:
        return _unknown("缺热负荷", checks, warnings)
    dt = _num((case.get("lmtd") or {}).get("used_c"))
    if dt is None:
        return _unknown("缺有效平均温差 ΔTm", checks, warnings)

    # 公用工程侧等温相变:单相式一律不套,直接给"转 EDR"的结论(不算 unknown 之外的态)
    if cand.get("l2_limit") == "UTILITY_ISOTHERMAL":
        warnings.append("UTILITY_ISOTHERMAL")
        text = NOTE_TEXT["UTILITY_ISOTHERMAL_L2"]
        return {
            "verdict": "unknown",
            "text": VERDICT_TEXT["unknown"],
            "notes": [text],
            "reasons": [
                {"code": "UTILITY_ISOTHERMAL", "text": text, "level": "unknown", "detail": ""}
            ],
            "checks": checks,
            "warnings": list(dict.fromkeys(warnings)),
        }

    tube = cand.get("tube") or {}
    shell = cand.get("shell") or {}
    h_t = _num(tube.get("h_wm2k"))
    h_s = _num(shell.get("h_wm2k"))
    if h_t is None or h_s is None:
        missing = [f"管程 {m}" for m in (tube.get("missing") or [])] + [
            f"壳程 {m}" for m in (shell.get("missing") or [])
        ]
        return _unknown(
            "缺" + "、".join(dict.fromkeys(missing)) if missing else "缺膜系数", checks, warnings
        )
    if not _num(cand.get("u_dirty_wm2k")):
        return _unknown("U 算不出", checks, warnings)

    # 多管程温差修正:单程 F=1(逆流即精确),不进这条判据
    passes = int(_num(cand.get("tube_passes")) or 1)
    f_t = _num(cand.get("f_t"))
    checks["tube_passes"] = passes
    checks["f_t"] = f_t
    f_bad = None
    if passes > 1:
        if f_t is None:
            _reason(
                notes,
                reasons,
                "F_UNDEFINED",
                NOTE_TEXT["F_UNDEFINED"],
                "fail",
                f"{passes} 管程,F_T 无解",
            )
            f_bad = "F_UNDEFINED"
        elif f_t < FT_MIN:
            _reason(
                notes,
                reasons,
                "F_BELOW_MIN",
                NOTE_TEXT["F_BELOW_MIN"],
                "fail",
                f"F_T = {f_t:.2f}(下限 {FT_MIN:.2f})",
            )
            f_bad = "F_BELOW_MIN"
        if f_bad:
            warnings.append(f_bad)

    # 压降:简捷冷凝估算侧(dp_bar=None)由冷凝假设封顶 reference,豁免硬压降值;
    # 其余侧压降值或允许压降缺失都算「校核未完成」,不能给 pass / 推荐。
    allow_t = _num(((case.get("design") or {}).get("tube") or {}).get("dp_allow_bar"))
    allow_s = _num(((case.get("design") or {}).get("shell") or {}).get("dp_allow_bar"))
    dp_t = _num(tube.get("dp_bar"))
    dp_s = _num(shell.get("dp_bar"))
    cond_t = bool(tube.get("condensing")) or tube.get("nusselt_regime") == "condensing"
    cond_s = bool(shell.get("condensing")) or shell.get("nusselt_regime") == "condensing"
    checks["dp_tube"] = _ratio_check(
        dp_t, allow_t, "DP_TUBE", notes, reasons, exempt=cond_t, label="管程"
    )
    checks["dp_shell"] = _ratio_check(
        dp_s, allow_s, "DP_SHELL", notes, reasons, exempt=cond_s, label="壳程"
    )

    # 面积:A_std vs A_need(本条几何的真实需求面积)为准;A_req 只作对照。
    # 不能用 L1 经验 U 估出的 A_req 去否决 L2 按物性算出的结果。
    a_std = _num(cand.get("area_std_m2"))
    a_req = _num(cand.get("area_req_m2"))
    ratio = _num(cand.get("area_ratio"))
    checks["area_ratio"] = ratio
    if a_std and a_req and ratio is not None:
        if ratio < AREA_SHORT_RATIO:
            _reason(
                notes,
                reasons,
                "AREA_SHORT",
                NOTE_TEXT["AREA_SHORT"],
                "info",
                f"A_std / A_req = {ratio:.2f}",
            )
        elif ratio > AREA_LARGE_RATIO:
            _reason(
                notes,
                reasons,
                "AREA_LARGE",
                NOTE_TEXT["AREA_LARGE"],
                "info",
                f"A_std / A_req = {ratio:.2f}",
            )
            warnings.append("AREA_LARGE")
    need_ratio = _num(cand.get("area_need_ratio"))
    checks["area_need_ratio"] = need_ratio
    area_short = False
    if need_ratio is not None:
        a_need = _num(cand.get("area_needed_m2"))
        detail = (
            f"需求 {a_need:.1f} m² / 公称 {a_std:.1f} m²({need_ratio:.2f}×)"
            if a_need and a_std
            else f"需求 / 公称 = {need_ratio:.2f}"
        )
        if need_ratio > AREA_NEED_LIMIT:
            _reason(notes, reasons, "AREA_NEED", NOTE_TEXT["AREA_NEED"], "fail", detail)
            area_short = True
        elif need_ratio > AREA_TIGHT_RATIO:
            _reason(notes, reasons, "AREA_TIGHT", NOTE_TEXT["AREA_TIGHT"], "info", detail)

    # U 自洽:反算 U 与几何算的 U 差异过大只告警(可能 U 来自经验值)
    u_back = _num((case.get("u") or {}).get("back_calc_wm2k"))
    u_dirty = _num(cand.get("u_dirty_wm2k"))
    if u_back and u_dirty and abs(u_dirty - u_back) / u_back > geometry.U_SELF_CONSISTENCY:
        warnings.append("U_MISMATCH")

    # 接管:只提示未核算
    for key in ("tube_in", "shell_in"):
        nz = (cand.get("nozzle") or {}).get(key) or {}
        if nz and nz.get("dn_mm"):
            warnings.append("NOZZLE_ESTIMATED")
            break

    warnings = list(dict.fromkeys(warnings))

    if checks["dp_tube"].get("over") or checks["dp_shell"].get("over") or area_short or f_bad:
        return {
            "verdict": "fail",
            "text": VERDICT_TEXT["fail"],
            "notes": notes,
            "reasons": reasons,
            "checks": checks,
            "warnings": warnings,
        }

    dp_incomplete = any(
        not exempt and (value is None or allow is None or allow <= 0)
        for exempt, value, allow in (
            (cond_t, dp_t, allow_t),
            (cond_s, dp_s, allow_s),
        )
    )
    if need_ratio is None or dp_incomplete:
        _reason(
            notes,
            reasons,
            "L2_CHECK_INCOMPLETE",
            "压降或需求面积校核未完成,不给通过结论",
            "unknown",
        )
        return {
            "verdict": "unknown",
            "text": VERDICT_TEXT["unknown"],
            "notes": notes,
            "reasons": reasons,
            "checks": checks,
            "warnings": list(dict.fromkeys(warnings)),
        }

    # 关联式超范围 / 流速区间外 / U 未折算:算得出但只能当参考
    caps = [code for code in CAP_WARNINGS if code in warnings]
    if assumptions or caps:
        for code in caps:
            _reason(notes, reasons, code, NOTE_TEXT.get(code, code), "cap")
        if assumptions:
            _reason(notes, reasons, "ASSUMED_INPUT", NOTE_TEXT["ASSUMED_INPUT"], "cap")
        return {
            "verdict": "reference",
            "text": VERDICT_TEXT["reference"],
            "notes": notes,
            "reasons": reasons,
            "checks": checks,
            "warnings": warnings,
        }

    _reason(notes, reasons, "PASS", "简捷通过,未做 EDR rating", "ok")
    return {
        "verdict": "pass",
        "text": VERDICT_TEXT["pass"],
        "notes": notes,
        "reasons": reasons,
        "checks": checks,
        "warnings": warnings,
    }


def _unknown(reason: str, checks: dict, warnings: list[str]) -> dict:
    return {
        "verdict": "unknown",
        "text": VERDICT_TEXT["unknown"],
        "notes": [reason],
        "reasons": [{"code": "UNKNOWN", "text": reason, "level": "unknown", "detail": ""}],
        "checks": checks,
        "warnings": list(dict.fromkeys(warnings)),
    }


def _ratio_check(
    value,
    allow,
    code: str,
    notes: list[str],
    reasons: list[dict],
    *,
    exempt: bool = False,
    label: str = "",
) -> dict:
    """压降检查:{value, allow, ratio, over, exempt}。非豁免侧缺值记 unknown 原因。"""
    v, a = _num(value), _num(allow)
    if exempt:
        return {"value": v, "allow": a, "ratio": None, "over": None, "exempt": True}
    if v is None:
        _reason(
            notes, reasons, "DP_UNKNOWN", f"{label}压降未算出:{NOTE_TEXT['DP_UNKNOWN']}", "unknown"
        )
        return {"value": v, "allow": a, "ratio": None, "over": None, "exempt": False}
    if a is None or a <= 0:
        _reason(
            notes,
            reasons,
            "DP_ALLOW_UNKNOWN",
            f"{label}{NOTE_TEXT['DP_ALLOW_UNKNOWN']}",
            "unknown",
        )
        return {"value": v, "allow": a, "ratio": None, "over": None, "exempt": False}
    ratio = v / a
    if ratio > 1.0:
        _reason(
            notes,
            reasons,
            code,
            NOTE_TEXT[code],
            "fail",
            f"{v:.2f} bar / 允许 {a:.2f} bar({ratio:.2f}×)",
        )
    return {"value": v, "allow": a, "ratio": round(ratio, 3), "over": ratio > 1.0, "exempt": False}


def select(
    case: dict,
    candidates: list[dict],
    side_props: dict | None = None,
    std_state: str = "ok",
    geom_source=None,
    limit: int | None = 8,
    selected_key: str | None = None,
    assumptions: list[str] | None = None,
) -> dict:
    """给全部候选判一遍,按「判定优先 → 面积需求比最接近 1」排序后再截断返回条数。

    `counts` 与 `overall` 统计全部判定过的候选(不受 `limit` 截断影响);
    `selected_key` 为人工已采用的标准行键,单独随 `selected` 返回,不篡改自动推荐。
    """
    if assumptions is None:
        assumptions = assumptions_for(case, side_props, std_state, geom_source)
    judged = []
    for cand in candidates:
        verdict = judge(case, cand, assumptions)
        item = dict(cand)
        item["verdict"] = verdict["verdict"]
        item["verdict_text"] = verdict["text"]
        item["notes"] = verdict["notes"]
        item["reasons"] = verdict["reasons"]
        item["checks"] = verdict["checks"]
        item["warnings"] = verdict["warnings"]
        judged.append(item)

    judged.sort(
        key=lambda c: (
            VERDICT_RANK.get(c["verdict"], 9),
            geometry._closeness_key(c),
        )
    )
    kept = judged[:limit] if limit is not None else judged
    recommended = next((c for c in judged if c["verdict"] in ("pass", "reference")), None)
    selected = next(
        (c for c in judged if selected_key and c.get("std_row_key") == selected_key), None
    )
    if selected is not None:
        selected = dict(selected, selected=True)
    counts = {}
    for item in judged:
        counts[item["verdict"]] = counts.get(item["verdict"], 0) + 1
    overall = _overall(case, judged, assumptions)

    return {
        "candidates": kept,
        "recommended_key": recommended.get("std_row_key") if recommended else None,
        "recommended": recommended,
        "selected_key": selected_key if selected is not None else None,
        "selected": selected,
        "assumptions": assumptions,
        "counts": counts,
        "total_judged": len(judged),
        "verdict": overall,
        "verdict_text": VERDICT_TEXT[overall],
    }


def _overall(case: dict, kept: list[dict], assumptions: list[str]) -> str:
    """设备级结论:取候选里最好的那一态(仍受 L1 与假设封顶)。"""
    if case.get("verdict") == "blocked":
        return "blocked"
    if not kept:
        return "unknown"
    best = min(kept, key=lambda c: VERDICT_RANK.get(c["verdict"], 9))
    if best["verdict"] == "pass" and assumptions:
        return "reference"
    return best["verdict"]


def evaluate(
    case: dict,
    side_props: dict | None = None,
    stored: dict | None = None,
    snap: standards.Snapshot | None = None,
    limit: int = 8,
) -> dict:
    """一步到位:L1 case → 几何候选 + 五态判定 + 人工覆盖对照。

    API 的详情页与 xlsx 导出共用这一份 —— 页面看到的与导出的一定一致。
    `stored` 是 `hx_design` 的一行,用于取人工覆盖的几何与 `geom_source`。
    """
    stored = stored or {}
    # 先对全部符合组合表的行做 L2 计算与判定,再按推荐顺序截断前 limit 条。
    geo = geometry.candidates(case, side_props, snap, limit=None)
    state = (snap or standards.snapshot()).state
    geom_source = stored.get("geom_source")
    base_assumptions = assumptions_for(case, side_props, state, geom_source=None)
    shell_code = str(stored.get("shell_code") or "E").upper()
    selected_std_key = (
        stored.get("std_row_key")
        if geom_source == "standard" and stored.get("geom_tube_od_mm")
        else None
    )
    judged = select(
        case,
        geo.get("candidates") or [],
        side_props,
        std_state=state,
        geom_source=None,
        limit=limit,
        selected_key=selected_std_key,
        assumptions=base_assumptions,
    )
    # 若已选标准行落在前 limit 之外,也保留在展示列表首位附近的 selected 字段中。
    selected = judged.get("selected")
    geo.update(judged)
    geo["shell_code"] = shell_code
    if shell_code != "E" and selected is not None:
        selected = dict(selected, shell_passes_supported=False)

    manual = None
    manual_assumptions = list(base_assumptions)
    if stored.get("geom_source") == "manual":
        geom = {k[5:]: v for k, v in stored.items() if k.startswith("geom_")}
        geom["area_nominal_m2"] = stored.get("area_nominal_m2")
        manual = geometry.manual_candidate(case, geom, side_props)
        if manual:
            if shell_code != "E":
                manual["shell_passes_supported"] = False
            else:
                manual["shell_passes_supported"] = True
            manual["geom_source"] = "manual"
            if "几何为人工覆盖" not in manual_assumptions:
                manual_assumptions.append("几何为人工覆盖")
            verdict = judge(case, manual, manual_assumptions)
            # 与 select() 里标准候选的键结构保持一致(judge 文本键是 text 而非 verdict_text)
            manual["verdict"] = verdict["verdict"]
            manual["verdict_text"] = verdict["text"]
            manual["notes"] = verdict["notes"]
            manual["reasons"] = verdict["reasons"]
            manual["checks"] = verdict["checks"]
            manual["warnings"] = verdict["warnings"]
            manual["std_row_key"] = None
            manual["selected"] = True
            manual["assumptions"] = manual_assumptions
    geo["manual"] = manual

    # 设备级结论:已选几何(人工或采用的标准行)优先;未选几何时取全量候选最佳态。
    if manual is not None and manual.get("verdict"):
        geo["selected"] = manual
        geo["selected_key"] = manual.get("std_row_key")
        geo["verdict"] = manual["verdict"]
        geo["verdict_text"] = manual["verdict_text"]
        geo["assumptions"] = manual.get("assumptions") or manual_assumptions
    elif selected is not None:
        geo["verdict"] = selected["verdict"]
        geo["verdict_text"] = selected["verdict_text"]
    return geo


def describe(case: dict, result: dict) -> str:
    """一句话结论(台账/导出共用)。"""
    text = f"{result.get('verdict_text') or VERDICT_TEXT['unknown']}("
    key = result.get("recommended_key")
    if key:
        text += f"推荐 {key}"
    else:
        text += "无推荐规格"
    if result.get("std_skipped"):
        text += ",未加载标准表"
    return text + ")"
