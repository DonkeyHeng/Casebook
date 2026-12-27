"""纯选型计算工具(3 个):单台泵、单管段、单台换热器;只读工况与缓存,不写库。"""

from __future__ import annotations

import math
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any, Literal

from pydantic import Field

from app.design import block_family, pump_line_context, pump_selection
from app.design import pipe as pipe_calc
from app.design.heat import assemble, rating, standards
from app.design.heat import data as hx_data
from app.design.heat import params as hx_params
from app.design.pipe import data as pipe_data
from app.design.pipe.constants import TablesNotReady
from app.mcp.context import ServiceContext, run_safe, tool_annotations
from app.services.errors import ErrorCode, ServiceError
from app.store import db, heat_config

CaseIdArg = Annotated[int, Field(ge=1)]


@contextmanager
def _open_conn(db_path: str) -> Iterator[Any]:
    conn = db.open_db(db_path)
    try:
        yield conn
    finally:
        conn.close()


_VEL_KEYS = ("liquid", "gas", "two", "pump_inlet")

# 参数名 -> (规范化 options 路径, 上下限);支持友好的平铺名与 options 原名
_PIPE_SCALAR_MAP: dict[str, tuple[str, tuple[float, float] | None]] = {
    "factor": ("pressure_factor", (1.0, 10.0)),
    "pressure_factor": ("pressure_factor", (1.0, 10.0)),
    "floor": ("pressure_floor_mpa", (0.0, 100.0)),
    "pressure_floor_mpa": ("pressure_floor_mpa", (0.0, 100.0)),
    "pressure_add_mpa": ("pressure_add_mpa", (0.0, 10.0)),
    "max_dn": ("max_dn", (1.0, 10000.0)),
    "material": ("material", None),
    "pipe_type": ("pipe_type", None),
    "weld_joint_factor": ("weld_joint_factor", (0.5, 1.0)),
    "static_head": ("static_head_m", (0.0, 200.0)),
    "static_head_m": ("static_head_m", (0.0, 200.0)),
    "design_pressure": ("design_pressure_override_mpa", (0.01, 100.0)),
    "design_pressure_override_mpa": ("design_pressure_override_mpa", (0.01, 100.0)),
    "test_medium": ("test_medium", None),
    "test_temp": ("test_temp_c", (0.0, 600.0)),
    "test_temp_c": ("test_temp_c", (0.0, 600.0)),
    "pneumatic_ok": ("pneumatic_ok", None),
    "pneumatic_corr": ("pneumatic_temp_correction", None),
    "pneumatic_temp_correction": ("pneumatic_temp_correction", None),
    "test_pressure": ("test_pressure_override_mpa", (0.01, 100.0)),
    "test_pressure_override_mpa": ("test_pressure_override_mpa", (0.01, 100.0)),
}


def _pipe_options(conn, case_id: int, overrides: dict[str, Any] | None) -> dict:
    options = pump_line_context.options_for(conn, case_id)
    options["velocity"] = dict(options.get("velocity") or {})
    if not overrides:
        return options

    allowed = set(_VEL_KEYS) | set(_PIPE_SCALAR_MAP) | {"velocity"}
    unknown = sorted(set(overrides) - allowed)
    if unknown:
        raise ServiceError(
            f"不支持的管路覆盖参数:{', '.join(unknown)}",
            ErrorCode.VALIDATION,
            status=400,
            details={"unknown": unknown, "allowed": sorted(allowed)},
        )

    vel_over = dict(overrides.get("velocity") or {})
    for key in _VEL_KEYS:
        if key in overrides:
            vel_over[key] = overrides[key]
    bad_vel_keys = sorted(set(vel_over) - set(_VEL_KEYS))
    if bad_vel_keys:
        raise ServiceError(
            f"未知流速项:{', '.join(bad_vel_keys)}", ErrorCode.VALIDATION, status=400
        )
    for key, raw in vel_over.items():
        val = _finite_float(raw, 0.01, 100.0, f"velocity.{key}")
        options["velocity"][key] = val

    for key, raw in overrides.items():
        if key in _VEL_KEYS or key == "velocity":
            continue
        canon, bounds = _PIPE_SCALAR_MAP[key]
        if bounds is not None:
            val: Any = _finite_float(raw, bounds[0], bounds[1], key)
            if canon == "max_dn":
                val = int(val)
        elif canon == "material":
            val = str(raw or "").strip()
            available = pipe_data.piping_class_grades()
            if available and val not in available:
                raise ServiceError(
                    f"牌号 {val!r} 不在已录入的表 B.1 里",
                    ErrorCode.VALIDATION,
                    status=400,
                )
        elif canon == "pipe_type":
            val = str(raw or "").strip().lower()
            if val not in ("auto", "welded"):
                raise ServiceError(
                    "pipe_type 只能是 auto / welded", ErrorCode.VALIDATION, status=400
                )
        elif canon == "test_medium":
            val = str(raw or "").strip().lower()
            if val not in pipe_data.TEST_MEDIA:
                raise ServiceError(
                    "test_medium 只能是 auto / hydraulic / pneumatic",
                    ErrorCode.VALIDATION,
                    status=400,
                )
        elif canon in ("pneumatic_ok", "pneumatic_temp_correction"):
            if not isinstance(raw, bool):
                raise ServiceError(f"{key} 必须是布尔值", ErrorCode.VALIDATION, status=400)
            val = raw
        else:
            val = raw
        options[canon] = val
    return options


def _finite_float(raw: Any, lo: float, hi: float, label: str) -> float:
    if isinstance(raw, bool) or raw is None:
        raise ServiceError(f"{label} 必须是数字", ErrorCode.VALIDATION, status=400)
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ServiceError(f"{label} 必须是数字", ErrorCode.VALIDATION, status=400) from exc
    if not math.isfinite(value) or not lo <= value <= hi:
        raise ServiceError(f"{label} 要在 {lo}~{hi} 之间", ErrorCode.VALIDATION, status=400)
    return value


def _cached_heat_props(conn, block_rec: dict, conns: list, streams: list) -> dict[str, Any]:
    """只读库内缓存物性构造 L2 side_props(不访问 Aspen,不回写缓存表)。"""
    sides = hx_params.build_sides(block_rec, conns, streams)
    cached = {r["stream"]: dict(r) for r in db.read_hx_props(conn, int(block_rec["case_id"]))}
    duty = block_rec.get("duty_kw")
    side_out: dict[str, dict] = {}
    missing: list[str] = []
    for key, side in sides.items():
        name = side.get("stream")
        row = cached.get(name) if name else None
        info = hx_params.side_props(side, row, duty)
        side_out[key] = {**info, "stream": name}
        if name:
            for item in info.get("missing") or []:
                if item not in missing:
                    missing.append(item)
    return {"sides": side_out, "missing": missing, "source": "cache_only"}


def register_tools(srv, services: ServiceContext) -> None:
    """注册 3 个纯计算工具(不写选型台账或设计表)。"""

    @srv.tool(
        name="run_pump_design",
        title="计算泵选型与校核",
        description=(
            "计算单台泵扬程、NPSH 与台账视图;npsh_margin_m 可临时覆盖 NPSH 余量(m),不写库。"
        ),
        annotations=tool_annotations("计算泵选型与校核"),
        structured_output=True,
    )
    async def run_pump_design(
        case_id: CaseIdArg,
        block_name: str,
        npsh_margin_m: Annotated[float | None, Field(ge=0.0, le=100.0)] = None,
    ) -> dict[str, Any]:
        def _run():
            services.cases.require_case(case_id)
            with _open_conn(services.cases.db_path) as conn:
                block_row = next(
                    (dict(b) for b in db.read_blocks(conn, case_id) if b["name"] == block_name),
                    None,
                )
                if block_row is None:
                    raise ServiceError(
                        f"工况 {case_id} 没有设备 {block_name}", ErrorCode.NOT_FOUND, status=404
                    )
                if block_family.family_of_block(block_row) != "pump":
                    raise ServiceError(
                        f"设备 {block_name} 不是泵类设备", ErrorCode.VALIDATION, status=400
                    )
                design_found = db.find_pump_design(conn, case_id, block_name)
                selection_found = db.find_pump_selection(conn, case_id, block_name)
                # NPSH 余量只在本次内存副本上覆盖,不写回 pump_selection 表
                saved_for_calc = dict(selection_found["row"] or {})
                if npsh_margin_m is not None:
                    saved_for_calc["margin_m"] = float(npsh_margin_m)
                lines = pump_line_context.lines_for(
                    conn,
                    case_id,
                    block_row,
                    blocks=[dict(b) for b in db.read_blocks(conn, case_id)],
                    streams=[dict(r) for r in db.read_streams(conn, case_id)],
                    connections=[dict(c) for c in db.read_connections(conn, case_id)],
                    saved=saved_for_calc,
                )
                view = pump_selection.compute_view(
                    block_row,
                    design_found["row"],
                    saved_for_calc,
                    lines=lines,
                )
            return {
                "ok": True,
                "block": block_name,
                **view,
                "sources": {
                    "selection": selection_found["source"],
                    "design": design_found["source"],
                },
                "meta": {
                    "npsh_margin_m_applied": npsh_margin_m,
                    "note": (
                        "npsh_margin_m 为 NPSH 余量(m),本次仅在内存覆盖计算,未写库;"
                        "与扬程设计系数 design_margin 不同"
                    ),
                    "units": {"head_m": "m", "npsh_m": "m", "flow_m3h": "m3/h"},
                },
            }

        return await run_safe(_run)

    @srv.tool(
        name="run_pipe_design",
        title="计算单管段十步选型",
        description="计算指定流股的管路选型与校核,可临时覆盖白名单参数;不写库。",
        annotations=tool_annotations("计算单管段十步选型"),
        structured_output=True,
    )
    async def run_pipe_design(
        case_id: CaseIdArg, stream_name: str, overrides: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        def _run():
            services.cases.require_case(case_id)
            with _open_conn(services.cases.db_path) as conn:
                streams = [dict(r) for r in db.read_streams(conn, case_id)]
                blocks = [dict(r) for r in db.read_blocks(conn, case_id)]
                conns = [dict(r) for r in db.read_connections(conn, case_id)]
                options = _pipe_options(conn, case_id, overrides)
                try:
                    result = pipe_calc.build(streams, blocks, conns, options=options)
                except TablesNotReady as exc:
                    raise ServiceError(str(exc), ErrorCode.CONFLICT, status=409) from exc
                names = [str(r.get("stream")) for r in result.get("rows") or []]
                runs, _sources = db.pipe_runs_for(conn, case_id, names)
                rows = pipe_calc.apply_pipe_run_overrides(result["rows"], runs, options)
                validation = pipe_calc.validate(rows, options)
                row = next((r for r in rows if r.get("stream") == stream_name), None)
                if row is None:
                    miss = next(
                        (
                            m
                            for m in (result.get("missing") or [])
                            if isinstance(m, dict) and m.get("stream") == stream_name
                        ),
                        None,
                    )
                    reason = (miss or {}).get("reason") or (
                        f"工况 {case_id} 没有可选型的流股 {stream_name}"
                    )
                    raise ServiceError(
                        str(reason),
                        ErrorCode.NOT_FOUND,
                        status=404,
                        details={"stream": stream_name, "missing": miss},
                    )
            findings = [
                f for f in validation.get("findings") or [] if f.get("stream") == stream_name
            ]
            return {
                "ok": True,
                "stream": stream_name,
                "row": row,
                "validation": {
                    "summary": validation.get("summary"),
                    "findings": findings,
                    "note": "校核项以纯计算已实现范围为准(V14 等未实现项不判通过)",
                },
                "options_applied": options,
            }

        return await run_safe(_run)

    @srv.tool(
        name="run_heat_selection",
        title="计算换热器选型与评级",
        description="计算单台换热器 L1 与型号编码;mode=evaluate 用库内缓存物性评 L2,不读 Aspen。",
        annotations=tool_annotations("计算换热器选型与评级"),
        structured_output=True,
    )
    async def run_heat_selection(
        case_id: CaseIdArg,
        block_name: str,
        mode: Literal["select", "evaluate"] = "select",
    ) -> dict[str, Any]:
        def _run():
            services.cases.require_case(case_id)
            with _open_conn(services.cases.db_path) as conn:
                blocks = [dict(b) for b in db.read_blocks(conn, case_id)]
                conns = [dict(r) for r in db.read_connections(conn, case_id)]
                streams = [dict(s) for s in db.read_streams(conn, case_id)]
                model_key = db.model_key(conn, case_id) or ""
                configs = {}
                for name, defaults in (
                    ("fouling", hx_data.FOULING_DEFAULTS),
                    ("u-reference", hx_data.U_REFERENCE_DEFAULTS),
                    ("utility-presets", hx_data.UTILITY_PRESET_DEFAULTS),
                ):
                    cfg, _src, _warn = heat_config.load_config(name, defaults)
                    configs[name] = cfg
                designs = {r["block"]: dict(r) for r in db.read_hx_design(conn, model_key)}
                selections = {r["block"]: dict(r) for r in db.read_hx_selection(conn, model_key)}
                target = next((b for b in blocks if b.get("name") == block_name), None)
                if target is None:
                    raise ServiceError(
                        f"工况 {case_id} 没有设备 {block_name}",
                        ErrorCode.NOT_FOUND,
                        status=404,
                    )
                if (target.get("type") or "") not in assemble.HEAT_TYPES:
                    raise ServiceError(
                        f"{block_name} 不是换热类设备", ErrorCode.VALIDATION, status=400
                    )
                row = assemble.build_row(
                    target,
                    conns,
                    streams,
                    designs.get(block_name, {}),
                    selections.get(block_name, {}),
                    configs,
                )
                result: dict[str, Any] = {
                    "ok": True,
                    "block": block_name,
                    "mode": mode,
                    "row": row,
                }
                if mode == "evaluate":
                    props = _cached_heat_props(conn, target, conns, streams)
                    l2 = rating.evaluate(
                        row["case"],
                        props["sides"],
                        stored=designs.get(block_name) or {},
                        snap=standards.snapshot(),
                    )
                    l2.pop("manual", None)
                    result["l2"] = l2
                    result["props"] = {
                        "source": props["source"],
                        "missing": props["missing"],
                        "note": (
                            "仅使用库内缓存物性;缺失项标 unknown/缺数据,未访问 Aspen"
                            if props["missing"]
                            else "物性全部来自库内缓存;未访问 Aspen"
                        ),
                    }
                return result

        return await run_safe(_run)
