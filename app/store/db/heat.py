"""换热器设计输入、选型台账与流股物性缓存存储。"""

from __future__ import annotations

import json
import sqlite3
import time

_HX_DESIGN_COLUMNS = (
    "utility_id",
    "utility_mode",
    "utility_key",
    "utility_t_in_c",
    "utility_t_out_c",
    "utility_phase",
    "utility_p_op_bar",
    "tube_fluid",
    "tube_fluid_source",
    "p_design_tube_bar",
    "p_design_shell_bar",
    "t_design_tube_c",
    "t_design_shell_c",
    "dp_allow_tube_bar",
    "dp_allow_shell_bar",
    "t_design_offset_c",
    "fouling_tube",
    "fouling_shell",
    "fouling_tube_key",
    "fouling_shell_key",
    "u_assumed",
    "u_ref_key",
    "margin",
    "f_correction",
    "area_source",
    "area_manual_m2",
    "area_nominal_m2",
    "geom_tube_od_mm",
    "geom_tube_wall_mm",
    "geom_tube_length_mm",
    "geom_tube_passes",
    "geom_tube_pitch_mm",
    "geom_tube_count",
    "geom_arrangement",
    "geom_shell_od_mm",
    "geom_shell_id_mm",
    "geom_baffle_type",
    "geom_baffle_spacing_mm",
    "geom_baffle_cut",
    "geom_baffle_orient",
    "geom_source",
    "std_row_key",
    "nozzle_tube_in_mm",
    "nozzle_tube_out_mm",
    "nozzle_shell_in_mm",
    "nozzle_shell_out_mm",
    "head_code",
    "shell_code",
    "rear_code",
    "bundle_grade",
    "note",
)


_HX_SELECTION_COLUMNS = (
    "model_no",
    "service_name",
    "qty",
    "shell_material",
    "tube_material",
    "std_code",
    "note",
)


def save_hx_design(conn: sqlite3.Connection, model_key: str, block: str, values: dict) -> bool:
    """写一台设备的换热器设计输入(upsert,version 自增)。

    只写 `_HX_DESIGN_COLUMNS` 里的列;未知键直接忽略,避免拼 SQL 注入。
    values 为空也允许写,但至少要有一列,否则返回 False。
    """
    clean = {k: values[k] for k in _HX_DESIGN_COLUMNS if k in values}
    if not model_key or not block or not clean:
        return False
    clean["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    columns = ["model_key", "block", *clean.keys(), "version"]
    placeholders = ",".join("?" for _ in columns)
    updates = ",".join(f"{k}=excluded.{k}" for k in clean)
    sql = (
        f"INSERT INTO hx_design ({','.join(columns)}) VALUES ({placeholders}) "
        f"ON CONFLICT(model_key, block) DO UPDATE SET {updates}, "
        "version=hx_design.version+1"
    )
    conn.execute(sql, [model_key, block, *clean.values(), 0])
    conn.commit()
    return True


def read_hx_design(conn: sqlite3.Connection, model_key: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM hx_design WHERE model_key=? ORDER BY block", (model_key,)
    ).fetchall()


def get_hx_design(conn: sqlite3.Connection, model_key: str, block: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM hx_design WHERE model_key=? AND block=?", (model_key, block)
    ).fetchone()
    return dict(row) if row else None


def save_hx_selection(conn: sqlite3.Connection, model_key: str, block: str, values: dict) -> bool:
    """写选型台账(upsert)。"""
    clean = {k: values[k] for k in _HX_SELECTION_COLUMNS if k in values}
    if not model_key or not block or not clean:
        return False
    clean["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    columns = ["model_key", "block", *clean.keys()]
    placeholders = ",".join("?" for _ in columns)
    updates = ",".join(f"{k}=excluded.{k}" for k in clean)
    sql = (
        f"INSERT INTO hx_selection ({','.join(columns)}) VALUES ({placeholders}) "
        f"ON CONFLICT(model_key, block) DO UPDATE SET {updates}"
    )
    conn.execute(sql, [model_key, block, *clean.values()])
    conn.commit()
    return True


def read_hx_selection(conn: sqlite3.Connection, model_key: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM hx_selection WHERE model_key=? ORDER BY block", (model_key,)
    ).fetchall()


def save_hx_props(conn: sqlite3.Connection, case_id: int, stream: str, values: dict) -> bool:
    """写一条物性缓存(Phase 2 用)。`unit_gaps` 传列表,入库存 JSON。"""
    clean = {k: values[k] for k in ("mu_cp", "cp_jkgk", "k_wmk", "source") if k in values}
    if "unit_gaps" in values:
        clean["unit_gaps"] = json.dumps(list(values["unit_gaps"] or []), ensure_ascii=False)
    if not case_id or not stream or not clean:
        return False
    clean["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    columns = ["case_id", "stream", *clean.keys()]
    placeholders = ",".join("?" for _ in columns)
    updates = ",".join(f"{k}=excluded.{k}" for k in clean)
    sql = (
        f"INSERT INTO hx_props ({','.join(columns)}) VALUES ({placeholders}) "
        f"ON CONFLICT(case_id, stream) DO UPDATE SET {updates}"
    )
    conn.execute(sql, [case_id, stream, *clean.values()])
    conn.commit()
    return True


def read_hx_props(conn: sqlite3.Connection, case_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM hx_props WHERE case_id=? ORDER BY stream", (case_id,)
    ).fetchall()
