"""整份快照的事务写入与行映射(只做 SQLite 落库,不解释业务判定)。"""

from __future__ import annotations

import json
import sqlite3

from app.provenance import SourceInfo, SourceKind


def _stream_row(s: dict, case_id: int) -> tuple:
    return (
        case_id,
        s.get("name"),
        s.get("temperature_c"),
        s.get("pressure_bar"),
        s.get("mass_flow_kgh"),
        s.get("mole_flow_kmolh"),
        s.get("vap_frac"),
        s.get("vol_flow_m3h"),
        s.get("enthalpy_kjkg"),
        s.get("enthalpy_kjkmol"),
        s.get("enthalpy_flow_kw"),
        s.get("stream_type") or None,
        json.dumps(s.get("raw", {}), ensure_ascii=False),
    )


def _conn_row(c: dict, case_id: int) -> tuple:
    return (
        case_id,
        c.get("block"),
        c.get("direction"),
        c.get("stream"),
        c.get("side") or "",
        c.get("port") or "",
        c.get("stage"),
        c.get("source"),
        c.get("seq"),
    )


def _comp_row(stream: dict, comp: dict, case_id: int) -> tuple:
    return (
        case_id,
        stream["name"],
        comp["component"],
        comp.get("x_liq"),
        comp.get("y_vap"),
        comp.get("mass_flow_kgh"),
    )


def _block_row(b: dict, case_id: int) -> tuple:
    return (
        case_id,
        b.get("name"),
        b.get("type"),
        b.get("duty_kw"),
        b.get("power_kw"),
        b.get("area_m2"),
        b.get("nstage"),
        b.get("top_temp_c"),
        b.get("bottom_temp_c"),
        b.get("status"),
        b.get("message"),
        b.get("head_m"),
        b.get("flow_m3h"),
        b.get("pump_eff"),
        b.get("p_in_bar"),
        b.get("p_out_bar"),
        b.get("dp_bar"),
        b.get("rho_kgm3"),
        b.get("pump_vap_frac"),
        b.get("mu_cp"),
        b.get("motor_kw"),
        b.get("pv_bar"),
        b.get("pv_source"),
        b.get("inlet_temp_c"),
        b.get("outlet_temp_c"),
        b.get("cold_in_temp_c"),
        b.get("cold_out_temp_c"),
        b.get("outlet_vap_frac"),
        b.get("cond_duty_kw"),
        b.get("reb_duty_kw"),
        (b.get("balance") or {}).get("dh_kw"),
        (b.get("balance") or {}).get("ref_kw"),
        (b.get("balance") or {}).get("ref_kind"),
        (b.get("balance") or {}).get("balance_state"),
        (b.get("balance") or {}).get("balance_note"),
        json.dumps(b.get("raw", {}), ensure_ascii=False),
        b.get("power_source"),
        b.get("ua_wk"),
        b.get("hx_dtlm_c"),
        b.get("hx_f_factor"),
        b.get("hx_u_design_wm2k"),
        b.get("util_id"),
        b.get("util_type"),
        b.get("util_medium"),
        b.get("util_t_in_c"),
        b.get("util_t_out_c"),
        b.get("util_enth_in_kjkg"),
        b.get("util_enth_out_kjkg"),
        b.get("util_mass_flow_kgh"),
        b.get("util_isothermal"),
        b.get("util_source"),
    )


def _stage_row(col: dict, st: dict, case_id: int) -> tuple:
    return (
        case_id,
        col["block"],
        st.get("stage"),
        st.get("temperature_c"),
        st.get("pressure_bar"),
        st.get("liq_flow"),
        st.get("vap_flow"),
        st.get("duty_kw"),
    )


def _insert_case(
    conn: sqlite3.Connection, case: dict, model_hash: str | None, source: SourceInfo
) -> int:
    source_kind = source.kind.value if isinstance(source.kind, SourceKind) else str(source.kind)
    conv = case.get("convergence", {})
    model = case.get("model", {})
    run = conv.get("run", {})
    stats = case.get("stats", {})
    gaps = case.get("unit_gaps") or {}
    cur = conn.execute(
        """
INSERT INTO cases (model_path, model_name, model_hash, read_at, run_id,
                           run_date, run_user, aspen_version, severity, converged,
                           reasons_json, errtxt, status_json, tear_json,
                           block_errors, block_warnings, unit_gaps, unit_gaps_json,
                           stream_count, block_count, elapsed_sec, source_kind, source_json)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
""",
        (
            model.get("path") or "",
            model.get("name"),
            model_hash,
            model.get("read_at") or "",
            run.get("RUNID"),
            run.get("ITDATE"),
            run.get("USER"),
            run.get("VERNO"),
            conv.get("severity"),
            1 if conv.get("converged") else 0,
            json.dumps(conv.get("reasons", []), ensure_ascii=False),
            conv.get("errtxt"),
            json.dumps(conv.get("codes", {}), ensure_ascii=False),
            json.dumps(conv.get("tears", []), ensure_ascii=False),
            json.dumps(conv.get("block_errors", []), ensure_ascii=False),
            json.dumps(conv.get("block_warnings", []), ensure_ascii=False),
            gaps.get("count"),
            json.dumps(gaps, ensure_ascii=False),
            stats.get("stream_count"),
            stats.get("block_count"),
            stats.get("elapsed_sec"),
            source_kind,
            json.dumps(source.as_dict(), ensure_ascii=False),
        ),
    )
    return int(cur.lastrowid)


def _insert_streams(conn: sqlite3.Connection, case_id: int, streams: list[dict]) -> None:
    rows = [_stream_row(s, case_id) for s in streams]
    if rows:
        conn.executemany(
            """
INSERT INTO streams (
            case_id, name, temperature_c, pressure_bar, mass_flow_kgh,
            mole_flow_kmolh, vap_frac, vol_flow_m3h,
            enthalpy_kjkg, enthalpy_kjkmol, enthalpy_flow_kw, stream_type, raw_json
        )
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
""",
            rows,
        )


def _insert_connections(conn: sqlite3.Connection, case_id: int, connections: list[dict]) -> None:
    rows = [_conn_row(c, case_id) for c in connections]
    if rows:
        conn.executemany(
            """
INSERT OR REPLACE INTO connections
                (case_id, block, direction, stream, side, port, stage, source, seq)
            VALUES (?,?,?,?,?,?,?,?,?)
""",
            rows,
        )


def _insert_composition(
    conn: sqlite3.Connection,
    case_id: int,
    streams: list[dict],
    component_meta: list[dict],
) -> None:
    comp_rows = [
        _comp_row(stream, comp, case_id)
        for stream in streams
        for comp in stream.get("composition") or []
    ]
    if comp_rows:
        conn.executemany(
            """
INSERT INTO stream_components
                (case_id, stream, component, x_liq, y_vap, mass_flow_kgh)
            VALUES (?,?,?,?,?,?)
""",
            comp_rows,
        )
    meta_rows = [
        (case_id, m.get("component"), m.get("cas"), m.get("dbname"))
        for m in component_meta
        if m.get("component")
    ]
    if meta_rows:
        conn.executemany(
            "INSERT OR REPLACE INTO components (case_id, component, cas, dbname) VALUES (?,?,?,?)",
            meta_rows,
        )


def _insert_blocks(conn: sqlite3.Connection, case_id: int, blocks: list[dict]) -> None:
    rows = [_block_row(b, case_id) for b in blocks]
    if rows:
        conn.executemany(
            """
INSERT INTO blocks (case_id, name, type, duty_kw, power_kw, area_m2, nstage,
                            top_temp_c, bottom_temp_c, status, message,
                            head_m, flow_m3h, pump_eff, p_in_bar, p_out_bar, dp_bar,
                            rho_kgm3, pump_vap_frac, mu_cp, motor_kw, pv_bar, pv_source,
                            inlet_temp_c, outlet_temp_c, cold_in_temp_c, cold_out_temp_c,
                            outlet_vap_frac, cond_duty_kw, reb_duty_kw,
                            dh_kw, ref_kw, ref_kind, balance_state, balance_note, raw_json,
                            power_source,
                            ua_wk, hx_dtlm_c, hx_f_factor, hx_u_design_wm2k,
                            util_id, util_type, util_medium, util_t_in_c, util_t_out_c,
                            util_enth_in_kjkg, util_enth_out_kjkg, util_mass_flow_kgh,
                            util_isothermal, util_source)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,
                ?,?,?,?,?,?,?,?,?,?,?,?,?,?)
""",
            rows,
        )


def _insert_stages(conn: sqlite3.Connection, case_id: int, columns: list[dict]) -> None:
    stage_rows = [_stage_row(col, st, case_id) for col in columns for st in col.get("stages", [])]
    if stage_rows:
        conn.executemany(
            """
INSERT INTO column_stages (case_id, block, stage, temperature_c, pressure_bar,
                                       liq_flow, vap_flow, duty_kw)
            VALUES (?,?,?,?,?,?,?,?)
""",
            stage_rows,
        )


def save_case(conn: sqlite3.Connection, case: dict, source: SourceInfo | None = None) -> int:
    """把快照整份事务写入库中,返回 case_id;任一步失败回滚整份快照。

    `source` 只记录快照来源类别(默认 Aspen COM),不改变模型身份 `model_hash` 的计算。
    """
    from app.design import model_identity

    info = source or SourceInfo.from_dict(case.get("source"))
    model_hash = model_identity.hash_file((case.get("model") or {}).get("path"))
    with conn:
        case_id = _insert_case(conn, case, model_hash, info)
        _insert_streams(conn, case_id, case.get("streams", []))
        _insert_connections(conn, case_id, case.get("connections", []))
        _insert_composition(
            conn, case_id, case.get("streams", []), case.get("component_meta") or []
        )
        _insert_blocks(conn, case_id, case.get("blocks", []))
        _insert_stages(conn, case_id, case.get("columns", []))
    return case_id
