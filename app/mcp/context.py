"""MCP 服务上下文装配与统一错误包络转换。"""

from __future__ import annotations

import inspect
import sys
import traceback
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp.types import ToolAnnotations

from app import paths
from app.mcp.approvals import ACTION_CONFIG_WRITE
from app.mcp.com_worker import AspenComWorker, McpWorkerAspenGateway
from app.services.cases import CaseService, default_db_path
from app.services.confirmation import ActionAuthorizer
from app.services.errors import ErrorCode, ServiceError
from app.services.live import ComAspenGateway, LiveReadService
from app.services.offline_import import OfflineImportService
from app.services.registry import default_source_registry


@dataclass
class ServiceContext:
    """工具注册闭包捕获的依赖集合;不使用 `srv.state` 全局可变状态。"""

    cases: CaseService
    live: LiveReadService
    authorizer: ActionAuthorizer
    worker: AspenComWorker
    offline_import: OfflineImportService
    exports_dir: Path
    allow_destructive: bool = False
    model_path: str | None = None


def build_service_context(
    db_path: str | None = None,
    *,
    allow_actions: Iterable[str] = (),
    allow_destructive: bool = False,
    model_path: str | None = None,
    exports_dir: str | Path | None = None,
) -> ServiceContext:
    """按 stdio 启动参数装配真实服务;普通 `--allow-action` 不能预授权 `config.write`。"""
    allowed = {str(a).strip() for a in allow_actions if str(a).strip()}
    allowed.discard(ACTION_CONFIG_WRITE)
    if allow_destructive:
        allowed.add(ACTION_CONFIG_WRITE)
    cases = CaseService(db_path or default_db_path())
    worker = AspenComWorker()
    gateway = McpWorkerAspenGateway(ComAspenGateway(), worker)
    live = LiveReadService(cases, gateway)
    return ServiceContext(
        cases=cases,
        live=live,
        authorizer=ActionAuthorizer(preauthorized_actions=allowed),
        worker=worker,
        offline_import=OfflineImportService(cases, default_source_registry()),
        exports_dir=Path(exports_dir) if exports_dir is not None else paths.data_dir("exports"),
        allow_destructive=bool(allow_destructive),
        model_path=model_path,
    )


def tool_annotations(
    title: str,
    *,
    read_only: bool = True,
    destructive: bool = False,
    idempotent: bool = True,
) -> ToolAnnotations:
    return ToolAnnotations(
        title=title,
        read_only_hint=read_only,
        destructive_hint=destructive,
        idempotent_hint=idempotent,
        open_world_hint=False,
    )


async def run_safe(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> dict[str, Any]:
    """把 ServiceError 映射为业务错误包络,未预期异常记 stderr traceback 后收敛。"""
    try:
        result = fn(*args, **kwargs)
        if inspect.isawaitable(result):
            result = await result
        return result
    except ServiceError as exc:
        return exc.as_dict()
    except Exception as exc:
        sys.stderr.write(f"[casebook-mcp] unexpected {type(exc).__name__}: {exc}\n")
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()
        return {
            "ok": False,
            "error": {
                "code": ErrorCode.INTERNAL.value,
                "message": f"内部处理失败({type(exc).__name__}),详情见服务 stderr 日志",
                "details": {},
            },
        }


def paginate(items: list[dict[str, Any]], limit: int, offset: int) -> dict[str, Any]:
    """统一分页包络:仅返回当前页,显式给出 has_more / next_offset。"""
    total = len(items)
    start = max(0, int(offset))
    size = max(1, min(200, int(limit)))
    page = items[start : start + size]
    has_more = start + len(page) < total
    return {
        "ok": True,
        "items": page,
        "total": total,
        "limit": size,
        "offset": start,
        "has_more": has_more,
        "next_offset": start + len(page) if has_more else None,
    }
