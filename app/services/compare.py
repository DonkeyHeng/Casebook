"""工况对比应用服务:逐流股 / 逐设备并排比较并汇总变动。"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.services.cases import default_db_path
from app.services.errors import ErrorCode, ServiceError
from app.store import db

#: 流股对比字段;顺序是接口契约,前端 app.js 的 BLOCK_COMPARE_FIELDS 按同一口径同步。
STREAM_FIELDS = [
    "temperature_c",
    "pressure_bar",
    "mass_flow_kgh",
    "mole_flow_kmolh",
    "vap_frac",
    "vol_flow_m3h",
]

#: 设备对比字段:负荷/功率/级数/顶底温 + ΔH(焓平衡自检) + 泵的流量/扬程。
BLOCK_FIELDS = [
    "duty_kw",
    "power_kw",
    "nstage",
    "top_temp_c",
    "bottom_temp_c",
    "dh_kw",
    "ref_kw",
    "head_m",
    "flow_m3h",
]


def _delta(
    base: dict[str, Any] | None, other: dict[str, Any] | None, fields: list[str]
) -> dict[str, float | None]:
    """逐字段求 other - base,任一侧不是数值就给 None(不补 0)。"""
    result: dict[str, float | None] = {}
    for field in fields:
        va = base.get(field) if base else None
        vb = other.get(field) if other else None
        result[field] = (
            round(vb - va, 6)
            if isinstance(va, (int, float)) and isinstance(vb, (int, float))
            else None
        )
    return result


class CompareService:
    """工况对比服务;缺任一工况统一报 404「工况不存在」。"""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = str(db_path) if db_path is not None else default_db_path()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = db.open_db(self.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def compare(self, base_id: int, other_id: int) -> dict[str, Any]:
        """返回两个工况的流股/设备对比与变动汇总(字段与旧接口一致)。"""
        base_id, other_id = int(base_id), int(other_id)
        with self._connect() as conn:
            base = db.get_case(conn, base_id)
            other = db.get_case(conn, other_id)
            if base is None or other is None:
                raise ServiceError("工况不存在", ErrorCode.NOT_FOUND, status=404)
            left = {r["name"]: dict(r) for r in db.read_streams(conn, base_id)}
            right = {r["name"]: dict(r) for r in db.read_streams(conn, other_id)}
            b_left = {r["name"]: dict(r) for r in db.read_blocks(conn, base_id)}
            b_right = {r["name"]: dict(r) for r in db.read_blocks(conn, other_id)}

        rows, common, changed = [], 0, 0
        for name in sorted(set(left) | set(right)):
            a, b = left.get(name), right.get(name)
            delta = _delta(a, b, STREAM_FIELDS)
            if a and b:
                common += 1
                if any(d not in (None, 0) for d in delta.values()):
                    changed += 1
            rows.append(
                {
                    "name": name,
                    "base": {f: a.get(f) for f in STREAM_FIELDS} if a else None,
                    "other": {f: b.get(f) for f in STREAM_FIELDS} if b else None,
                    "delta": delta,
                }
            )

        block_rows, b_common, b_changed = [], 0, 0
        for name in sorted(set(b_left) | set(b_right)):
            a, b = b_left.get(name), b_right.get(name)
            delta = _delta(a, b, BLOCK_FIELDS)
            status_a = a.get("status") if a else None
            status_b = b.get("status") if b else None
            balance_a = a.get("balance_state") if a else None
            balance_b = b.get("balance_state") if b else None
            if a and b:
                b_common += 1
                if (
                    any(d not in (None, 0) for d in delta.values())
                    or status_a != status_b
                    or balance_a != balance_b
                ):
                    b_changed += 1
            block_rows.append(
                {
                    "name": name,
                    "type": (a or b or {}).get("type"),
                    "base": {f: a.get(f) for f in BLOCK_FIELDS} if a else None,
                    "other": {f: b.get(f) for f in BLOCK_FIELDS} if b else None,
                    "delta": delta,
                    "status": {"base": status_a, "other": status_b},
                    # 焓平衡判定不能相减,只能并排看:A 通过 → B 超差 才算"变了"
                    "balance": {"base": balance_a, "other": balance_b},
                }
            )

        return {
            "base": {
                "id": base["id"],
                "model_name": base["model_name"],
                "read_at": base["read_at"],
                "severity": base["severity"],
            },
            "other": {
                "id": other["id"],
                "model_name": other["model_name"],
                "read_at": other["read_at"],
                "severity": other["severity"],
            },
            "fields": STREAM_FIELDS,
            "block_fields": BLOCK_FIELDS,
            "streams": rows,
            "blocks": block_rows,
            "summary": {
                "total": len(rows),
                "common": common,
                "changed": changed,
                "only_base": sorted(set(left) - set(right)),
                "only_other": sorted(set(right) - set(left)),
                "block_total": len(block_rows),
                "block_common": b_common,
                "block_changed": b_changed,
                "block_only_base": sorted(set(b_left) - set(b_right)),
                "block_only_other": sorted(set(b_right) - set(b_left)),
            },
        }
