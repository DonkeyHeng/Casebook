"""厂商泵选型库(曲线 / 性能点表)存储与内置中联表回退。

* 用户导入的数据存本机库,全局一份、单事务整体替换;写入前由调用方解析校验。
* 随仓库与安装包内置的中联泵业官网公开选型表(`datasets/pump/zhonglian-pumps.csv`)
  采用**只读回退**:本机库从未写入过选型库记录时,读取接口直接在内存返回内置数据,
  不写 SQLite 表(只读 GET 接口保持只读)。
* 用户点「清空曲线库」时写入 `builtin_cleared` 停用标记,后续不再回退内置数据,
  尊重用户主动清空的选择;用户再次导入自定义表时整体覆盖该标记。
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from app import paths

_POINT_COLS = "shaft_kw, motor_kw, product_type, series, source_url"


def save_pump_catalog(
    conn: sqlite3.Connection,
    source_name: str,
    curves: list[dict],
    row_count: int,
    source_kind: str | None = None,
    skipped_count: int = 0,
) -> dict:
    """单事务清空旧数据并写入新库;中途异常整批回滚,不留下半份数据。"""
    if not curves:
        raise ValueError("拒绝写入空选型库;如需清空请调用 clear_pump_catalog")
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    name = str(source_name or "pump-catalog.csv").strip()[:200] or "pump-catalog.csv"
    kind = str(source_kind or "generic").strip()[:32] or "generic"
    with conn:
        conn.execute("DELETE FROM pump_catalog_point")
        conn.execute("DELETE FROM pump_catalog_meta")
        conn.execute(
            "INSERT INTO pump_catalog_meta "
            "(id, source_name, imported_at, row_count, curve_count, source_kind, skipped_count) "
            "VALUES (1, ?, ?, ?, ?, ?, ?)",
            (name, now, int(row_count), len(curves), kind, int(skipped_count or 0)),
        )
        for curve in curves:
            key = curve["key"]
            model_no = curve["model_no"]
            rpm = curve.get("rpm")
            ptype = curve.get("product_type")
            series = curve.get("series")
            surl = curve.get("source_url")
            for seq, p in enumerate(curve["points"]):
                conn.execute(
                    "INSERT INTO pump_catalog_point "
                    "(curve_key, seq, model_no, rpm, flow_m3h, head_m, eff, npshr_m, "
                    f"{_POINT_COLS}) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        key,
                        seq,
                        model_no,
                        rpm,
                        p["flow_m3h"],
                        p["head_m"],
                        p.get("eff"),
                        p.get("npshr_m"),
                        p.get("shaft_kw"),
                        p.get("motor_kw"),
                        p.get("product_type") or ptype,
                        p.get("series") or series,
                        p.get("source_url") or surl,
                    ),
                )
    return {
        "source_name": name,
        "imported_at": now,
        "row_count": int(row_count),
        "curve_count": len(curves),
        "source_kind": kind,
        "skipped_count": int(skipped_count or 0),
    }


def _group_rows(rows) -> list[dict]:
    grouped: dict[str, dict] = {}
    for r in rows:
        key = r["curve_key"]
        c = grouped.get(key)
        if c is None:
            rpm = r["rpm"]
            label = r["model_no"] if rpm is None else f"{r['model_no']} ({rpm:g} rpm)"
            c = {
                "key": key,
                "model_no": r["model_no"],
                "rpm": rpm,
                "label": label,
                "product_type": r["product_type"],
                "series": r["series"],
                "source_url": r["source_url"],
                "points": [],
            }
            grouped[key] = c
        for mk, col in (
            ("product_type", "product_type"),
            ("series", "series"),
            ("source_url", "source_url"),
        ):
            if not c[mk] and r[col]:
                c[mk] = r[col]
        pt = {
            "flow_m3h": r["flow_m3h"],
            "head_m": r["head_m"],
            "eff": r["eff"],
            "npshr_m": r["npshr_m"],
        }
        if r["shaft_kw"] is not None or r["motor_kw"] is not None:
            pt["shaft_kw"] = r["shaft_kw"]
            pt["motor_kw"] = r["motor_kw"]
        c["points"].append(pt)
    curves = sorted(grouped.values(), key=lambda c: (c["model_no"], c["rpm"] or 0.0))
    for c in curves:
        distinct_q = len({p["flow_m3h"] for p in c["points"]})
        c["point_mode"] = "interp" if distinct_q >= 2 else "single"
    return curves


_BUILTIN_CLEARED = "builtin_cleared"
_BUILTIN_FILE = ("datasets", "pump", "zhonglian-pumps.csv")
_builtin_cache: dict | None = None
_builtin_loaded = False


def _builtin_parsed() -> dict | None:
    """懒加载并缓存内置中联官网选型表(进程内只解析一次);文件缺失或解析失败返回 None。"""
    global _builtin_cache, _builtin_loaded  # noqa: PLW0603 - 模块级单次懒加载缓存
    if _builtin_loaded:
        return _builtin_cache
    _builtin_loaded = True
    _builtin_cache = None
    try:
        path = paths.resource_root().joinpath(*_BUILTIN_FILE)
        if not path.is_file():
            return None
        from app.design import pump_catalog as catalog_rules

        parsed = catalog_rules.parse_catalog_upload(Path(path).name, path.read_bytes())
        if parsed.get("source_kind") == "zhonglian" and parsed.get("curves"):
            _builtin_cache = parsed
    except Exception:  # noqa: BLE001 - 内置回退失败不应打断用户本机曲线库读取
        _builtin_cache = None
    return _builtin_cache


def _builtin_status(parsed: dict) -> dict:
    curves = [
        {
            "model_no": c["model_no"],
            "rpm": c["rpm"],
            "q_min": min(p["flow_m3h"] for p in c["points"]),
            "q_max": max(p["flow_m3h"] for p in c["points"]),
            "point_count": len(c["points"]),
            "has_eff": any(p.get("eff") is not None for p in c["points"]),
            "has_npshr": any(p.get("npshr_m") is not None for p in c["points"]),
        }
        for c in parsed["curves"]
    ]
    return {
        "available": True,
        "source_name": "中联泵业官网选型数据(内置)",
        "imported_at": None,
        "row_count": int(parsed["row_count"]),
        "curve_count": len(parsed["curves"]),
        "source_kind": "zhonglian",
        "skipped_count": int(parsed.get("skipped_count") or 0),
        "builtin": True,
        "curves": curves,
    }


def read_pump_catalog(conn: sqlite3.Connection) -> dict | None:
    """读回完整选型库(供匹配);本机未导入且无内置回退时返回 None。"""
    meta = conn.execute("SELECT * FROM pump_catalog_meta WHERE id = 1").fetchone()
    if meta is None:
        parsed = _builtin_parsed()
        if not parsed:
            return None
        st = _builtin_status(parsed)
        st.pop("builtin", None)
        st["curves"] = parsed["curves"]
        return st
    if meta["source_kind"] == _BUILTIN_CLEARED:
        return None
    return _read_db_catalog(conn, meta)


def _read_db_catalog(conn: sqlite3.Connection, meta) -> dict:
    rows = conn.execute(
        f"SELECT curve_key, model_no, rpm, flow_m3h, head_m, eff, npshr_m, {_POINT_COLS} "
        "FROM pump_catalog_point ORDER BY curve_key, seq"
    ).fetchall()
    curves = _group_rows(rows)
    keys = set(meta.keys())
    return {
        "source_name": meta["source_name"],
        "imported_at": meta["imported_at"],
        "row_count": meta["row_count"],
        "curve_count": meta["curve_count"],
        "source_kind": meta["source_kind"] if "source_kind" in keys else "generic",
        "skipped_count": int(meta["skipped_count"] or 0) if "skipped_count" in keys else 0,
        "curves": curves,
    }


def pump_catalog_status(conn: sqlite3.Connection) -> dict:
    """只读元信息与型号规格摘要(不展开全部采样点,供状态接口与空态判断)。"""
    meta = conn.execute("SELECT * FROM pump_catalog_meta WHERE id = 1").fetchone()
    if meta is None:
        parsed = _builtin_parsed()
        return _builtin_status(parsed) if parsed else _empty_status()
    if meta["source_kind"] == _BUILTIN_CLEARED:
        return _empty_status()
    rows = conn.execute(
        "SELECT model_no, rpm, MIN(flow_m3h) AS q_min, MAX(flow_m3h) AS q_max, "
        "COUNT(*) AS point_count, MAX(eff IS NOT NULL) AS has_eff, "
        "MAX(npshr_m IS NOT NULL) AS has_npshr "
        "FROM pump_catalog_point GROUP BY curve_key, model_no, rpm "
        "ORDER BY model_no, rpm"
    ).fetchall()
    curves = [
        {
            "model_no": r["model_no"],
            "rpm": r["rpm"],
            "q_min": r["q_min"],
            "q_max": r["q_max"],
            "point_count": r["point_count"],
            "has_eff": bool(r["has_eff"]),
            "has_npshr": bool(r["has_npshr"]),
        }
        for r in rows
    ]
    keys = set(meta.keys())
    return {
        "available": True,
        "source_name": meta["source_name"],
        "imported_at": meta["imported_at"],
        "row_count": meta["row_count"],
        "curve_count": meta["curve_count"],
        "source_kind": meta["source_kind"] if "source_kind" in keys else "generic",
        "skipped_count": int(meta["skipped_count"] or 0) if "skipped_count" in keys else 0,
        "builtin": False,
        "curves": curves,
    }


def _empty_status() -> dict:
    return {
        "available": False,
        "source_name": None,
        "imported_at": None,
        "row_count": 0,
        "curve_count": 0,
        "source_kind": None,
        "skipped_count": 0,
        "builtin": False,
        "curves": [],
    }


def clear_pump_catalog(conn: sqlite3.Connection) -> bool:
    """清空曲线/选型库并停用内置回退(幂等:重复调用保持停用标记,不报错)。"""
    with conn:
        conn.execute("DELETE FROM pump_catalog_point")
        conn.execute("DELETE FROM pump_catalog_meta")
        conn.execute(
            "INSERT INTO pump_catalog_meta "
            "(id, source_name, imported_at, row_count, curve_count, source_kind, skipped_count) "
            "VALUES (1, ?, ?, 0, 0, ?, 0)",
            ("内置选型库已停用", time.strftime("%Y-%m-%d %H:%M:%S"), _BUILTIN_CLEARED),
        )
    return True
