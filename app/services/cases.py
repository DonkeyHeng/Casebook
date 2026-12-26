"""工况读写应用服务(统一连接生命周期、来源元数据与详情组装)。"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app import paths
from app.provenance import SourceInfo, SourceKind, coerce_source_kind
from app.services.errors import ErrorCode, ServiceError
from app.services.sources import SnapshotBundle, normalize_snapshot
from app.store import db

ENV_DB_PATH = "CASEBOOK_DB"


def default_db_path() -> str:
    """默认工况库路径:优先 `CASEBOOK_DB`,否则使用 `app.paths.data_dir('cases.db')`。"""
    override = os.environ.get(ENV_DB_PATH, "").strip()
    return str(Path(override).resolve()) if override else str(paths.data_dir("cases.db"))


class CaseService:
    """不持有长连接的应用服务;每次方法调用独立开库并在 finally 关闭。"""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = str(db_path) if db_path is not None else default_db_path()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = db.open_db(self.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def list_cases(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            return [dict(r) for r in db.list_cases(conn)]

    def get_case_row(self, case_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = db.get_case(conn, int(case_id))
            return dict(row) if row is not None else None

    def require_case(self, case_id: int) -> dict[str, Any]:
        row = self.get_case_row(case_id)
        if row is None:
            raise ServiceError(f"没有 id={int(case_id)} 的工况", ErrorCode.NOT_FOUND, status=404)
        return row

    def case_detail(self, case_id: int) -> dict[str, Any]:
        """详情字典(与现有 GET /api/cases/{id} 字段一致)。"""
        with self._connect() as conn:
            row = db.get_case(conn, int(case_id))
            if row is None:
                raise ServiceError(
                    f"没有 id={int(case_id)} 的工况", ErrorCode.NOT_FOUND, status=404
                )
            payload = dict(row)
            payload["source"] = self._source_payload(row)
            payload["connection_count"] = len(db.read_connections(conn, int(case_id)))
            payload["balance_summary"] = db.balance_summary(conn, int(case_id))
        for key in ("reasons_json", "status_json", "tear_json", "block_errors", "block_warnings"):
            if payload.get(key):
                try:
                    payload[key.replace("_json", "")] = json.loads(payload[key])
                except (TypeError, ValueError):
                    pass
        return payload

    @staticmethod
    def _source_payload(row: Any) -> dict[str, Any]:
        data = dict(row)
        raw = data.get("source_json")
        if raw:
            try:
                return SourceInfo.from_dict(json.loads(raw)).as_dict()
            except (TypeError, ValueError):
                pass
        kind = data.get("source_kind") or SourceKind.ASPEN_COM.value
        return SourceInfo(kind=coerce_source_kind(kind)).as_dict()

    def case_source(self, case_id: int) -> dict[str, Any]:
        """返回工况的来源元数据(老库无 source_json 时按 source_kind 回填)。"""
        return self._source_payload(self.require_case(case_id))

    def get_streams(self, case_id: int) -> list[dict[str, Any]]:
        self.require_case(case_id)
        with self._connect() as conn:
            return [dict(r) for r in db.read_streams(conn, int(case_id))]

    def get_blocks(self, case_id: int) -> list[dict[str, Any]]:
        self.require_case(case_id)
        with self._connect() as conn:
            return [dict(r) for r in db.read_blocks(conn, int(case_id))]

    def get_connections(self, case_id: int) -> list[dict[str, Any]]:
        self.require_case(case_id)
        with self._connect() as conn:
            return [dict(r) for r in db.read_connections(conn, int(case_id))]

    def get_columns(self, case_id: int) -> list[dict[str, Any]]:
        self.require_case(case_id)
        with self._connect() as conn:
            return [dict(r) for r in db.list_columns(conn, int(case_id))]

    def get_column_stages(self, case_id: int, block: str) -> list[dict[str, Any]]:
        self.require_case(case_id)
        with self._connect() as conn:
            return [dict(r) for r in db.read_column_stages(conn, int(case_id), block)]

    def save_bundle(self, bundle: SnapshotBundle, inherit_pv: bool = True) -> dict[str, Any]:
        """把规范化快照连同来源信息事务入库。"""
        return self.save_snapshot(bundle.snapshot, source=bundle.source, inherit_pv=inherit_pv)

    def save_snapshot(
        self,
        snapshot: dict[str, Any],
        source: SourceInfo | None = None,
        inherit_pv: bool = True,
    ) -> dict[str, Any]:
        normalized = normalize_snapshot(snapshot)
        info = source or SourceInfo.from_dict(normalized.get("source"))
        with self._connect() as conn:
            case_id = db.save_case(conn, normalized, source=info)
            if inherit_pv:
                db.inherit_pump_pv(conn, case_id)
            model_name = (normalized.get("model") or {}).get("name")
            conv = normalized.get("convergence") or {}
            stats = normalized.get("stats") or {}
        return {
            "case_id": case_id,
            "model_name": model_name,
            "source_kind": info.kind.value,
            "severity": conv.get("severity"),
            "converged": conv.get("converged"),
            "stream_count": stats.get("stream_count"),
            "block_count": stats.get("block_count"),
        }

    def delete_case(self, case_id: int) -> dict[str, Any]:
        with self._connect() as conn:
            row = db.get_case(conn, int(case_id))
            if row is None:
                raise ServiceError(
                    f"没有 id={int(case_id)} 的工况", ErrorCode.NOT_FOUND, status=404
                )
            removed = db.delete_case(conn, int(case_id))
            return {
                "ok": True,
                "deleted": int(case_id),
                "model_name": row["model_name"],
                "read_at": row["read_at"],
                "removed": removed,
            }
