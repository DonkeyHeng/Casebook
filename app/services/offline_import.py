"""离线工况导入应用服务:预览(preview) → 确认入库(commit) 与 TOCTOU 防换文件。

无论入口是 HTTP、MCP 还是 `preview_offline_import` / `commit_offline_import` 工具,
都走本模块的同一套流水线:

    file path → SourceRegistry.resolve → adapter.read → validate_bundle
              → preview_id(HMAC 收据) → 用户确认 → 重算文件 sha256 核对
              → 重新 adapter.read → CaseService.save_bundle(单事务入库)

`preview_id` 只用于证明「这次提交对应的正是当时预览过的那份文件与参数」,
**不是审批凭证**;副作用审批由服务层 `ActionAuthorizer` 在更外层完成。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from app.provenance import SourceInfo
from app.services.cases import CaseService
from app.services.errors import ErrorCode, ServiceError
from app.services.registry import default_source_registry
from app.services.sources import (
    SnapshotBundle,
    SnapshotReadOptions,
    SourceRegistry,
)

MAX_IMPORT_BYTES = 64 * 1024 * 1024
DEFAULT_PREVIEW_TTL_SEC = 900.0
MAX_VALIDATION_ERRORS = 20


def sha256_file(path: str | Path) -> str:
    """流式计算文件字节 sha256(hex)。"""
    digest = hashlib.sha256()
    with Path(path).open("rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def topology_hash(snapshot: dict[str, Any]) -> str:
    """只读拓扑指纹:组分集合 + 设备(类型, 位号)集合的规范化 JSON sha256。"""
    comps = sorted({str(c) for c in (snapshot.get("components") or []) if c})
    blocks = sorted(
        [
            [str(b.get("type") or ""), str(b.get("name") or "")]
            for b in (snapshot.get("blocks") or [])
            if isinstance(b, dict)
        ]
    )
    payload = json.dumps({"components": comps, "blocks": blocks}, ensure_ascii=False).encode(
        "utf-8"
    )
    return hashlib.sha256(payload).hexdigest()


def _is_finite_number(value: Any) -> bool:
    import math

    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _check_name(value: Any, label: str, errors: list[str]) -> str:
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{label} 不能为空")
        return ""
    if len(value) > 120 or any(ch in value for ch in "\r\n\0"):
        errors.append(f"{label} {value[:20]!r} 含非法字符或过长")
    return value


def validate_bundle(bundle: SnapshotBundle) -> list[str]:
    """跨表引用完整性、数值有限性与范围检查;返回硬错误描述列表(空 = 通过)。"""
    errors: list[str] = []
    snapshot = bundle.snapshot
    streams = snapshot.get("streams") or []
    blocks = snapshot.get("blocks") or []
    connections = snapshot.get("connections") or []
    if not isinstance(streams, list) or not streams:
        errors.append("streams 必须是非空数组")
        return errors
    stream_names: set[str] = set()
    for i, stream in enumerate(streams, start=1):
        if not isinstance(stream, dict):
            errors.append(f"streams 第 {i} 项不是对象")
            continue
        name = _check_name(stream.get("name"), f"streams 第 {i} 项 name", errors)
        if name:
            if name in stream_names:
                errors.append(f"streams 流股重名:{name}")
            stream_names.add(name)
        for key in (
            "temperature_c",
            "pressure_bar",
            "mass_flow_kgh",
            "mole_flow_kmolh",
            "vap_frac",
            "vol_flow_m3h",
            "enthalpy_kjkg",
            "enthalpy_kjkmol",
            "enthalpy_flow_kw",
        ):
            value = stream.get(key)
            if value is not None and not _is_finite_number(value):
                errors.append(f"流股 {name or i} 的 {key} 不是有限数值:{value!r}")
        vap = stream.get("vap_frac")
        if _is_finite_number(vap) and not (-1e-6 <= float(vap) <= 1 + 1e-6):
            errors.append(f"流股 {name or i} 的 vap_frac={vap} 超出 0–1 范围")
        for comp in stream.get("composition") or []:
            if not isinstance(comp, dict) or not comp.get("component"):
                errors.append(f"流股 {name or i} 的组成行缺少 component")
                continue
            for ck in ("x_liq", "y_vap"):
                cv = comp.get(ck)
                if cv is None:
                    continue
                if not _is_finite_number(cv):
                    errors.append(f"流股 {name} 组分 {comp.get('component')} 的 {ck} 非数值")
                elif not (-1e-6 <= float(cv) <= 1 + 1e-6):
                    errors.append(
                        f"流股 {name} 组分 {comp.get('component')} 的 {ck}={cv} 超出 0–1 范围"
                    )
            mass = comp.get("mass_flow_kgh")
            if mass is not None and not _is_finite_number(mass):
                errors.append(f"流股 {name} 组分 {comp.get('component')} 的质量流量非数值")
    block_names: set[str] = set()
    for i, block in enumerate(blocks, start=1):
        if not isinstance(block, dict):
            errors.append(f"blocks 第 {i} 项不是对象")
            continue
        name = _check_name(block.get("name"), f"blocks 第 {i} 项 name", errors)
        if name:
            if name in block_names:
                errors.append(f"blocks 设备位号重名:{name}")
            block_names.add(name)
        status = block.get("status")
        if status is not None and status not in (0, 1, 2):
            errors.append(f"设备 {name or i} 的 status={status} 不是 0/1/2")
        eff = block.get("pump_eff")
        if _is_finite_number(eff) and not (0 < float(eff) <= 1):
            errors.append(f"设备 {name or i} 的 pump_eff={eff} 应在 (0, 1] 内")
    for i, conn in enumerate(connections, start=1):
        if not isinstance(conn, dict):
            errors.append(f"connections 第 {i} 项不是对象")
            continue
        if conn.get("block") not in block_names:
            errors.append(f"connections 第 {i} 项引用了不存在的设备:{conn.get('block')!r}")
        if conn.get("stream") not in stream_names:
            errors.append(f"connections 第 {i} 项引用了不存在的流股:{conn.get('stream')!r}")
        if conn.get("direction") not in ("in", "out"):
            errors.append(f"connections 第 {i} 项 direction 必须是 in/out")
    components = snapshot.get("components") or []
    if components and any(not isinstance(c, str) or not c.strip() for c in components):
        errors.append("components 必须是非空字符串数组")
    return errors


def _options_payload(options: SnapshotReadOptions | None) -> dict[str, Any]:
    opts = options or SnapshotReadOptions()
    return {
        "include_composition": bool(opts.include_composition),
        "include_profiles": bool(opts.include_profiles),
        "extra": dict(opts.extra or {}),
    }


def _options_from_payload(payload: dict[str, Any]) -> SnapshotReadOptions:
    return SnapshotReadOptions(
        include_composition=bool(payload.get("include_composition")),
        include_profiles=bool(payload.get("include_profiles", True)),
        extra=dict(payload.get("extra") or {}),
    )


@dataclass
class PreviewResult:
    """一次离线导入预览的结果(不写库)。"""

    preview_id: str
    expires_at: float
    path: str
    file_sha256: str
    case_name: str
    source_kind: str
    counts: dict[str, int]
    convergence: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    gaps_count: int = 0
    gaps: list[dict[str, Any]] = field(default_factory=list)
    source: dict[str, Any] = field(default_factory=dict)
    suggested_inherit_from: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "preview_id": self.preview_id,
            "expires_at": self.expires_at,
            "path": self.path,
            "file_sha256": self.file_sha256,
            "case_name": self.case_name,
            "source_kind": self.source_kind,
            "counts": dict(self.counts),
            "convergence": dict(self.convergence),
            "warnings": list(self.warnings),
            "gaps_count": self.gaps_count,
            "gaps": list(self.gaps),
            "source": dict(self.source),
            "suggested_inherit_from": list(self.suggested_inherit_from),
        }


class OfflineImportService:
    """离线文件预览与确认入库(同进程内 HMAC 预览收据,重启后自然失效)。"""

    def __init__(
        self,
        cases: CaseService,
        registry: SourceRegistry | None = None,
        *,
        ttl_sec: float = DEFAULT_PREVIEW_TTL_SEC,
        max_file_bytes: int = MAX_IMPORT_BYTES,
    ) -> None:
        self.cases = cases
        self.registry = registry or default_source_registry()
        self.ttl_sec = float(ttl_sec)
        self.max_file_bytes = int(max_file_bytes)
        self._secret = secrets.token_bytes(32)
        self._receipts: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------ 内部工具

    def _check_path(self, path: str | Path) -> Path:
        p = Path(path)
        if not p.is_file():
            raise ServiceError(f"文件不存在:{p.name}", ErrorCode.NOT_FOUND, status=404)
        size = p.stat().st_size
        if size > self.max_file_bytes:
            raise ServiceError(
                f"文件大小 {size} 字节超过导入上限 {self.max_file_bytes}",
                ErrorCode.VALIDATION,
                status=413,
            )
        return p

    def _read_bundle(
        self, path: Path, options: SnapshotReadOptions, origin: str | None = None
    ) -> tuple[SnapshotBundle, str]:
        digest = sha256_file(path)
        adapter = self.registry.resolve(path)
        bundle = adapter.read(path, options)
        errors = validate_bundle(bundle)
        if errors:
            raise ServiceError(
                "离线工况校验未通过",
                ErrorCode.SOURCE_INVALID,
                status=422,
                details={
                    "errors": errors[:MAX_VALIDATION_ERRORS],
                    "error_count": len(errors),
                },
            )
        source: SourceInfo = bundle.source
        extra = dict(source.extra)
        extra.setdefault("topology_hash", topology_hash(bundle.snapshot))
        source = replace(
            source,
            sha256=digest,
            origin=origin or source.origin or str(path),
            extra=extra,
        )
        return SnapshotBundle(
            snapshot=bundle.snapshot, source=source, warnings=bundle.warnings
        ), digest

    def _sign(self, receipt: dict[str, Any]) -> str:
        msg = (
            f"{receipt['sha256']}\n{receipt['parser_version']}\n"
            f"{receipt['options_digest']}\n{receipt['expires_at']:.3f}\n{receipt['origin']}"
        ).encode()
        return hmac.new(self._secret, msg, hashlib.sha256).hexdigest()

    def _suggest_inherit(self, current: SourceInfo) -> list[dict[str, Any]]:
        """拓扑相同但来源不同的历史工况,提示用户可显式勾选继承人工参数。"""
        topo = (current.extra or {}).get("topology_hash")
        if not topo:
            return []
        out: list[dict[str, Any]] = []
        try:
            rows = self.cases.list_cases()
        except Exception:
            return out
        for row in rows:
            try:
                info = self.cases.case_source(int(row["id"]))
            except Exception:
                continue
            if (info.get("extra") or {}).get("topology_hash") == topo and info.get(
                "kind"
            ) != current.kind.value:
                out.append(
                    {
                        "case_id": row["id"],
                        "name": row.get("model_name"),
                        "source_kind": info.get("kind"),
                    }
                )
        return out

    # ------------------------------------------------------------ 公共接口

    def preview(
        self,
        path: str | Path,
        options: SnapshotReadOptions | None = None,
        *,
        origin: str | None = None,
    ) -> PreviewResult:
        """解析并预览;不写库、不产生任何副作用。"""
        p = self._check_path(path)
        opts = options or SnapshotReadOptions()
        bundle, digest = self._read_bundle(p, opts, origin=origin)
        source = bundle.source
        snapshot = bundle.snapshot
        conv = snapshot.get("convergence") or {}
        parser_version = source.parser_version or ""
        options_digest = hashlib.sha256(
            json.dumps(
                _options_payload(opts), sort_keys=True, ensure_ascii=False, default=str
            ).encode()
        ).hexdigest()[:16]
        expires_at = time.time() + self.ttl_sec
        receipt = {
            "sha256": digest,
            "parser_version": parser_version,
            "options_digest": options_digest,
            "options": _options_payload(opts),
            "origin": source.origin,
            "expires_at": expires_at,
            "path": str(p),
        }
        sig = self._sign(receipt)
        preview_id = f"{int(expires_at)}.{sig}"
        receipt["preview_id"] = preview_id
        with self._lock:
            now = time.time()
            expired = [k for k, v in self._receipts.items() if v["expires_at"] < now]
            for k in expired:
                self._receipts.pop(k, None)
            self._receipts[preview_id] = receipt
        gaps = list(source.gaps)
        convergence = {
            "severity": conv.get("severity"),
            "converged": bool(conv.get("converged")),
            "reasons": list(conv.get("reasons") or []),
            "block_errors": list(conv.get("block_errors") or []),
            "block_warnings": list(conv.get("block_warnings") or []),
        }
        model = snapshot.get("model") or {}
        case_name = str(model.get("name") or Path(source.origin).stem)
        counts = {
            "streams": len(snapshot.get("streams") or []),
            "blocks": len(snapshot.get("blocks") or []),
            "connections": len(snapshot.get("connections") or []),
            "components": len(snapshot.get("components") or []),
            "stream_components": sum(
                len(s.get("composition") or []) for s in (snapshot.get("streams") or [])
            ),
        }
        return PreviewResult(
            preview_id=preview_id,
            expires_at=expires_at,
            path=str(p),
            file_sha256=digest,
            case_name=case_name,
            source_kind=source.kind.value,
            counts=counts,
            convergence=convergence,
            warnings=list(source.warnings),
            gaps_count=len(gaps),
            gaps=gaps[:10],
            source=source.as_dict(),
            suggested_inherit_from=self._suggest_inherit(source),
        )

    def commit(
        self,
        path: str | Path,
        preview_id: str,
        *,
        inherit_pv: bool = True,
    ) -> dict[str, Any]:
        """确认入库:核对文件哈希未变后重新解析并单事务保存。"""
        with self._lock:
            receipt = self._receipts.get(str(preview_id or ""))
        if receipt is None:
            raise ServiceError(
                "预览凭证不存在或服务已重启,请重新预览",
                ErrorCode.CONFLICT,
                status=409,
            )
        if time.time() > float(receipt["expires_at"]):
            with self._lock:
                self._receipts.pop(receipt["preview_id"], None)
            raise ServiceError("预览已过期,请重新预览", ErrorCode.CONFLICT, status=409)
        sig = str(preview_id).split(".", 1)[-1]
        if not hmac.compare_digest(self._sign(receipt), sig):
            raise ServiceError("预览凭证无效,请重新预览", ErrorCode.CONFLICT, status=409)
        try:
            p = self._check_path(path)
        except ServiceError as exc:
            if exc.status == 404:
                raise ServiceError(
                    "预览时的文件已不存在,请重新预览", ErrorCode.CONFLICT, status=409
                ) from exc
            raise
        if sha256_file(p) != receipt["sha256"]:
            raise ServiceError("文件在预览后已被修改,请重新预览", ErrorCode.CONFLICT, status=409)
        opts = _options_from_payload(receipt["options"])
        bundle, digest = self._read_bundle(p, opts, origin=receipt["origin"])
        if digest != receipt["sha256"]:
            raise ServiceError("文件在预览后已被修改,请重新预览", ErrorCode.CONFLICT, status=409)
        saved = self.cases.save_bundle(bundle, inherit_pv=inherit_pv)
        with self._lock:
            self._receipts.pop(receipt["preview_id"], None)
        conv = bundle.snapshot.get("convergence") or {}
        return {
            "ok": True,
            **saved,
            "case_name": (bundle.snapshot.get("model") or {}).get("name"),
            "source": bundle.source.as_dict(),
            "warnings": list(bundle.source.warnings),
            "gaps_count": len(bundle.source.gaps),
            "convergence": {
                "severity": conv.get("severity"),
                "converged": bool(conv.get("converged")),
                "reasons": list(conv.get("reasons") or []),
            },
        }


__all__ = [
    "DEFAULT_PREVIEW_TTL_SEC",
    "MAX_IMPORT_BYTES",
    "OfflineImportService",
    "PreviewResult",
    "sha256_file",
    "topology_hash",
    "validate_bundle",
]
