"""泵选型三出口共用取数组装(分类 Excel、整本 Excel、AI 包 pumps.csv)。

数值与泵抽屉都经 `pump_selection.compute_view(block, saved, lines)` 实时算出;
人工台账字段(型号、台数、材质、配套电机、NPSHᵣ、余量、备注)只读库回显,
不让 Excel 与页面各算一套 NPSH 或漏掉已保存的选型结果。
"""

from __future__ import annotations

from app.design import pump_line_context, pump_selection
from app.store import db

STATUS_TEXT = {0: "正常", 1: "错误", 2: "告警"}
SELECTION_STATE_TEXT = {"ok": "满足", "bad": "不满足", "unknown": "待完善"}
NPSH_STATE_TEXT = {"ok": "满足", "bad": "不满足", "unknown": "无法判定"}
NPSH_BASIS_TEXT = {"flange": "泵口法兰(含速度头)", "surface": "上游液面修正"}

PUMP_BASE_HEADERS = (
    "设备",
    "状态",
    "流量 m³/h",
    "扬程 m",
    "效率 %",
    "轴功率 kW",
    "建议电机 kW",
    "电机功率口径",
    "进口压力 bar",
    "出口压力 bar",
    "压升 bar",
    "密度 kg/m³",
    "粘度 cP",
    "进口汽化率",
    "p_v bar",
    "NPSHₐ m",
    "NPSHₐ(修正) m",
    "吸入 DN",
    "吸入 Σhf m",
    "排出 DN",
    "排出 Σhf m",
    "Σhf 合计 m",
    "提示",
)
PUMP_BASE_WIDTHS = (
    14,
    8,
    12,
    10,
    10,
    12,
    14,
    28,
    14,
    14,
    12,
    12,
    10,
    12,
    10,
    12,
    14,
    10,
    10,
    10,
    10,
    12,
    50,
)

EXTRA_HEADERS = (
    "进口温度 ℃",
    "设计扬程 m",
    "选型扬程 m",
    "NPSH 基准",
    "NPSH判定",
    "已选型号",
    "泵名称",
    "台数",
    "主体材质",
    "配套电机 kW",
    "NPSHᵣ m",
    "NPSH余量 m",
    "调节阀压降 bar",
    "设备压降 bar",
    "电机核对",
    "综合核对",
    "综合核对说明",
    "选型备注",
)
EXTRA_WIDTHS = (12, 12, 12, 20, 12, 18, 16, 8, 14, 14, 10, 12, 14, 14, 30, 12, 46, 24)

PUMP_HEADERS_ALL = tuple(PUMP_BASE_HEADERS) + tuple(EXTRA_HEADERS)
PUMP_WIDTHS_ALL = tuple(PUMP_BASE_WIDTHS) + tuple(EXTRA_WIDTHS)

#: AI 包 pumps.csv 追加列(顺序与 EXTRA_HEADERS 一一对应,值同源)
AI_EXTRA_HEADERS = (
    "进口温度℃",
    "设计扬程m",
    "选型扬程m",
    "NPSH基准",
    "NPSH判定",
    "已选型号",
    "泵名称",
    "台数",
    "主体材质",
    "配套电机kW",
    "NPSHr m",
    "NPSH余量 m",
    "调节阀压降bar",
    "设备压降bar",
    "电机核对",
    "综合核对",
    "综合核对说明",
    "选型备注",
)


def _r(value, digits: int = 2):
    if value is None:
        return None
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def collect_pump_export(
    conn,
    case_id: int,
    pumps: list,
    *,
    blocks=None,
    streams=None,
    connections=None,
) -> list[dict]:
    """批量组装泵导出视图:管段全表算一次,台账与页面同源(含同模型旧版本兜底)。"""
    blocks = list(blocks) if blocks is not None else db.read_blocks(conn, case_id)
    streams = list(streams) if streams is not None else db.read_streams(conn, case_id)
    connections = (
        list(connections) if connections is not None else db.read_connections(conn, case_id)
    )
    table = pump_line_context.pipe_table_for(
        conn, case_id, blocks=blocks, streams=streams, connections=connections
    )
    out = []
    for b_raw in pumps:
        b = dict(b_raw)
        saved = db.find_pump_selection(conn, case_id, b["name"])["row"]
        lines = pump_line_context.lines_for(
            conn,
            case_id,
            b,
            blocks=blocks,
            streams=streams,
            connections=connections,
            saved=saved,
            pipe_table=table,
        )
        view = pump_selection.compute_view(b, None, saved, lines=lines)
        out.append({"block": b, "saved": saved or {}, "lines": lines, "view": view})
    return out


def core_row_values(item: dict, status_text: dict | None = None, *, rounded: bool = True) -> list:
    """前 23 列数值;列位固定。

    分类 Excel 用 `rounded=True` 显示取整,整本 Excel 与 AI 包用 `rounded=False` 原始值对拍。
    """
    st = status_text or STATUS_TEXT
    b, lines, view = item["block"], item["lines"], item["view"]
    suction = lines.get("suction") or {}
    discharge = lines.get("discharge") or {}
    warns = list(dict.fromkeys(view.get("warnings") or []))
    message = "；".join(str(x) for x in [b.get("message"), *warns] if x)

    def f(v, d):
        return _r(v, d) if rounded else v

    return [
        b.get("name"),
        st.get(b.get("status"), ""),
        f(b.get("flow_m3h"), 2),
        f(b.get("head_m"), 2),
        None if b.get("pump_eff") is None else round(float(b.get("pump_eff")) * 100, 1),
        b.get("power_kw") if not rounded else f(b.get("power_kw"), 2),
        view.get("motor_suggested_kw"),
        view.get("motor_power_source") or "",
        b.get("p_in_bar"),
        b.get("p_out_bar"),
        b.get("dp_bar"),
        f(b.get("rho_kgm3"), 1),
        f(b.get("mu_cp"), 4),
        f(b.get("pump_vap_frac"), 4),
        f(b.get("pv_bar"), 4),
        f(view.get("npsh_a_m"), 2),
        f(view.get("npsh_a_corrected_m"), 2),
        suction.get("dn"),
        f(suction.get("hf_m"), 2),
        discharge.get("dn"),
        f(discharge.get("hf_m"), 2),
        f((lines.get("totals") or {}).get("hf_m"), 2),
        message,
    ]


def extra_row_values(item: dict) -> list:
    """追加的 18 个台账与核对列;顺序与 `EXTRA_HEADERS` / `AI_EXTRA_HEADERS` 一致。"""
    s, view = item["saved"], item["view"]
    return [
        _r(item["block"].get("inlet_temp_c"), 1),
        _r(view.get("design_head_m"), 2),
        view.get("selection_head_m"),
        NPSH_BASIS_TEXT.get(view.get("npsh_basis"), view.get("npsh_basis") or "—"),
        NPSH_STATE_TEXT.get(view.get("npsh_state"), "无法判定"),
        s.get("model_no"),
        s.get("pump_name"),
        s.get("qty"),
        s.get("material"),
        s.get("motor_kw"),
        _r(s.get("npshr_m"), 2),
        _r(view.get("margin_used_m"), 2),
        s.get("cv_dp_bar"),
        s.get("equip_dp_bar"),
        view.get("motor_check_text"),
        SELECTION_STATE_TEXT.get(view.get("selection_state"), "待完善"),
        view.get("selection_reason"),
        s.get("note"),
    ]
