"""工况与流股/设备/连接/塔剖面的基础查询及模型身份匹配。"""

from __future__ import annotations

import sqlite3


def list_cases(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id, read_at, model_name, severity, converged, stream_count, block_count, "
        "source_kind FROM cases ORDER BY id DESC"
    ).fetchall()


def get_case(conn: sqlite3.Connection, case_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()


def latest_case(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM cases ORDER BY id DESC LIMIT 1").fetchone()


def read_streams(conn: sqlite3.Connection, case_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM streams WHERE case_id = ? ORDER BY name", (case_id,)
    ).fetchall()


def read_blocks(conn: sqlite3.Connection, case_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM blocks WHERE case_id = ? ORDER BY name", (case_id,)
    ).fetchall()


def read_connections(conn: sqlite3.Connection, case_id: int) -> list[sqlite3.Row]:
    """某个工况的设备 ↔ 流股连接关系(按写入顺序)。"""
    return conn.execute(
        "SELECT block, direction, stream, side, port, stage, source, seq "
        "FROM connections WHERE case_id = ? ORDER BY seq, block, direction, stream",
        (case_id,),
    ).fetchall()


def read_column_stages(conn: sqlite3.Connection, case_id: int, block: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM column_stages WHERE case_id = ? AND block = ? ORDER BY stage",
        (case_id, block),
    ).fetchall()


def balance_summary(conn: sqlite3.Connection, case_id: int) -> dict:
    """某个工况的焓平衡四态台数(给首页仪表盘用)。"""
    counts = {"ok": 0, "bad": 0, "no_data": 0, "skip": 0}
    for row in conn.execute(
        "SELECT balance_state, COUNT(*) AS n FROM blocks WHERE case_id = ? GROUP BY balance_state",
        (case_id,),
    ):
        key = row["balance_state"]
        if key in counts:
            counts[key] = row["n"]
    return counts


def list_columns(conn: sqlite3.Connection, case_id: int) -> list[sqlite3.Row]:
    """某个工况里存了剖面的塔。"""
    return conn.execute(
        "SELECT block, COUNT(*) AS stage_count FROM column_stages "
        "WHERE case_id = ? GROUP BY block ORDER BY block",
        (case_id,),
    ).fetchall()


def previous_case_same_model(conn: sqlite3.Connection, case_id: int) -> int | None:
    """同一模型里更早的一个工况 id;没有返回 None。

    按模型身份键匹配(内容哈希优先、老工况退回文件名),与
    `model_identity.key_of()` 口径一致 —— 别只改这一处。
    """
    from app.design import model_identity

    target = conn.execute(
        "SELECT model_hash, model_name FROM cases WHERE id = ?", (case_id,)
    ).fetchone()
    if target is None:
        return None
    key = model_identity.key_of(target["model_hash"], target["model_name"])
    if not key:
        return None
    row = conn.execute(
        """
        SELECT id FROM cases
        WHERE id < ?
          AND (CASE WHEN model_hash IS NOT NULL AND model_hash <> ''
                    THEN 'sha256:' || model_hash
                    ELSE COALESCE(model_name, '') END) = ?
        ORDER BY id DESC LIMIT 1
        """,
        (case_id, key),
    ).fetchone()
    return int(row["id"]) if row else None


def model_key(conn: sqlite3.Connection, case_id: int) -> str:
    """这个工况的模型身份键;没这个工况返回空串。

    所有「按模型挂」的读写都走这里,别再各自从 cases 里直接取 model_name,
    否则身份口径又会出现只改一处的分叉。
    """
    from app.design import model_identity

    row = conn.execute(
        "SELECT model_hash, model_name FROM cases WHERE id = ?", (case_id,)
    ).fetchone()
    if row is None:
        return ""
    return model_identity.key_of(row["model_hash"], row["model_name"])


def delete_case(conn: sqlite3.Connection, case_id: int) -> dict:
    """删掉一个工况及其全部明细,返回各表删除的行数。

    明细表显式删除,不依赖 `ON DELETE CASCADE`(外键 pragma 在不同连接上未必生效)。
    """
    counts: dict[str, int] = {}
    for table in (
        "components",
        "connections",
        "stream_components",
        "column_stages",
        "blocks",
        "streams",
    ):
        cur = conn.execute(f"DELETE FROM {table} WHERE case_id = ?", (case_id,))
        counts[table] = cur.rowcount
    conn.execute("DELETE FROM cases WHERE id = ?", (case_id,))
    conn.commit()
    return counts


def model_case_candidates(conn: sqlite3.Connection, case_id: int) -> list[dict]:
    """比当前工况更早的**同一份模型文件**的工况,按可信度分两档排序。

    档位(`match`):
      * `same-version` —— 身份键完全相同(同一内容哈希 / 都退回文件名);
      * `same-path`    —— 同一份模型文件(路径相同)、内容已变(保存过)。

    **不按文件名匹配**:同名不同路径可能是别人发来的另一份模型,拿它的手填值
    会串库 —— 这正是当初把身份从文件名升级成内容哈希要解决的问题。模型只是
    被移动 / 改名而内容没动时,哈希不变,仍会落在 `same-version` 档。

    档内按工况 id 倒序(最近的在前)。返回 [{case_id, read_at, match}]。
    """
    from app.design import model_identity

    target = conn.execute(
        "SELECT id, model_path, model_name, model_hash FROM cases WHERE id = ?", (case_id,)
    ).fetchone()
    if target is None:
        return []
    target_key = model_identity.key_of(target["model_hash"], target["model_name"])
    path = str(target["model_path"] or "").strip()

    tiers: dict[str, list[dict]] = {"same-version": [], "same-path": []}
    for row in conn.execute(
        "SELECT id, model_path, model_name, model_hash, read_at FROM cases WHERE id < ?",
        (case_id,),
    ):
        if target_key and model_identity.key_of(row["model_hash"], row["model_name"]) == target_key:
            tier = "same-version"
        elif path and str(row["model_path"] or "").strip() == path:
            tier = "same-path"
        else:
            continue
        tiers[tier].append({"case_id": int(row["id"]), "read_at": row["read_at"], "match": tier})

    out: list[dict] = []
    for tier in ("same-version", "same-path"):
        out.extend(sorted(tiers[tier], key=lambda entry: entry["case_id"], reverse=True))
    return out


def previous_model_case(conn: sqlite3.Connection, case_id: int) -> dict | None:
    """同模型更早的一个工况(宽松:哈希变了也认,只要路径 / 名字对得上)。

    返回 {case_id, read_at, match};没有返回 None。只给「沿用」类操作做候选,
    真正写不写由用户点按钮决定。
    """
    candidates = model_case_candidates(conn, case_id)
    return candidates[0] if candidates else None
