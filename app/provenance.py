"""工况来源与快照来源元数据(中性层,任何层都可依赖)。

`SourceInfo` 描述「这份快照从哪里来」,区别于「模型身份」:
`model_hash` 仍按现有模型文件哈希规则计算,用于同模型历史工况匹配;
而 `source.sha256` 是**来源文件本身**的字节哈希(例如 `.bkp` 每次保存都会变),
两者不能混用。离线导入尚未落地的格式只定义契约,不在此处解析文件。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class SourceKind(StrEnum):
    """快照进入工况库的来源类别。"""

    ASPEN_COM = "aspen_com"
    ASPEN_BKP = "aspen_bkp"
    CSV_TEMPLATE = "csv_template"
    XLSX_TEMPLATE = "xlsx_template"


def coerce_source_kind(value: SourceKind | str | None) -> SourceKind:
    """把字符串或枚举归一成 SourceKind;未知值抛 ValueError,不静默当成 COM。"""
    if value is None:
        return SourceKind.ASPEN_COM
    if isinstance(value, SourceKind):
        return value
    return SourceKind(str(value).strip())


@dataclass(frozen=True)
class SourceInfo:
    """一份工况快照的来源、文件指纹与导入告警。

    * `kind`: 来源类别,入库到 `cases.source_kind`;
    * `origin`: 来源说明(如文件名或 Aspen 会话描述),不保证跨机器可用;
    * `sha256`: 来源文件字节哈希,仅用于溯源与去重参考,**不参与**同模型判定;
    * `parser_version`: 离线解析器版本,便于以后识别解析口径变化;
    * `warnings` / `gaps`: 导入期非致命告警与缺失字段说明(缺失绝不补 0)。
    """

    kind: SourceKind | str = SourceKind.ASPEN_COM
    origin: str = ""
    sha256: str | None = None
    parser_version: str | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)
    gaps: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        kind = coerce_source_kind(self.kind)
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "origin", str(self.origin or ""))
        object.__setattr__(self, "warnings", tuple(str(w) for w in self.warnings or ()))
        object.__setattr__(self, "gaps", tuple(dict(g) for g in self.gaps or ()))

    @classmethod
    def com(cls, origin: str = "") -> SourceInfo:
        """Aspen COM 实时读取的来源。"""
        return cls(kind=SourceKind.ASPEN_COM, origin=origin)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> SourceInfo:
        """从普通 dict 恢复 SourceInfo(非 dict 时返回默认 COM 来源)。"""
        if not isinstance(data, dict):
            return cls.com()
        return cls(
            kind=coerce_source_kind(data.get("kind")),
            origin=str(data.get("origin") or ""),
            sha256=data.get("sha256"),
            parser_version=data.get("parser_version"),
            warnings=tuple(data.get("warnings") or ()),
            gaps=tuple(data.get("gaps") or ()),
        )

    def as_dict(self) -> dict[str, Any]:
        """转成可直接 JSON 序列化的结构。"""
        return {
            "kind": self.kind.value,
            "origin": self.origin,
            "sha256": self.sha256,
            "parser_version": self.parser_version,
            "warnings": list(self.warnings),
            "gaps": [dict(g) for g in self.gaps],
        }
