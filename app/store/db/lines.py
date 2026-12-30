"""管段记录(乐观锁)、管道页参数与泵两侧流股指定存储。"""

from __future__ import annotations

import json
import sqlite3

from .queries import model_case_candidates, model_key
from .schema import _now


class VersionConflict(RuntimeError):
    """提交的版本号与库里的不一致(有人在别处改过)。"""

    def __init__(self, current: int):
        self.current_version = int(current)
        super().__init__("pipe_run 版本冲突")


RUN_NUM_FIELDS = (
    "l_m",
    "zeta_sum",
    "lambda_manual",
    "dz_m",
    "dn_override",
    "od_override_mm",
    "wall_override_mm",
    "mu_cp",
)


RUN_INPUT_FIELDS = (*RUN_NUM_FIELDS, "lambda_method", "fittings_json", "note")


def _run_row(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    data = {k: row[k] for k in (*RUN_INPUT_FIELDS, "version", "updated_at")}
    raw = data.get("fittings_json")
    try:
        data["fittings"] = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        data["fittings"] = {}  # 坏 JSON 只影响管件数量,不让整行读不出来
    return data


def read_pipe_run(conn: sqlite3.Connection, key: str, stream: str) -> dict | None:
    """读一条管段记录(当前身份键);没有返回 None。"""
    key = str(key or "").strip()
    name = str(stream or "").strip()
    if not key or not name:
        return None
    row = conn.execute(
        f"SELECT {', '.join((*RUN_INPUT_FIELDS, 'version', 'updated_at'))} "
        "FROM pipe_run WHERE model_key = ? AND stream = ?",
        (key, name),
    ).fetchone()
    return _run_row(row)


def save_pipe_run(
    conn: sqlite3.Connection,
    key: str,
    stream: str,
    values: dict,
    expected_version: int = 0,
) -> tuple[bool, int]:
    """写一条管段记录,返回 `(是否写入, 新版本号)`;全空即删行。

    `expected_version` 是客户端读到的版本:与库里不一致就抛 `VersionConflict`,
    不静默覆盖(两个页面都能写同一行,这是唯一的冲突出口)。
    """
    key = str(key or "").strip()
    name = str(stream or "").strip()
    if not key or not name:
        return False, 0

    row = conn.execute(
        "SELECT version FROM pipe_run WHERE model_key = ? AND stream = ?", (key, name)
    ).fetchone()
    current = int(row["version"]) if row is not None else 0
    if int(expected_version or 0) != current:
        raise VersionConflict(current)

    vals = {k: values.get(k) for k in RUN_INPUT_FIELDS}
    empty = (
        not vals.get("fittings_json")
        and not vals.get("note")
        and all(vals.get(k) is None for k in RUN_NUM_FIELDS)
        and not vals.get("lambda_method")
    )
    if empty:
        if row is not None:
            conn.execute("DELETE FROM pipe_run WHERE model_key = ? AND stream = ?", (key, name))
            conn.commit()
        return False, 0

    next_version = current + 1
    cols = ", ".join(("model_key", "stream", *RUN_INPUT_FIELDS, "version", "updated_at"))
    marks = ", ".join("?" for _ in range(len(RUN_INPUT_FIELDS) + 4))
    updates = ", ".join(f"{f} = excluded.{f}" for f in RUN_INPUT_FIELDS)
    conn.execute(
        f"""
        INSERT INTO pipe_run ({cols}) VALUES ({marks})
        ON CONFLICT(model_key, stream)
        DO UPDATE SET {updates}, version = excluded.version, updated_at = excluded.updated_at
        """,
        (
            key,
            name,
            *(vals.get(f) for f in RUN_INPUT_FIELDS),
            next_version,
            _now(),
        ),
    )
    conn.commit()
    return True, next_version


def find_pipe_run(conn: sqlite3.Connection, case_id: int, stream: str) -> dict:
    """读一条管段记录:当前身份键优先,没有就借同模型旧版本(口径同台账)。"""
    key = model_key(conn, case_id)
    row = read_pipe_run(conn, key, stream)
    if row is not None:
        return {"row": row, "key": key, "via": "current", "source": None}
    for candidate in model_case_candidates(conn, case_id):
        sibling_key = model_key(conn, candidate["case_id"])
        if not sibling_key or sibling_key == key:
            continue
        row = read_pipe_run(conn, sibling_key, stream)
        if row is not None:
            return {"row": row, "key": sibling_key, "via": "same-model", "source": candidate}
    return {"row": None, "key": key, "via": "none", "source": None}


def pipe_runs_for(conn: sqlite3.Connection, case_id: int, streams) -> tuple[dict, dict]:
    """一次取多条流股的管段记录(给泵两侧与导出用)。

    返回 `({stream: 行}, {stream: 来源})`;来源与 `find_pipe_run` 同口径,
    只在确实借了旧版本时才有值。
    """
    rows: dict[str, dict] = {}
    sources: dict[str, dict] = {}
    for stream in {str(s) for s in streams or [] if s}:
        found = find_pipe_run(conn, case_id, stream)
        if found["row"] is not None:
            rows[stream] = found["row"]
            if found["source"]:
                sources[stream] = found["source"]
    return rows, sources


def read_frozen_pipe_runs(conn: sqlite3.Connection, key: str) -> list[dict]:
    """被人工 DN / 外径壁厚冻结的管段(改管道页参数不会再动它们)。"""
    key = str(key or "").strip()
    if not key:
        return []
    rows = conn.execute(
        "SELECT stream, dn_override, od_override_mm, wall_override_mm "
        "FROM pipe_run WHERE model_key = ? "
        "AND (dn_override IS NOT NULL OR od_override_mm IS NOT NULL)",
        (key,),
    ).fetchall()
    return [dict(row) for row in rows]


def read_pipe_options(conn: sqlite3.Connection, key: str) -> dict | None:
    """该模型的管道页参数;没存过返回 None(调用方用内置默认值)。"""
    key = str(key or "").strip()
    if not key:
        return None
    row = conn.execute(
        "SELECT options_json FROM pipe_setting WHERE model_key = ?", (key,)
    ).fetchone()
    if row is None:
        return None
    try:
        data = json.loads(row["options_json"])
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def save_pipe_options(conn: sqlite3.Connection, key: str, options: dict) -> bool:
    """存该模型的管道页参数;整份替换(None / 空对象 = 删除,回到默认)。"""
    key = str(key or "").strip()
    if not key:
        return False
    if not options:
        cur = conn.execute("DELETE FROM pipe_setting WHERE model_key = ?", (key,))
        conn.commit()
        return cur.rowcount > 0
    conn.execute(
        """
        INSERT INTO pipe_setting (model_key, options_json, updated_at)
        VALUES (?,?,?)
        ON CONFLICT(model_key)
        DO UPDATE SET options_json = excluded.options_json, updated_at = excluded.updated_at
        """,
        (key, json.dumps(options, ensure_ascii=False, separators=(",", ":")), _now()),
    )
    conn.commit()
    return True
