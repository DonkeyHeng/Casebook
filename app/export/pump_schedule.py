"""《泵选型一览表》Word —— 泵选型台账与设计点的正式交付表。

数值与页面泵抽屉、Excel 泵表同源(都走 `pump_rows.collect_pump_export` →
`pump_selection.compute_view`);人工决定(型号、材质、台数、配套电机)如实写,
空值写「—」,不补 0。
"""

from __future__ import annotations

import io
import time

from app.design import block_family
from app.export import docx_kit as kit
from app.export import pump_rows
from app.store import db

TITLE = "泵选型一览表"
INITIAL_TITLE = "泵选型初算汇总"

HEADERS = [
    "位号",
    "名称",
    "型号",
    "流量|m³/h",
    "压升扬程|m",
    "设计扬程|m",
    "选型扬程|m",
    "轴功率|kW",
    "配套电机|kW",
    "材质",
    "台数",
    "NPSH有效|m",
    "NPSHᵣ+余量|m",
    "综合核对",
    "备注",
]
WIDTHS = (1.15, 1.2, 1.8, 0.9, 0.85, 0.9, 0.9, 0.85, 0.9, 0.95, 0.4, 0.95, 1.05, 0.85, 2.2)


def _num(value, digits: int = 2) -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{float(value):.{digits}f}".rstrip("0").rstrip(".") or "0"
    return str(value).strip() or "—"


def _row_values(item: dict) -> list[str]:
    b, s, v = item["block"], item["saved"], item["view"]
    npshr, margin = s.get("npshr_m"), v.get("margin_used_m")
    npshr_pair = f"{_num(npshr)}+{_num(margin)}" if npshr is not None else "—"
    motor = s.get("motor_kw") if s.get("motor_kw") is not None else v.get("motor_suggested_kw")
    if s.get("motor_kw") is not None:
        motor_note = _num(motor, 1)
    elif motor is not None:
        motor_note = f"{_num(motor, 1)}(建议)"
    else:
        motor_note = "—"

    if v.get("selection_state") == "ok":
        remark = "型号、NPSH 与配套电机核对满足"
    else:
        remark = v.get("selection_reason") or v.get("motor_check_text") or ""
    if s.get("note"):
        remark = f"{remark};{s['note']}" if remark else str(s["note"])

    return [
        _num(b.get("name")),
        str(s["pump_name"]) if s.get("pump_name") else "泵",
        _num(s.get("model_no")),
        _num(v.get("flow_m3h")),
        _num(v.get("head_m")),
        _num(v.get("design_head_m")),
        _num(v.get("selection_head_m"), 0),
        _num(b.get("power_kw")),
        motor_note,
        _num(s.get("material")),
        _num(s.get("qty"), 0),
        _num(v.get("npsh_a_corrected_m")),
        npshr_pair,
        pump_rows.SELECTION_STATE_TEXT.get(v.get("selection_state"), "待完善"),
        remark or "—",
    ]


def build_pump_docx(conn, case_id: int) -> tuple[bytes, str]:
    """生成《泵选型一览表》,返回 (字节, 文件名)。"""
    case = db.get_case(conn, case_id)
    if case is None:
        raise LookupError(case_id)
    case = dict(case)
    blocks = [dict(b) for b in db.read_blocks(conn, case_id)]
    pumps = [b for b in blocks if block_family.family_of_block(b) == "pump"]
    if not pumps:
        raise LookupError("这个工况没有泵设备")

    items = pump_rows.collect_pump_export(conn, case_id, pumps, blocks=blocks)

    try:
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Pt
    except ImportError as exc:  # pragma: no cover - 取决于运行环境
        raise ImportError("没有安装 python-docx,无法导出泵选型 Word") from exc

    kit.activate("pump")
    doc = Document()
    kit._setup(doc, case, "pump")
    kit._cover(
        doc,
        case,
        "pump",
        extra_rows=[
            ("泵数量", f"{len(items)} 台"),
            ("表格口径", "设计点实时计算 + 人工选型台账(15 列)"),
        ],
    )
    kit._body_section(doc, case, "pump")

    kit._heading(doc, TITLE, 1)
    kit._para(
        doc,
        f"本表按泵设备逐台给出当前工况设计点与人工选型台账,共 {len(items)} 台。"
        "「型号/材质/台数」为人工台账值;「配套电机」优先取台账值,未填时显示程序建议值并标注。"
        "NPSH 有效值按所选基准计算(默认泵口法兰含速度头),综合核对只反映已实现的 NPSH、"
        "配套电机与型号完整性,不替代泵厂 Q–H 曲线与机械密封校核。",
        None,
        False,
        WD_ALIGN_PARAGRAPH.LEFT,
    )

    kit._three_line(
        doc,
        HEADERS,
        [_row_values(it) for it in items],
        WIDTHS,
        caption="表 1  泵选型明细",
        font_pt=8.0,
        center_cols=(3, 4, 5, 6, 7, 8, 10, 11, 12, 13),
    )

    ok_n = sum(1 for it in items if it["view"].get("selection_state") == "ok")
    bad_n = sum(1 for it in items if it["view"].get("selection_state") == "bad")
    unk_n = len(items) - ok_n - bad_n
    summary = f"汇总:共 {len(items)} 台;综合满足 {ok_n} 台、不满足 {bad_n} 台、待完善 {unk_n} 台。"
    para = kit._para(doc, summary, Pt(8), False, WD_ALIGN_PARAGRAPH.LEFT, space_after=4)
    for run in para.runs:
        run.font.color.rgb = kit._rgb("595959")

    notes = [
        "注 1:NPSH 有效值默认取泵口法兰基准(进口静压项 + 入口速度头),与泵进口流股压力同基准,"
        "不重复扣吸入管段;选择上游液面基准时已扣吸入位差与管损。",
        "注 2:设计扬程含已填的调节阀压降与设备压降水头;若 Aspen 泵压升设定已包含外部位差或管损,"
        "外部位差/管损须人工核实后再输入,避免重复叠加。",
        "注 3:空值「—」表示未取得或未填写,不是 0。终版泵型请以厂商曲线库或原厂样本复核后填入台账。",
    ]
    for line in notes:
        p = kit._para(doc, line, Pt(7.5), False, WD_ALIGN_PARAGRAPH.LEFT, space_after=2)
        p.paragraph_format.line_spacing = 1.35

    buffer = io.BytesIO()
    doc.save(buffer)
    stamp = time.strftime("%Y%m%d_%H%M")
    return buffer.getvalue(), f"Casebook_pumps_case{case_id}_{stamp}.docx"


#: 初算简表:设计点数值 + 台账型号/配套电机(无台账写「—」,不回退建议值)与核对状态。
INITIAL_HEADERS = [
    "位号",
    "型号",
    "流量|m³/h",
    "效率|%",
    "压升扬程|m",
    "设计扬程|m",
    "轴功率|kW",
    "建议电机|kW",
    "配套电机|kW",
    "NPSH有效|m",
    "NPSH核对",
    "综合状态",
]
INITIAL_WIDTHS = (1.3, 2.3, 1.3, 1.0, 1.35, 1.35, 1.25, 1.35, 1.35, 1.35, 1.05, 1.05)


def _initial_row_values(item: dict) -> list[str]:
    b, s, v = item["block"], item["saved"], item["view"]
    flow = v.get("flow_m3h")
    if flow is None:
        flow = b.get("flow_m3h")
    eff = v.get("pump_eff")
    return [
        _num(b.get("name")),
        _num(s.get("model_no")),
        _num(flow),
        _num(eff * 100 if eff is not None else None, 1),
        _num(v.get("head_m")),
        _num(v.get("design_head_m")),
        _num(b.get("power_kw")),
        _num(v.get("motor_suggested_kw")),
        _num(s.get("motor_kw"), 1),
        _num(v.get("npsh_a_corrected_m")),
        pump_rows.NPSH_STATE_TEXT.get(v.get("npsh_state"), "无法判定"),
        pump_rows.SELECTION_STATE_TEXT.get(v.get("selection_state"), "待完善"),
    ]


def build_pump_initial_docx(conn, case_id: int) -> tuple[bytes, str]:
    """生成《泵选型初算汇总》简表 Word:12 列设计点数值、型号/配套电机与状态,不带大段说明。

    Raises:
        LookupError: 没有这个工况或没有泵设备。
        ImportError: 没装 python-docx。
    """
    case = db.get_case(conn, case_id)
    if case is None:
        raise LookupError(case_id)
    case = dict(case)
    blocks = [dict(b) for b in db.read_blocks(conn, case_id)]
    pumps = [b for b in blocks if block_family.family_of_block(b) == "pump"]
    if not pumps:
        raise LookupError("这个工况没有泵设备")

    items = pump_rows.collect_pump_export(conn, case_id, pumps, blocks=blocks)

    try:
        from docx import Document
        from docx.shared import Pt
    except ImportError as exc:  # pragma: no cover - 取决于运行环境
        raise ImportError("没有安装 python-docx,无法导出泵初算 Word") from exc

    kit.activate("pump")
    doc = Document()
    kit._setup(doc, case, "pump")
    kit._cover(
        doc,
        case,
        "pump",
        title=INITIAL_TITLE,
        book="机泵专业 · 初算简表",
        extra_rows=[("泵数量", f"{len(items)} 台"), ("汇总口径", "初算数值与核对状态")],
    )
    kit._body_section(doc, case, "pump")
    kit._heading(doc, INITIAL_TITLE, 1)
    kit._three_line(
        doc,
        INITIAL_HEADERS,
        [_initial_row_values(it) for it in items],
        INITIAL_WIDTHS,
        caption=f"表 1  泵初算明细(共 {len(items)} 台)",
        font_pt=8.0,
        center_cols=(10, 11),
    )

    ok_n = sum(1 for it in items if it["view"].get("selection_state") == "ok")
    bad_n = sum(1 for it in items if it["view"].get("selection_state") == "bad")
    unk_n = len(items) - ok_n - bad_n
    kit._para(doc, f"状态汇总:满足 {ok_n} · 不满足 {bad_n} · 待完善 {unk_n}", Pt(9), False)
    note = kit._para(
        doc,
        "注:NPSH有效为修正后数值;「—」表示未取得或未填写。综合状态含 NPSH、电机与型号核对。",
        Pt(8),
        False,
    )
    note.runs[0].font.color.rgb = kit._rgb("595959")

    buffer = io.BytesIO()
    doc.save(buffer)
    stamp = time.strftime("%Y%m%d_%H%M")
    return buffer.getvalue(), f"Casebook_pump-summary_case{case_id}_{stamp}.docx"
