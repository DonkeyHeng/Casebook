"""AI 分析包门面:build_zip 打包入口在此,CSV/JSON/README 构建拆在同目录子模块。"""

from __future__ import annotations

import io
import time
import zipfile

from app import component_names as names
from app.store import db

from .aipack_common import (
    BALANCE_TEXT,
    CODE_NOTES,
    HEAT_HEADERS,
    HX_SELECTION_PROMPT,
    PACK_VERSION,
    PUMP_HEADERS,
    SEVERITY_TEXT,
    STATUS_TEXT,
    UNITS,
)
from .aipack_csv import (
    _blocks_csv,  # noqa: F401
    _case_json,  # noqa: F401
    _compact,  # noqa: F401
    _composition_csv,  # noqa: F401
    _connections_csv,  # noqa: F401
    _csv_bytes,  # noqa: F401
    _heat_csv,  # noqa: F401
    _json,  # noqa: F401
    _line_cells,  # noqa: F401
    _metrics_rows,  # noqa: F401
    _num,  # noqa: F401
    _pipe_csv,  # noqa: F401
    _pipe_result,  # noqa: F401
    _profiles_csv,  # noqa: F401
    _pump_blocks,  # noqa: F401
    _pumps_csv,  # noqa: F401
    _streams_csv,  # noqa: F401
    has_pumps,
)
from .aipack_readme import (
    _cell,  # noqa: F401
    _md_bytes,  # noqa: F401
    _readme,  # noqa: F401
    _readme_fields,  # noqa: F401
    _readme_units,  # noqa: F401
)

__all__ = [
    "BALANCE_TEXT",
    "CODE_NOTES",
    "HEAT_HEADERS",
    "HX_SELECTION_PROMPT",
    "PACK_VERSION",
    "PUMP_HEADERS",
    "SEVERITY_TEXT",
    "STATUS_TEXT",
    "UNITS",
    "build_zip",
    "has_pumps",
]


def build_zip(conn, case_id: int) -> tuple[bytes, str]:
    """生成整个分析包。返回 (zip 字节, 建议文件名)。

    Raises:
        LookupError: 没有这个工况 id。
    """
    case = db.get_case(conn, case_id)
    if case is None:
        raise LookupError(case_id)

    streams = db.read_streams(conn, case_id)
    blocks = db.read_blocks(conn, case_id)
    columns = db.list_columns(conn, case_id)
    stage_counts = [c["stage_count"] for c in columns]
    stages_by_block = {
        c["block"]: db.read_column_stages(conn, case_id, c["block"]) for c in columns
    }

    connections = db.read_connections(conn, case_id)
    comp_rows = db.read_all_composition(conn, case_id)
    # 手填的 CAS 也要带上(手填只补空缺,Aspen/文件读到的优先)
    cas_map = db.read_cas_map(conn, case_id, str(case["model_name"] or ""))
    composition = {
        "rows": comp_rows,
        "streams": db.list_composed_streams(conn, case_id),
        "components": sorted(
            {names.cas_or_name(cas_map.get(r["component"]), r["component"]) for r in comp_rows}
        ),
    }

    reasons = _json(case["reasons_json"], [])
    codes = _json(case["status_json"], {})
    tears = _json(case["tear_json"], [])

    metrics_rows = _metrics_rows(
        case, columns, stage_counts, reasons, codes, tears, blocks, composition
    )
    readme = _readme(
        case,
        columns,
        stage_counts,
        reasons,
        codes,
        tears,
        blocks,
        composition,
        connections,
        len(metrics_rows),
    )
    files: list[tuple[str, bytes]] = [
        ("README.md", _md_bytes(readme)),
        ("metrics.csv", _csv_bytes(["类别", "项目", "值", "单位", "说明"], metrics_rows)),
        ("streams.csv", _streams_csv(streams)),
        ("blocks.csv", _blocks_csv(blocks)),
    ]
    if connections:
        files.append(("connections.csv", _connections_csv(connections)))
    pumps = _pump_blocks(blocks)
    if pumps:
        from app.design import pump_line_context

        # 全表选型一次算好,所有泵共用(与设备表、Excel 导出同一口径)
        table = pump_line_context.pipe_table_for(
            conn, case_id, blocks=blocks, streams=streams, connections=connections
        )
        lines_by_block = {
            b["name"]: pump_line_context.lines_for(
                conn,
                case_id,
                b,
                blocks=blocks,
                streams=streams,
                connections=connections,
                pipe_table=table,
            )
            for b in pumps
        }
        files.append(("pumps.csv", _pumps_csv(pumps, lines_by_block)))
        # 选型提示词与工具里「复制选泵提示词」按钮、分类 Excel 的「选泵提示词」
        # 工作表同一份(app/design/pump_prompt.py)
        from app.design import pump_prompt

        files.append(("pump_prompt.md", pump_prompt.PUMP_SELECTION_PROMPT.encode("utf-8")))
    if columns:
        files.append(("column_profiles.csv", _profiles_csv(stages_by_block)))
    if comp_rows:
        files.append(("composition.csv", _composition_csv(comp_rows, cas_map)))
    pipe_runs, _pipe_run_sources = db.pipe_runs_for(conn, case_id, [s["name"] for s in streams])
    pipe_res, pipe_checks = _pipe_result(streams, blocks, connections, pipe_runs)
    if pipe_res:
        files.append(("pipe_schedule.csv", _pipe_csv(pipe_res["rows"], pipe_checks)))
    hx_rows = []
    try:
        from app.export import heat as heat_export

        hx_rows = heat_export.collect(conn, case_id)
    except Exception:  # 换热结果有问题不该拖垮整包
        hx_rows = []
    if hx_rows:
        files.append(("heat_exchangers.csv", _heat_csv(hx_rows)))
        files.append(("hx_prompt.md", HX_SELECTION_PROMPT.encode("utf-8")))
    files.append(
        (
            "case.json",
            _case_json(
                case,
                columns,
                stage_counts,
                reasons,
                codes,
                tears,
                blocks,
                composition,
                connections,
                has_pipe=bool(pipe_res),
                has_heat=bool(hx_rows),
            ),
        )
    )

    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files:
            zf.writestr(name, data)

    stamp = time.strftime("%Y%m%d_%H%M")
    # 文件名用 ASCII:HTTP 头的 Content-Disposition 对非 ASCII 支持不一致,避免踩坑
    filename = f"Casebook_case{case_id}_ai-pack_{stamp}.zip"
    return bio.getvalue(), filename
