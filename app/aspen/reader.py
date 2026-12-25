"""Aspen Plus 只读读取门面:对外保持 reader.xxx 不变,实现按职责拆在 reader_*.py。

只调 FindNode / .Value / 单位转换只读接口,绝不 Run / Reinit / Save / 写模型。
"""

from __future__ import annotations

import time

from . import balance as balance_rules
from .reader_blocks import (
    _first_converted,  # noqa: F401
    _utility_fluid,  # noqa: F401
    enrich_heat_utilities,
    read_block,
    read_blocks,
    read_column_profiles,
    read_connections,
    read_stage_duty_ends,
    read_utilities,
)
from .reader_components import (
    _find_component_base,  # noqa: F401
    _leaf_fields,  # noqa: F401
    _meta_from_model_file,  # noqa: F401
    read_component_meta,
)
from .reader_convergence import (
    _read_tears,  # noqa: F401
    judge,
    mark_empty,
    read_convergence,
    value_coverage,
)
from .reader_fields import (
    _CAS_FIELDS,  # noqa: F401
    _COMPONENT_PARENTS,  # noqa: F401
    _CP_SCAN_KEYS,  # noqa: F401
    _DBNAME_FIELDS,  # noqa: F401
    _DESCEND_MAX_DEPTH,  # noqa: F401
    _DESCEND_NAMES,  # noqa: F401
    _K_SCAN_KEYS,  # noqa: F401
    BLOCK_AREA_FIELDS,
    BLOCK_DUTY_FIELDS,
    BLOCK_POWER_FIELDS,
    BLOCK_TOWER_DUTY_FIELDS,
    CP_STREAM_NODES,
    EMPTY_COVERAGE,
    ENTHALPY_FIELDS,
    HEATX_BLOCK_FIELDS,
    HEATX_BLOCK_TYPES,
    K_STREAM_NODES,
    PUMP_BLOCK_FIELDS,
    PV_STREAM_PATHS,
    RUN_STATUS_FIELDS,
    STREAM_FIELDS,
    STREAM_VALUE_KEYS,
    UTILITY_BLOCK_TYPES,
    UTILITY_FIELDS,
    UTILITY_ISOTHERMAL_DT,
    UTILITY_ROOT,
    UTILITY_TYPE_PATHS,
    VISC_STREAM_PATHS,
    PhaseHook,
    Progress,
)
from .reader_nodes import (
    _looks_index,  # noqa: F401
    _squash,  # noqa: F401
    _unit_of,  # noqa: F401
    child_names,
    element_pairs,
    fetch,
    fetch_converted,
)
from .reader_props import (
    _cp_mass_from_molar,  # noqa: F401
    _lower_leaf,  # noqa: F401
    _scan_prop,  # noqa: F401
    _stream_mw,  # noqa: F401
    _to_cp,  # noqa: F401
    enrich_side_temperatures,
    heat_side_streams,
    read_hx_props,
    read_pump_fields,
    read_stream_hx_props,
    read_stream_vapor_pressure,
    read_stream_viscosity,
)
from .reader_streams import (
    _enthalpy_leaf,  # noqa: F401
    _flow_kw_from_mass,  # noqa: F401
    read_composition,
    read_streams,
    stream_type,
    unit_gaps,
)

__all__ = [
    "BLOCK_AREA_FIELDS",
    "BLOCK_DUTY_FIELDS",
    "BLOCK_POWER_FIELDS",
    "BLOCK_TOWER_DUTY_FIELDS",
    "CP_STREAM_NODES",
    "EMPTY_COVERAGE",
    "ENTHALPY_FIELDS",
    "HEATX_BLOCK_FIELDS",
    "HEATX_BLOCK_TYPES",
    "K_STREAM_NODES",
    "PUMP_BLOCK_FIELDS",
    "PV_STREAM_PATHS",
    "PhaseHook",
    "Progress",
    "RUN_STATUS_FIELDS",
    "STREAM_FIELDS",
    "STREAM_VALUE_KEYS",
    "UTILITY_BLOCK_TYPES",
    "UTILITY_FIELDS",
    "UTILITY_ISOTHERMAL_DT",
    "UTILITY_ROOT",
    "UTILITY_TYPE_PATHS",
    "VISC_STREAM_PATHS",
    "child_names",
    "element_pairs",
    "enrich_heat_utilities",
    "enrich_side_temperatures",
    "fetch",
    "fetch_converted",
    "heat_side_streams",
    "judge",
    "mark_empty",
    "read_block",
    "read_blocks",
    "read_case",
    "read_column_profiles",
    "read_component_meta",
    "read_composition",
    "read_connections",
    "read_convergence",
    "read_hx_props",
    "read_pump_fields",
    "read_stage_duty_ends",
    "read_stream_hx_props",
    "read_stream_vapor_pressure",
    "read_stream_viscosity",
    "read_streams",
    "read_utilities",
    "stream_type",
    "unit_gaps",
    "value_coverage",
]


def read_case(
    session,
    include_composition: bool = False,
    include_profiles: bool = True,
    progress: Progress | None = None,
    on_phase: PhaseHook | None = None,
) -> dict:
    """读一整个工况,返回可直接入库的 dict。"""
    t0 = time.time()

    def phase(name: str) -> None:
        if on_phase:
            try:
                on_phase(name)
            except Exception:
                pass  # 进度回调出错不能连累读取

    phase("读取流股")
    streams = read_streams(session, progress=progress, include_composition=include_composition)
    phase("读取设备")
    blocks = read_blocks(session, progress=progress)
    # 收敛判定要用逐台设备的运行状态,所以必须放在 blocks 之后
    phase("判定收敛状态")
    convergence = read_convergence(session, blocks)
    # 再补一刀:模型可能根本没运行过 —— 那种情况"没有任何信号",不能当 ok
    mark_empty(convergence, value_coverage(streams), convergence.get("run", {}).get("RUNID"))
    phase("读取连接关系")
    connections = read_connections(session, streams, blocks)
    phase("读取公用工程")
    utilities = read_utilities(session)
    enrich_heat_utilities(blocks, utilities)
    phase("补设备进出温度")
    enrich_side_temperatures(streams, blocks, connections)
    phase("读取泵参数")
    read_pump_fields(session, streams, blocks, connections)
    phase("焓平衡自检")
    stage_ends = read_stage_duty_ends(session, blocks)
    results = balance_rules.compute(streams, blocks, connections, stages=stage_ends)
    for block in blocks:
        block["balance"] = results.get(block["name"])
    phase("读取塔板剖面")
    profiles = read_column_profiles(session, blocks) if include_profiles else []

    phase("整理结果")
    components = []
    if streams:
        components = child_names(session.find(rf"\Data\Streams\{streams[0]['name']}\Output\X"))
    phase("读取组分字典")
    # 组分名只能取流股里的组分 ID:\Data\Components 的第一层是分组名,不是组分
    component_meta = read_component_meta(session, components)

    return {
        "model": {
            "path": session.model_path,
            "name": _model_name(session.model_path),  # 文件名,不是 COM 服务名
            "server": _doc_name(session),  # 'Aspen Plus 41.0 OLE 服务'
            "process_id": session.process_id,
            "read_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        },
        "convergence": convergence,
        "streams": streams,
        "blocks": blocks,
        "utilities": utilities,
        "columns": profiles,
        "connections": connections,
        "balance": results,
        "components": components,
        "component_meta": component_meta,
        "unit_gaps": unit_gaps(streams, blocks),
        "stats": {
            "stream_count": len(streams),
            "block_count": len(blocks),
            "column_count": len(profiles),
            "connection_count": len(connections),
            "balance_summary": balance_rules.summarize(results),
            "elapsed_sec": round(time.time() - t0, 1),
        },
    }


def _doc_name(session) -> str:
    try:
        return str(session.doc.Name)
    except Exception:
        return ""


def _model_name(path: str) -> str:
    """从路径取文件名(去掉目录),用作工况显示名。"""
    try:
        return str(path).replace("/", "\\").rsplit("\\", 1)[-1]
    except Exception:
        return str(path)
