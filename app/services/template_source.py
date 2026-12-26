"""CSV / Excel 分层模板离线导入适配器。

统一把以下三种容器解析成同一份 canonical 工况快照(与 `reader.read_case()` 同形):

* 单文件 `.csv`(基础层极简版,文件本身即 streams 表)
* 多表 `.zip`(必须含 `meta.csv` 与 `streams.csv`,可选 `stream_comp.csv` /
  `blocks.csv` / `connections.csv` / `components.csv`)
* 多 sheet `.xlsx`(必须含 `meta` 与 `streams` sheet,可选表同上)

纪律:空单元格 / `N/A` 等占位一律存 `None` 并记 gap,**绝不补 0**;列名冲突、
别名并存、未知单位声明等一律硬错误 422,不替用户猜用哪一列。
"""

from __future__ import annotations

import csv
import io
import math
import re
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.provenance import SourceInfo, SourceKind
from app.services.errors import ErrorCode, ServiceError
from app.services.sources import (
    ProgressCallback,
    SnapshotBundle,
    SnapshotReadOptions,
    normalize_snapshot,
)
from app.version import __version__

TEMPLATE_VERSION = 1

MAX_TABLE_ROWS: dict[str, int] = {
    "streams": 20_000,
    "stream_comp": 500_000,
    "blocks": 10_000,
    "connections": 50_000,
}
MAX_ZIP_MEMBERS = 20
MAX_ZIP_TOTAL_BYTES = 50 * 1024 * 1024
MAX_RAW_FILE_BYTES = 64 * 1024 * 1024

# 固定允许的单位别名换算表:别名 → (目标列, 换算函数, 说明)
COLUMN_ALIASES: dict[str, tuple[str, Callable[[float], float], str]] = {
    "temperature_k": ("temperature_c", lambda v: v - 273.15, "K - 273.15"),
    "pressure_mpa": ("pressure_bar", lambda v: v * 10.0, "×10"),
    "pressure_kpa": ("pressure_bar", lambda v: v * 0.01, "×0.01"),
    "mass_flow_kgs": ("mass_flow_kgh", lambda v: v * 3600.0, "×3600"),
    "pump_eff_pct": ("pump_eff", lambda v: v / 100.0, "÷100"),
}

STREAM_COLUMNS = frozenset(
    {
        "name",
        "temperature_c",
        "pressure_bar",
        "mass_flow_kgh",
        "mole_flow_kmolh",
        "vap_frac",
        "vol_flow_m3h",
        "enthalpy_kjkg",
        "enthalpy_kjkmol",
        "enthalpy_flow_kw",
        "stream_type",
    }
)
STREAM_REQUIRED = ("name", "temperature_c", "pressure_bar", "mass_flow_kgh")
STREAM_NUMERIC = (
    "temperature_c",
    "pressure_bar",
    "mass_flow_kgh",
    "mole_flow_kmolh",
    "vap_frac",
    "vol_flow_m3h",
    "enthalpy_kjkg",
    "enthalpy_kjkmol",
    "enthalpy_flow_kw",
)

STREAM_COMP_COLUMNS = frozenset(
    {"stream", "component", "mole_frac", "x_liq", "y_vap", "mass_flow_kgh"}
)
BLOCK_COLUMNS = frozenset(
    {
        "name",
        "type",
        "status",
        "message",
        "duty_kw",
        "power_kw",
        "area_m2",
        "nstage",
        "head_m",
        "flow_m3h",
        "pump_eff",
        "p_in_bar",
        "p_out_bar",
        "dp_bar",
        "rho_kgm3",
        "motor_kw",
        "inlet_temp_c",
        "outlet_temp_c",
        "cold_in_temp_c",
        "cold_out_temp_c",
        "top_temp_c",
        "bottom_temp_c",
        "pump_vap_frac",
        "outlet_vap_frac",
        "cond_duty_kw",
        "reb_duty_kw",
    }
)
BLOCK_NUMERIC = (
    "duty_kw",
    "power_kw",
    "area_m2",
    "head_m",
    "flow_m3h",
    "pump_eff",
    "p_in_bar",
    "p_out_bar",
    "dp_bar",
    "rho_kgm3",
    "motor_kw",
    "inlet_temp_c",
    "outlet_temp_c",
    "cold_in_temp_c",
    "cold_out_temp_c",
    "top_temp_c",
    "bottom_temp_c",
    "pump_vap_frac",
    "outlet_vap_frac",
    "cond_duty_kw",
    "reb_duty_kw",
)
CONN_COLUMNS = frozenset({"block", "direction", "stream", "side", "port", "stage", "source", "seq"})
COMP_COLUMNS = frozenset({"component", "cas", "dbname"})

_MISSING_TOKENS = frozenset({"", "none", "null", "n/a", "na", "--", "-", "—"})
_FORTRAN_EXP = re.compile(r"(?<=[\d.])[Dd](?=[+-]?\d)")
_NAME_BAD = re.compile(r"[\r\n\0]")
MAX_NAME_LEN = 120
MAX_GAP_ENTRIES = 500
_CONVERGENCE_STATUSES = ("converged", "unconverged", "unknown")


def _invalid(message: str, *, code: ErrorCode = ErrorCode.VALIDATION) -> ServiceError:
    return ServiceError(message, code, status=422)


def clean_cell(value: Any) -> str:
    """单元格转字符串并去首尾空白;None 当空串。"""
    if value is None:
        return ""
    return str(value).strip()


@dataclass
class RawTable:
    """一张原始表:表头 + 按行排列的字符串单元格。"""

    headers: list[str]
    rows: list[list[str]] = field(default_factory=list)
    label: str = ""


@dataclass
class _ColumnMap:
    index: dict[str, int]
    conversions: dict[str, str]
    unknown: list[str]


def parse_float_cell(raw: Any, where: str) -> float | None:
    """解析数值单元格:占位符与空串 → None;Fortran D 指数、非有限值、非数字硬报错。"""
    text = clean_cell(raw)
    if text.lower() in _MISSING_TOKENS:
        return None
    fixed = _FORTRAN_EXP.sub("e", text)
    try:
        value = float(fixed)
    except ValueError as exc:
        preview = text[:30]
        raise _invalid(f"{where} 不是有效数字:{preview!r}") from exc
    if not math.isfinite(value):
        preview = text[:30]
        raise _invalid(f"{where} 不是有限数值(NaN / inf 不可入库):{preview!r}")
    return value


def _parse_int_cell(raw: Any, where: str) -> int | None:
    text = clean_cell(raw)
    if text.lower() in _MISSING_TOKENS:
        return None
    value = parse_float_cell(text, where)
    if value is None:
        return None
    if float(value) != int(value):
        raise _invalid(f"{where} 必须是整数:{text[:30]!r}")
    return int(value)


def _validate_name(name: str, kind: str, where: str) -> None:
    if not name:
        raise _invalid(f"{where} 缺少{kind}名")
    if len(name) > MAX_NAME_LEN:
        raise _invalid(f"{where} {kind}名过长(>{MAX_NAME_LEN} 字符)")
    if _NAME_BAD.search(name):
        raise _invalid(f"{where} {kind}名含换行或空字符")


def _decode_text(data: bytes, warnings: list[str], label: str) -> str:
    if len(data) > MAX_RAW_FILE_BYTES:
        raise _invalid(
            f"{label} 超过 {MAX_RAW_FILE_BYTES // (1024 * 1024)} MB 读取上限",
            code=ErrorCode.SOURCE_INVALID,
        )
    for enc in ("utf-8-sig", "gb18030"):
        try:
            text = data.decode(enc)
        except UnicodeDecodeError:
            continue
        if enc == "gb18030" and any(b >= 0x80 for b in data[:4096] + data[-4096:]):
            warnings.append(
                f"{label}: CSV 非 UTF-8 编码,已按 GB18030 解码,请核对中文组分/备注是否乱码"
            )
        return text
    raise _invalid(
        f"{label} 编码无法识别(既不是 UTF-8 也不是 GB18030)", code=ErrorCode.SOURCE_INVALID
    )


def _sniff_delimiter(text: str) -> str:
    lines = [
        line
        for line in text[:4096].splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    sample = "\n".join(lines[:20])
    if not sample:
        return ","
    try:
        return csv.Sniffer().sniff(sample, delimiters=",\t;").delimiter
    except csv.Error:
        return ","


def parse_csv_rows(data: bytes, label: str, warnings: list[str]) -> list[list[str]]:
    """把 CSV 字节解成去掉空行的单元格行列表。"""
    text = _decode_text(data, warnings, label)
    delimiter = _sniff_delimiter(text)
    rows: list[list[str]] = []
    for row in csv.reader(io.StringIO(text), delimiter=delimiter):
        cells = [clean_cell(c) for c in row]
        if any(cells):
            rows.append(cells)
    return rows


def _split_meta_comment(cells: list[str]) -> tuple[str, str] | None:
    first = cells[0].strip() if cells else ""
    if not first.startswith("#"):
        return None
    body = first.lstrip("#").strip()
    if ":" not in body:
        return None
    key, value = body.split(":", 1)
    key = key.strip().lower()
    value = value.strip()
    if key:
        return key, value
    return None


def table_from_rows(
    rows: list[list[str]],
    label: str,
    warnings: list[str],
    *,
    limit: int | None = None,
    allow_meta_comments: bool = False,
) -> tuple[RawTable, dict[str, str]]:
    """把原始行拆成表头 + 数据行;单 CSV 可顺带收集 `# key: value` 注释元信息。"""
    headers: list[str] | None = None
    data_rows: list[list[str]] = []
    meta: dict[str, str] = {}
    for cells in rows:
        if not any(c.strip() for c in cells):
            continue
        if allow_meta_comments:
            kv = _split_meta_comment(cells)
            if kv is not None:
                meta[kv[0]] = kv[1]
                continue
        if cells[0].strip().startswith("#"):
            continue
        if headers is None:
            headers = [c.strip() for c in cells]
            continue
        data_rows.append(cells)
        if limit is not None and len(data_rows) > limit:
            raise _invalid(f"{label} 行数超过上限 {limit}", code=ErrorCode.SOURCE_INVALID)
    if headers is None:
        raise _invalid(f"{label} 缺少表头行", code=ErrorCode.SOURCE_INVALID)
    return RawTable(headers=headers, rows=data_rows, label=label), meta


def _map_columns(
    table: RawTable, allowed: frozenset[str], required: tuple[str, ...], warnings: list[str]
) -> _ColumnMap:
    index: dict[str, int] = {}
    origin: dict[str, str] = {}
    conversions: dict[str, str] = {}
    seen: set[str] = set()
    unknown: list[str] = []
    for idx, raw in enumerate(table.headers):
        name = clean_cell(raw).lower()
        if not name:
            continue
        if name in seen:
            raise _invalid(f"{table.label} 存在重复列名:{name}")
        seen.add(name)
        if name in allowed:
            target = name
        elif name in COLUMN_ALIASES and COLUMN_ALIASES[name][0] in allowed:
            target, _fn, desc = COLUMN_ALIASES[name]
            warnings.append(f"{table.label}: 列 {name} 已按 {desc} 换算为 {target}")
            conversions[target] = name
        else:
            unknown.append(name)
            continue
        if target in index:
            raise _invalid(
                f"{table.label} 列名冲突:{origin[target]} 与 {name} 都对应 {target},"
                "请只保留其中一列"
            )
        index[target] = idx
        origin[target] = name
    missing = [col for col in required if col not in index]
    if missing:
        raise _invalid(f"{table.label} 缺少必填列:{', '.join(missing)}")
    if unknown:
        head = ", ".join(unknown[:10])
        tail = f" 等 {len(unknown)} 列" if len(unknown) > 10 else ""
        warnings.append(f"{table.label}: 忽略未知列 {head}{tail}")
    return _ColumnMap(index=index, conversions=conversions, unknown=unknown)


def _cell(row: list[str], cmap: _ColumnMap, col: str) -> str:
    idx = cmap.index.get(col)
    if idx is None or idx >= len(row):
        return ""
    return row[idx]


def _number(
    row: list[str], cmap: _ColumnMap, col: str, where: str, *, convert: bool = True
) -> float | None:
    raw = _cell(row, cmap, col)
    value = parse_float_cell(raw, f"{where} 列 {col}")
    if value is not None and convert and col in cmap.conversions:
        alias = COLUMN_ALIASES[cmap.conversions[col]]
        value = alias[1](value)
    return value


def _validate_fractions(values: list[tuple[str, float | None]], where: str, label: str) -> None:
    for col, value in values:
        if value is None:
            continue
        if value < -1e-6 or value > 1 + 1e-6:
            hint = ""
            if col == "vap_frac" and 1 < value <= 100:
                hint = "(vap_frac 应为 0–1 小数,如 0.85,而非 85)"
            raise _invalid(f"{where} 列 {col}={value} 超出 0–1 范围{hint}")


def _build_streams(table: RawTable, warnings: list[str]) -> tuple[list[dict], list[dict]]:
    cmap = _map_columns(table, STREAM_COLUMNS, STREAM_REQUIRED, warnings)
    gaps: list[dict] = []
    streams: list[dict] = []
    seen: set[str] = set()
    for rowno, row in enumerate(table.rows, start=2):
        if all(not c.strip() for c in row):
            continue
        where = f"streams 第 {rowno} 行"
        name = _cell(row, cmap, "name")
        _validate_name(name, "流股", where)
        if name in seen:
            raise _invalid(f"{where} 流股重名:{name}")
        seen.add(name)
        stream: dict[str, Any] = {
            "name": name,
            "stream_type": _cell(row, cmap, "stream_type") or "MATERIAL",
            "raw": {"offline_extra": {"row": rowno}},
        }
        for col in STREAM_NUMERIC:
            stream[col] = _number(row, cmap, col, where)
        _validate_fractions([("vap_frac", stream["vap_frac"])], where, "streams")
        if stream["pressure_bar"] is not None and stream["pressure_bar"] < 0:
            warnings.append(f"{where} {name}: pressure_bar 为负值,请核对压力口径")
        for col in ("mass_flow_kgh", "mole_flow_kmolh"):
            value = stream[col]
            if value is not None and value < 0:
                warnings.append(f"{where} {name}: {col} 为负值(反向流或填写有误,请核对)")
        streams.append(stream)
    if not streams:
        raise _invalid("streams 表没有任何有效数据行")
    return streams, gaps


def _build_stream_comp(
    table: RawTable,
    streams: list[dict],
    components: dict[str, dict],
    warnings: list[str],
    gaps: list[dict],
) -> None:
    cmap = _map_columns(table, STREAM_COMP_COLUMNS, ("stream", "component"), warnings)
    frac_cols = [c for c in ("mole_frac", "x_liq", "y_vap") if c in cmap.index]
    if not frac_cols:
        raise _invalid("stream_comp 表至少需要 mole_frac / x_liq / y_vap 之一")
    by_name = {s["name"]: s for s in streams}
    for s in streams:
        s.setdefault("composition", [])
    sums: dict[tuple[str, str], float] = {}
    sums_count: dict[tuple[str, str], int] = {}
    mixed_mole_warned = False
    for rowno, row in enumerate(table.rows, start=2):
        if all(not c.strip() for c in row):
            continue
        where = f"stream_comp 第 {rowno} 行"
        stream_name = _cell(row, cmap, "stream")
        comp_name = _cell(row, cmap, "component")
        if stream_name not in by_name:
            raise _invalid(f"{where} 引用了不存在的流股:{stream_name!r}")
        _validate_name(comp_name, "组分", where)
        mole = _number(row, cmap, "mole_frac", where) if "mole_frac" in cmap.index else None
        x_liq = _number(row, cmap, "x_liq", where) if "x_liq" in cmap.index else None
        y_vap = _number(row, cmap, "y_vap", where) if "y_vap" in cmap.index else None
        mass = _number(row, cmap, "mass_flow_kgh", where) if "mass_flow_kgh" in cmap.index else None
        _validate_fractions(
            [("mole_frac", mole), ("x_liq", x_liq), ("y_vap", y_vap)], where, "stream_comp"
        )
        for col, value in (("mole_frac", mole), ("x_liq", x_liq), ("y_vap", y_vap)):
            if value is not None:
                key = (stream_name, col)
                sums[key] = sums.get(key, 0.0) + value
                sums_count[key] = sums_count.get(key, 0) + 1
        stream = by_name[stream_name]
        entry = _composition_entry(
            stream, comp_name, mole, x_liq, y_vap, mass, warnings, gaps, mixed_mole_warned
        )
        if entry is not None:
            stream["composition"].append(entry)
        if comp_name not in components:
            components[comp_name] = {"component": comp_name, "cas": None, "dbname": None}
            warnings.append(f"组分 {comp_name} 未在 components 表定义,已按名称并入组件列表")
    for (stream_name, col), total in sums.items():
        dev = abs(total - 1.0)
        if dev > 0.2:
            raise _invalid(
                f"流股 {stream_name} 的 {col} 之和为 {total:.4f},应归一化为 0–1 小数"
                "(例如 0.85 而不是 85)"
            )
        if dev > 0.02:
            if len(gaps) < MAX_GAP_ENTRIES:
                gaps.append(
                    {
                        "code": "composition_sum_off",
                        "stream": stream_name,
                        "column": col,
                        "sum": round(total, 6),
                    }
                )
            warnings.append(
                f"流股 {stream_name} 的 {col} 之和为 {total:.4f},与 1 偏差 {dev:.2%},请核对"
            )


def _composition_entry(
    stream: dict,
    comp_name: str,
    mole: float | None,
    x_liq: float | None,
    y_vap: float | None,
    mass: float | None,
    warnings: list[str],
    gaps: list[dict],
    mixed_mole_warned: bool,
) -> dict | None:
    """按 §3.3 的严格映射规则生成一条 composition 行。"""
    if x_liq is not None or y_vap is not None:
        if mole is not None and not mixed_mole_warned:
            warnings.append("stream_comp 同时提供 x_liq/y_vap 与 mole_frac,以分相组成为准")
        return {"component": comp_name, "x_liq": x_liq, "y_vap": y_vap, "mass_flow_kgh": mass}
    if mole is None:
        return (
            {"component": comp_name, "x_liq": None, "y_vap": None, "mass_flow_kgh": mass}
            if mass is not None
            else None
        )
    stream_name = stream["name"]
    vap = stream.get("vap_frac")
    if vap is not None and vap <= 1e-9:
        return {"component": comp_name, "x_liq": mole, "y_vap": None, "mass_flow_kgh": mass}
    if vap is not None and vap >= 1 - 1e-9:
        return {"component": comp_name, "x_liq": None, "y_vap": mole, "mass_flow_kgh": mass}
    # vap_frac 缺失或处于两相区:总组成等同填两相并记录缺口,不偷偷编相平衡 K 值
    if len(gaps) < MAX_GAP_ENTRIES:
        gaps.append({"code": "phase_split_missing", "stream": stream_name, "component": comp_name})
    note = "缺气相分率" if vap is None else "为两相流股"
    warning = (
        f"流股 {stream_name} 只给总摩尔分率且{note},气液分相组成未做平衡估算,"
        "相平衡分布按总组成等价展示"
    )
    if warning not in warnings:
        warnings.append(warning)
    return {"component": comp_name, "x_liq": mole, "y_vap": mole, "mass_flow_kgh": mass}


def _build_blocks(table: RawTable, warnings: list[str]) -> list[dict]:
    cmap = _map_columns(table, BLOCK_COLUMNS, ("name",), warnings)
    blocks: list[dict] = []
    seen: set[str] = set()
    for rowno, row in enumerate(table.rows, start=2):
        if all(not c.strip() for c in row):
            continue
        where = f"blocks 第 {rowno} 行"
        name = _cell(row, cmap, "name")
        _validate_name(name, "设备", where)
        if name in seen:
            raise _invalid(f"{where} 设备位号重名:{name}")
        seen.add(name)
        block: dict[str, Any] = {"name": name}
        btype = _cell(row, cmap, "type")
        block["type"] = btype.upper() if btype else None
        status = _parse_int_cell(_cell(row, cmap, "status"), f"{where} 列 status")
        block["status"] = 0 if "status" not in cmap.index or status is None else status
        message = _cell(row, cmap, "message")
        block["message"] = message or None
        for col in BLOCK_NUMERIC:
            block[col] = _number(row, cmap, col, where) if col in cmap.index else None
        if block["pump_eff"] is not None and not (0 < block["pump_eff"] <= 1):
            raise _invalid(f"{where} 列 pump_eff={block['pump_eff']} 应在 (0, 1] 内")
        nstage = _parse_int_cell(_cell(row, cmap, "nstage"), f"{where} 列 nstage")
        if nstage is not None and nstage <= 0:
            raise _invalid(f"{where} 列 nstage={nstage} 应为正整数")
        block["nstage"] = nstage
        blocks.append(block)
    return blocks


def _normalize_direction(raw: str, where: str) -> str:
    text = raw.strip().lower()
    if text in ("in", "进料", "入", "进口"):
        return "in"
    if text in ("out", "出口", "出", "出料"):
        return "out"
    raise _invalid(f"{where} direction={raw!r} 无法识别(只接受 in/out 或 进料/出口)")


def _build_connections(
    table: RawTable, streams: list[dict], blocks: list[dict], warnings: list[str]
) -> list[dict]:
    cmap = _map_columns(table, CONN_COLUMNS, ("block", "direction", "stream"), warnings)
    stream_names = {s["name"] for s in streams}
    block_names = {b["name"] for b in blocks}
    out: list[dict] = []
    for rowno, row in enumerate(table.rows, start=2):
        if all(not c.strip() for c in row):
            continue
        where = f"connections 第 {rowno} 行"
        block = _cell(row, cmap, "block")
        stream = _cell(row, cmap, "stream")
        if block not in block_names:
            raise _invalid(f"{where} 引用了不存在的设备:{block!r}")
        if stream not in stream_names:
            raise _invalid(f"{where} 引用了不存在的流股:{stream!r}")
        direction = _normalize_direction(_cell(row, cmap, "direction"), where)
        stage = _parse_int_cell(_cell(row, cmap, "stage"), f"{where} 列 stage")
        seq = _parse_int_cell(_cell(row, cmap, "seq"), f"{where} 列 seq")
        out.append(
            {
                "block": block,
                "direction": direction,
                "stream": stream,
                "side": _cell(row, cmap, "side") or None,
                "port": _cell(row, cmap, "port") or None,
                "stage": stage,
                "source": _cell(row, cmap, "source") or "stream",
                "seq": seq if seq is not None else len(out) + 1,
            }
        )
    return out


def _build_components(table: RawTable, warnings: list[str]) -> dict[str, dict]:
    cmap = _map_columns(table, COMP_COLUMNS, ("component",), warnings)
    out: dict[str, dict] = {}
    for rowno, row in enumerate(table.rows, start=2):
        if all(not c.strip() for c in row):
            continue
        where = f"components 第 {rowno} 行"
        comp = _cell(row, cmap, "component")
        _validate_name(comp, "组分", where)
        if comp in out:
            warnings.append(f"components 组分 {comp} 重复定义,以最后一行为准")
        out[comp] = {
            "component": comp,
            "cas": _cell(row, cmap, "cas") or None,
            "dbname": _cell(row, cmap, "dbname") or None,
        }
    return out


def _parse_meta_table(table: RawTable, warnings: list[str]) -> dict[str, str]:
    if len(table.headers) >= 2 and table.headers[0].strip().lower() == "key":
        headers = [h.strip().lower() for h in table.headers]
        if "value" not in headers:
            raise _invalid(f"{table.label} 缺少 value 列", code=ErrorCode.SOURCE_INVALID)
        idx = headers.index("value")
        meta: dict[str, str] = {}
        for row in table.rows:
            key = clean_cell(row[0]).lower()
            if not key:
                continue
            meta[key] = clean_cell(row[idx]) if idx < len(row) else ""
        return meta
    # 单行宽表也容忍:第一行是 key 名,第二行是 value
    if table.rows:
        meta = {}
        for i, raw_key in enumerate(table.headers):
            key = clean_cell(raw_key).lower()
            if key:
                meta[key] = clean_cell(table.rows[0][i]) if i < len(table.rows[0]) else ""
        warnings.append(f"{table.label}: meta 使用宽表形式,请优先使用两列 key,value")
        return meta
    return {}


def _validate_template_meta(
    meta: dict[str, str], *, require_version: bool, stem: str, warnings: list[str]
) -> dict[str, str]:
    out = {k.strip().lower(): clean_cell(v) for k, v in meta.items()}
    if "template_version" not in out or not out["template_version"]:
        if require_version:
            raise _invalid("meta 缺少必填模板版本 template_version")
        out["template_version"] = "1"
    version = parse_float_cell(out["template_version"], "meta.template_version")
    if version is None or float(version) != float(TEMPLATE_VERSION):
        raise _invalid(
            f"不支持的模板版本 template_version={out['template_version']!r}(当前仅支持 1)",
            code=ErrorCode.SOURCE_UNSUPPORTED,
        )
    case_name = out.get("case_name", "")
    if case_name:
        if len(case_name) > 120:
            raise _invalid("meta.case_name 超过 120 字符")
    else:
        case_name = stem
        out["case_name"] = case_name
        warnings.append(f"工况名取自文件名 stem:{case_name}")
    model_name = out.get("model_name") or case_name
    out["model_name"] = model_name
    status = (out.get("convergence_status") or "unknown").strip().lower()
    if status not in _CONVERGENCE_STATUSES:
        raise _invalid(
            f"meta.convergence_status={status!r} 无效(可选 converged/unconverged/unknown)"
        )
    out["convergence_status"] = status
    unit_system = (out.get("unit_system") or "").strip().lower()
    if unit_system and unit_system != "metric_si":
        warnings.append(f"meta.unit_system={unit_system!r} 非 metric_si;按带单位后缀的显式列名解析")
    notes = out.get("notes", "")
    if len(notes) > 1000:
        raise _invalid("meta.notes 超过 1000 字")
    return out


def _convergence_for_template(status: str, streams: list[dict]) -> dict:
    if status == "unconverged":
        conv = {
            "severity": "error",
            "converged": False,
            "reasons": ["用户在离线模板中声明未收敛"],
            "codes": {},
            "errtxt": "",
            "tears": [],
            "block_errors": [],
            "block_warnings": [],
        }
    elif status == "converged":
        conv = {
            "severity": "warning",
            "converged": True,
            "reasons": ["模板声明已收敛（离线导入未经 Aspen COM 复核）"],
            "codes": {},
            "errtxt": "",
            "tears": [],
            "block_errors": [],
            "block_warnings": [],
        }
    else:
        conv = {
            "severity": "warning",
            "converged": False,
            "reasons": ["离线模板导入，未提供 Aspen 运行收敛证明"],
            "codes": {},
            "errtxt": "",
            "tears": [],
            "block_errors": [],
            "block_warnings": [],
        }
    from app.aspen.reader_convergence import value_coverage
    from app.aspen.reader_fields import EMPTY_COVERAGE

    coverage = value_coverage(streams)
    if coverage < EMPTY_COVERAGE and conv["severity"] != "error":
        conv["severity"] = "empty"
        conv["converged"] = False
        conv["reasons"] = [
            f"离线导入流股数值填充率仅 {coverage:.0%}，关键物性缺失，已标为空数据态"
        ] + list(conv["reasons"])
    return conv


def validate_and_build_bundle(
    tables: dict[str, RawTable],
    meta: dict[str, str],
    *,
    kind: SourceKind,
    origin: str,
    sha256: str,
    warnings: list[str],
    require_version: bool,
    stem: str,
) -> SnapshotBundle:
    """把已读入的表 + meta 统一校验并组装成 canonical 快照与 SourceInfo。"""
    gaps: list[dict] = []
    meta_clean = _validate_template_meta(
        meta, require_version=require_version, stem=stem, warnings=warnings
    )
    streams_table = tables.get("streams")
    if streams_table is None:
        raise _invalid("缺少 streams 表", code=ErrorCode.SOURCE_INVALID)
    streams, stream_gaps = _build_streams(streams_table, warnings)
    gaps.extend(stream_gaps)
    components: dict[str, dict] = {}
    if "components" in tables:
        components = _build_components(tables["components"], warnings)
    if "stream_comp" in tables:
        _build_stream_comp(tables["stream_comp"], streams, components, warnings, gaps)
    blocks = _build_blocks(tables["blocks"], warnings) if "blocks" in tables else []
    connections = (
        _build_connections(tables["connections"], streams, blocks, warnings)
        if "connections" in tables
        else []
    )
    if len(gaps) >= MAX_GAP_ENTRIES:
        warnings.append(f"缺失项记录超过 {MAX_GAP_ENTRIES} 条,已截断")
    read_at = time.strftime("%Y-%m-%d %H:%M:%S")
    snapshot = normalize_snapshot(
        {
            "model": {
                "name": meta_clean["model_name"],
                "path": None,
                "file_name": Path(origin).name,
                "read_at": read_at,
            },
            "convergence": _convergence_for_template(meta_clean["convergence_status"], streams),
            "balance": {},
            "unit_gaps": {"count": 0, "units": []},
            "stats": {},
            "streams": streams,
            "blocks": blocks,
            "utilities": [],
            "columns": [],
            "connections": connections,
            "components": list(components.keys()),
            "component_meta": list(components.values()),
        }
    )
    extra: dict[str, Any] = {}
    if meta_clean.get("notes"):
        extra["notes"] = meta_clean["notes"]
    source = SourceInfo(
        kind=kind,
        origin=str(origin),
        sha256=sha256,
        parser_version=__version__,
        warnings=tuple(warnings),
        gaps=tuple(gaps[:MAX_GAP_ENTRIES]),
        extra=extra,
    )
    return SnapshotBundle(snapshot=snapshot, source=source, warnings=tuple(warnings))


# ---------------------------------------------------------------- CSV / ZIP


def _read_zip_tables(path: Path, warnings: list[str]) -> dict[str, RawTable]:
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise _invalid("文件不是有效的 zip 压缩包", code=ErrorCode.SOURCE_INVALID) from exc
    with zf:
        infos = [info for info in zf.infolist() if not info.is_dir()]
        if len(infos) > MAX_ZIP_MEMBERS:
            raise _invalid(f"zip 成员数超过上限 {MAX_ZIP_MEMBERS}", code=ErrorCode.SOURCE_INVALID)
        total = sum(max(0, int(info.file_size)) for info in infos)
        if total > MAX_ZIP_TOTAL_BYTES:
            raise _invalid(
                f"zip 解压后总大小 {total} 字节超过上限 {MAX_ZIP_TOTAL_BYTES}",
                code=ErrorCode.SOURCE_INVALID,
            )
        members: dict[str, zipfile.ZipInfo] = {}
        for info in infos:
            name = info.filename.replace("\\", "/")
            parts = name.split("/")
            if name.startswith("/") or ".." in parts or ":" in name:
                raise _invalid(
                    f"zip 含非法成员路径(疑似路径穿越):{info.filename!r}",
                    code=ErrorCode.SOURCE_INVALID,
                )
            if "/" in name:
                warnings.append(f"zip 含子目录成员 {name},已忽略")
                continue
            low = name.lower()
            if not low.endswith(".csv"):
                warnings.append(f"zip 含非 CSV 成员 {name},已忽略")
                continue
            if low in members:
                raise _invalid(f"zip 成员重名:{name}", code=ErrorCode.SOURCE_INVALID)
            members[low] = info
        required = ("meta.csv", "streams.csv")
        missing = [m for m in required if m not in members]
        if missing:
            raise _invalid(
                f"zip 缺少必需成员:{', '.join(missing)}(至少需要 meta.csv 与 streams.csv)",
                code=ErrorCode.SOURCE_INVALID,
            )
        tables: dict[str, RawTable] = {}
        known = {
            "meta.csv": "meta",
            "streams.csv": "streams",
            "stream_comp.csv": "stream_comp",
            "blocks.csv": "blocks",
            "connections.csv": "connections",
            "components.csv": "components",
        }
        for low, info in members.items():
            if low not in known:
                warnings.append(f"zip 忽略未知成员 {info.filename}")
                continue
            sheet = known[low]
            data = zf.read(info)
            if len(data) > MAX_ZIP_TOTAL_BYTES:
                raise _invalid(f"zip 成员 {info.filename} 过大", code=ErrorCode.SOURCE_INVALID)
            rows = parse_csv_rows(data, low, warnings)
            limit = MAX_TABLE_ROWS.get(sheet)
            table, _meta = table_from_rows(rows, sheet, warnings, limit=limit)
            tables[sheet] = table
        return tables


class CsvTemplateSourceAdapter:
    """CSV / zip 分层模板适配器(kind = csv_template)。"""

    kind = SourceKind.CSV_TEMPLATE

    def supports(self, path: str | Path) -> bool:
        p = Path(path)
        suffix = p.suffix.lower()
        if suffix == ".csv":
            return True
        if suffix == ".zip":
            return zipfile.is_zipfile(p)
        return False

    def read(
        self,
        path: str | Path,
        options: SnapshotReadOptions | None = None,
        progress: ProgressCallback | None = None,
    ) -> SnapshotBundle:
        p = Path(path)
        warnings: list[str] = []
        try:
            raw = p.read_bytes()
        except OSError as exc:
            raise _invalid(f"无法读取文件:{exc}", code=ErrorCode.SOURCE_INVALID) from exc
        import hashlib

        digest = hashlib.sha256(raw).hexdigest()
        suffix = p.suffix.lower()
        if suffix == ".csv":
            rows = parse_csv_rows(raw, p.name, warnings)
            table, meta = table_from_rows(
                rows,
                "streams",
                warnings,
                limit=MAX_TABLE_ROWS["streams"],
                allow_meta_comments=True,
            )
            return validate_and_build_bundle(
                {"streams": table},
                meta,
                kind=self.kind,
                origin=str(p),
                sha256=digest,
                warnings=warnings,
                require_version=False,
                stem=p.stem,
            )
        tables = _read_zip_tables(p, warnings)
        meta = _parse_meta_table(tables.pop("meta"), warnings)
        return validate_and_build_bundle(
            tables,
            meta,
            kind=self.kind,
            origin=str(p),
            sha256=digest,
            warnings=warnings,
            require_version=True,
            stem=p.stem,
        )


# ---------------------------------------------------------------- XLSX


def _xlsx_formula_cells(path: Path) -> dict[str, set[tuple[int, int]]]:
    """只读扫一遍公式单元格坐标(data_only=False),用于提示无缓存公式。"""
    from openpyxl import load_workbook

    out: dict[str, set[tuple[int, int]]] = {}
    try:
        wb = load_workbook(str(path), read_only=True, data_only=False)
    except Exception:
        return out
    try:
        for ws in wb.worksheets:
            coords: set[tuple[int, int]] = set()
            for r_idx, row in enumerate(ws.iter_rows(), start=1):
                for c_idx, cell in enumerate(row, start=1):
                    if getattr(cell, "data_type", None) == "f":
                        coords.add((r_idx, c_idx))
            if coords:
                out[ws.title.strip().lower()] = coords
    finally:
        wb.close()
    return out


def _xlsx_table_from_rows(sheet: str, rows: list[list[str]], warnings: list[str]) -> RawTable:
    limit = MAX_TABLE_ROWS.get(sheet)
    table, _meta = table_from_rows(rows, sheet, warnings, limit=limit)
    return table


def _read_xlsx_tables(path: Path, warnings: list[str]) -> dict[str, RawTable]:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(str(path), read_only=True, data_only=True)
    except Exception as exc:
        raise _invalid(
            f"无法读取 xlsx 文件:{type(exc).__name__}", code=ErrorCode.SOURCE_INVALID
        ) from exc
    formula_cells = _xlsx_formula_cells(path)
    known = {
        "meta": "meta",
        "streams": "streams",
        "stream_comp": "stream_comp",
        "blocks": "blocks",
        "connections": "connections",
        "components": "components",
    }
    try:
        names = {ws.title.strip().lower(): ws.title for ws in wb.worksheets}
        missing = [k for k in ("meta", "streams") if k not in names]
        if missing:
            raise _invalid(
                f"xlsx 缺少必需 sheet:{', '.join(missing)}",
                code=ErrorCode.SOURCE_INVALID,
            )
        tables: dict[str, RawTable] = {}
        for low, real in names.items():
            if low not in known:
                warnings.append(f"xlsx 忽略未知 sheet:{real}")
                continue
            ws = wb[real]
            coords = formula_cells.get(low, set())
            formula_hit = False
            rows: list[list[str]] = []
            for r_idx, row_cells in enumerate(ws.iter_rows(), start=1):
                values: list[str] = []
                for c_idx, cell in enumerate(row_cells, start=1):
                    value = cell.value
                    if value is None and (r_idx, c_idx) in coords:
                        formula_hit = True
                    values.append(clean_cell(value))
                if any(values):
                    rows.append(values)
            if formula_hit:
                warnings.append(
                    f"xlsx 工作表 {real} 存在无缓存计算值的公式单元格,已按空值处理;"
                    "请先用 Excel/WPS 打开保存后再导入"
                )
            sheet = known[low]
            tables[sheet] = _xlsx_table_from_rows(sheet, rows, warnings)
        return tables
    finally:
        wb.close()


class XlsxTemplateSourceAdapter:
    """Excel `.xlsx` 分层模板适配器(kind = xlsx_template)。"""

    kind = SourceKind.XLSX_TEMPLATE

    def supports(self, path: str | Path) -> bool:
        p = Path(path)
        if p.suffix.lower() != ".xlsx":
            return False
        try:
            with zipfile.ZipFile(p) as zf:
                names = {n.lower() for n in zf.namelist()}
        except (OSError, zipfile.BadZipFile):
            return False
        return "xl/workbook.xml" in names

    def read(
        self,
        path: str | Path,
        options: SnapshotReadOptions | None = None,
        progress: ProgressCallback | None = None,
    ) -> SnapshotBundle:
        p = Path(path)
        raw = p.read_bytes()
        import hashlib

        digest = hashlib.sha256(raw).hexdigest()
        warnings: list[str] = []
        tables = _read_xlsx_tables(p, warnings)
        meta = _parse_meta_table(tables.pop("meta"), warnings)
        return validate_and_build_bundle(
            tables,
            meta,
            kind=self.kind,
            origin=str(p),
            sha256=digest,
            warnings=warnings,
            require_version=True,
            stem=p.stem,
        )
