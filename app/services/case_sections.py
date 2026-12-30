"""工段(界区)边界应用服务:草稿合并、保存、修订号校验与沿用。

业务规则从 HTTP 路由下沉到这里,统一走 `sections_config` 持久化与
`app.design.sections` 纯计算;返回值里的 HTTP 状态仅作为适配提示,
服务层不依赖 `app.api`。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.design import sections as section_rules
from app.services.cases import default_db_path
from app.services.errors import ErrorCode, ServiceError
from app.store import db, sections_config


class CaseSectionsService:
    """工段边界读写服务;每次调用独立开库,写盘与修订号比较交给存储层加锁。"""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = str(db_path) if db_path is not None else default_db_path()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = db.open_db(self.db_path)
        try:
            yield conn
        finally:
            conn.close()

    @staticmethod
    def _require_case(conn: sqlite3.Connection, case_id: int) -> None:
        if db.get_case(conn, case_id) is None:
            raise ServiceError(f"没有 id={case_id} 的工况", ErrorCode.NOT_FOUND, status=404)

    @staticmethod
    def _stale_payload(revision: str) -> dict[str, Any]:
        return {
            "ok": False,
            "code": "stale_revision",
            "errors": ["工段边界已在别处更新,请重新载入后再保存"],
            "revision": revision,
        }

    def get_sections(self, case_id: int) -> tuple[dict[str, Any], int]:
        """自动草稿、已确认边界与合并结果。"""
        case_id = int(case_id)
        with self._connect() as conn:
            self._require_case(conn, case_id)
            blocks = [dict(r) for r in db.read_blocks(conn, case_id)]
            connections = [dict(r) for r in db.read_connections(conn, case_id)]
        draft = section_rules.draft(blocks, connections)
        confirmed, overrides, deleted, error = sections_config.load(case_id)
        payload = {
            "case_id": case_id,
            "draft": draft,
            "confirmed": confirmed,
            "deleted": deleted,
            "merged": section_rules.merge(draft, confirmed, deleted),
            "auto": not confirmed,
            "device_sections": overrides,
            "config": sections_config.status(),
            "revision": sections_config.revision(case_id),
            "error": error,
        }
        return payload, 200

    def save_sections(self, case_id: int, payload: Any) -> tuple[dict[str, Any], int]:
        """保存工段边界;旧 revision 或锁内比较失败回 409,校验失败回 400。

        返回 `(JSON 载荷, HTTP 状态)`;缺工况抛 `ServiceError` 404。
        """
        case_id = int(case_id)
        with self._connect() as conn:
            self._require_case(conn, case_id)
        body = payload if isinstance(payload, dict) else {}
        expected = str(body.get("revision") or "").strip()
        if not expected:
            return {
                "ok": False,
                "code": "missing_revision",
                "errors": ["缺少 revision:请重新载入工段后再保存"],
            }, 400
        current = sections_config.revision(case_id)
        if expected != current:
            return self._stale_payload(current), 409
        parts, overrides, deleted, errors = sections_config.validate(payload)
        if errors:
            return {"ok": False, "errors": errors}, 400
        status, save_errors = sections_config.save_checked(
            case_id, parts, overrides, deleted, expected
        )
        if status == "conflict":
            return self._stale_payload(sections_config.revision(case_id)), 409
        ok = status == "ok"
        result = {
            "ok": ok,
            "errors": save_errors,
            "config": sections_config.status(),
            "revision": sections_config.revision(case_id),
        }
        return result, 200 if ok else 500

    def inherit_sections(self, case_id: int) -> tuple[dict[str, Any], int]:
        """沿用同模型更早工况保存过的边界;源工况没有保存过就报 404。"""
        case_id = int(case_id)
        with self._connect() as conn:
            self._require_case(conn, case_id)
            prev_case = db.previous_model_case(conn, case_id)
        if prev_case is None:
            raise ServiceError("同一模型没有更早的工况可以沿用", ErrorCode.NOT_FOUND, status=404)
        prev = prev_case["case_id"]
        parts, overrides, _deleted, err = sections_config.load(prev)
        if err:
            raise ServiceError(err, ErrorCode.INTERNAL, status=500)
        if not parts and not overrides:
            raise ServiceError(
                f"工况 #{prev} 没有保存过工段边界,无从沿用", ErrorCode.NOT_FOUND, status=404
            )
        ok, save_errors = sections_config.save(case_id, parts, overrides)
        payload = {
            "ok": ok,
            "from_case": prev,
            "match": prev_case["match"],
            "errors": save_errors,
            "zones": sorted(parts.keys()),
            "config": sections_config.status(),
        }
        return payload, 200 if ok else 500
