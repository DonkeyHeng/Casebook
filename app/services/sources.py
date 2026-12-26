"""多来源工况适配契约(为未来 .bkp、CSV/Excel 模板导入预留;本轮不做具体解析器)。

核心约定:所有来源最终都产出**同一份 `reader.read_case()` 快照形状**,因此下游的
`db.save_case`、设备页、选型、报告、AI 包和 MCP 查询无需按来源分叉。缺失字段用 `None`、
`[]` 与缺口清单表达,绝不用 0 冒充未知值。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from app.provenance import SourceInfo, SourceKind
from app.services.errors import ErrorCode, ServiceError

ProgressCallback = Callable[[int, int, str], None]

REQUIRED_SNAPSHOT_KEYS: tuple[str, ...] = (
    "model",
    "convergence",
    "streams",
    "blocks",
    "utilities",
    "columns",
    "connections",
    "balance",
    "components",
    "component_meta",
    "unit_gaps",
    "stats",
)


@dataclass(frozen=True)
class SnapshotReadOptions:
    """一次工况读取的选项;离线来源对不支持的项通过告警说明,不静默假装已读。"""

    include_composition: bool = False
    include_profiles: bool = True
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SnapshotBundle:
    """规范化快照 + 来源信息。"""

    snapshot: dict[str, Any]
    source: SourceInfo
    warnings: tuple[str, ...] = field(default_factory=tuple)


def normalize_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """补齐规范化快照的结构性键,并检查基本类型。

    只补容器/元数据空结构,**绝不补任何温度、压力、流量、负荷等物理数值**。
    """
    if not isinstance(snapshot, dict):
        raise ServiceError("工况快照必须是 dict", ErrorCode.SOURCE_INVALID, status=422)
    out = dict(snapshot)
    out.setdefault("model", {})
    out.setdefault("convergence", {})
    out.setdefault("streams", [])
    out.setdefault("blocks", [])
    # utilities 与 read_utilities() 一致用 {名字: 记录} dict,供 enrich_heat_utilities 按名查
    out.setdefault("utilities", {})
    out.setdefault("columns", [])
    out.setdefault("connections", [])
    out.setdefault("balance", {})
    out.setdefault("components", [])
    out.setdefault("component_meta", [])
    out.setdefault("unit_gaps", {"count": 0, "units": [], "samples": []})
    out.setdefault("stats", {})
    for key in ("model", "convergence", "utilities", "balance", "unit_gaps", "stats"):
        if not isinstance(out[key], dict):
            raise ServiceError(f"快照字段 {key} 必须是对象", ErrorCode.SOURCE_INVALID, status=422)
    for key in (
        "streams",
        "blocks",
        "columns",
        "connections",
        "components",
        "component_meta",
    ):
        if not isinstance(out[key], list):
            raise ServiceError(f"快照字段 {key} 必须是数组", ErrorCode.SOURCE_INVALID, status=422)
    # 同步统计字段:只统计列表长度,不编造运行状态
    stats = dict(out["stats"])
    stats.setdefault("stream_count", len(out["streams"]))
    stats.setdefault("block_count", len(out["blocks"]))
    stats.setdefault("column_count", len(out["columns"]))
    stats.setdefault("connection_count", len(out["connections"]))
    out["stats"] = stats
    return out


@runtime_checkable
class CaseSourceAdapter(Protocol):
    """离线/在线工况来源适配器协议。"""

    kind: SourceKind

    def supports(self, path: str | Path) -> bool:
        """判断能否处理该文件(只看扩展名与轻量文件头,不做完整解析)。"""
        ...

    def read(
        self,
        path: str | Path,
        options: SnapshotReadOptions | None = None,
        progress: ProgressCallback | None = None,
    ) -> SnapshotBundle:
        """读取并归一化为快照;无法可靠识别的字段写入 gaps/warnings。"""
        ...


class SourceRegistry:
    """来源适配器注册表:同一路径被多个适配器声明支持时拒绝猜测。"""

    def __init__(self) -> None:
        self._adapters: dict[SourceKind, CaseSourceAdapter] = {}

    def register(self, adapter: CaseSourceAdapter, replace: bool = False) -> None:
        kind = SourceKind(adapter.kind)
        if kind in self._adapters and not replace:
            raise ValueError(f"来源 {kind.value} 已注册适配器")
        self._adapters[kind] = adapter

    def adapter(self, kind: SourceKind | str) -> CaseSourceAdapter:
        key = SourceKind(kind)
        try:
            return self._adapters[key]
        except KeyError as exc:
            raise ServiceError(
                f"来源类型 {key.value} 尚未接入适配器",
                ErrorCode.SOURCE_UNSUPPORTED,
                status=501,
            ) from exc

    def resolve(self, path: str | Path) -> CaseSourceAdapter:
        matched = []
        for adapter in self._adapters.values():
            try:
                if adapter.supports(path):
                    matched.append(adapter)
            except Exception as exc:
                raise ServiceError(
                    f"来源探测失败({type(exc).__name__}): {exc}",
                    ErrorCode.SOURCE_INVALID,
                    status=422,
                ) from exc
        if not matched:
            p = Path(path)
            if p.suffix.lower() == ".apw":
                raise ServiceError(
                    f"不支持直接导入 .apw 工程二进制文件({p.name}):"
                    "请在 Aspen Plus 中另存为「备份文件(*.bkp)」后重试",
                    ErrorCode.SOURCE_UNSUPPORTED,
                    status=415,
                )
            raise ServiceError(
                f"没有适配器支持该格式文件({p.name}),支持 .bkp / .csv / .xlsx 或模板 ZIP",
                ErrorCode.SOURCE_UNSUPPORTED,
                status=415,
            )
        if len(matched) > 1:
            kinds = ", ".join(sorted(a.kind.value for a in matched))
            raise ServiceError(
                f"多个来源适配器同时声明支持该文件({kinds}),拒绝猜测",
                ErrorCode.CONFLICT,
                status=409,
            )
        return matched[0]
