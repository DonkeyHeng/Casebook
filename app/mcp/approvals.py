"""副作用工具的审批动作常量、ConfirmForm 表单与一次性授权校验。"""

from __future__ import annotations

from typing import Any

from mcp.server.elicitation import AcceptedElicitation, ElicitationResult
from mcp.server.mcpserver.context import Context
from mcp.server.mcpserver.resolve import Elicit
from pydantic import BaseModel, ConfigDict, Field

from app.services.confirmation import ActionAuthorizer
from app.services.errors import ConfirmationRequiredError

ACTION_ASPEN_READ = "aspen.read"
ACTION_CASE_IMPORT_LIVE = "case.import_live"
ACTION_EXPORT_FILES = "export.files"
ACTION_CASE_IMPORT = "case.import"
ACTION_CONFIG_WRITE = "config.write"


class ConfirmForm(BaseModel):
    """只收集本次布尔确认;扁平模型,不含 token / 密码。"""

    model_config = ConfigDict(extra="forbid")

    allow: bool = Field(description="是否允许本次操作执行(仅本次有效)")


ApprovalOutcome = ElicitationResult[ConfirmForm]


def has_form_capability(ctx: Context) -> bool:
    """客户端具备 form 能力(或协议约定的空 elicitation 声明),且非仅 url 模式。"""
    caps = getattr(ctx, "client_capabilities", None)
    elic = getattr(caps, "elicitation", None) if caps is not None else None
    if elic is None:
        return False
    form = getattr(elic, "form", None)
    url = getattr(elic, "url", None)
    return not (form is None and url is not None)


def elicit_form(ctx: Context, action: str, lines: list[str]) -> Elicit | None:
    """纯 resolver 辅助:无 form 能力返回 None;有 form 能力发起多轮表单确认。"""
    if not has_form_capability(ctx):
        return None
    body = "\n".join(f"- {line}" for line in lines[:12] if line)
    return Elicit(f"[{action}] 请确认是否执行本次操作:\n{body}", ConfirmForm)


def form_approved(approval: Any) -> bool:
    """仅接受 SDK 交付的 `AcceptedElicitation(ConfirmForm(allow=True))`,拒绝字符串等占位。"""
    return (
        isinstance(approval, AcceptedElicitation)
        and isinstance(getattr(approval, "data", None), ConfirmForm)
        and approval.data.allow is True
    )


def is_preauthorized(
    authorizer: ActionAuthorizer, action: str, *, allow_destructive: bool = False
) -> bool:
    """`config.write` 只在 `--allow-destructive-actions` 打开时免弹表单,普通 allow-action 无效。"""
    if action == ACTION_CONFIG_WRITE:
        return bool(allow_destructive)
    return authorizer.preauthorized(action)


def enforce_approval(
    authorizer: ActionAuthorizer,
    action: str,
    resource: str,
    payload_fp: dict[str, Any],
    approval: Any,
    summary: dict[str, Any],
    *,
    allow_destructive: bool = False,
) -> None:
    """预授权直通;否则核对表单并签发/立即消费一次性 `ApprovalGrant`,失败抛确认异常。"""
    if is_preauthorized(authorizer, action, allow_destructive=allow_destructive):
        return
    if not form_approved(approval):
        raise ConfirmationRequiredError(action, resource, summary)
    grant = authorizer.grant_human_approval(action, resource, payload_fp, ttl_sec=60.0)
    authorizer.authorize(action, resource, payload_fp, grant)
