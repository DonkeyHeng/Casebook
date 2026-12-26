"""副作用工具(3 个):实时 Aspen 读取、工况文件导出、人工配置白名单写入。"""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.mcpserver.context import Context
from mcp.server.mcpserver.resolve import Elicit, Resolve
from pydantic import BaseModel, ConfigDict, Field

from app import paths
from app.design import pump_line_context
from app.mcp.approvals import (
    ACTION_ASPEN_READ,
    ACTION_CASE_IMPORT_LIVE,
    ACTION_CONFIG_WRITE,
    ACTION_EXPORT_FILES,
    ApprovalOutcome,
    elicit_form,
    enforce_approval,
)
from app.mcp.com_worker import DEFAULT_MUTEX_TIMEOUT_MS
from app.mcp.context import ServiceContext, run_safe, tool_annotations
from app.mcp.tools.compute import _pipe_options
from app.services.errors import ErrorCode, ServiceError
from app.services.sources import SnapshotReadOptions
from app.store import db, sections_config

CaseIdArg = Annotated[int, Field(ge=1)]
_SECTION_LOCK = threading.Lock()
_FITTING_KEYS = ("el90", "gate", "globe", "check", "reducer")


class PipeSettingsPayload(BaseModel):
    """管道页参数白名单(extra 拒绝任意键)。"""

    model_config = ConfigDict(extra="forbid")

    velocity: dict[str, float] | None = None
    pressure_factor: float | None = Field(None, ge=1.0, le=10.0)
    pressure_add_mpa: float | None = Field(None, ge=0.0, le=10.0)
    pressure_floor_mpa: float | None = Field(None, ge=0.0, le=100.0)
    max_dn: int | None = Field(None, ge=1, le=10000)
    material: str | None = None
    pipe_type: Literal["auto", "welded"] | None = None
    weld_joint_factor: float | None = Field(None, ge=0.5, le=1.0)
    static_head_m: float | None = Field(None, ge=0.0, le=200.0)
    design_pressure_override_mpa: float | None = Field(None, ge=0.01, le=100.0)
    test_medium: Literal["auto", "hydraulic", "pneumatic"] | None = None
    test_temp_c: float | None = Field(None, ge=0.0, le=600.0)
    pneumatic_ok: bool | None = None
    pneumatic_temp_correction: bool | None = None
    test_pressure_override_mpa: float | None = Field(None, ge=0.01, le=100.0)


class PumpDesignPayload(BaseModel):
    """单台泵手填设计参数(extra 拒绝任意键);block_name 在工具顶层参数传入。"""

    model_config = ConfigDict(extra="forbid")

    dz_m: float | None = Field(None, ge=-1000.0, le=5000.0)
    hf_m: float | None = Field(None, ge=-1000.0, le=5000.0)
    l_m: float | None = Field(None, ge=0.0, le=100000.0)
    zeta_json: dict[str, Any] | None = None


class SectionBoundaryPayload(BaseModel):
    """工段边界白名单(extra 拒绝任意键)。"""

    model_config = ConfigDict(extra="forbid")

    parts: dict[str, Any] | None = None
    device_sections: dict[str, str] | None = None
    deleted: list[str] | None = None


def _clean_zeta(raw: dict[str, Any] | None) -> str | None:
    """复用路由层管件/覆盖/λ 白名单口径,返回紧凑 JSON 文本或 None。"""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ServiceError("zeta_json 必须是对象", ErrorCode.VALIDATION, status=400)
    unknown_top = set(raw) - {"zeta_sum", "fittings", "overrides", "lambda"}
    if unknown_top:
        raise ServiceError(
            f"zeta_json 含未知键:{', '.join(sorted(unknown_top))}",
            ErrorCode.VALIDATION,
            status=400,
        )
    zsum = raw.get("zeta_sum")
    if zsum is not None and (
        isinstance(zsum, bool) or not isinstance(zsum, (int, float)) or not 0 <= zsum <= 100000
    ):
        raise ServiceError("zeta_sum 超出合理范围", ErrorCode.VALIDATION, status=400)
    clean: dict[str, int] = {}
    fits = raw.get("fittings") or {}
    if not isinstance(fits, dict):
        raise ServiceError("fittings 必须是对象", ErrorCode.VALIDATION, status=400)
    for key, val in fits.items():
        bad = isinstance(val, bool) or not isinstance(val, int) or not 0 <= val <= 10000
        if key not in _FITTING_KEYS or bad:
            raise ServiceError(f"管件 {key} 的数量非法", ErrorCode.VALIDATION, status=400)
        clean[key] = val
    clean_ov: dict[str, float] = {}
    ov = raw.get("overrides") or {}
    if not isinstance(ov, dict):
        raise ServiceError("overrides 必须是对象", ErrorCode.VALIDATION, status=400)
    for key, val in ov.items():
        if key not in ("id_mm", "mu_cp", "eps_mm"):
            raise ServiceError(f"不认识的覆盖项:{key}", ErrorCode.VALIDATION, status=400)
        if val in (None, ""):
            continue
        bad = isinstance(val, bool) or not isinstance(val, (int, float)) or not 0 < val <= 100000
        if bad:
            raise ServiceError(f"{key} 超出合理范围", ErrorCode.VALIDATION, status=400)
        clean_ov[key] = float(val)
    clean_lam: dict[str, Any] = {}
    lam = raw.get("lambda") or {}
    if not isinstance(lam, dict):
        raise ServiceError("lambda 必须是对象", ErrorCode.VALIDATION, status=400)
    method = str(lam.get("method") or "colebrook").strip().lower()
    if method not in ("colebrook", "gu", "manual"):
        raise ServiceError("lambda.method 非法", ErrorCode.VALIDATION, status=400)
    manual = lam.get("manual")
    if manual is not None:
        bad = (
            isinstance(manual, bool)
            or not isinstance(manual, (int, float))
            or not 0.0001 <= manual <= 1.0
        )
        if bad:
            raise ServiceError("lambda.manual 超出合理范围", ErrorCode.VALIDATION, status=400)
        manual = float(manual)
    if method != "colebrook" or manual is not None:
        clean_lam = {"method": method, "manual": manual}
    if zsum is None and not any(clean.values()) and not clean_ov and not clean_lam:
        return None
    out = {"zeta_sum": zsum, "fittings": clean, "overrides": clean_ov}
    if clean_lam:
        out["lambda"] = clean_lam
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


def _safe_stem(name: str) -> str:
    stem = Path(str(name or "")).stem or "case"
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .")[:80] or "case"


def _validate_config_payload(kind: str, payload: dict[str, Any]) -> BaseModel:
    model_cls = {
        "pipe_settings": PipeSettingsPayload,
        "pump_design": PumpDesignPayload,
        "section_boundary": SectionBoundaryPayload,
    }[kind]
    try:
        return model_cls.model_validate(payload)
    except Exception as exc:
        errors = json.loads(exc.json()) if hasattr(exc, "json") else [str(exc)]
        raise ServiceError(
            f"{kind} 配置参数校验失败",
            ErrorCode.VALIDATION,
            status=400,
            details={"validation": errors},
        ) from exc


def _export_bytes(conn, case_id: int, fmt: str) -> tuple[bytes, str]:
    from app.export import aipack, hx_schedule, pipe_schedule
    from app.export.workbook import build_workbook

    try:
        if fmt == "workbook":
            return build_workbook(conn, case_id), f"Casebook_case{case_id}.xlsx"
        if fmt == "aipack":
            data, fname = aipack.build_zip(conn, case_id)
            return data, fname
        if fmt == "pipe_docx":
            data, fname = pipe_schedule.build_pipe_docx(conn, case_id)
            return data, fname
        data, fname = hx_schedule.build_hx_docx(conn, case_id)
        return data, fname
    except LookupError as exc:
        raise ServiceError(f"工况 {case_id} 不存在", ErrorCode.NOT_FOUND, status=404) from exc
    except ImportError as exc:
        raise ServiceError(f"缺少导出依赖:{exc}", ErrorCode.INTERNAL, status=500) from exc
    except ServiceError:
        raise
    except Exception as exc:
        raise ServiceError(f"导出内容生成失败:{exc}", ErrorCode.VALIDATION, status=400) from exc


def _build_and_write_export(
    services: ServiceContext, case_id: int, fmt: str, out_dir: str | None, overwrite: bool
) -> dict[str, Any]:
    row = services.cases.require_case(case_id)
    conn = db.open_db(services.cases.db_path)
    try:
        data, raw_name = _export_bytes(conn, case_id, fmt)
    finally:
        conn.close()
    fname = Path(raw_name).name
    if out_dir:
        target_dir = Path(out_dir).resolve()
    else:
        stem = _safe_stem(str(row.get("model_name") or ""))
        target_dir = Path(services.exports_dir) / f"{case_id}-{fmt}-{stem}"
    target = target_dir / fname
    existed = target.exists()
    if existed and not overwrite:
        raise ServiceError(
            f"目标文件已存在:{fname};如需覆盖请显式传 overwrite=True",
            ErrorCode.CONFLICT,
            status=409,
            details={"filename": fname, "dir": str(target_dir)},
        )
    target_dir.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + f".tmp-{os.getpid()}")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return {
        "ok": True,
        "case_id": case_id,
        "format": fmt,
        "path": str(target),
        "filename": fname,
        "bytes": len(data),
        "overwritten": existed,
    }


def _write_pipe_settings(
    services: ServiceContext, case_id: int, clean: dict[str, Any]
) -> dict[str, Any]:
    conn = db.open_db(services.cases.db_path)
    try:
        services.cases.require_case(case_id)
        key = db.model_key(conn, case_id)
        if not key:
            raise ServiceError("工况缺模型身份,无法保存管道参数", ErrorCode.CONFLICT, status=409)
        before = pump_line_context.options_for(conn, case_id)
        merged = _pipe_options(conn, case_id, clean)
        if not db.save_pipe_options(conn, key, merged):
            raise ServiceError("管道参数未写入", ErrorCode.INTERNAL, status=500)
        return {"kind": "pipe_settings", "case_id": case_id, "before": before, "after": merged}
    finally:
        conn.close()


def _write_pump_design(
    services: ServiceContext, case_id: int, block_name: str | None, clean: dict[str, Any]
) -> dict[str, Any]:
    if not block_name or not block_name.strip():
        raise ServiceError("pump_design 必须提供 block_name", ErrorCode.VALIDATION, status=400)
    zeta_text = _clean_zeta(clean.get("zeta_json"))
    conn = db.open_db(services.cases.db_path)
    try:
        services.cases.require_case(case_id)
        exists = any(b["name"] == block_name for b in db.read_blocks(conn, case_id))
        if not exists:
            raise ServiceError(
                f"工况 {case_id} 没有设备 {block_name}", ErrorCode.NOT_FOUND, status=404
            )
        key = db.model_key(conn, case_id)
        if not key:
            raise ServiceError("工况缺模型身份,无法保存泵设计", ErrorCode.CONFLICT, status=409)
        before = db.find_pump_design(conn, case_id, block_name)["row"]
        ok = db.save_pump_design(
            conn,
            key,
            block_name,
            clean.get("dz_m"),
            clean.get("hf_m"),
            clean.get("l_m"),
            zeta_text,
        )
        if not ok:
            raise ServiceError("泵设计参数未写入", ErrorCode.INTERNAL, status=500)
        after = db.find_pump_design(conn, case_id, block_name)["row"]
        return {
            "kind": "pump_design",
            "case_id": case_id,
            "block": block_name,
            "before": before,
            "after": after,
        }
    finally:
        conn.close()


def _write_section_boundary(
    services: ServiceContext, case_id: int, clean: dict[str, Any]
) -> dict[str, Any]:
    raw = {
        "parts": clean.get("parts") or {},
        "device_sections": clean.get("device_sections"),
        "deleted": clean.get("deleted"),
    }
    parts, overrides, deleted, errors = sections_config.validate(raw)
    if errors:
        raise ServiceError(
            "工段边界校验未通过", ErrorCode.VALIDATION, status=400, details={"errors": errors}
        )
    stream_names = {s["name"] for s in services.cases.get_streams(case_id)}
    referenced = {n for p in parts.values() for k in ("in", "out") for n in p.get(k, [])}
    unknown = sorted(referenced - stream_names)
    if unknown:
        raise ServiceError(
            f"工段边界引用了不存在的流股:{', '.join(unknown[:10])}",
            ErrorCode.VALIDATION,
            status=400,
            details={"unknown_streams": unknown[:50]},
        )
    config_file = Path(paths.data_dir("config", "sections.json"))
    with _SECTION_LOCK:
        before = sections_config.load(case_id)[:3]
        old_path = sections_config.CONFIG_PATH
        sections_config.CONFIG_PATH = str(config_file)
        try:
            ok, save_errors = sections_config.save(case_id, parts, overrides, deleted)
            after = sections_config.load(case_id)[:3]
        finally:
            sections_config.CONFIG_PATH = old_path
    if not ok:
        raise ServiceError(
            "工段边界保存失败", ErrorCode.CONFLICT, status=409, details={"errors": save_errors}
        )
    return {
        "kind": "section_boundary",
        "case_id": case_id,
        "before": before,
        "after": after,
        "config_file": config_file.name,
    }


async def _live_resolver(
    ctx: Context,
    model_path: str | None = None,
    save: bool = False,
    include_profiles: bool = False,
) -> Elicit | None:
    action = ACTION_CASE_IMPORT_LIVE if save else ACTION_ASPEN_READ
    target = Path(model_path).name if model_path else "当前打开的 Aspen"
    return elicit_form(
        ctx,
        action,
        [
            f"模型: {target}",
            f"模式: {'读取并写入工况库' if save else '只读读取摘要(不入库)'}",
            f"读取塔板剖面: {'是' if include_profiles else '否'}",
        ],
    )


async def _export_resolver(
    ctx: Context,
    case_id: int,
    format: str,
    out_dir: str | None = None,
    overwrite: bool = False,
) -> Elicit | None:
    return elicit_form(
        ctx,
        ACTION_EXPORT_FILES,
        [
            f"工况 ID: {case_id}",
            f"导出格式: {format}",
            f"目标目录: {Path(out_dir).name if out_dir else '默认 data/exports 子目录'}",
            f"允许覆盖同名文件: {'是' if overwrite else '否'}",
        ],
    )


async def _config_resolver(
    ctx: Context,
    kind: str,
    case_id: int,
    payload: dict[str, Any],
    block_name: str | None = None,
) -> Elicit | None:
    keys = ", ".join(sorted(payload.keys())[:12])
    return elicit_form(
        ctx,
        ACTION_CONFIG_WRITE,
        [
            f"配置类型: {kind}",
            f"工况 ID: {case_id}" + (f" / 设备: {block_name}" if block_name else ""),
            f"将覆盖以下键: {keys or '(空)'}",
        ],
    )


def register_tools(srv, services: ServiceContext) -> None:
    """注册 read_aspen_live / export_case_files / update_case_config。"""

    @srv.tool(
        name="read_aspen_live",
        title="实时只读读取 Aspen",
        description="在专用 STA 线程与互斥锁内只读 Aspen;save=False 只回摘要,save=True 入库。",
        annotations=tool_annotations(
            "实时只读读取 Aspen", read_only=False, destructive=False, idempotent=False
        ),
        structured_output=True,
    )
    async def read_aspen_live(
        model_path: str | None = None,
        save: bool = False,
        include_profiles: bool = False,
        approval: Annotated[ApprovalOutcome, Resolve(_live_resolver)] = None,
    ) -> dict[str, Any]:
        async def _run():
            target = model_path or services.model_path
            action = ACTION_CASE_IMPORT_LIVE if save else ACTION_ASPEN_READ
            resource = target or "<rot-default-aspen>"
            payload_fp = {
                "model_path": target,
                "save": bool(save),
                "include_profiles": bool(include_profiles),
            }
            enforce_approval(
                services.authorizer,
                action,
                resource,
                payload_fp,
                approval,
                {"model_file": Path(target).name if target else None, "save": bool(save)},
            )
            opts = SnapshotReadOptions(include_composition=False, include_profiles=include_profiles)
            if save:
                res = await services.worker.call_exclusive(
                    services.live.read_and_save,
                    target,
                    opts,
                    timeout_ms=DEFAULT_MUTEX_TIMEOUT_MS,
                )
                summary = dict(res.summary)
                full_model = str(summary.pop("model_path", "") or "")
                summary["model_file"] = Path(full_model).name if full_model else None
                summary["source_kind"] = res.source.kind.value
                return {"ok": True, **summary}

            def _read_summary():
                session = services.live.gateway.attach(target)
                snapshot = services.live.gateway.read_case(
                    session,
                    include_composition=False,
                    include_profiles=include_profiles,
                )
                conv = snapshot.get("convergence") or {}
                stats = snapshot.get("stats") or {}
                gaps = snapshot.get("unit_gaps") or {}
                model = snapshot.get("model") or {}
                session_path = str(getattr(session, "model_path", "") or target or "")
                return {
                    "ok": True,
                    "saved": False,
                    "model_name": model.get("name"),
                    "model_file": Path(session_path).name if session_path else None,
                    "convergence": {
                        "severity": conv.get("severity"),
                        "converged": bool(conv.get("converged")),
                        "reasons": list(conv.get("reasons") or [])[:20],
                        "errtxt": conv.get("errtxt"),
                    },
                    "counts": {
                        "streams": stats.get("stream_count", len(snapshot.get("streams") or [])),
                        "blocks": stats.get("block_count", len(snapshot.get("blocks") or [])),
                        "connections": len(snapshot.get("connections") or []),
                    },
                    "unit_gaps": gaps.get("count", 0),
                }

            return await services.worker.call_exclusive(_read_summary)

        return await run_safe(_run)

    @srv.tool(
        name="export_case_files",
        title="导出工况文件到本地",
        description="导出 Excel、AI 包或 Word 表到本地;overwrite=False 时同名文件冲突报错。",
        annotations=tool_annotations(
            "导出工况文件到本地", read_only=False, destructive=False, idempotent=True
        ),
        structured_output=True,
    )
    async def export_case_files(
        case_id: CaseIdArg,
        format: Literal["workbook", "aipack", "pipe_docx", "hx_docx"],
        out_dir: str | None = None,
        overwrite: bool = False,
        approval: Annotated[ApprovalOutcome, Resolve(_export_resolver)] = None,
    ) -> dict[str, Any]:
        async def _run():
            resource = str(Path(out_dir).resolve()) if out_dir else str(services.exports_dir)
            payload_fp = {
                "case_id": int(case_id),
                "format": format,
                "out_dir": out_dir,
                "overwrite": bool(overwrite),
            }
            enforce_approval(
                services.authorizer,
                ACTION_EXPORT_FILES,
                resource,
                payload_fp,
                approval,
                {"case_id": int(case_id), "format": format, "overwrite": bool(overwrite)},
            )
            return await asyncio.to_thread(
                _build_and_write_export, services, int(case_id), format, out_dir, bool(overwrite)
            )

        return await run_safe(_run)

    @srv.tool(
        name="update_case_config",
        title="写入人工选型/边界配置",
        description="按白名单写入人工选型与边界配置;需表单或二次开关。",
        annotations=tool_annotations(
            "写入人工选型/边界配置", read_only=False, destructive=True, idempotent=True
        ),
        structured_output=True,
    )
    async def update_case_config(
        kind: Literal["pipe_settings", "pump_design", "section_boundary"],
        case_id: CaseIdArg,
        payload: dict[str, Any],
        block_name: str | None = None,
        approval: Annotated[ApprovalOutcome, Resolve(_config_resolver)] = None,
    ) -> dict[str, Any]:
        async def _run():
            resource = f"case:{int(case_id)}"
            payload_fp = {"kind": kind, "payload": payload, "block_name": block_name}
            enforce_approval(
                services.authorizer,
                ACTION_CONFIG_WRITE,
                resource,
                payload_fp,
                approval,
                {"kind": kind, "case_id": int(case_id), "keys": sorted(payload.keys())},
                allow_destructive=services.allow_destructive,
            )
            validated = _validate_config_payload(kind, payload)
            clean = validated.model_dump(exclude_unset=True, exclude_none=True)
            if kind == "pipe_settings":
                result = await asyncio.to_thread(
                    _write_pipe_settings, services, int(case_id), clean
                )
            elif kind == "pump_design":
                result = await asyncio.to_thread(
                    _write_pump_design, services, int(case_id), block_name, clean
                )
            else:
                result = await asyncio.to_thread(
                    _write_section_boundary, services, int(case_id), clean
                )
            return {"ok": True, **result}

        return await run_safe(_run)
