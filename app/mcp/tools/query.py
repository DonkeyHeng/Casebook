"""只读查询工具(6 个):工况列表/摘要、流股/设备/连接分页、双工况差异。"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field

from app.mcp.context import ServiceContext, paginate, run_safe, tool_annotations
from app.store import db

LimitArg = Annotated[int, Field(ge=1, le=200)]
OffsetArg = Annotated[int, Field(ge=0)]
CaseIdArg = Annotated[int, Field(ge=1)]

UNIT_META = {
    "temperature_c": "℃",
    "pressure_bar": "bar",
    "mass_flow_kgh": "kg/h",
    "mole_flow_kmolh": "kmol/h",
    "power_kw": "kW",
    "duty_kw": "kW",
    "head_m": "m",
}

STREAM_DEFAULT_FIELDS = (
    "name",
    "temperature_c",
    "pressure_bar",
    "mass_flow_kgh",
    "mole_flow_kmolh",
    "vap_frac",
    "vol_flow_m3h",
    "enthalpy_kjkg",
    "enthalpy_kjkmol",
    "enthalpy_flow_kw",
)
BLOCK_DEFAULT_FIELDS = (
    "name",
    "type",
    "duty_kw",
    "power_kw",
    "head_m",
    "flow_m3h",
    "pump_eff",
    "status",
    "message",
)


@contextmanager
def _open_conn(db_path: str) -> Iterator[Any]:
    conn = db.open_db(db_path)
    try:
        yield conn
    finally:
        conn.close()


def _redact_source(source: dict[str, Any], include_full_path: bool) -> dict[str, Any]:
    out = dict(source)
    origin = str(out.get("origin") or "")
    if origin and not include_full_path:
        out["origin"] = Path(origin).name
    out["gaps_count"] = len(out.get("gaps") or [])
    out["warnings"] = list(out.get("warnings") or [])
    return out


def _select_fields(
    rows: list[dict[str, Any]], default_fields: tuple[str, ...], fields: list[str] | None
) -> tuple[list[dict[str, Any]], list[str]]:
    if not rows:
        return [], []
    allowed = (set(rows[0].keys()) - {"raw_json"}) | {"name"}
    unavailable: list[str] = []
    if fields is None:
        keys = [k for k in default_fields if k in rows[0] or k == "name"]
    else:
        requested = set(fields)
        unknown = sorted(k for k in requested if k not in allowed)
        unavailable.extend(unknown)
        keys = ["name", *sorted(k for k in requested if k in allowed and k != "name")]
    return [{k: row.get(k) for k in keys} for row in rows], unavailable


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _numeric_changes(base: dict[str, Any], target: dict[str, Any]) -> dict[str, dict[str, Any]]:
    changes: dict[str, dict[str, Any]] = {}
    keys = sorted((set(base) | set(target)) - {"case_id", "raw_json"})
    for key in keys:
        a, b = base.get(key), target.get(key)
        fa, fb = _num(a), _num(b)
        if fa is None and fb is None:
            continue
        if fa is not None and fb is not None:
            if abs(fb - fa) <= 1e-6 * max(1.0, abs(fa), abs(fb)):
                continue
            changes[key] = {"base": fa, "target": fb, "delta": fb - fa}
        else:
            changes[key] = {"base": a, "target": b}
    return changes


def _diff_rows(
    base_rows: list[dict[str, Any]], target_rows: list[dict[str, Any]], kind: str
) -> list[dict[str, Any]]:
    base_map = {str(r.get("name")): r for r in base_rows}
    target_map = {str(r.get("name")): r for r in target_rows}
    items: list[dict[str, Any]] = []
    for name in sorted(set(base_map) | set(target_map)):
        b, t = base_map.get(name), target_map.get(name)
        if b is None:
            items.append({"kind": kind, "name": name, "change": "added"})
        elif t is None:
            items.append({"kind": kind, "name": name, "change": "removed"})
        else:
            diff = _numeric_changes(b, t)
            if diff:
                items.append({"kind": kind, "name": name, "change": "modified", "changes": diff})
    return items


def register_tools(srv, services: ServiceContext) -> None:
    """注册 6 个只读查询工具;闭包捕获 `services`。"""

    @srv.tool(
        name="list_cases",
        title="列出已入库工况",
        description="分页返回已入库工况的标识、模型名、收敛级别与来源类型;不含完整快照。",
        annotations=tool_annotations("列出已入库工况"),
        structured_output=True,
    )
    async def list_cases(
        keyword: str | None = None,
        limit: LimitArg = 50,
        offset: OffsetArg = 0,
    ) -> dict[str, Any]:
        def _run():
            rows = services.cases.list_cases()
            if keyword and keyword.strip():
                kw = keyword.strip().casefold()
                rows = [r for r in rows if kw in str(r.get("model_name") or "").casefold()]
            page = paginate(rows, limit, offset)
            page["meta"] = {"units": UNIT_META}
            return page

        return await run_safe(_run)

    @srv.tool(
        name="get_case_detail",
        title="查询工况摘要与来源",
        description="返回工况收敛判定、设备/流股/连接计数与脱敏来源信息;origin 默认仅文件名。",
        annotations=tool_annotations("查询工况摘要与来源"),
        structured_output=True,
    )
    async def get_case_detail(
        case_id: CaseIdArg,
        include_gaps: bool = False,
        include_full_path: bool = False,
    ) -> dict[str, Any]:
        def _run():
            detail = services.cases.case_detail(case_id)
            source = _redact_source(services.cases.case_source(case_id), include_full_path)
            reasons = detail.get("reasons")
            if reasons is None and detail.get("reasons_json"):
                try:
                    reasons = json.loads(detail["reasons_json"])
                except (TypeError, ValueError):
                    reasons = []
            model_path = str(detail.get("model_path") or "")
            data: dict[str, Any] = {
                "id": detail.get("id"),
                "model_name": detail.get("model_name"),
                "model_file": Path(model_path).name if model_path else "",
                "read_at": detail.get("read_at"),
                "aspen_version": detail.get("aspen_version"),
                "source_kind": detail.get("source_kind"),
                "convergence": {
                    "severity": detail.get("severity"),
                    "converged": bool(detail.get("converged")),
                    "reasons": list(reasons or [])[:20],
                    "errtxt": detail.get("errtxt"),
                },
                "counts": {
                    "streams": detail.get("stream_count"),
                    "blocks": detail.get("block_count"),
                    "connections": detail.get("connection_count"),
                },
                "balance_summary": detail.get("balance_summary"),
                "unit_gaps": detail.get("unit_gaps") or 0,
                "source": (
                    source if include_gaps else {k: v for k, v in source.items() if k != "gaps"}
                ),
            }
            if include_gaps and detail.get("unit_gaps_json"):
                data["unit_gaps_detail"] = str(detail["unit_gaps_json"])[:4000]
            return {"ok": True, **data}

        return await run_safe(_run)

    @srv.tool(
        name="query_streams",
        title="分页查询流股物性",
        description="分页返回流股物性;fields 指定列,include_composition 带组成。",
        annotations=tool_annotations("分页查询流股物性"),
        structured_output=True,
    )
    async def query_streams(
        case_id: CaseIdArg,
        names: list[str] | None = None,
        fields: list[str] | None = None,
        include_composition: bool = False,
        limit: LimitArg = 50,
        offset: OffsetArg = 0,
    ) -> dict[str, Any]:
        def _run():
            services.cases.require_case(case_id)
            rows = [dict(r) for r in services.cases.get_streams(case_id)]
            if names is not None:
                wanted = set(names)
                rows = [r for r in rows if r.get("name") in wanted]
            rows, unavailable = _select_fields(rows, STREAM_DEFAULT_FIELDS, fields)
            if include_composition:
                with _open_conn(services.cases.db_path) as conn:
                    comp_rows = [dict(r) for r in db.read_all_composition(conn, case_id)]
                grouped: dict[str, list[dict[str, Any]]] = {}
                for item in comp_rows:
                    sname = str(item.pop("stream"))
                    grouped.setdefault(sname, []).append(item)
                for row in rows:
                    row["composition"] = grouped.get(str(row.get("name")), [])
            page = paginate(rows, limit, offset)
            page["meta"] = {"units": UNIT_META, "unavailable_fields": unavailable}
            return page

        return await run_safe(_run)

    @srv.tool(
        name="query_blocks",
        title="分页查询设备结果",
        description="分页返回设备类型、负荷、功率、扬程、状态与报错信息;fields 可指定扩展列。",
        annotations=tool_annotations("分页查询设备结果"),
        structured_output=True,
    )
    async def query_blocks(
        case_id: CaseIdArg,
        block_type: str | None = None,
        names: list[str] | None = None,
        fields: list[str] | None = None,
        limit: LimitArg = 50,
        offset: OffsetArg = 0,
    ) -> dict[str, Any]:
        def _run():
            services.cases.require_case(case_id)
            rows = [dict(r) for r in services.cases.get_blocks(case_id)]
            if block_type:
                rows = [r for r in rows if str(r.get("type")) == block_type]
            if names is not None:
                wanted = set(names)
                rows = [r for r in rows if r.get("name") in wanted]
            rows, unavailable = _select_fields(rows, BLOCK_DEFAULT_FIELDS, fields)
            page = paginate(rows, limit, offset)
            page["meta"] = {"units": UNIT_META, "unavailable_fields": unavailable}
            return page

        return await run_safe(_run)

    @srv.tool(
        name="query_connections",
        title="分页查询流股设备连接",
        description="分页返回设备与流股的进出连接关系;可按 block、stream、direction 过滤。",
        annotations=tool_annotations("分页查询流股设备连接"),
        structured_output=True,
    )
    async def query_connections(
        case_id: CaseIdArg,
        block: str | None = None,
        stream: str | None = None,
        direction: Literal["in", "out"] | None = None,
        limit: LimitArg = 50,
        offset: OffsetArg = 0,
    ) -> dict[str, Any]:
        def _run():
            services.cases.require_case(case_id)
            rows = [dict(r) for r in services.cases.get_connections(case_id)]
            if block:
                rows = [r for r in rows if r.get("block") == block]
            if stream:
                rows = [r for r in rows if r.get("stream") == stream]
            if direction:
                rows = [r for r in rows if r.get("direction") == direction]
            page = paginate(rows, limit, offset)
            page["meta"] = {"units": {}}
            return page

        return await run_safe(_run)

    @srv.tool(
        name="compare_cases",
        title="对比两个工况差异",
        description="按键名对齐两个工况的流股/设备,只返回数值变化超阈或单侧存在的条目并分页。",
        annotations=tool_annotations("对比两个工况差异"),
        structured_output=True,
    )
    async def compare_cases(
        base_case_id: CaseIdArg,
        target_case_id: CaseIdArg,
        scope: Literal["streams", "blocks", "all"] = "all",
        limit: LimitArg = 50,
        offset: OffsetArg = 0,
    ) -> dict[str, Any]:
        def _run():
            services.cases.require_case(base_case_id)
            services.cases.require_case(target_case_id)
            items: list[dict[str, Any]] = []
            if scope in ("streams", "all"):
                items.extend(
                    _diff_rows(
                        services.cases.get_streams(base_case_id),
                        services.cases.get_streams(target_case_id),
                        "stream",
                    )
                )
            if scope in ("blocks", "all"):
                items.extend(
                    _diff_rows(
                        services.cases.get_blocks(base_case_id),
                        services.cases.get_blocks(target_case_id),
                        "block",
                    )
                )
            page = paginate(items, limit, offset)
            page["meta"] = {"base_case_id": base_case_id, "target_case_id": target_case_id}
            return page

        return await run_safe(_run)
