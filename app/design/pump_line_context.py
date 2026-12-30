"""把「库里的管段记录 + 管道页选型结果 + 泵读数」拼成一份可渲染的泵管路视图。

纯计算在 `app/design/pump_line.py`;这里只负责口径对齐与视图拼装,给三个地方共用:
页面接口、Excel / AI 包导出、自测。所有入口都走同一函数,避免"页面一个数、
导出另一个数"。

`pipe.build()` 必须带**该模型存下来的管道页参数**;旧实现没传 options,
泵面板用的是默认流速,和管道页顶栏参数不一致(同一根管子两个 DN)。

一次请求里有多台泵时,`pipe.build()` 只该跑一次:它选的是**全表**流股,
和第几台泵无关。设备表给 27 台泵各跑一遍,实测 `/blocks` 要 0.80–0.90 s;
改走 `pipe_table_for()` 一次算好、`lines_for(..., pipe_table=...)` 共用,
同一份结果从 27 次降到 1 次。单个泵面板只有一个 block,走默认路径即可。

取数不在这里做:SQL 与 `app.store` 的访问由 `app/store/pump_line.py` 实现,
`app.store` 导入时通过 `bind_store()` 注入;本模块只保留纯计算与口径对齐,
不直接 import `app.store` / `sqlite3`,也不写 SQL。
"""

from __future__ import annotations

import json

from app.design import pipe as pipe_calc
from app.design import pump_line

_store = None


def bind_store(store) -> None:
    """绑定取数端口(由 `app.store` 在导入时注入,design 层不直接依赖 store)。"""
    global _store
    _store = store


def _require_store():
    if _store is None:
        raise RuntimeError("泵管路取数端口未绑定:请先导入 app.store")
    return _store


def default_pipe_options() -> dict:
    """管道页参数的内置默认值,与 `GET /pipes` 的默认口径一致。"""
    return {
        "velocity": dict(pipe_calc.DEFAULT_VELOCITY),
        "pressure_factor": 1.15,
        "pressure_add_mpa": 0.15,
        "pressure_floor_mpa": 1.0,
        "max_dn": 1000,
        "material": "S30408",
        "pipe_type": "auto",
        "weld_joint_factor": None,
        "static_head_m": 0.0,
        "design_pressure_override_mpa": None,
        # GB 50235-2010 §8.6 试压参数:默认液压、20 ℃、气压未确认、不乘温度修正
        "test_medium": "auto",
        "test_temp_c": pipe_calc.data.TEST_TEMP_C,
        "pneumatic_ok": False,
        "pneumatic_temp_correction": False,
        "test_pressure_override_mpa": None,
    }


def _merge_options(stored: dict | None) -> dict:
    base = default_pipe_options()
    if not isinstance(stored, dict):
        return base
    out = {**base, **{k: v for k, v in stored.items() if v is not None}}
    if isinstance(stored.get("velocity"), dict):
        out["velocity"] = {**base["velocity"], **stored["velocity"]}
    # 旧库可能存过 K_p < 1 的死区值。读侧统一抬到 1.0,避免页面/泵面板/导出
    # 三条路径继续用低于操作表压的设计压力;下次保存按新校验落成 ≥1.0。
    try:
        out["pressure_factor"] = max(1.0, float(out.get("pressure_factor")))
    except (TypeError, ValueError):
        out["pressure_factor"] = base["pressure_factor"]
    return out


def options_for(conn, case_id: int) -> dict:
    """该模型当前生效的管道页参数(存过就用存的,没存用默认)。"""
    store = _require_store()
    return _merge_options(store.read_pipe_options(conn, case_id))


def _pipe_rows(conn, case_id: int, *, blocks, streams, connections, options):
    """跑一次管道选型;标准表没录全时返回错误文本,不造空表。"""
    try:
        result = pipe_calc.build(streams, blocks, connections, options=options)
        return result.get("rows") or [], result.get("missing") or [], ""
    except pipe_calc.TablesNotReady as exc:
        return [], [], str(exc)
    except Exception as exc:  # 坏数据不该让整个泵面板打不开
        return [], [], f"管道选型失败:{exc}"


def pipe_table_for(
    conn, case_id: int, *, blocks=None, streams=None, connections=None, options: dict | None = None
) -> dict:
    """跑**一次**全表管道选型,结果给同一次请求里的多台泵共用。

    `pipe.build()` 选的是全表流股,和第几台泵无关;每台泵各跑一遍纯属重复劳动
    (27 台泵 × 27 ms ≈ 0.9 s,实测设备表 0.80–0.90 s)。返回值原样传给
    `lines_for(..., pipe_table=...)` 即可,数字与单台自己算完全一致。

    返回 `{options, rows, missing, error}`。`error` 是标准表没录全时的中文原因,
    此时 rows 为空,由 `lines_for` 按"表格给不出规格"照常展示。
    """
    store = _require_store()

    streams = [
        dict(s) for s in (streams if streams is not None else store.read_streams(conn, case_id))
    ]
    blocks = [dict(b) for b in (blocks if blocks is not None else store.read_blocks(conn, case_id))]
    connections = [
        dict(c)
        for c in (connections if connections is not None else store.read_connections(conn, case_id))
    ]
    options = _merge_options(options if options is not None else options_for(conn, case_id))
    rows, missing, error = _pipe_rows(
        conn,
        case_id,
        blocks=blocks,
        streams=streams,
        connections=connections,
        options=options,
    )
    return {"options": options, "rows": rows, "missing": missing, "error": error}


def lines_for(
    conn,
    case_id: int,
    block: dict,
    *,
    blocks=None,
    streams=None,
    connections=None,
    options: dict | None = None,
    saved: dict | None = None,
    pipe_table: dict | None = None,
) -> dict:
    """一台泵的两侧管段视图(含合计、修正 NPSHₐ、三态)。

    `pipe_table` 传 `pipe_table_for()` 的结果时不再自己跑选型 —— 同一次请求里
    多台泵共用一份,数字不变,只是不再重复计算。
    """
    store = _require_store()

    block = dict(block)
    streams = [
        dict(s) for s in (streams if streams is not None else store.read_streams(conn, case_id))
    ]
    blocks = [dict(b) for b in (blocks if blocks is not None else store.read_blocks(conn, case_id))]
    connections = [
        dict(c)
        for c in (connections if connections is not None else store.read_connections(conn, case_id))
    ]
    table = (
        pipe_table
        if pipe_table is not None
        else pipe_table_for(
            conn, case_id, blocks=blocks, streams=streams, connections=connections, options=options
        )
    )
    options = table["options"]
    rows, missing, tables_error = table["rows"], table["missing"], table["error"]

    if saved is None:
        # 未显式传台账时按位号自动读(含同模型旧版本兜底),避免漏传 saved 导致 NPSHᵣ
        # 与 NPSH 基准在页面、导出、MCP 之间悄悄不一致。
        saved = store.find_pump_selection(conn, case_id, block["name"])["row"]

    picks = store.read_pump_stream_pick(conn, case_id, block["name"])
    names = pump_line.stream_side(connections, block["name"], "in", picks.get("suction")).get(
        "streams", []
    ) + pump_line.stream_side(connections, block["name"], "out", picks.get("discharge")).get(
        "streams", []
    )
    runs, run_sources = store.pipe_runs_for(conn, case_id, names)

    if tables_error:
        # 表格给不出规格时仍返回两侧流股与状态,只把原因说清楚
        missing = [{"stream": s, "reason": tables_error} for s in names]

    view = pump_line.compute(
        block,
        connections,
        streams,
        rows,
        missing,
        runs=runs,
        saved=saved,
        eps_mm=options.get("roughness_mm"),
        picks=picks,
    )
    view["options"] = options
    view["picks"] = picks
    view["run_sources"] = run_sources
    view["tables_error"] = tables_error
    view["has_runs"] = bool(runs)
    # 借来的旧版本只用于回显,不能把它的 version 带进保存:
    # 写入目标是当前工况(可能还没有这条记录,version=0),否则每次保存都 409。
    for side in ("suction", "discharge"):
        line = view.get(side)
        if line and line.get("stream") in run_sources:
            line["version"] = 0
            if isinstance(line.get("run"), dict):
                line["run"]["version"] = 0
    return view


FITTING_ZETA = {
    "el90": 0.75,
    "gate": 0.17,  # 全开闸阀;半开需按实际开度另计
    "globe": 9.5,
    "check": 2.0,
    "reducer": 0.04,
}


def legacy_of(conn, case_id: int, block: str) -> dict | None:
    """旧单一 Σhf 的迁移状态;没有可迁移内容返回 None。"""
    store = _require_store()

    row = store.read_pump_design_legacy(conn, case_id, block)
    if row is None:
        return None
    has_old = any(row.get(k) is not None for k in ("hf_m", "l_m", "zeta_json", "dz_m"))
    if not has_old and not row.get("legacy_split"):
        return None
    fittings = {}
    zeta_sum = None
    legacy_id = None
    raw = row.get("zeta_json")
    if raw:
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            fittings = parsed.get("fittings") if isinstance(parsed.get("fittings"), dict) else {}
            for key_name in ("zeta", "zeta_sum"):
                if isinstance(parsed.get(key_name), (int, float)):
                    zeta_sum = float(parsed[key_name])
                    break
            overrides = parsed.get("overrides")
            if isinstance(overrides, dict) and isinstance(overrides.get("id_mm"), (int, float)):
                legacy_id = float(overrides["id_mm"])
    if zeta_sum is None and fittings:
        zeta_sum = sum(float(qty or 0) * FITTING_ZETA.get(k, 0.0) for k, qty in fittings.items())
    return {
        "block": block,
        "hf_m": row.get("hf_m"),
        "dz_m": row.get("dz_m"),
        "l_m": row.get("l_m"),
        "zeta_sum": zeta_sum,
        "fittings": fittings,
        "legacy_id_mm": legacy_id,
        "legacy_split": row.get("legacy_split"),
        "legacy_total_hf": row.get("legacy_total_hf"),
        "needs_choice": not row.get("legacy_split"),
    }


def legacy_candidates(conn, case_id: int, blocks=None) -> list[dict]:
    """需要迁移向导的泵(旧 Σhf 还在、且没做过归属选择)。"""
    store = _require_store()

    blocks = blocks if blocks is not None else store.read_blocks(conn, case_id)
    out = []
    for block in blocks:
        item = legacy_of(conn, case_id, str(block.get("name")))
        if item and item["needs_choice"]:
            out.append(item)
    return out


def freeze_state(conn, case_id: int) -> dict:
    """哪些管段被人工 DN 冻结了(改管道页参数不会再动它们)。

    冻结是显式选择,不是故障;改参数前要让人知道"这几根不会跟着变"。
    """
    store = _require_store()

    rows = store.read_frozen_pipe_runs(conn, case_id)
    return {
        "count": len(rows),
        "streams": [
            {
                "stream": r["stream"],
                "dn": r["dn_override"],
                "custom": bool(r["od_override_mm"] and r["wall_override_mm"]),
            }
            for r in rows
        ],
    }
