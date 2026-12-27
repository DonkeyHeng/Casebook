"""泵设计输入、泵选型台账、饱和蒸气压沿用与旧阻力迁移存储。"""

from __future__ import annotations

import sqlite3

from .queries import model_case_candidates, model_key
from .schema import _now


def inherit_pump_pv(conn: sqlite3.Connection, case_id: int) -> dict | None:
    """把**同一模型**更早工况里填过的 p_v 按位号搬到当前工况。

    只填空着的行(用户已经手填的不覆盖)。同模型按「同内容哈希 → 同文件路径」逐档
    找(见 `model_case_candidates`),找到第一份**确实填过 p_v** 的工况就停 ——
    模型每保存一版哈希就变,只认同哈希会让「改完再读」沿用不到。
    不跨模型搬:不同模型里同一个位号未必是同一种液体(同名但不同路径也不搬)。
    返回 {source_case_id, source_read_at, match, copied, skipped};
    没有可沿用的返回 source_case_id=None。
    """
    exists = conn.execute("SELECT id FROM cases WHERE id=?", (case_id,)).fetchone()
    if exists is None:
        return None
    source = None
    for candidate in model_case_candidates(conn, case_id):
        filled = conn.execute(
            "SELECT COUNT(*) AS n FROM blocks WHERE case_id=? AND pv_bar IS NOT NULL",
            (candidate["case_id"],),
        ).fetchone()["n"]
        if filled:
            source = candidate
            break
    if source is None:
        return {
            "source_case_id": None,
            "source_read_at": None,
            "match": None,
            "copied": 0,
            "skipped": 0,
        }

    rows = conn.execute(
        "SELECT name, pv_bar, pv_source FROM blocks WHERE case_id=? AND pv_bar IS NOT NULL",
        (source["case_id"],),
    ).fetchall()
    copied = skipped = 0
    for row in rows:
        cur = conn.execute(
            "UPDATE blocks SET pv_bar=?, pv_source=? WHERE case_id=? AND name=? AND pv_bar IS NULL",
            (row["pv_bar"], row["pv_source"], case_id, row["name"]),
        )
        if cur.rowcount:
            copied += 1
        else:
            skipped += 1
    conn.commit()
    return {
        "source_case_id": source["case_id"],
        "source_read_at": source["read_at"],
        "match": source["match"],
        "copied": copied,
        "skipped": skipped,
    }


def set_pump_pv(
    conn: sqlite3.Connection, case_id: int, block: str, pv_bar, source: str | None = "manual"
) -> bool:
    """写入一台泵的饱和蒸气压(bar)与来源。传 None 表示清空(来源一并清空)。

    口径:p_v 优先取 Aspen 进口流股的泡点压力(见 docs/aspen-field-map.md §13.2);
    这里只处理**手填补位**——Aspen 没给出读数、或用户要改用厂家实测值时才写,
    来源记为 manual,页面参数卡上会标出来。重新读取工况会用 Aspen 的值覆盖手填值。
    NPSHₐ 直接拿它与 Aspen 的进口压力相减,所以两者必须同基准。
    返回是否真的更新到了行(设备名写错时返回 False,不静默成功)。
    """
    src = source if pv_bar is not None else None
    cur = conn.execute(
        "UPDATE blocks SET pv_bar=?, pv_source=? WHERE case_id=? AND name=?",
        (pv_bar, src, case_id, block),
    )
    conn.commit()
    return cur.rowcount > 0


def update_pump_live_fields(
    conn: sqlite3.Connection, case_id: int, block: str, values: dict
) -> bool:
    """把按需重读的泵参数写回 `blocks`(只更新非空读数;手填 p_v 不被覆盖)。

    `mu_cp` 同理只在读到非空值时覆盖,避免模型没挂物性集时把已有读数清成空。
    调用方负责 commit(批量读取每台泵读完统一提交一次,部分结果也不丢)。
    """
    cols = (
        "head_m",
        "flow_m3h",
        "pump_eff",
        "dp_bar",
        "p_in_bar",
        "p_out_bar",
        "rho_kgm3",
        "pump_vap_frac",
        "motor_kw",
        "mu_cp",
    )
    assigns = ", ".join(f"{col}=COALESCE(?, {col})" for col in cols)
    params = [values.get(col) for col in cols]
    cur = conn.execute(
        f"""
        UPDATE blocks SET {assigns},
            pv_bar = CASE WHEN pv_source = 'manual' OR ? IS NULL THEN pv_bar ELSE ? END,
            pv_source = CASE WHEN pv_source = 'manual' OR ? IS NULL THEN pv_source ELSE 'aspen' END
        WHERE case_id = ? AND name = ?
        """,
        (*params, values.get("pv_bar"), values.get("pv_bar"), values.get("pv_bar"), case_id, block),
    )
    return cur.rowcount > 0


def read_pump_design(conn: sqlite3.Connection, model_name: str, block: str) -> dict | None:
    """某台泵手填的设计参数;没填过返回 None。

    zeta_json 原样透传(不解析):库里万一存了坏 JSON,也不能让 ΔZ / Σhf 一起读不出来。
    """
    row = conn.execute(
        "SELECT dz_m, hf_m, l_m, zeta_json FROM pump_design WHERE model_name = ? AND block = ?",
        (str(model_name or "").strip(), str(block or "").strip()),
    ).fetchone()
    if row is None:
        return None
    return {
        "dz_m": row["dz_m"],
        "hf_m": row["hf_m"],
        "l_m": row["l_m"],
        "zeta_json": row["zeta_json"],
    }


def save_pump_design(
    conn: sqlite3.Connection,
    model_name: str,
    block: str,
    dz_m,
    hf_m,
    l_m=None,
    zeta_json: str | None = None,
) -> bool:
    """写一台泵的手填设计参数;所有项都空表示清除。返回是否写到东西。

    zeta_json 是 API 层校验过的 JSON 文本,库层只存不解析,也不补默认值。
    新增参数放在末尾且可缺省,老调用点 `save_pump_design(c, m, b, dz, hf)` 语义不变。
    """
    name = str(model_name or "").strip()
    key = str(block or "").strip()
    if not name or not key:
        return False
    if all(v is None for v in (dz_m, hf_m, l_m, zeta_json)):
        cur = conn.execute(
            "DELETE FROM pump_design WHERE model_name = ? AND block = ?", (name, key)
        )
        conn.commit()
        return cur.rowcount > 0
    conn.execute(
        """
        INSERT INTO pump_design
            (model_name, block, dz_m, hf_m, l_m, zeta_json, updated_at)
        VALUES (?,?,?,?,?,?,?)
        ON CONFLICT(model_name, block)
        DO UPDATE SET dz_m = excluded.dz_m, hf_m = excluded.hf_m,
                      l_m = excluded.l_m, zeta_json = excluded.zeta_json,
                      updated_at = excluded.updated_at
        """,
        (name, key, dz_m, hf_m, l_m, zeta_json, _now()),
    )
    conn.commit()
    return True


SELECTION_FIELDS = (
    "model_no",
    "pump_name",
    "qty",
    "material",
    "motor_kw",
    "npshr_m",
    "margin_m",
    "note",
    "npsh_basis",
    "p_surface_bar",
    "cv_dp_bar",
    "equip_dp_bar",
)


def read_pump_selection(conn: sqlite3.Connection, key: str, block: str) -> dict | None:
    """某台泵手填的选型结果;没填过返回 None。"""
    key = str(key or "").strip()
    name = str(block or "").strip()
    if not key or not name:
        return None
    row = conn.execute(
        f"SELECT {', '.join(SELECTION_FIELDS)} FROM pump_selection "
        "WHERE model_key = ? AND block = ?",
        (key, name),
    ).fetchone()
    return dict(row) if row is not None else None


def save_pump_selection(conn: sqlite3.Connection, key: str, block: str, values: dict) -> bool:
    """写一台泵的选型结果;所有字段都空表示清除。返回是否写到东西。

    values 已由 API 层校验,这里只做持久化:不补默认值、不算任何数值。
    只更新传进来的字段,没传的保留原值(支持只改一个字段)。
    """
    key = str(key or "").strip()
    name = str(block or "").strip()
    if not key or not name:
        return False
    fields = [f for f in SELECTION_FIELDS if f in values]
    vals = [values[f] for f in fields]
    if not vals:
        return False
    cols = ", ".join(("model_key", "block", *fields, "updated_at"))
    marks = ", ".join("?" for _ in range(len(fields) + 3))
    updates = ", ".join(f"{f} = excluded.{f}" for f in fields)
    conn.execute(
        f"""
        INSERT INTO pump_selection ({cols}) VALUES ({marks})
        ON CONFLICT(model_key, block)
        DO UPDATE SET {updates}, updated_at = excluded.updated_at
        """,
        (key, name, *vals, _now()),
    )
    # 部分更新时若只把一个字段清空,不能误删整行;读回合并后的全行全空才清除。
    merged = read_pump_selection(conn, key, name)
    substantive = [f for f in SELECTION_FIELDS if f != "npsh_basis"]
    basis_idle = merged is not None and merged.get("npsh_basis") in (None, "", "flange")
    if (
        merged is not None
        and basis_idle
        and all(merged[f] is None or merged[f] == "" for f in substantive)
    ):
        conn.execute("DELETE FROM pump_selection WHERE model_key = ? AND block = ?", (key, name))
    conn.commit()
    return True


def find_pump_selection(conn: sqlite3.Connection, case_id: int, block: str) -> dict:
    """读一台泵的选型台账:当前身份键优先,没有就借同模型旧版本。

    返回 `{"row", "key", "via", "source"}`,其中
      * `via="current"`    —— 当前键下就有,`source=None`;
      * `via="same-model"` —— 借的同模型旧版本,`source={case_id, read_at, match}`;
      * `via="none"`       —— 哪里都没有,`row=None`(界面显示空表,不编值)。
    """
    key = model_key(conn, case_id)
    row = read_pump_selection(conn, key, block)
    if row is not None:
        return {"row": row, "key": key, "via": "current", "source": None}
    for candidate in model_case_candidates(conn, case_id):
        sibling_key = model_key(conn, candidate["case_id"])
        if not sibling_key or sibling_key == key:
            continue
        row = read_pump_selection(conn, sibling_key, block)
        if row is not None:
            return {"row": row, "key": sibling_key, "via": "same-model", "source": candidate}
    return {"row": None, "key": key, "via": "none", "source": None}


def find_pump_design(conn: sqlite3.Connection, case_id: int, block: str) -> dict:
    """读一台泵的设计扬程参数;兜底口径与 `find_pump_selection` 相同。"""
    key = model_key(conn, case_id)
    row = read_pump_design(conn, key, block)
    if row is not None:
        return {"row": row, "key": key, "via": "current", "source": None}
    for candidate in model_case_candidates(conn, case_id):
        sibling_key = model_key(conn, candidate["case_id"])
        if not sibling_key or sibling_key == key:
            continue
        row = read_pump_design(conn, sibling_key, block)
        if row is not None:
            return {"row": row, "key": sibling_key, "via": "same-model", "source": candidate}
    return {"row": None, "key": key, "via": "none", "source": None}


def read_pump_stream_pick(conn: sqlite3.Connection, key: str, block: str) -> dict:
    """这台泵人工指定的吸入 / 排出流股(空值 = 仍按拓扑自动认)。"""
    key = str(key or "").strip()
    name = str(block or "").strip()
    if not key or not name:
        return {"suction": None, "discharge": None}
    row = conn.execute(
        "SELECT suction_stream, discharge_stream FROM pump_design "
        "WHERE model_name = ? AND block = ?",
        (key, name),
    ).fetchone()
    if row is None:
        return {"suction": None, "discharge": None}
    return {"suction": row["suction_stream"], "discharge": row["discharge_stream"]}


def save_pump_stream_pick(
    conn: sqlite3.Connection,
    key: str,
    block: str,
    suction=None,
    discharge=None,
) -> bool:
    """存人工指定的流股;只写这一项,不动 L / Σζ / 台账。"""
    key = str(key or "").strip()
    name = str(block or "").strip()
    if not key or not name:
        return False
    conn.execute(
        """
        INSERT INTO pump_design (model_name, block, suction_stream, discharge_stream, updated_at)
        VALUES (?,?,?,?,?)
        ON CONFLICT(model_name, block)
        DO UPDATE SET suction_stream = excluded.suction_stream,
                      discharge_stream = excluded.discharge_stream,
                      updated_at = excluded.updated_at
        """,
        (key, name, suction, discharge, _now()),
    )
    conn.commit()
    return True


def read_pump_design_legacy(conn: sqlite3.Connection, key: str, block: str) -> dict | None:
    """旧 `pump_design` 行(含迁移决策字段),只给迁移向导读。"""
    key = str(key or "").strip()
    name = str(block or "").strip()
    if not key or not name:
        return None
    row = conn.execute(
        "SELECT dz_m, hf_m, l_m, zeta_json, legacy_split, legacy_total_hf "
        "FROM pump_design WHERE model_name = ? AND block = ?",
        (key, name),
    ).fetchone()
    return dict(row) if row is not None else None


def save_legacy_split(
    conn: sqlite3.Connection,
    key: str,
    block: str,
    split: str,
    total_hf=None,
) -> bool:
    """记下旧 Σhf 的归属(suction / discharge / total),下次不再问。"""
    key = str(key or "").strip()
    name = str(block or "").strip()
    if not key or not name or split not in ("suction", "discharge", "total"):
        return False
    conn.execute(
        """
        INSERT INTO pump_design (model_name, block, legacy_split, legacy_total_hf, updated_at)
        VALUES (?,?,?,?,?)
        ON CONFLICT(model_name, block)
        DO UPDATE SET legacy_split = excluded.legacy_split,
                      legacy_total_hf = excluded.legacy_total_hf,
                      updated_at = excluded.updated_at
        """,
        (key, name, split, total_hf, _now()),
    )
    conn.commit()
    return True
