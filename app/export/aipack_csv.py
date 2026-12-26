"""AI 分析包内 CSV 表与 case.json 摘要构建器(纯函数)。"""

from __future__ import annotations

import csv
import io
import json
import time

from app import component_names as names

from .aipack_common import (
    BALANCE_TEXT,
    CODE_NOTES,
    HEAT_HEADERS,
    PACK_VERSION,
    PUMP_HEADERS,
    SEVERITY_TEXT,
    STATUS_TEXT,
    UNITS,
)


def _csv_bytes(header: list[str], rows: list[list]) -> bytes:
    """UTF-8 带 BOM:Excel 双击打开不乱码,AI 工具也能正常读。"""
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")


def _num(value):
    """CSV 里的数字:None 一律留空,不要把"读不到"写成 0。

    不做四舍五入 —— 撕裂流误差常在 1e-14 量级,`round(1.1e-14, 6)` 会变成 0.0,
    把"数值上已经收敛"写成"误差为零",这是丢信息。
    """
    if value is None:
        return ""
    return value


def _json(value, fallback):
    try:
        return json.loads(value) if value else fallback
    except (TypeError, ValueError):
        return fallback


def _compact(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _metrics_rows(
    case, columns, stage_counts, reasons, codes, tears, blocks, composition
) -> list[list]:
    rows: list[list] = []

    def add(category, item, value="", unit="", note=""):
        rows.append([category, item, value, unit, note])

    severity = case["severity"] or ""
    add("概览", "模型文件", case["model_name"] or "", "", case["model_path"] or "")
    add("概览", "工况编号", case["id"], "", "本机工况库里的 id")
    add("概览", "采集时间", case["read_at"] or "", "", "从 Aspen 读数的时刻")
    add("概览", "Aspen 版本", case["aspen_version"] or "", "", "运行状态页的 VERNO")
    add("概览", "运行 ID", case["run_id"] or "", "", "Aspen 本次运行的编号")
    add("概览", "运行时间", case["run_date"] or "", "", "Aspen 记录的上次运行时刻")
    add("概览", "运行用户", case["run_user"] or "", "", "")
    add("概览", "流股数", _num(case["stream_count"]), "条", "")
    add("概览", "设备数", _num(case["block_count"]), "个", "")
    add("概览", "塔数", len(columns), "座", "有逐板剖面的 RadFrac/Absorber")
    add("概览", "读取耗时", _num(case["elapsed_sec"]), "s", "本程序从 Aspen 读一遍的耗时")
    add("概览", "撕裂流条数", len(tears), "条", "闭环回路的撕裂流,误差见下")
    add(
        "概览",
        "已读组成的流股数",
        len(composition["streams"]),
        "条",
        "组成按需读,不是全量;见 composition.csv",
    )
    add(
        "概览",
        "收敛判定",
        SEVERITY_TEXT.get(severity, severity),
        "",
        "ok=收敛 / warning=有告警 / error=有错误",
    )
    add(
        "概览",
        "能否用于统计对比",
        "是" if case["converged"] else "否",
        "",
        "只有无报错的工况才建议做定量对比或优化判断",
    )

    for key, note in CODE_NOTES.items():
        if key in codes:
            add("状态码", key, _num(codes.get(key)), "", note)

    for n, reason in enumerate(reasons, 1):
        add("判定理由", f"第 {n} 条", reason, "", "")

    # 焓平衡自检:ΔH = Σ出 − Σ入(流股能量流),对设备热负荷 / 功率
    counts = {"ok": 0, "bad": 0, "no_data": 0, "skip": 0}
    for b in blocks:
        state = b["balance_state"]
        if state in counts:
            counts[state] += 1
    checked = counts["ok"] + counts["bad"]
    add(
        "焓平衡",
        "参与校验台数",
        checked,
        "台",
        "塔 / 反应器按约定不校验;缺数据 / 缺参照值的记「无法校验」",
    )
    add("焓平衡", "通过", counts["ok"], "台", "|ΔH − 参照| 在容差内(热负荷 1% 或 0.5 kW 取大)")
    add("焓平衡", "超差", counts["bad"], "台", "超出容差,明细见 blocks.csv 的「平衡说明」列")
    add("焓平衡", "无法校验", counts["no_data"], "台", "有流股没有焓值,或缺热负荷 / 轴功率字段")
    add(
        "焓平衡",
        "不校验",
        counts["skip"],
        "台",
        "目前为空:塔按冷凝 + 再沸、反应器按 QCALC 也参与校验了",
    )
    worst = sorted(
        (b for b in blocks if b["balance_state"] == "bad"),
        key=lambda b: -abs((b["dh_kw"] or 0) - (b["ref_kw"] or 0)),
    )[:5]
    for b in worst:
        add("焓平衡-超差", b["name"], f"ΔH {b['dh_kw']:.2f} kW", "kW", b["balance_note"] or "")

    # 报错/告警模块逐条列原文(Aspen 的 BLKMSG 是唯一可得的准确原因)
    for b in blocks:
        status = b["status"]
        if status in (1, 2):
            add(
                "异常模块",
                b["name"],
                STATUS_TEXT.get(status, status),
                "",
                f"{b['type'] or '-'} · BLKMSG = {b['message'] or '(空)'}",
            )

    for tear in tears:
        add(
            "撕裂流",
            tear.get("stream") or "",
            _num(tear.get("error")),
            "",
            f"{tear.get('variable') or ''} · 容差 {tear.get('tolerance')}",
        )

    gaps = _json(case["unit_gaps_json"], {}) if "unit_gaps_json" in case else {}
    add(
        "数据质量",
        "单位不认识而留空的字段数",
        gaps.get("count") or 0,
        "个",
        "这些字段是换算表没覆盖,不是模型没结果:" + ("、".join(gaps.get("units") or []) or "无"),
    )

    add(
        "数据规模",
        "塔剖面级数合计",
        sum(stage_counts),
        "级",
        "、".join(f"{c['block']}({c['stage_count']})" for c in columns) or "无",
    )
    return rows


def _streams_csv(streams) -> bytes:
    rows = []
    for s in streams:
        raw = _json(s["raw_json"], {})
        rows.append(
            [
                s["name"],
                _num(s["temperature_c"]),
                _num(s["pressure_bar"]),
                _num(s["mass_flow_kgh"]),
                _num(s["mole_flow_kmolh"]),
                _num(s["vap_frac"]),
                _num(s["vol_flow_m3h"]),
                _num(s["enthalpy_kjkg"]),
                _num(s["enthalpy_kjkmol"]),
                _num(s["enthalpy_flow_kw"]),
                _compact(raw),
            ]
        )
    return _csv_bytes(
        [
            "流股",
            "温度℃",
            "压力bar",
            "质量流量kg/h",
            "摩尔流量kmol/h",
            "汽化率",
            "体积流量m³/h",
            "质量焓kJ/kg",
            "摩尔焓kJ/kmol",
            "能量流kW",
            "原始数据(JSON:字段→值+单位)",
        ],
        rows,
    )


def _connections_csv(connections) -> bytes:
    rows = []
    for c in connections:
        rows.append(
            [
                c["block"],
                "进" if c["direction"] == "in" else "出",
                c["stream"],
                c["side"] or "",
                c["port"] or "",
                _num(c["stage"]),
                c["source"] or "",
            ]
        )
    return _csv_bytes(
        ["设备", "方向", "流股", "分侧", "端口", "进料板", "来源"],
        rows,
    )


def _blocks_csv(blocks) -> bytes:
    rows = []
    for b in blocks:
        raw = _json(b["raw_json"], {})
        rows.append(
            [
                b["name"],
                b["type"] or "",
                _num(b["status"]),
                STATUS_TEXT.get(b["status"], ""),
                _num(b["duty_kw"]),
                _num(b["power_kw"]),
                _num(b["area_m2"]),
                _num(b["nstage"]),
                _num(b["top_temp_c"]),
                _num(b["bottom_temp_c"]),
                _num(b["dh_kw"]),
                _num(b["ref_kw"]),
                BALANCE_TEXT.get(b["balance_state"], ""),
                b["balance_note"] or "",
                b["message"] or "",
                _compact(raw),
            ]
        )
    return _csv_bytes(
        [
            "设备",
            "类型",
            "状态码",
            "状态",
            "热负荷kW",
            "功率kW",
            "换热面积m²",
            "理论级数",
            "顶温℃",
            "底温℃",
            "ΔH kW",
            "参照kW",
            "焓平衡",
            "平衡说明",
            "提示原文(BLKMSG)",
            "原始数据(JSON)",
        ],
        rows,
    )


def _profiles_csv(stages_by_block) -> bytes:
    rows = []
    for block, stages in stages_by_block.items():
        for st in stages:
            rows.append(
                [
                    block,
                    st["stage"],
                    _num(st["temperature_c"]),
                    _num(st["pressure_bar"]),
                    _num(st["liq_flow"]),
                    _num(st["vap_flow"]),
                    _num(st["duty_kw"]),
                ]
            )
    return _csv_bytes(
        ["塔", "级", "温度℃", "压力bar", "液流量(模型单位)", "气流量(模型单位)", "热负荷kW"],
        rows,
    )


def _composition_csv(rows, cas_map: dict[str, str] | None = None) -> bytes:
    """组成明细。组分列一律用 CAS 号(跨模型对齐靠它),读不到 CAS 才退回 Aspen 原名。

    Word / Excel 两个出口刻意保持 Aspen 原名(见 docs/pump-selection-plan.md),
    只有 AI 包用 CAS —— 给程序和模型读的东西,标识要稳定,中文名反而会变。
    """
    cas_map = cas_map or {}
    out = []
    for r in rows:
        out.append(
            [
                r["stream"],
                names.cas_or_name(cas_map.get(r["component"]), r["component"]),
                _num(r["x_liq"]),
                _num(r["y_vap"]),
            ]
        )
    return _csv_bytes(
        ["流股", "组分(CAS/原名)", "液相摩尔分数x", "气相摩尔分数y"],
        out,
    )


def _pump_blocks(blocks) -> list:
    """只挑 Pump 块。类型名大小写不保证,统一转小写比。"""
    from app.design import block_family

    # 位号 K 开头的透平在 Aspen 里也是 Pump 类型,不能算泵(见 block_family 注释)
    return [b for b in blocks if block_family.family_of_block(b) == "pump"]


def has_pumps(blocks) -> bool:
    return bool(_pump_blocks(blocks))


def _line_cells(lines: dict | None, side: str) -> tuple:
    line = (lines or {}).get(side) or {}
    return (line.get("dn"), _num(line.get("hf_m")))


def _pumps_csv(pumps, lines_by_block: dict | None = None) -> bytes:
    """泵参数(只有 Pump 块)。

    两个值必须标清楚是**算的**,不能让读包的 AI 当成 Aspen 实测:
      * 建议电机kW = **设计扬程口径**的 ρ·Q·H_设计·g/(3.6×10⁶·η) 为基准,
        两侧管段齐全且非两相时优先用它;否则回退 Aspen 轴功率
        (BRAKE_POWER;ELEC_POWER 回退时先 ×0.95 折回轴功率);
        基准功率再 ÷ 传动效率 × **分段裕量**(<22 kW 1.25;22–55 kW 1.15;>55 kW 1.10);
      * NPSHa m  = (进口压力 − p_v)×10⁵ ÷ (ρ·g),**只在有 p_v 时才有值**;
      * NPSHa修正 m = 进口基准值 − ΔZ_吸 − Σhf_吸,三态判据用它;
      * 吸入/排出 DN 与 Σhf 来自与管道页共享的管段记录。
    空 = 没算,不是"不会汽蚀"。
    """
    from app.design import pump as pump_rules

    lines_by_block = lines_by_block or {}
    rows = []
    for b in pumps:
        npsh = pump_rules.npsh_available_m(
            b["p_in_bar"], b["pv_bar"], b["rho_kgm3"], b["pump_vap_frac"]
        )
        lines = lines_by_block.get(b["name"]) or {}
        npsh_corrected = (lines.get("npsh") or {}).get("corrected_m")
        hf_total = (lines.get("totals") or {}).get("hf_m")
        motor = (lines.get("totals") or {}).get("motor") or {}
        suction = _line_cells(lines, "suction")
        discharge = _line_cells(lines, "discharge")
        warns = (lines.get("totals") or {}).get("warnings") or []
        message = "；".join(x for x in [b["message"], *warns] if x)
        rows.append(
            [
                b["name"],
                STATUS_TEXT.get(b["status"], ""),
                _num(b["flow_m3h"]),
                _num(b["head_m"]),
                _num(None if b["pump_eff"] is None else round(b["pump_eff"] * 100, 1)),
                _num(b["power_kw"]),
                _num(motor.get("kw") if motor else b["motor_kw"]),
                (motor.get("power_source") or "") if motor else "Aspen轴功率（历史建议值）",
                _num(b["p_in_bar"]),
                _num(b["p_out_bar"]),
                _num(b["dp_bar"]),
                _num(b["rho_kgm3"]),
                _num(b["mu_cp"]),
                _num(b["pump_vap_frac"]),
                _num(b["pv_bar"]),
                _num(npsh),
                _num(npsh_corrected),
                suction[0],
                suction[1],
                discharge[0],
                discharge[1],
                _num(hf_total),
                message,
            ]
        )
    return _csv_bytes(PUMP_HEADERS, rows)


def _heat_csv(rows: list[dict]) -> bytes:
    """换热器 L1 结果 → CSV;空值是空串,不是 0,也不是 `—`。"""
    out = []
    for row in rows:
        case = row.get("case") or {}
        stored = row.get("design_row") or {}
        selection = row.get("selection") or {}
        code = row.get("model_code") or {}
        area = case.get("area") or {}
        u = case.get("u") or {}
        lmtd = case.get("lmtd") or {}
        hot = case.get("hot") or {}
        cold = case.get("cold") or {}
        utility = case.get("utility") or {}
        design = case.get("design") or {}
        length_mm = stored.get("geom_tube_length_mm")
        out.append(
            [
                row.get("block"),
                row.get("type"),
                selection.get("service_name"),
                code.get("code") or code.get("code_partial"),
                stored.get("area_nominal_m2"),
                area.get("used_m2"),
                area.get("required_m2"),
                area.get("source"),
                stored.get("geom_tube_count"),
                length_mm / 1000 if isinstance(length_mm, (int, float)) else None,
                stored.get("geom_tube_od_mm"),
                stored.get("geom_tube_passes"),
                stored.get("geom_shell_id_mm"),
                selection.get("shell_material"),
                selection.get("tube_material"),
                selection.get("qty") or 1,
                selection.get("std_code"),
                u.get("back_calc_wm2k"),
                u.get("aspen_wm2k"),
                u.get("source"),
                utility.get("source"),
                utility.get("t_in_c"),
                utility.get("t_out_c"),
                case.get("tube_fluid"),
                (design.get("tube") or {}).get("p_design_bar"),
                (design.get("shell") or {}).get("p_design_bar"),
                (design.get("tube") or {}).get("t_design_c"),
                (design.get("shell") or {}).get("t_design_c"),
                (case.get("fouling") or {}).get("tube"),
                (case.get("fouling") or {}).get("shell"),
                lmtd.get("self_c"),
                lmtd.get("aspen_c"),
                lmtd.get("f"),
                case.get("verdict"),
                "/".join(str(m) for m in code.get("missing") or []),
                "; ".join(str(b) for b in case.get("blockers") or []),
                "; ".join(str(w) for w in case.get("warnings") or []),
                f"面积 {area.get('source') or 'none'};公用工程 {utility.get('source') or 'none'};"
                f"U {u.get('source') or 'none'};LMTD {lmtd.get('source') or 'none'};"
                f"热侧 {hot.get('t_in_c')}->{hot.get('t_out_c')} ℃;"
                f"冷侧 {cold.get('t_in_c')}->{cold.get('t_out_c')} ℃",
            ]
        )
    return _csv_bytes(HEAT_HEADERS, out)


def _case_json(
    case,
    columns,
    stage_counts,
    reasons,
    codes,
    tears,
    blocks,
    composition,
    connections,
    has_pipe: bool = False,
    has_heat: bool = False,
) -> bytes:
    files = {
        "README.md": "说明书 + 数据字典(先读这个)",
        "metrics.csv": "精简指标:概览 / 状态码 / 异常清单",
        "streams.csv": "流股完整数据(已归一单位)",
        "blocks.csv": "设备完整数据 + 模块状态",
        "case.json": "本文件:机器可读元数据",
    }
    if columns:
        files["column_profiles.csv"] = "塔逐板剖面"
    if has_pumps(blocks):
        files["pumps.csv"] = "泵参数(流量/扬程/效率/电机/p_v/NPSHa;标注哪几个是算的)"
        files["pump_prompt.md"] = (
            "泵选型的提示词(配合 pumps.csv 一起给 AI;与工具里「复制选泵提示词」同源)"
        )
    if connections:
        files["connections.csv"] = "设备 ↔ 流股连接关系(拓扑)"
    if composition["rows"]:
        files["composition.csv"] = "已读流股的逐组分摩尔分数"
    if has_pipe:
        files["pipe_schedule.csv"] = "管路选型(实时算,不写库;校验码见「校验码」列)"
    if has_heat:
        files["heat_exchangers.csv"] = "换热器 L1 结果(面积/公用工程/U/LMTD 均带来源;空值=未取得)"
        files["hx_prompt.md"] = "换热器选型提示词(配合 heat_exchangers.csv 一起给 AI)"

    payload = {
        "generator": "Casebook",
        "pack_version": PACK_VERSION,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "units": UNITS,
        "files": files,
        "case": {
            "id": case["id"],
            "model_name": case["model_name"],
            "model_path": case["model_path"],
            "read_at": case["read_at"],
            "aspen_version": case["aspen_version"],
            "run_id": case["run_id"],
            "run_date": case["run_date"],
            "run_user": case["run_user"],
            "stream_count": case["stream_count"],
            "block_count": case["block_count"],
            "connection_count": len(connections),
            "balance": {
                state: sum(1 for b in blocks if b["balance_state"] == state)
                for state in ("ok", "bad", "no_data", "skip")
            },
            "elapsed_sec": case["elapsed_sec"],
        },
        "convergence": {
            "severity": case["severity"],
            "severity_text": SEVERITY_TEXT.get(case["severity"] or "", ""),
            "converged": bool(case["converged"]),
            "usable_for_comparison": bool(case["converged"]),
            "reasons": reasons,
            "codes": codes,
            "code_notes": CODE_NOTES,
            "tears": tears,
            "block_errors": [b["name"] for b in blocks if b["status"] == 1],
            "block_warnings": [b["name"] for b in blocks if b["status"] == 2],
            "errtxt": case["errtxt"] or "",
        },
        "columns": [{"block": c["block"], "stage_count": c["stage_count"]} for c in columns],
        "composition": {
            "streams": composition["streams"],
            "components": composition["components"],
            "file": "composition.csv" if composition["rows"] else None,
            "note": "组成按需读取:只包含在网页上点开过的流股,不是全量",
        },
        "notes": [
            "空值表示该模型里没有这个字段/读不到,不等于 0",
            "数值已换算到固定单位,原始值与原始单位保留在「原始数据」列",
            "本包只陈述事实,不含任何修复或调参建议",
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def _pipe_result(streams, blocks, connections, runs=None):
    """管路选型结果;标准表没录全时返回 (None, None),不硬造数据。

    人工 `pipe_run` 覆盖在 validate 之前合并,AI 包与页面、Excel、Word 同口径。
    """
    from app.design import pipe as pipe_calc

    try:
        res = pipe_calc.build(
            [dict(s) for s in streams], [dict(b) for b in blocks], [dict(c) for c in connections]
        )
    except pipe_calc.TablesNotReady:
        return None, None
    except Exception:  # 选型出问题不该拖垮整个分析包
        return None, None
    res["rows"] = pipe_calc.apply_pipe_run_overrides(res["rows"], runs)
    return res, pipe_calc.validate(res["rows"])


def _pipe_csv(rows, checks) -> bytes:
    """管路选型表:一行一条流股,校验码写在一列里。"""
    from app.design import pipe as pipe_calc

    hit: dict[str, list[str]] = {}
    for f in checks["findings"]:
        hit.setdefault(f["stream"], []).append(f["code"])
    header = [
        "流股",
        "相态",
        "介质代号",
        "体积流量_m3h",
        "公称直径",
        "外径_mm",
        "壁厚_mm",
        "管材",
        "等级号",
        "设计压力_MPa",
        "设计温度_C",
        "许用应力_MPa",
        "计算壁厚_mm",
        "所需壁厚_mm",
        "最小壁厚_mm",
        "壁厚按下限",
        "实际流速_ms",
        "校验码",
        "备注",
    ]
    body = []
    for r in rows:
        body.append(
            [
                r["stream"],
                r["phase"],
                r["medium_code"],
                _num(r["vol_flow_m3h"]),
                pipe_calc.pipe_dn_text(r),
                _num(r["od_mm"]),
                _num(r["wall_mm"]),
                r["material"],
                r["grade_code"],
                _num(r["design_pressure_mpa"]),
                _num(r["design_temp_c"]),
                _num(r["stress_mpa"]),
                _num(r["t_calc_mm"]),
                _num(r["t_required_mm"]),
                _num(r.get("min_wall_mm")),
                "是" if r.get("wall_floored") else "",
                _num(r["velocity_ms"]),
                " ".join(hit.get(r["stream"], [])),
                "; ".join(r["warnings"]),
            ]
        )
    return _csv_bytes(header, body)
