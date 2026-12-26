"""流股组成与组分字典读写、CAS 映射查询。"""

from __future__ import annotations

import sqlite3

from .queries import model_case_candidates, model_key
from .schema import _now


def read_stream_composition(
    conn: sqlite3.Connection, case_id: int, stream: str
) -> list[sqlite3.Row]:
    """某条流股已存的组成;没读过返回空列表(不区分"0 组分")。"""
    return conn.execute(
        "SELECT component, x_liq, y_vap, mass_flow_kgh FROM stream_components "
        "WHERE case_id = ? AND stream = ? ORDER BY component",
        (case_id, stream),
    ).fetchall()


def save_stream_composition(
    conn: sqlite3.Connection, case_id: int, stream: str, rows: list[dict]
) -> int:
    """把一条流股的组成整条替换进工况库,返回写入条数。

    只有"点开看过"的流股才会走到这里 —— 组成默认不读,全量读会让耗时从 9 s 涨到 41 s。

    先删旧记录再插入,并且同一个事务:只做 INSERT OR REPLACE 时,若这次读出的
    组分比上次少(fill_composition.py --force 重读就是这样),多出来的旧组分
    会留在库里,页面和 AI 导出会把新旧两版混在一起。空列表也要清 —— 那表示
    "这次确实没有组分",不是"别动库里那份"。
    """
    try:
        conn.execute(
            "DELETE FROM stream_components WHERE case_id = ? AND stream = ?",
            (case_id, stream),
        )
        if rows:
            conn.executemany(
                """
                INSERT INTO stream_components
                    (case_id, stream, component, x_liq, y_vap, mass_flow_kgh)
                VALUES (?,?,?,?,?,?)
                """,
                [
                    (
                        case_id,
                        stream,
                        r["component"],
                        r.get("x_liq"),
                        r.get("y_vap"),
                        r.get("mass_flow_kgh"),
                    )
                    for r in rows
                ],
            )
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        raise
    return len(rows)


def list_composed_streams(conn: sqlite3.Connection, case_id: int) -> list[str]:
    """这个工况里已经读过组成的流股名。"""
    return [
        r["stream"]
        for r in conn.execute(
            "SELECT DISTINCT stream FROM stream_components WHERE case_id = ? ORDER BY stream",
            (case_id,),
        )
    ]


def read_all_composition(conn: sqlite3.Connection, case_id: int) -> list[sqlite3.Row]:
    """整个工况已存的组成(按流股、组分排序),给 AI 分析包用。"""
    return conn.execute(
        "SELECT stream, component, x_liq, y_vap, mass_flow_kgh FROM stream_components "
        "WHERE case_id = ? ORDER BY stream, component",
        (case_id,),
    ).fetchall()


def read_components(conn: sqlite3.Connection, case_id: int) -> list[sqlite3.Row]:
    """这个工况已存的组分字典;没读过返回空列表(调用方据此决定要不要去 Aspen 现读)。"""
    return conn.execute(
        "SELECT component, cas, dbname FROM components WHERE case_id = ? ORDER BY component",
        (case_id,),
    ).fetchall()


def save_components(conn: sqlite3.Connection, case_id: int, rows: list[dict]) -> int:
    """整份替换组分字典,返回写入条数。

    和组成一样整份替换:同一份模型重新读过之后,组分可能变少,
    留着旧行会让页面显示出上一版模型的组分。
    """
    try:
        conn.execute("DELETE FROM components WHERE case_id = ?", (case_id,))
        if rows:
            conn.executemany(
                """
                INSERT OR REPLACE INTO components (case_id, component, cas, dbname)
                VALUES (?,?,?,?)
                """,
                [
                    (case_id, r.get("component"), r.get("cas"), r.get("dbname"))
                    for r in rows
                    if r.get("component")
                ],
            )
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        raise
    return len(rows)


def read_component_cas(conn: sqlite3.Connection, model_name: str) -> dict[str, str]:
    """这个模型手填过的组分 CAS:{组分 → CAS};没填过返回空 dict。"""
    name = str(model_name or "").strip()
    if not name:
        return {}
    return {
        r["component"]: r["cas"]
        for r in conn.execute(
            "SELECT component, cas FROM component_cas WHERE model_name = ? ORDER BY component",
            (name,),
        )
    }


def save_component_cas(
    conn: sqlite3.Connection, model_name: str, component: str, cas: str | None
) -> bool:
    """写一条手填 CAS;cas 为空表示清除。返回是否写到了东西。"""
    name = str(model_name or "").strip()
    comp = str(component or "").strip()
    if not name or not comp:
        return False
    if not cas:
        cur = conn.execute(
            "DELETE FROM component_cas WHERE model_name = ? AND component = ?", (name, comp)
        )
        conn.commit()
        return cur.rowcount > 0
    conn.execute(
        """
        INSERT INTO component_cas (model_name, component, cas, updated_at)
        VALUES (?,?,?,?)
        ON CONFLICT(model_name, component)
        DO UPDATE SET cas = excluded.cas, updated_at = excluded.updated_at
        """,
        (name, comp, str(cas), _now()),
    )
    conn.commit()
    return True


def read_cas_map(
    conn: sqlite3.Connection, case_id: int, model_name: str | None = None
) -> dict[str, str]:
    """组分 → CAS 的合并视图:Aspen / 模型文件读到的优先,读不到才用手填的。

    手填只补空缺 —— 读得到的时候以模型为准,免得手误覆盖真实读数。
    手填表按**模型身份键**取(hash 优先、老工况退回文件名);第三参数只作
    库里查不到该工况时的兜底,调用方不必再自己拼 model_name。
    """
    out = {
        r["component"]: r["cas"]
        for r in conn.execute(
            "SELECT component, cas FROM components WHERE case_id = ? AND cas IS NOT NULL",
            (case_id,),
        )
    }
    key = model_key(conn, case_id) or str(model_name or "").strip()
    if key:
        for comp, cas in read_component_cas(conn, key).items():
            out.setdefault(comp, cas)
    return out


def find_component_cas(conn: sqlite3.Connection, case_id: int) -> dict:
    """手填组分 CAS:当前键优先,缺的组分再从同模型旧版本补。

    多个旧版本各填过几组分时会合并(就近优先),**已有值不覆盖**。
    返回 `{"rows", "via", "source", "sources"}`;`sources` 列出实际借到的工况。
    """
    key = model_key(conn, case_id)
    rows = dict(read_component_cas(conn, key))
    sources: list[dict] = []
    seen = {key} if key else set()
    for candidate in model_case_candidates(conn, case_id):
        sibling_key = model_key(conn, candidate["case_id"])
        if not sibling_key or sibling_key in seen:
            continue
        seen.add(sibling_key)
        borrowed = 0
        for comp, cas in read_component_cas(conn, sibling_key).items():
            if comp not in rows:
                rows[comp] = cas
                borrowed += 1
        if borrowed:
            sources.append({**candidate, "borrowed": borrowed})
    via = "same-model" if sources else ("current" if rows else "none")
    return {"rows": rows, "via": via, "source": sources[0] if sources else None, "sources": sources}
