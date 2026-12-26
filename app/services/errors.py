"""服务层统一错误码与异常(与 HTTP 状态码解耦,供 HTTP / CLI / MCP 映射)。"""

from __future__ import annotations

from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    """对外稳定的机器可读错误码。"""

    VALIDATION = "validation_error"
    NOT_FOUND = "not_found"
    CONFLICT = "conflict"
    CONFIRMATION_REQUIRED = "confirmation_required"
    ASPEN_UNAVAILABLE = "aspen_unavailable"
    SOURCE_UNSUPPORTED = "source_unsupported"
    SOURCE_INVALID = "source_invalid"
    INTERNAL = "internal_error"


class ServiceError(Exception):
    """服务层业务异常;`status` 仅供 HTTP 适配器映射状态码,服务本身不依赖 HTTP。"""

    def __init__(
        self,
        message: str,
        code: ErrorCode | str = ErrorCode.VALIDATION,
        status: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = str(message)
        self.code = ErrorCode(code)
        self.status = int(status)
        self.details = dict(details or {})

    def as_dict(self) -> dict[str, Any]:
        """新契约错误包络;旧 HTTP 路由仍可使用 `message` 保持原有 `{"error": ...}`。"""
        return {
            "ok": False,
            "error": {
                "code": self.code.value,
                "message": self.message,
                "details": dict(self.details),
            },
        }


class ConfirmationRequiredError(ServiceError):
    """副作用操作缺少人类审批或启动预授权时抛出;绝不携带可重放的审批令牌。"""

    def __init__(self, action: str, resource: str, summary: dict[str, Any]) -> None:
        super().__init__(
            f"操作 {action} 需要用户确认后才能执行",
            code=ErrorCode.CONFIRMATION_REQUIRED,
            status=409,
            details={"action": action, "resource": resource, "preview": dict(summary)},
        )
        self.action = action
        self.resource = resource
        self.summary = dict(summary)
