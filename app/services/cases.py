"""工况读写应用服务(统一连接生命周期、来源元数据与详情组装)。"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app import component_names, paths
from app.design import block_family, pump_line_context
from app.provenance import SourceInfo, SourceKind, coerce_source_kind
from app.services.errors import ErrorCode, ServiceError
from app.services.sources import SnapshotBundle, normalize_snapshot
from app.store import db, flowsheet, impact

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

    def get_flowsheet(self, case_id: int) -> dict[str, Any]:
        """流程图数据(节点 = 设备,边 = 流股)。"""
        case_id = int(case_id)
        self.require_case(case_id)
        with self._connect() as conn:
            connections = [dict(r) for r in db.read_connections(conn, case_id)]
            blocks = [dict(r) for r in db.read_blocks(conn, case_id)]
        return flowsheet.build(connections, blocks)

    def get_impact(self, case_id: int) -> dict[str, Any]:
        """报错设备的波及范围。"""
        case_id = int(case_id)
        self.require_case(case_id)
        with self._connect() as conn:
            connections = [dict(r) for r in db.read_connections(conn, case_id)]
            blocks = [dict(r) for r in db.read_blocks(conn, case_id)]
        return impact.build(connections, blocks)

    def get_device_table(self, case_id: int) -> list[dict[str, Any]]:
        """设备表:现算家族、进出口流股/压力,并给泵补建议电机功率。

        泵两侧管段计算与泵选型页、Excel、AI 包同源;全表选型一次算好给所有泵共用,
        单台泵计算失败只回退该泵的电机字段,不让整张设备表打不开。
        """
        case_id = int(case_id)
        self.require_case(case_id)
        with self._connect() as conn:
            blocks = [dict(r) for r in db.read_blocks(conn, case_id)]
            streams = [dict(r) for r in db.read_streams(conn, case_id)]
            connections = [dict(r) for r in db.read_connections(conn, case_id)]
            # 家族先算一遍:下面要按家族挑泵,不能让同一台设备算两次
            for item in blocks:
                item["family"] = block_family.family_of_block(item)

            # 进出口流股名与进/出口压力:由连接关系 + 流股读数现算,不入库 ——
            # 老工况读一次也能看到,不必等重读或迁移。
            by_stream = {s["name"]: s for s in streams}
            inflow: dict[str, list[str]] = {}
            outflow: dict[str, list[str]] = {}
            for link in connections:
                bucket = inflow if (link.get("direction") or "") == "in" else outflow
                bucket.setdefault(link.get("block"), []).append(link.get("stream"))
            for item in blocks:
                name = item.get("name")
                ins = [s for s in dict.fromkeys(inflow.get(name, [])) if s in by_stream]
                outs = [s for s in dict.fromkeys(outflow.get(name, [])) if s in by_stream]
                item["in_streams"] = ins
                item["out_streams"] = outs
                main_in = next((by_stream[s] for s in ins), None)
                main_out = next((by_stream[s] for s in outs), None)
                # 入口/出口压力都取连接流股的 Pressure(实测),同一口径;
                # 不要拿泵块的 IN_PRES —— 那个名字像进口压力,实测是压升。
                item["inlet_pressure_bar"] = main_in.get("pressure_bar") if main_in else None
                item["outlet_pressure_bar"] = main_out.get("pressure_bar") if main_out else None

            # 全表选型只跑一次给所有泵共用。每台泵各跑一遍是 27 × 27 ms ≈ 0.9 s
            # (实测 #67 有 27 台泵时 /blocks 0.80–0.90 s);设备表本来就不该为同一份
            # 结果算 27 次。
            pipe_table = None
            if any(item["family"] == "pump" for item in blocks):
                pipe_table = pump_line_context.pipe_table_for(
                    conn, case_id, blocks=blocks, streams=streams, connections=connections
                )

            rows = []
            for item in blocks:
                if item["family"] == "pump":
                    try:
                        lines = pump_line_context.lines_for(
                            conn,
                            case_id,
                            item,
                            blocks=blocks,
                            streams=streams,
                            connections=connections,
                            pipe_table=pipe_table,
                        )
                        motor = (lines.get("totals") or {}).get("motor") or {}
                        item["motor_suggested_kw"] = motor.get("kw")
                        item["motor_power_source"] = motor.get("power_source")
                        item["motor_basis_kw"] = motor.get("basis_kw")
                        item["motor_margin"] = motor.get("margin")
                        item["motor_note"] = motor.get("note")
                    except Exception:  # 单台泵算不出不该让整张设备表打不开
                        item["motor_suggested_kw"] = item.get("motor_kw")
                        item["motor_power_source"] = "Aspen 轴功率(回退)"
                        item["motor_basis_kw"] = None
                        item["motor_margin"] = None
                        item["motor_note"] = "泵两侧管段计算失败:暂取 Aspen 轴功率列值"
                rows.append(item)
        return rows

    def set_component_cas(self, case_id: int, component: Any, raw_cas: Any) -> dict[str, Any]:
        """手动填写某个组分的 CAS 号;cas 为空表示清除。

        按模型存、不写回 components 表:组分是模型的属性,重读工况会整份重建
        components(手填会被冲掉);该组分从 Aspen / 模型文件读得到 CAS 时以读数为准。
        """
        case_id = int(case_id)
        name = str(component or "").strip()
        if not name:
            raise ServiceError("component 不能为空")
        raw = str(raw_cas or "").strip()
        cas = None
        if raw:
            cas = component_names.clean_cas(raw)
            if not cas:
                raise ServiceError("CAS 号形状不对:应为 数字-数字-数字 的形式,例如 2134-29-4")
        with self._connect() as conn:
            row = db.get_case(conn, case_id)
            if row is None:
                raise ServiceError(f"没有 id={case_id} 的工况", ErrorCode.NOT_FOUND, status=404)
            key = db.model_key(conn, case_id)
            if not key:
                raise ServiceError("这个工况没有可用的模型身份,无法挂手填 CAS")
            db.save_component_cas(conn, key, name, cas)
        return {
            "ok": True,
            "case_id": case_id,
            "model_name": row["model_name"],
            "component": name,
            "cas": cas,
            "cn": component_names.cn_name(cas) if cas else None,
        }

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
