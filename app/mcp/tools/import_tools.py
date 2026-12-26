"""离线工况导入工具:preview 只读预览(自由调用),commit 需审批入库。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated, Any

from mcp.server.mcpserver.context import Context
from mcp.server.mcpserver.resolve import Elicit, Resolve

from app.mcp.approvals import (
    ACTION_CASE_IMPORT,
    ApprovalOutcome,
    elicit_form,
    enforce_approval,
)
from app.mcp.context import ServiceContext, run_safe, tool_annotations


async def _commit_resolver(
    ctx: Context, path: str, preview_id: str, inherit_pv: bool = True
) -> Elicit | None:
    """纯预览摘要 resolver;不读库、不读文件哈希,每轮重跑无副作用。"""
    return elicit_form(
        ctx,
        ACTION_CASE_IMPORT,
        [
            f"文件: {Path(path).name}",
            f"继承同模型 p_v: {'是' if inherit_pv else '否'}",
            f"预览凭证前缀: {preview_id[:16]}",
        ],
    )


def register_tools(srv, services: ServiceContext) -> None:
    """注册 preview_offline_import / commit_offline_import。"""

    @srv.tool(
        name="preview_offline_import",
        title="预览离线文件导入",
        description="解析离线文件并返回计数、校验、缺口与 preview_id;绝不写库。",
        annotations=tool_annotations("预览离线文件导入"),
        structured_output=True,
    )
    async def preview_offline_import(path: str) -> dict[str, Any]:
        return await run_safe(lambda: services.offline_import.preview(path).as_dict())

    @srv.tool(
        name="commit_offline_import",
        title="确认导入离线工况",
        description="在用户确认(或预授权)后核对 preview_id 与文件哈希未变,单事务导入工况库。",
        annotations=tool_annotations(
            "确认导入离线工况", read_only=False, destructive=False, idempotent=False
        ),
        structured_output=True,
    )
    async def commit_offline_import(
        path: str,
        preview_id: str,
        inherit_pv: bool = True,
        approval: Annotated[ApprovalOutcome, Resolve(_commit_resolver)] = None,
    ) -> dict[str, Any]:
        async def _run():
            payload_fp = {"preview_id": preview_id, "inherit_pv": bool(inherit_pv)}
            enforce_approval(
                services.authorizer,
                ACTION_CASE_IMPORT,
                path,
                payload_fp,
                approval,
                {"path": Path(path).name, "preview_id_prefix": preview_id[:16]},
            )
            return await asyncio.to_thread(
                services.offline_import.commit,
                path,
                preview_id,
                inherit_pv=inherit_pv,
            )

        return await run_safe(_run)
