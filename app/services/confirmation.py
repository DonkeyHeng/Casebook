"""副作用操作的人类审批与启动预授权边界。

安全原则
--------
1. 审批凭证是**进程内不可 JSON 序列化的对象**(`ApprovalGrant`),由宿主人工确认回调
   (例如 MCP elicitation 用户点「接受」后)调用 `grant_human_approval()` 签发;
2. 缺审批时抛 `ConfirmationRequiredError`,详情只给操作预览,**绝不返回模型可直接重放的令牌**;
3. 宿主不支持交互确认时,只能由用户在启动配置里预授权具体动作名(如 `export` / `case.save`);
4. 凭证绑定动作、目标资源、参数摘要、过期时间与一次性 nonce,防跨操作或改参重放。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any

from app.services.errors import ConfirmationRequiredError


def _fingerprint(action: str, resource: str, payload: dict[str, Any] | None) -> str:
    raw = json.dumps(
        {"action": action, "resource": resource, "payload": payload or {}},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class ApprovalGrant:
    """进程内一次性审批凭证(由 `ActionAuthorizer` 内部签发)。"""

    action: str
    resource: str
    payload_digest: str
    expires_at: float
    nonce: str
    signature: str

    def __reduce__(self):
        raise TypeError("ApprovalGrant 只在进程内使用，禁止 pickle / 序列化")

    def __reduce_ex__(self, protocol):
        raise TypeError("ApprovalGrant 只在进程内使用，禁止 pickle / 序列化")


class ActionAuthorizer:
    """线程安全的副作用授权器(预授权动作集 + 人类审批 capability)。"""

    def __init__(self, preauthorized_actions: set[str] | frozenset[str] = ()) -> None:
        self._secret = secrets.token_bytes(32)
        self._preauthorized = frozenset(str(a) for a in preauthorized_actions)
        self._used_nonces: dict[str, float] = {}
        self._lock = threading.Lock()

    def preauthorized(self, action: str) -> bool:
        """动作是否已被启动配置预先授权(`*` 为显式全开)。"""
        return action in self._preauthorized or "*" in self._preauthorized

    def _sign(self, action: str, resource: str, digest: str, expires_at: float, nonce: str) -> str:
        msg = f"{action}\n{resource}\n{digest}\n{expires_at:.6f}\n{nonce}".encode()
        return hmac.new(self._secret, msg, hashlib.sha256).hexdigest()

    def grant_human_approval(
        self,
        action: str,
        resource: str,
        payload: dict[str, Any] | None = None,
        ttl_sec: float = 300.0,
    ) -> ApprovalGrant:
        """宿主确认用户已同意后调用;工具 handler 不得把它作为普通返回值交给模型。"""
        if ttl_sec <= 0:
            raise ValueError("ttl_sec 必须大于 0")
        digest = _fingerprint(action, resource, payload)
        expires = time.time() + float(ttl_sec)
        nonce = secrets.token_hex(16)
        sig = self._sign(action, resource, digest, expires, nonce)
        return ApprovalGrant(action, resource, digest, expires, nonce, sig)

    def authorize(
        self,
        action: str,
        resource: str,
        payload: dict[str, Any] | None = None,
        grant: ApprovalGrant | None = None,
    ) -> None:
        """校验预授权或一次性人类审批凭证;不通过则抛 ConfirmationRequiredError。"""
        if self.preauthorized(action):
            return
        if grant is not None and self._consume_if_valid(action, resource, payload, grant):
            return
        raise ConfirmationRequiredError(action, resource, dict(payload or {}))

    def _consume_if_valid(
        self,
        action: str,
        resource: str,
        payload: dict[str, Any] | None,
        grant: ApprovalGrant,
    ) -> bool:
        if not isinstance(grant, ApprovalGrant):
            return False
        now = time.time()
        if grant.expires_at < now or grant.action != action or grant.resource != resource:
            return False
        if grant.payload_digest != _fingerprint(action, resource, payload):
            return False
        expected = self._sign(action, resource, grant.payload_digest, grant.expires_at, grant.nonce)
        if not hmac.compare_digest(expected, grant.signature):
            return False
        with self._lock:
            expired = [n for n, exp in self._used_nonces.items() if exp < now]
            for n in expired:
                self._used_nonces.pop(n, None)
            if grant.nonce in self._used_nonces:
                return False
            self._used_nonces[grant.nonce] = grant.expires_at
            return True
