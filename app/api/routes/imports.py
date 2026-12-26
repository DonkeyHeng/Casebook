"""离线工况导入域:已运行 `.bkp` 与分层 CSV/Excel 模板的预览(preview)与确认入库(commit)。

两条路由(不往 `do_POST` 里塞分支,按路由表登记):

* `POST /api/import/preview` → `preview_import`
* `POST /api/import/commit`  → `commit_import`

请求体两种形态,都不引入 Python 3.13 已删除的 `cgi` 模块:

1. **本机路径(JSON)** —— `{"path": "D:/.../x.bkp", "options": {...}}`。
   桌面端弹原生文件框或用户粘贴本机绝对路径时走这条,体积只有几百字节。
2. **原始字节上传(`application/octet-stream`)** —— 浏览器 `<input type="file">`
   直接 `fetch`,文件名经 `X-Casebook-Filename`(URL 编码)传入;服务端把 body
   流式写入系统临时目录下的随机文件再交给 `OfflineImportService`,请求结束
   `finally` 删除,不留残渣。上传确认(commit)时前端把同一份文件连同
   `X-Casebook-Preview-Id` 再传一遍 —— 服务端重算 sha256 与预览收据比对,
   文件若在预览后被改过会得到 409。

错误响应统一是 `ServiceError.as_dict()`:`{"ok": false, "error": {...}}`,
HTTP 状态取 `ServiceError.status`(415/422/409/413…)。
"""

from __future__ import annotations

import os
import tempfile
import threading
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from app.api.errors import BadBody
from app.services.cases import CaseService
from app.services.errors import ErrorCode, ServiceError
from app.services.offline_import import OfflineImportService
from app.services.sources import SnapshotReadOptions

UPLOAD_SUFFIXES = (".bkp", ".csv", ".zip", ".xlsx")
_CHUNK = 1024 * 1024

_SERVICES: dict[str, OfflineImportService] = {}
_SERVICES_LOCK = threading.Lock()


def service_for(db_path: str) -> OfflineImportService:
    """每个库一个进程内导入服务(持有 HMAC 预览收据密钥,重启即失效)。"""
    key = str(Path(db_path).resolve()) if db_path else ""
    with _SERVICES_LOCK:
        svc = _SERVICES.get(key)
        if svc is None:
            svc = OfflineImportService(CaseService(db_path))
            _SERVICES[key] = svc
        return svc


def _options_from(obj: Any) -> SnapshotReadOptions:
    if not isinstance(obj, dict):
        return SnapshotReadOptions()
    extra = obj.get("extra")
    return SnapshotReadOptions(
        include_composition=bool(obj.get("include_composition", False)),
        include_profiles=bool(obj.get("include_profiles", True)),
        extra=dict(extra) if isinstance(extra, dict) else {},
    )


def _truthy(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in ("0", "false", "no", "off", "")


class ImportRoutes:
    """离线工况导入域的路由与处理(仅组装 HTTP I/O,解析与入库都在 services)。"""

    # ------------------------------------------------------------ 原始字节上传

    def _receive_upload(self) -> tuple[str, str]:
        """把 `application/octet-stream` body 流式写到系统临时文件,返回 (路径, 原文件名)。"""
        raw_name = unquote(self.headers.get("X-Casebook-Filename") or "").strip()
        filename = os.path.basename(raw_name.replace("\\", "/"))
        suffix = Path(filename).suffix.lower()
        if suffix not in UPLOAD_SUFFIXES:
            raise ServiceError(
                f"上传文件类型不受支持:{filename or '(未提供文件名)'};"
                f"支持 {' / '.join(UPLOAD_SUFFIXES)}",
                ErrorCode.SOURCE_UNSUPPORTED,
                status=415,
            )
        raw_len = self.headers.get("Content-Length")
        try:
            length = int(raw_len or 0)
        except (TypeError, ValueError):
            raise BadBody(f"Content-Length 不是整数:{raw_len!r}") from None
        if length <= 0:
            raise ServiceError(
                "上传文件为空(0 字节)",
                ErrorCode.SOURCE_INVALID,
                status=422,
            )
        limit = int(getattr(self, "IMPORT_BODY_LIMIT", 64 * 1024 * 1024))
        if length > limit:
            raise ServiceError(
                f"上传文件 {length} 字节超过导入上限 {limit} 字节",
                ErrorCode.VALIDATION,
                status=413,
            )
        fd, temp_path = tempfile.mkstemp(prefix="casebook-import-", suffix=suffix)
        try:
            remaining = length
            with os.fdopen(fd, "wb") as fp:
                while remaining > 0:
                    chunk = self.rfile.read(min(_CHUNK, remaining))
                    if not chunk:
                        break
                    fp.write(chunk)
                    remaining -= len(chunk)
            if remaining != 0:
                raise BadBody("上传请求体读到一半就断了")
        except BaseException:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
            raise
        return temp_path, filename

    # ------------------------------------------------------------ 公共入口

    def _import_action(self, action: str) -> None:
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        temp_path: str | None = None
        origin: str | None = None
        inherit_pv = True
        try:
            try:
                if ctype == "application/octet-stream":
                    temp_path, origin = self._receive_upload()
                    target = temp_path
                    options = SnapshotReadOptions()
                    preview_id = (self.headers.get("X-Casebook-Preview-Id") or "").strip()
                    inherit_pv = _truthy(self.headers.get("X-Casebook-Inherit-Pv"), True)
                else:
                    body = self._read_json_body(self.JSON_BODY_LIMIT)
                    target = str(body.get("path") or "").strip()
                    if not target:
                        raise ServiceError(
                            "缺少 path:请提供本机文件绝对路径,或选择文件上传",
                            ErrorCode.VALIDATION,
                            status=400,
                        )
                    options = _options_from(body.get("options"))
                    preview_id = str(body.get("preview_id") or "").strip()
                    given_origin = str(body.get("origin") or "").strip()
                    origin = given_origin or None
                    raw_inherit = body.get("inherit_pv")
                    if raw_inherit is None and isinstance(body.get("options"), dict):
                        raw_inherit = (body["options"].get("extra") or {}).get("inherit_pv")
                    inherit_pv = _truthy(raw_inherit, True)

                svc = service_for(self.db_path)
                if action == "preview":
                    result: dict[str, Any] = svc.preview(target, options, origin=origin).as_dict()
                    if temp_path is not None:
                        result["upload_name"] = origin
                else:
                    if not preview_id:
                        raise ServiceError(
                            "缺少 preview_id:请先调用预览接口",
                            ErrorCode.VALIDATION,
                            status=400,
                        )
                    result = svc.commit(target, preview_id, inherit_pv=inherit_pv)
                self._json(result, 200)
            except ServiceError as exc:
                self._json(exc.as_dict(), exc.status)
        finally:
            if temp_path:
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass

    # ------------------------------------------------------------ 路由处理函数

    def post_import_preview(self, m, query):
        """POST /api/import/preview —— 离线文件预览解析(不写库、无副作用)。"""
        self._import_action("preview")

    def post_import_commit(self, m, query):
        """POST /api/import/commit —— 确认导入(核对文件哈希后单事务入库)。"""
        self._import_action("commit")
