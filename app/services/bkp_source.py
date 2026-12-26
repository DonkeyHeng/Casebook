"""已运行 Aspen `.bkp` 备份文件的离线解析适配器(kind = aspen_bkp)。

解析采用**流式状态机**:`DSET ...` 记录头 + 多行缩进续行,逐行扫描、边读边归类,
不把整份文件读入内存后做巨型正则;单遍收集段标志并分桶累积。

重要诚实声明(与 `docs/offline-import-plan.md` §5 一致)
------------------------------------------------------
* `<N>` 标签语义已于 2026-12-26 在本机真实已运行 `.bkp` 与在线 COM 上完成只读对拍:
  数据值后的 `<U>` 是**该字段所属量纲 D 内部的单位变体序号(1-based)**,必须配合
  `IDSET` 中的 `<D>`(量纲号,对应 COM `Unit Table` 下 `.Value == D` 的子节点)与
  `UNITSET` 向量一起解释,单位字符串为 `Unit Table` 该量纲 `.Elements` 第 U 项的名字
  (如 `(D=22,U=4)='C'`、`(20,5)='bar'`、`(10,3)='kg/hr'`、`(11,3)='kmol/hr'`、`(12,3)='l/min'`);
  数值本身按模型当前单位集以该单位存储。**不存在脱离量纲的全局 `<N> → 单位` 字典**
  (`<3>` 在不同量纲下分别是 K / atm / kg/hr 等)。
* 真实 `.bkp` 的流股数值是 `STR_MAIN` / `RES_STR` 等 `LSET`/`IDSET` 定义的**位置向量**
  (`DSET STREAM MATERIAL <位号> RES_STR @L_... (...)`),不是本解析器假设的
  `TEMP value <tag>` 键值行;实测当前解析器在真实文件上会按子记录重复计流股且取不到温度压力。
  因此 `_BKP_UNIT_BY_TAG` 仅为**合成测试夹具约定**,`unit_dict_status` 保持 `"synthetic_unverified"`;
  真实 `.bkp` 离线导入需按 `IDSET`/`LSET`/`UNITSET` 重写解析器后再标定,绝不把合成约定冒充已验证。
* 结果段硬闸:缺 `DSET STREAM` 或缺 `DSET BLOCK` 一律 422 拒绝,不导入空壳工况。
* `DSET CONVERGENCE` 的有无**不参与**收敛判定;收敛结论交给 `reader_convergence.judge()`,
  无 RUNSTATUS 状态码时强制降为 warning,绝不给空 codes 默认绿勾。
* 溢出数值(`*`/`***`)与解析不了的值一律 `None` + gap,**绝不转 0**。
"""

from __future__ import annotations

import hashlib
import math
import re
import time
from pathlib import Path
from typing import Any

from app.aspen.reader_convergence import judge, mark_empty, value_coverage
from app.aspen.reader_fields import RUN_STATUS_FIELDS
from app.provenance import SourceInfo, SourceKind
from app.services.errors import ErrorCode, ServiceError
from app.services.sources import (
    ProgressCallback,
    SnapshotBundle,
    SnapshotReadOptions,
    normalize_snapshot,
)
from app.version import __version__

MAX_BKP_BYTES = 512 * 1024 * 1024  # 默认大小上限:512 MB
MAX_GAP_ENTRIES = 500

# 合成夹具约定(不是真机 Aspen 实测结果):标签 → 单位名
_BKP_UNIT_BY_TAG: dict[str, str] = {
    "1": "c",
    "2": "bar",
    "3": "kg/h",
    "4": "kmol/h",
    "5": "frac",
    "6": "m3/h",
    "7": "kj/kg",
    "8": "kj/kmol",
    "9": "kw",
    "10": "m",
    "11": "kg/m3",
    "12": "m2",
    "13": "pct",
    "14": "k",
    "15": "kg/s",
    "16": "mpa",
    "17": "kpa",
}

# 单位 → (系数, 偏移):目标值 = 原值 * 系数 + 偏移
_UNIT_CONVERSIONS: dict[str, tuple[float, float]] = {
    "c": (1.0, 0.0),
    "k": (1.0, -273.15),
    "bar": (1.0, 0.0),
    "mpa": (10.0, 0.0),
    "kpa": (0.01, 0.0),
    "kg/h": (1.0, 0.0),
    "kg/s": (3600.0, 0.0),
    "kmol/h": (1.0, 0.0),
    "frac": (1.0, 0.0),
    "pct": (0.01, 0.0),
    "m3/h": (1.0, 0.0),
    "kj/kg": (1.0, 0.0),
    "kj/kmol": (1.0, 0.0),
    "kw": (1.0, 0.0),
    "m": (1.0, 0.0),
    "kg/m3": (1.0, 0.0),
    "m2": (1.0, 0.0),
}

# 流股字段: BKP 关键字 → (canonical 键, 允许单位集合)
_STREAM_FIELDS: dict[str, tuple[str, frozenset[str]]] = {
    "TEMP": ("temperature_c", frozenset({"c", "k"})),
    "PRES": ("pressure_bar", frozenset({"bar", "mpa", "kpa"})),
    "MASS": ("mass_flow_kgh", frozenset({"kg/h", "kg/s"})),
    "MOLE": ("mole_flow_kmolh", frozenset({"kmol/h"})),
    "VFRAC": ("vap_frac", frozenset({"frac"})),
    "VOL": ("vol_flow_m3h", frozenset({"m3/h"})),
    "ENTH": ("enthalpy_kjkg", frozenset({"kj/kg"})),
    "ENTHMOLE": ("enthalpy_kjkmol", frozenset({"kj/kmol"})),
    "ENTHFLOW": ("enthalpy_flow_kw", frozenset({"kw"})),
}
_STREAM_NUMERIC = tuple(v[0] for v in _STREAM_FIELDS.values())

# 设备字段: BKP 关键字 → (canonical 键, 允许单位集合)
_BLOCK_FIELDS: dict[str, tuple[str, frozenset[str]]] = {
    "DUTY": ("duty_kw", frozenset({"kw"})),
    "POWER": ("power_kw", frozenset({"kw"})),
    "AREA": ("area_m2", frozenset({"m2"})),
    "HEAD": ("head_m", frozenset({"m"})),
    "FLOW": ("flow_m3h", frozenset({"m3/h"})),
    "PEFF": ("pump_eff", frozenset({"frac", "pct"})),
    "PIN": ("p_in_bar", frozenset({"bar", "mpa", "kpa"})),
    "POUT": ("p_out_bar", frozenset({"bar", "mpa", "kpa"})),
    "DP": ("dp_bar", frozenset({"bar", "mpa", "kpa"})),
    "RHO": ("rho_kgm3", frozenset({"kg/m3"})),
    "MOTOR": ("motor_kw", frozenset({"kw"})),
    "TIN": ("inlet_temp_c", frozenset({"c", "k"})),
    "TOUT": ("outlet_temp_c", frozenset({"c", "k"})),
    "TCIN": ("cold_in_temp_c", frozenset({"c", "k"})),
    "TCOUT": ("cold_out_temp_c", frozenset({"c", "k"})),
    "TTOP": ("top_temp_c", frozenset({"c", "k"})),
    "TBOTTOM": ("bottom_temp_c", frozenset({"c", "k"})),
    "VFRACOUT": ("outlet_vap_frac", frozenset({"frac"})),
}
_BLOCK_NUMERIC = tuple(v[0] for v in _BLOCK_FIELDS.values())

_TOKEN_RE = re.compile(r'"[^"]*"|<[^<>]*>|[^\s]+')
_FORTRAN_EXP = re.compile(r"(?<=[\d.])[Dd](?=[+-]?\d)")
_OVERFLOW_TOKENS = frozenset({"*", "**", "***"})
_DIRECTION_ALIASES = {
    "in": "in",
    "inlet": "in",
    "进料": "in",
    "入": "in",
    "进口": "in",
    "out": "out",
    "outlet": "out",
    "出口": "out",
    "出": "out",
    "出料": "out",
}


def _gap(gaps: list[dict], entry: dict) -> None:
    if len(gaps) < MAX_GAP_ENTRIES:
        gaps.append(entry)


def _tokens(line: str) -> list[str]:
    return _TOKEN_RE.findall(line)


def _unquote(token: str) -> str:
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        return token[1:-1]
    return token


def _parse_number(token: str) -> float | None:
    """解析 Fortran 风格数值;`*` 溢出或无法解析返回 None。"""
    text = token.strip()
    if not text or text in _OVERFLOW_TOKENS:
        return None
    fixed = _FORTRAN_EXP.sub("e", text)
    try:
        value = float(fixed)
    except ValueError:
        return None
    if not math.isfinite(value):
        return None
    return value


def _split_value(tokens: list[str]) -> tuple[str | None, str | None]:
    """从值 token 列表里拆出 (数值/字符串 token, 单位标签)。"""
    tag: str | None = None
    value_token: str | None = None
    for tok in tokens:
        if tok.startswith("<") and tok.endswith(">"):
            tag = tok[1:-1].strip()
        elif value_token is None:
            value_token = tok
    return value_token, tag


def _convert_number(
    value_token: str,
    tag: str | None,
    allowed: frozenset[str],
    *,
    field: str,
    gaps: list[dict],
    where: dict[str, Any],
) -> float | None:
    """按合成单位字典换算;未知/不匹配标签或溢出数值 → None + gap。"""
    if value_token in _OVERFLOW_TOKENS:
        _gap(gaps, {"code": "overflow_value", "field": field, **where})
        return None
    raw = _parse_number(value_token)
    if raw is None:
        _gap(gaps, {"code": "value_unparsed", "field": field, "token": value_token[:30], **where})
        return None
    if tag is None:
        return raw  # 无标签按标准单位
    unit = _BKP_UNIT_BY_TAG.get(tag)
    if unit is None:
        _gap(gaps, {"code": "unit_tag_unknown", "field": field, "tag": tag, **where})
        return None
    if unit not in allowed:
        _gap(
            gaps,
            {"code": "unit_mismatch", "field": field, "unit": unit, "tag": tag, **where},
        )
        return None
    factor, offset = _UNIT_CONVERSIONS[unit]
    return raw * factor + offset


def _parse_int_token(token: str) -> int | None:
    value = _parse_number(token)
    if value is None or float(value) != int(value):
        return None
    return int(value)


def _compose_entry(
    stream_name: str,
    comp: str,
    value: float | None,
    stream: dict,
    warnings: list[str],
    gaps: list[dict],
) -> dict | None:
    """单值总摩尔分率 → composition 行(纯液/纯气按对应相,否则两相等价并记缺口)。"""
    if value is None:
        return None
    vap = stream.get("vap_frac")
    if vap is not None and vap <= 1e-9:
        return {"component": comp, "x_liq": value, "y_vap": None, "mass_flow_kgh": None}
    if vap is not None and vap >= 1 - 1e-9:
        return {"component": comp, "x_liq": None, "y_vap": value, "mass_flow_kgh": None}
    _gap(gaps, {"code": "phase_split_missing", "stream": stream_name, "component": comp})
    note = "缺气相分率" if vap is None else "为两相流股"
    warning = (
        f"流股 {stream_name} 只给总摩尔分率且{note},气液分相组成未做平衡估算,"
        "相平衡分布按总组成等价展示"
    )
    if warning not in warnings:
        warnings.append(warning)
    return {"component": comp, "x_liq": value, "y_vap": value, "mass_flow_kgh": None}


def _parse_stream_record(
    header: str,
    lines: list[str],
    streams: list[dict],
    declared: set[str],
    component_order: list[str],
    warnings: list[str],
    gaps: list[dict],
) -> None:
    toks = _tokens(header)
    rest = toks[2:]  # 去掉 DSET STREAM
    if not rest:
        warnings.append(f"忽略缺少位号的流股记录:{header[:60]}")
        return
    if len(rest) >= 2:
        stream_type = _unquote(rest[0]).upper()
        name = _unquote(rest[-1])
    else:
        stream_type = "MATERIAL"
        name = _unquote(rest[0])
    if not name:
        warnings.append(f"忽略空位号的流股记录:{header[:60]}")
        return
    stream: dict[str, Any] = {
        "name": name,
        "stream_type": stream_type or "MATERIAL",
        "raw": {"offline_extra": {"record": header[:80]}},
    }
    comp_rows: list[tuple[str, float | None]] = []
    for raw_line in lines:
        parts = _tokens(raw_line)
        if not parts:
            continue
        key = parts[0].upper()
        args = parts[1:]
        if key == "TYPE" and args:
            stream["stream_type"] = _unquote(args[0])
            continue
        if key == "COMP" and args:
            comp_name = _unquote(args[0])
            value_token, tag = _split_value(args[1:])
            if comp_name and value_token is not None:
                value = _convert_number(
                    value_token,
                    tag,
                    frozenset({"frac"}),
                    field="composition",
                    gaps=gaps,
                    where={"stream": name, "component": comp_name},
                )
                comp_rows.append((comp_name, value))
            continue
        spec = _STREAM_FIELDS.get(key)
        if spec is None:
            continue
        canonical, allowed = spec
        value_token, tag = _split_value(args)
        if value_token is None:
            continue
        stream[canonical] = _convert_number(
            value_token, tag, allowed, field=canonical, gaps=gaps, where={"stream": name}
        )
    for col in _STREAM_NUMERIC:
        stream.setdefault(col, None)
    vap = stream.get("vap_frac")
    if vap is not None and (vap < -1e-6 or vap > 1 + 1e-6):
        warnings.append(f"流股 {name}: vap_frac={vap} 超出 0–1 范围,请核对")
    for comp_name, value in comp_rows:
        if comp_name not in declared and comp_name not in component_order:
            warnings.append(f"组分 {comp_name} 未在 DSET COMPONENTS 中定义,已按名称并入")
        if comp_name not in component_order:
            component_order.append(comp_name)
        entry = _compose_entry(name, comp_name, value, stream, warnings, gaps)
        if entry is not None:
            stream.setdefault("composition", []).append(entry)
    streams.append(stream)


def _parse_block_record(
    header: str,
    lines: list[str],
    blocks: list[dict],
    warnings: list[str],
    gaps: list[dict],
) -> None:
    toks = _tokens(header)
    rest = toks[2:]  # 去掉 DSET BLOCK
    if not rest:
        warnings.append(f"忽略缺少位号的设备记录:{header[:60]}")
        return
    if len(rest) >= 2 and not rest[0].startswith('"'):
        btype = _unquote(rest[0]).upper()
        name = _unquote(rest[1])
    else:
        btype = ""
        name = _unquote(rest[0])
    if not name:
        warnings.append(f"忽略空位号的设备记录:{header[:60]}")
        return
    block: dict[str, Any] = {"name": name, "type": btype or None, "raw": {}}
    for raw_line in lines:
        parts = _tokens(raw_line)
        if not parts:
            continue
        key = parts[0].upper()
        args = parts[1:]
        if key == "STATUS" and args:
            token, _tag = _split_value(args)
            status = _parse_int_token(token) if token is not None else None
            block["status"] = 0 if status is None else status
            continue
        if key == "MESSAGE" and args:
            block["message"] = _unquote(args[0]) or None
            continue
        if key == "NSTAGE" and args:
            token, _tag = _split_value(args)
            block["nstage"] = _parse_int_token(token) if token is not None else None
            continue
        spec = _BLOCK_FIELDS.get(key)
        if spec is None:
            continue
        canonical, allowed = spec
        value_token, tag = _split_value(args)
        if value_token is None:
            continue
        block[canonical] = _convert_number(
            value_token, tag, allowed, field=canonical, gaps=gaps, where={"block": name}
        )
    block.setdefault("status", 0)
    block.setdefault("message", None)
    block.setdefault("nstage", None)
    for col in _BLOCK_NUMERIC:
        block.setdefault(col, None)
    if block.get("pump_eff") is not None and not (0 < block["pump_eff"] <= 1):
        warnings.append(f"设备 {name}: pump_eff={block['pump_eff']} 不在 (0, 1] 内,已忽略")
        block["pump_eff"] = None
    blocks.append(block)


def _parse_flowsheet_record(lines: list[str], connections: list[dict], warnings: list[str]) -> None:
    for raw_line in lines:
        parts = _tokens(raw_line)
        if not parts:
            continue
        key = parts[0].upper()
        if key != "CONN" or len(parts) < 4:
            continue
        block = _unquote(parts[1])
        direction_raw = _unquote(parts[2]).lower()
        stream = _unquote(parts[3])
        direction = _DIRECTION_ALIASES.get(direction_raw)
        if direction is None:
            warnings.append(f"忽略方向无法识别的连接:{block} {direction_raw} {stream}")
            continue
        entry: dict[str, Any] = {
            "block": block,
            "direction": direction,
            "stream": stream,
            "side": None,
            "port": None,
            "stage": None,
            "source": "stream",
            "seq": len(connections) + 1,
        }
        extras = parts[4:]
        i = 0
        while i + 1 < len(extras):
            field = extras[i].upper()
            value = _unquote(extras[i + 1])
            if field == "SIDE":
                entry["side"] = value or None
            elif field == "PORT":
                entry["port"] = value or None
            elif field == "STAGE":
                entry["stage"] = _parse_int_token(value)
            elif field == "SEQ":
                seq = _parse_int_token(value)
                if seq is not None:
                    entry["seq"] = seq
            i += 2
        connections.append(entry)


def _parse_runstatus_record(lines: list[str], state: dict[str, Any]) -> None:
    for raw_line in lines:
        parts = _tokens(raw_line)
        if len(parts) < 2:
            continue
        key = parts[0].upper()
        value_token = parts[1]
        if key in RUN_STATUS_FIELDS:
            state["codes"][key] = _parse_int_token(value_token)
        elif key in ("RUNID", "ITDATE", "USER", "VERNO", "MACHINE", "NODENAME"):
            state["run"][key] = _unquote(value_token)


def _parse_components_record(
    lines: list[str], components_meta: dict[str, dict], warnings: list[str]
) -> None:
    for raw_line in lines:
        parts = _tokens(raw_line)
        if not parts or parts[0].upper() != "COMP" or len(parts) < 2:
            continue
        comp = _unquote(parts[1])
        if not comp:
            continue
        cas = None
        dbname = None
        rest = parts[2:]
        i = 0
        while i < len(rest):
            tok = rest[i].upper()
            if tok == "CAS" and i + 1 < len(rest):
                cas = _unquote(rest[i + 1]) or None
                i += 2
            elif tok in ("DBNAME", "DB") and i + 1 < len(rest):
                dbname = _unquote(rest[i + 1]) or None
                i += 2
            else:
                if cas is None:
                    cas = _unquote(rest[i]) or None
                elif dbname is None:
                    dbname = _unquote(rest[i]) or None
                i += 1
        components_meta[comp] = {"component": comp, "cas": cas, "dbname": dbname}
        if len(components_meta) > 5000:
            warnings.append("DSET COMPONENTS 定义超过 5000 项,其余忽略")
            break


def _looks_like_bkp_text(head: bytes) -> bool:
    if b"\x00" in head:
        return False
    try:
        text = head.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = head.decode("latin-1")
        except UnicodeDecodeError:
            return False
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in lines[:50]:
        if line.startswith('MM "') or line.startswith("ASPEN") or line.startswith("DSET"):
            return True
    return False


class AspenBkpSourceAdapter:
    """已运行 Aspen `.bkp` 文本备份适配器(只读解析,不调用 COM)。"""

    kind = SourceKind.ASPEN_BKP

    def supports(self, path: str | Path) -> bool:
        p = Path(path)
        if p.suffix.lower() != ".bkp":
            return False
        try:
            size = p.stat().st_size
            if size == 0:
                # 空 .bkp 交给 read() 给出明确的 422 硬闸提示
                return True
            with p.open("rb") as fp:
                head = fp.read(4096)
        except OSError:
            return False
        return _looks_like_bkp_text(head)

    def read(
        self,
        path: str | Path,
        options: SnapshotReadOptions | None = None,
        progress: ProgressCallback | None = None,
    ) -> SnapshotBundle:
        p = Path(path)
        if not p.is_file():
            raise ServiceError("文件不存在或不是普通文件", ErrorCode.SOURCE_INVALID, status=422)
        size = p.stat().st_size
        if size == 0:
            raise ServiceError(
                "文件为空(0 字节),请重新用 Aspen File→Export/Backup 导出已运行备份",
                ErrorCode.SOURCE_INVALID,
                status=422,
            )
        if size > MAX_BKP_BYTES:
            raise ServiceError(
                f".bkp 文件大小 {size} 字节超过上限 {MAX_BKP_BYTES}",
                ErrorCode.SOURCE_INVALID,
                status=422,
            )
        with p.open("rb") as fp:
            head = fp.read(4096)
            digest = hashlib.sha256(head)
            while True:
                chunk = fp.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
        if not _looks_like_bkp_text(head):
            raise ServiceError(
                ".bkp 文件头不是可识别的 Aspen 文本备份(可能是二进制或改名的其他文件)",
                ErrorCode.SOURCE_UNSUPPORTED,
                status=415,
            )
        sha256 = digest.hexdigest()

        warnings: list[str] = []
        gaps: list[dict] = []
        records: list[tuple[str, list[str]]] = []
        has_stream_dset = False
        has_block_dset = False
        current_header: str | None = None
        current_lines: list[str] = []
        with p.open("r", encoding="utf-8", errors="replace") as fp:
            for raw_line in fp:
                stripped = raw_line.strip()
                if not stripped:
                    continue
                if stripped.startswith("DSET"):
                    if current_header is not None:
                        records.append((current_header, current_lines))
                    current_header = stripped
                    current_lines = []
                    upper = stripped.upper()
                    if upper.startswith("DSET STREAM"):
                        has_stream_dset = True
                    elif upper.startswith("DSET BLOCK"):
                        has_block_dset = True
                elif current_header is not None:
                    current_lines.append(stripped)
        if current_header is not None:
            records.append((current_header, current_lines))
        if not (has_stream_dset and has_block_dset):
            raise ServiceError(
                "未检测到已运行的结果段(DSET STREAM / DSET BLOCK)。"
                "请先在 Aspen 中运行模型收敛后,另存为 .bkp 备份文件再导入。",
                ErrorCode.SOURCE_INVALID,
                status=422,
            )

        streams: list[dict] = []
        blocks: list[dict] = []
        connections: list[dict] = []
        components_meta: dict[str, dict] = {}
        component_order: list[str] = []
        run_state: dict[str, Any] = {"codes": {}, "run": {}}
        for header, lines in records:
            upper = header.upper()
            if upper.startswith("DSET STREAM"):
                _parse_stream_record(
                    header,
                    lines,
                    streams,
                    set(components_meta),
                    component_order,
                    warnings,
                    gaps,
                )
            elif upper.startswith("DSET BLOCK"):
                _parse_block_record(header, lines, blocks, warnings, gaps)
            elif upper.startswith("DSET FLOWSHEET"):
                _parse_flowsheet_record(lines, connections, warnings)
            elif upper.startswith("DSET RUNSTATUS"):
                _parse_runstatus_record(lines, run_state)
            elif upper.startswith("DSET COMPONENTS"):
                _parse_components_record(lines, components_meta, warnings)
            # 其他 DSET 记录(含 DSET CONVERGENCE)不参与判定,静默忽略
        if len(gaps) >= MAX_GAP_ENTRIES:
            warnings.append(f"缺失项记录超过 {MAX_GAP_ENTRIES} 条,已截断")

        if not streams:
            raise ServiceError(
                "DSET STREAM 段存在但未解析到有效流股记录,无法导入",
                ErrorCode.SOURCE_INVALID,
                status=422,
            )
        block_names = {b["name"] for b in blocks}
        stream_names = {s["name"] for s in streams}
        valid_conns: list[dict] = []
        for conn in connections:
            if conn["block"] in block_names and conn["stream"] in stream_names:
                valid_conns.append(conn)
            else:
                _gap(
                    gaps,
                    {
                        "code": "topology_dangling",
                        "block": conn["block"],
                        "stream": conn["stream"],
                    },
                )
        if not valid_conns:
            _gap(gaps, {"code": "topology_missing"})
        for s in streams:
            s.setdefault("composition", [])

        all_components = list(components_meta.keys())
        for c in component_order:
            if c not in all_components:
                all_components.append(c)
        meta_list = [
            components_meta.get(c, {"component": c, "cas": None, "dbname": None})
            for c in all_components
        ]

        codes = dict(run_state["codes"])
        run = dict(run_state["run"])
        verdict = judge(codes, "", [], blocks)
        if not any(v is not None for v in codes.values()) and verdict.get("severity") == "ok":
            verdict["severity"] = "warning"
            verdict["reasons"] = list(verdict.get("reasons") or []) + [
                "离线 .bkp 未读到完整运行状态码，无法确认本次运行已收敛"
            ]
        coverage = value_coverage(streams)
        verdict = mark_empty(verdict, coverage, run.get("RUNID"))
        convergence = {**verdict, "codes": codes, "errtxt": "", "run": run, "tears": []}

        read_at = time.strftime("%Y-%m-%d %H:%M:%S")
        model_name = p.stem
        snapshot = normalize_snapshot(
            {
                "model": {
                    "name": model_name,
                    "path": None,
                    "file_name": p.name,
                    "read_at": read_at,
                },
                "convergence": convergence,
                "balance": {},
                "unit_gaps": {"count": 0, "units": []},
                "stats": {},
                "streams": streams,
                "blocks": blocks,
                "utilities": {},
                "columns": [],
                "connections": valid_conns,
                "components": all_components,
                "component_meta": meta_list,
            }
        )
        source = SourceInfo(
            kind=SourceKind.ASPEN_BKP,
            origin=str(p),
            sha256=sha256,
            parser_version=__version__,
            warnings=tuple(warnings),
            gaps=tuple(gaps[:MAX_GAP_ENTRIES]),
            extra={"parser": "bkp-offline", "unit_dict_status": "synthetic_unverified"},
        )
        return SnapshotBundle(snapshot=snapshot, source=source, warnings=tuple(warnings))
