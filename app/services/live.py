"""实时 Aspen 读取应用服务(COM 细节通过网关接口隔离,供测试注入假网关)。

所有调用只对 Aspen 做读取;绝不调用 Run / Reinit / Save / 写节点。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from app.provenance import SourceInfo
from app.services.cases import CaseService
from app.services.errors import ErrorCode, ServiceError
from app.services.sources import ProgressCallback, SnapshotBundle, SnapshotReadOptions

PhaseHook = Callable[[str], None]


class LiveAspenGateway(Protocol):
    """实时模型来源网关接口。"""

    def attach(self, model_path: str | None = None) -> Any: ...

    def read_case(
        self,
        session: Any,
        include_composition: bool = False,
        include_profiles: bool = True,
        progress: ProgressCallback | None = None,
        on_phase: PhaseHook | None = None,
    ) -> dict: ...


class ComAspenGateway:
    """默认 pywin32 网关:惰性 import pywin32,无 Aspen 环境下服务层仍可导入与测试查询。"""

    def attach(self, model_path: str | None = None) -> Any:
        from app.aspen import connect

        try:
            return connect.attach(model_path)
        except Exception as exc:
            not_running = getattr(connect, "AspenNotRunning", ())
            if not_running and isinstance(exc, not_running):
                raise ServiceError(str(exc), ErrorCode.ASPEN_UNAVAILABLE, status=503) from exc
            raise

    def read_case(
        self,
        session: Any,
        include_composition: bool = False,
        include_profiles: bool = True,
        progress: ProgressCallback | None = None,
        on_phase: PhaseHook | None = None,
    ) -> dict:
        from app.aspen import reader

        return reader.read_case(
            session,
            include_composition=include_composition,
            include_profiles=include_profiles,
            progress=progress,
            on_phase=on_phase,
        )


@dataclass(frozen=True)
class LiveReadResult:
    """一次实时读取及可选入库的结果。"""

    snapshot: dict[str, Any]
    source: SourceInfo
    summary: dict[str, Any]


class LiveReadService:
    """封装附着、读取、入库与摘要汇总;不承担后台线程状态机。"""

    def __init__(
        self,
        cases: CaseService,
        gateway: LiveAspenGateway | None = None,
    ) -> None:
        self.cases = cases
        self.gateway = gateway or ComAspenGateway()

    def read_and_save(
        self,
        model_path: str | None = None,
        options: SnapshotReadOptions | None = None,
        progress: ProgressCallback | None = None,
        on_phase: PhaseHook | None = None,
        on_attached: Callable[[str], None] | None = None,
    ) -> LiveReadResult:
        opts = options or SnapshotReadOptions()
        started = time.time()
        session = self.gateway.attach(model_path)
        session_path = str(getattr(session, "model_path", "") or model_path or "")
        if on_attached is not None:
            on_attached(session_path)
        snapshot = self.gateway.read_case(
            session,
            include_composition=opts.include_composition,
            include_profiles=opts.include_profiles,
            progress=progress,
            on_phase=on_phase,
        )
        source = SourceInfo.com(session_path)
        if on_phase is not None:
            on_phase("写入工况库")
        saved = self.cases.save_bundle(SnapshotBundle(snapshot, source))
        conv = snapshot.get("convergence") or {}
        gaps = snapshot.get("unit_gaps") or {}
        summary = {
            **saved,
            "case_id": saved["case_id"],
            "model_path": session_path,
            "severity": conv.get("severity", ""),
            "converged": bool(conv.get("converged")),
            "unit_gaps": gaps.get("count", 0),
            "unit_units": gaps.get("units", []),
            "elapsed_sec": round(time.time() - started, 1),
            "reasons": list(conv.get("reasons") or []),
            "errtxt": conv.get("errtxt"),
        }
        return LiveReadResult(snapshot=snapshot, source=source, summary=summary)
