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
* 两条解析路径按文件自带 schema 分流(不混用):
  - **真实向量模式**(含 `IDSET`/`LSET` 定义):按流式顺序展开 `LSET`/`IDSET` 字段表(含括号分组、
    嵌套引用、`&` 模板重复与 `#N` 序号模板),解析 `RES_STR` 六项标量、`STR_MAIN` 混合流股焓与源汇、
    `STRM_XY` 组成(X/Y/MASSFLOW 分片)、`STRM_UPP` 泡点压力与粘度、`RAD_PRO2`/`RAD_PR2S` 塔板温压/
    气液流量/板负荷剖面、`BLKIN`/`BLKOUT` 连接、`BLKSTAT`/`BLKMSG` 设备状态与消息、泵压升
    (`IN_PRES`→`dp_bar`)与设备主结果,以及属性编号对应的运行状态码;
    单位按 `(量纲 D, 变体 U)` 查 `bkp_unit_table`(Aspen 内置 `Unit Table` 纯常量)并用
    `app.aspen.units.convert` 换算到 canonical 单位。该路径已用在线只读 COM `reader.read_case`
    做黄金对拍,`unit_dict_status="unit_table_com41_verified"`。塔板逐板组成与换热器 L1 物性缓存
    不在本模式展开;`PER_ERROR` 字符串索引序列不参与 `judge()` 判定故不解析。
  - **合成夹具兼容模式**(无 `IDSET`/`LSET` 定义):沿用早期 `TEMP value <tag>` 键值行解析器,
    `_BKP_UNIT_BY_TAG` 仅作**合成测试夹具约定**,`unit_dict_status="synthetic_unverified"`。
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

from app.aspen import balance as balance_rules
from app.aspen import units as unit_rules
from app.aspen.reader_convergence import judge, mark_empty, value_coverage
from app.aspen.reader_fields import RUN_STATUS_FIELDS
from app.provenance import SourceInfo, SourceKind
from app.services.bkp_unit_table import unit_label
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
        uset_parts: list[str] = []
        in_uset = False
        with p.open("r", encoding="utf-8", errors="replace") as fp:
            for raw_line in fp:
                stripped = raw_line.strip()
                if not stripped:
                    continue
                if in_uset:
                    uset_parts.append(stripped)
                    if ")" in stripped:
                        in_uset = False
                elif "UNITSET " in stripped and "BASESET" in stripped:
                    uset_parts = [stripped[stripped.index("UNITSET ") :]]
                    if ")" not in stripped:
                        in_uset = True
                if stripped.startswith(("DSET", "IDSET", "LSET")):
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

        if _is_vector_bkp(records):
            return _read_vector_bkp_bundle(p, records, " ".join(uset_parts), sha256)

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


# ---------------------------------------------------------------------------
# 真实 .bkp 向量解析(IDSET / LSET / UNITSET + (量纲 D, 变体 U) 单位表)
# 属性编号取自 Aspen 官方 rcpropnu.dat,并已与在线 COM 快照逐项对拍验证(2026-12-26)。
# ---------------------------------------------------------------------------

UNIT_TABLE_VERIFIED_STATUS = "unit_table_com41_verified"

_VEC_STREAM_PROPS: dict[int, tuple[str, str]] = {
    7001: ("temperature_c", "temperature"),  # TEMP
    7002: ("pressure_bar", "pressure"),  # PRES
    8103: ("mass_flow_kgh", "mass_flow"),  # MASSFLOW
    204: ("vol_flow_m3h", "volume_flow"),  # VOLFLOW
    8101: ("mole_flow_kmolh", "mole_flow"),  # MOLEFLOW
    7003: ("vap_frac", "fraction"),  # VFRAC(无量纲,无单位标签)
}

# (canonical 字段, 量纲 quantity, 属性 key, IDSET 量纲 dim 或 None, 允许的子记录集合)
# 按优先级先后排列,高优先级已填值时低优先级不再覆盖。
_VEC_BLOCK_RULES: tuple[tuple[str, str, int, int | None, frozenset[str] | None], ...] = (
    ("power_kw", "power", 16, 19, frozenset({"RES_W"})),  # BRAKE_POWER
    ("power_kw", "power", 17, 19, frozenset({"RES_W"})),  # ELEC_POWER
    (
        "power_kw",
        "power",
        22,
        19,
        frozenset({"MCMP_RES"}),
    ),  # WNET(MCompr 总轴功率=各级 BRAKE_POWER 之和)
    ("duty_kw", "power", 1, 13, frozenset({"RES_Q"})),  # QCALC
    ("duty_kw", "power", 1052, 13, frozenset({"MCMP_RES", "RES_Q"})),  # QNET
    ("duty_kw", "power", 944, 13, frozenset({"HTX_RES", "DET-RES1"})),  # HX_DUTY
    ("reb_duty_kw", "power", 7, 13, frozenset({"RES_D", "RESD"})),  # REB_DUTY
    ("cond_duty_kw", "power", 8, 13, frozenset({"RES_D", "RESD"})),  # COND_DUTY
    ("area_m2", "area", 945, 1, frozenset({"HTX_RES"})),  # HX_AREAC
    ("area_m2", "area", 946, 1, frozenset({"HTX_RES", "DET-RES1"})),  # HX_AREAP
    ("head_m", "length", 30119, 33, frozenset({"RES_W"})),  # HEAD_CAL
    ("flow_m3h", "volume_flow", 19, 12, frozenset({"RES_W"})),  # VFLOW
    ("pump_eff", "fraction", 21, None, frozenset({"RES_W"})),  # CEFF
    ("dp_bar", "pressure", 183, 75, frozenset({"RES_W"})),  # IN_PRES(实测为泵压升 ΔP,非进口压力)
)

# STR_MAIN 混合流股焓字段:key -> (canonical 字段, quantity)
_VEC_STREAM_ENTHALPY_PROPS: dict[int, tuple[str, str]] = {
    41142: ("enthalpy_kjkg", "enthalpy"),  # HMX_MASS(MIXED)
    2002: ("enthalpy_kjkmol", "enthalpy_molar"),  # HMX(MIXED)
    41143: ("enthalpy_flow_kw", "energy_flow"),  # HMX_FLOW(MIXED)
}

# 塔板剖面 RAD_PRO2/RAD_PR2S 中按 key 提取的逐板数组:board key -> (字段, quantity 或 None 表示原值)
_VEC_STAGE_ARRAY_PROPS: dict[int, tuple[str, str | None]] = {
    31: ("temperature_c", "temperature"),  # B_TEMP
    32: ("pressure_bar", "pressure"),  # B_PRES
    63: ("liq_flow", None),  # LIQ_FLOW(COM 读取器按原值 float 保存)
    64: ("vap_flow", None),  # VAP_FLOW(同上)
    62: ("duty_kw", "power"),  # DUTY -> kW
}

# 换热器 HTX_STRM 中冷热侧进/出口流股字符串键(rcpropnu 官方名:HOTIN/HOTOUT/COLDIN/COLDOUT)
# -> (connection direction, side);补全 BLKIN/BLKOUT 缺失的 side 使换热器冷侧焓平衡可算
_VEC_HTX_SIDE_KEYS: dict[int, tuple[str, str]] = {
    162: ("in", "hot"),
    163: ("out", "hot"),
    167: ("in", "cold"),
    168: ("out", "cold"),
}

# judge() 实际使用的运行状态属性 ID(rcpropnu.dat 官方名);PER_ERROR 不参与判定故不解析。
_VEC_CODE_BY_PROP: dict[int, str] = {
    130: "RSTAT",
    126: "CVSTAT",
    128: "CSSTAT",
    125: "UOSSTAT",
    272: "PPSTAT",
    127: "SENSSTAT",
    115: "ITSTAT",
}
_VEC_STATUS_GROUP_KEYS = frozenset({125, 126, 127, 128, 129, 130})

_VEC_COMMON_BLOCK_TYPES: dict[str, str] = {
    "HEATER": "Heater",
    "HEATX": "HeatX",
    "MHEATX": "MHeatX",
    "RADFRAC": "RadFrac",
    "PUMP": "Pump",
    "MIXER": "Mixer",
    "FSPLIT": "FSplit",
    "FLASH2": "Flash2",
    "FLASH3": "Flash3",
    "VALVE": "Valve",
    "COMPR": "Compr",
    "MCOMPR": "MCompr",
    "RPLUG": "RPlug",
    "RSTOIC": "RStoic",
    "REQUIL": "REquil",
    "RGIBBS": "RGibbs",
    "DECANTER": "Decanter",
}

# 保留带引号字符串(内部可含空格)的 token 正则,保证与 IDSET 字段表逐项对齐
_VEC_TOKEN_RE = re.compile(r'"[^"]*"|<[^<>]*>|[^\s()]+')

_UNIT_LABEL_ALIASES: dict[str, str] = {
    "watt": "w",
    "kg/sec": "kg/s",
    "kmol/sec": "kmol/s",
    "cum/sec": "m3/s",
    "gm/sec": "g/s",
    "n/sqm": "pa",
}

# 纯算术确定的少量额外单位因子(系数, 偏移):目标值 = 原值 * 系数 + 偏移。
# 像 MMscmh(标况体积流量,依赖标准状态基准)这类非纯换算标签**故意不放**,留给 unit_gaps 报告。
_UNIT_EXTRA_FACTORS: dict[tuple[str, str], tuple[float, float]] = {
    ("power", "mmkcal/hr"): (1163.0, 0.0),  # 1 kcal(IT)/hr = 0.001163 kW,1 MMkcal/hr = 10^6 kcal/hr
    ("mole_flow", "mol/min"): (0.06, 0.0),  # 60 s/min ÷ 1000 mol/kmol
}


def _is_vector_bkp(records: list[tuple[str, list[str]]]) -> bool:
    has_idset = any(h.startswith("IDSET ") for h, _ in records)
    has_lset = any(h.startswith("LSET ") for h, _ in records)
    return has_idset and has_lset


def _idset_inner(record_text: str) -> str:
    first = record_text.find("(")
    second = record_text.find("(", first + 1) if first >= 0 else -1
    last = record_text.rfind(")")
    if first < 0 or second < 0 or last <= second:
        return ""
    return record_text[second + 1 : last]


def _idset_items(inner: str) -> list[dict[str, Any]]:
    toks = inner.split()
    out: list[dict[str, Any]] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if t.startswith("<") and t.endswith(">"):
            i += 1
            continue
        key: Any = int(t) if re.fullmatch(r"-?\d+", t) else t
        i += 1
        star: str | None = None
        dim: int | None = None
        if i < len(toks) and toks[i].startswith("*"):
            star = toks[i][1:]
            i += 1
        if i < len(toks) and toks[i].startswith("<") and toks[i].endswith(">"):
            ds = toks[i][1:-1]
            dim = int(ds) if ds.lstrip("-").isdigit() else None
            i += 1
        out.append({"key": key, "star": star, "dim": dim})
    return out


_LSET_MAX_ITEMS = 200_000


def _expand_idset_items(name: str, idsets: dict[str, str]) -> list[dict[str, Any]] | None:
    inner = _idset_inner(idsets[name])
    toks = inner.split()
    # `(TRAY_NO) ( #45)` / `(NPOINT) (#6)` 这类纯计数模板表示 N 个序号槽位
    if len(toks) == 1 and toks[0].startswith("#") and toks[0][1:].isdigit():
        count = int(toks[0][1:])
        if count < 1 or count > _LSET_MAX_ITEMS:
            return None
        return [{"key": None, "star": None, "dim": None} for _ in range(count)]
    return _idset_items(inner)


def _parse_lset_seq(
    toks: list[str],
    pos: int,
    stop_at_paren: bool,
    lsets: dict[str, str],
    idsets: dict[str, str],
    depth: int,
) -> tuple[list[dict[str, Any]] | None, int]:
    if depth > 20:
        return None, pos

    def parse_atom(p: int) -> tuple[list[dict[str, Any]] | None, int]:
        if p >= len(toks):
            return None, p
        t = toks[p]
        if t == "(":
            return _parse_lset_seq(toks, p + 1, True, lsets, idsets, depth + 1)
        if t in (")", "&"):
            return None, p
        nm = t[1:] if t.startswith("%") else t
        if nm in idsets:
            return _expand_idset_items(nm, idsets), p + 1
        if nm in lsets:
            body = lsets[nm]
            sub_body = body[body.index("(") + 1 : body.rindex(")")]
            sub_toks = re.findall(r"[()]|[^\s()]+", sub_body)
            res, end_p = _parse_lset_seq(sub_toks, 0, False, lsets, idsets, depth + 1)
            if end_p < len(sub_toks):
                return None, p + 1
            return res, p + 1
        return None, p + 1

    items: list[dict[str, Any]] = []
    while pos < len(toks):
        t = toks[pos]
        if t == ")":
            if stop_at_paren:
                return items, pos + 1
            pos += 1
            continue
        if t == "&":
            return None, pos
        lhs, pos = parse_atom(pos)
        if lhs is None:
            return None, pos
        while pos < len(toks) and toks[pos] == "&":
            rhs, new_pos = parse_atom(pos + 1)
            if rhs is None or not lhs or not rhs or len(rhs) * len(lhs) > _LSET_MAX_ITEMS:
                return None, new_pos
            repeated: list[dict[str, Any]] = []
            for _ in rhs:
                repeated.extend(lhs)
            lhs = repeated
            pos = new_pos
        items.extend(lhs)
        if len(items) > _LSET_MAX_ITEMS:
            return None, pos
    if stop_at_paren:
        return None, pos
    return items, pos


def _exp_lset(
    name: str,
    lsets: dict[str, str],
    idsets: dict[str, str],
    depth: int = 0,
) -> list[dict[str, Any]] | None:
    """按 LSET 递归语法展开字段表:``%REF`` 引用、括号分组、空格并列、``A & B`` 模板重复。

    ``A & B`` 是把模板 A 按 B 的元素数重复展开(如 ``%ID_NCCNS & %ID_1316`` 把 18 组分
    按 5 个组成属性重复 5 次得 90 槽位;``%ID_495 & %ID_494`` 把板温属性按 ``#45``
    板数模板重复 45 次)。``&`` 优先级高于空格并列。无法展开或超长时返回 None,
    调用方仍按 ``len(ex) == len(vals)`` 严格对齐,绝不猜位置。
    """
    if depth > 20 or name not in lsets:
        return None
    s = lsets[name]
    if "(" not in s or ")" not in s:
        return None
    body = s[s.index("(") + 1 : s.rindex(")")]
    toks = re.findall(r"[()]|[^\s()]+", body)
    out, end_pos = _parse_lset_seq(toks, 0, False, lsets, idsets, depth)
    if out is None or end_pos < len(toks):
        return None
    return out


def _lset_label_from_header(tokens: list[str]) -> str:
    return next((t[1:] for t in tokens if t.startswith("@")), "")


def _split_val_tags(inner: str) -> list[tuple[str, int | None]]:
    """把 `(...) ` 内部拆成 (值 token, 紧随的数值标签) 对;字符串 token 也占一个槽位。"""
    vals: list[tuple[str, int | None]] = []
    for tok in _VEC_TOKEN_RE.findall(inner):
        if tok.startswith("<") and tok.endswith(">"):
            tg = tok[1:-1]
            if tg.lstrip("-").isdigit() and vals and vals[-1][1] is None:
                vals[-1] = (vals[-1][0], int(tg))
            continue
        vals.append((tok, None))
    return vals


def _numf(token: str) -> float | None:
    clean = _unquote(token)
    if clean in _OVERFLOW_TOKENS or not clean:
        return None
    try:
        return float(_FORTRAN_EXP.sub("E", clean))
    except ValueError:
        return None


def _unit_variant_for(dim: int | None, tag: int | None, unitset: list[int]) -> int | None:
    if tag is not None:
        return tag
    if dim is not None and 1 <= dim <= len(unitset):
        return unitset[dim - 1]
    return None


def _convert_vec(
    qty: str,
    raw: float | None,
    label: str | None,
    field: str,
    gaps: list[dict],
    ug_count: list[int],
    ug_units: set[str],
) -> float | None:
    if raw is None:
        return None
    if qty == "fraction":
        return raw
    if label is None:
        ug_count[0] += 1
        _gap(gaps, {"code": "unit_tag_missing", "field": field})
        return None
    # Unit Table 标签写法到 units.py 表内键的少量同义对齐(不猜未知单位)
    key_lbl = label.lower()
    extra = _UNIT_EXTRA_FACTORS.get((qty, key_lbl))
    if extra is not None:
        return raw * extra[0] + extra[1]
    conv_label = _UNIT_LABEL_ALIASES.get(key_lbl, label)
    cv = unit_rules.convert(qty, raw, conv_label)
    if cv is None:
        ug_count[0] += 1
        ug_units.add(label)
        _gap(gaps, {"code": "unit_unrecognized", "field": field, "unit": label})
    return cv


def _parse_unitset_vector(uset_text: str) -> list[int]:
    open_i = uset_text.find("(")
    if open_i < 0:
        return []
    close_i = uset_text.find(")", open_i + 1)
    inner = uset_text[open_i + 1 : close_i] if close_i > open_i else uset_text[open_i + 1 :]
    out: list[int] = []
    for tok in inner.split():
        if re.fullmatch(r"\d+", tok):
            out.append(int(tok))
    return out


def _read_vector_bkp_bundle(
    p: Path,
    records: list[tuple[str, list[str]]],
    uset_text: str,
    sha256: str,
) -> SnapshotBundle:
    warnings: list[str] = []
    gaps: list[dict] = []
    ug_count = [0]
    ug_units: set[str] = set()
    unitset = _parse_unitset_vector(uset_text)

    idsets: dict[str, str] = {}
    lsets: dict[str, str] = {}
    ncc_names: list[str] = []
    cas_list: list[str] = []
    # 流股与设备按文件出现顺序聚合子记录,每条记录留存当时的 IDSET 展开结果
    stream_recs: dict[str, dict[str, tuple[str, list[dict] | None, str]]] = {}
    block_recs: dict[str, list[tuple[str, str, list[dict] | None, str, str]]] = {}
    run_records: list[tuple[str, str, str, list[dict] | None]] = []

    for header, lines in records:
        full = " ".join([header, *lines]) if lines else header
        if header.startswith("IDSET "):
            name = header.split()[1]
            idsets[name] = full
            if name in ("ID_NCC", "ID_NCCNS") and not ncc_names:
                ncc_names = [str(it["key"]) for it in _idset_items(_idset_inner(full))]
            continue
        if header.startswith("LSET "):
            lsets[header.split()[1]] = full
            continue
        if not header.startswith("DSET "):
            continue
        toks = header.split()
        top = toks[1] if len(toks) > 1 else ""
        inner = full[full.index("(") + 1 : full.rindex(")")] if "(" in full and ")" in full else ""
        lbl = _lset_label_from_header(toks)
        ex = _exp_lset(lbl, lsets, idsets) if lbl else None
        if top == "STREAM" and len(toks) >= 5:
            stype, sname, sub = toks[2], toks[3], toks[4]
            stream_recs.setdefault(sname, {})[sub] = (stype, ex, inner)
        elif top == "BLOCK" and len(toks) >= 5:
            btype, bname, sub = toks[2], toks[3], toks[4]
            block_recs.setdefault(bname, []).append((btype, sub, ex, inner, lbl))
        elif top == "CASN" and not cas_list:
            cas_list = re.findall(r'"([^"]*)"', inner)
        elif top in ("RUN-STATUS", "SPSTAT"):
            run_records.append((top, toks[2] if len(toks) > 2 else "", inner, ex))

    if not ncc_names:
        warnings.append("未在 IDSET 中找到组分列表 ID_NCC,组成向量已跳过")
    ncc = len(ncc_names)
    streams: list[dict] = []
    stream_by_name: dict[str, dict] = {}
    for sname, subd in stream_recs.items():
        stype = next(iter(subd.values()))[0]
        s: dict[str, Any] = {
            "name": sname,
            "stream_type": stype,
            "temperature_c": None,
            "pressure_bar": None,
            "mass_flow_kgh": None,
            "mole_flow_kmolh": None,
            "vol_flow_m3h": None,
            "vap_frac": None,
            "enthalpy_kjkg": None,
            "enthalpy_kjkmol": None,
            "enthalpy_flow_kw": None,
            "composition": [],
            "source": "",
            "destination": "",
            "raw": {},
        }
        _pbub_liq = None
        _mu_liq = None
        _mu_vap = None
        if "RES_STR" in subd:
            _, ex, inner = subd["RES_STR"]
            vals = _split_val_tags(inner)
            if ex and len(ex) == len(vals):
                for item, (vt, tag) in zip(ex, vals, strict=True):
                    spec = _VEC_STREAM_PROPS.get(item["key"])
                    if spec is None:
                        continue
                    fld, qty = spec
                    raw_v = _numf(vt)
                    if raw_v is None and vt in _OVERFLOW_TOKENS:
                        _gap(gaps, {"code": "overflow_value", "field": fld, "stream": sname})
                    dim = item["dim"]
                    uv = _unit_variant_for(dim, tag, unitset)
                    lbl_u = unit_label(dim, uv)
                    if fld == "vap_frac":
                        s[fld] = raw_v
                    else:
                        s[fld] = _convert_vec(qty, raw_v, lbl_u, fld, gaps, ug_count, ug_units)
            else:
                _gap(gaps, {"code": "vector_layout_mismatch", "stream": sname, "record": "RES_STR"})
        elif stype == "MATERIAL":
            _gap(gaps, {"code": "stream_summary_missing", "stream": sname})
        # HEAT / WORK 能流股本身没有 RES_STR 物料摘要,不误报 stream_summary_missing

        if "STR_MAIN" in subd:
            # STR_MAIN 展开长度与数值数对齐时提取混合流股焓(HMX/HMX_MASS/HMX_FLOW)与源汇位号
            _st_ex, _st_inner = subd["STR_MAIN"][1], subd["STR_MAIN"][2]
            _st_vals = _split_val_tags(_st_inner)
            if _st_ex and len(_st_ex) == len(_st_vals):
                for item, (vt, tag) in zip(_st_ex, _st_vals, strict=True):
                    k = item["key"]
                    if k in _VEC_STREAM_ENTHALPY_PROPS:
                        fld, qty = _VEC_STREAM_ENTHALPY_PROPS[k]
                        if s[fld] is None:
                            raw_v = _numf(vt)
                            lbl_u = (
                                unit_label(
                                    item["dim"], _unit_variant_for(item["dim"], tag, unitset)
                                )
                                if item["dim"] is not None
                                else None
                            )
                            s[fld] = _convert_vec(qty, raw_v, lbl_u, fld, gaps, ug_count, ug_units)
                    elif k == 1 and item["dim"] == 13 and stype != "MATERIAL":
                        # 能流股能量取 QCALC 热负荷换算 kW;TBEGIN/TEND 是边界温度不作流股温
                        if s["enthalpy_flow_kw"] is None:
                            lbl_q = unit_label(13, _unit_variant_for(13, tag, unitset))
                            s["enthalpy_flow_kw"] = _convert_vec(
                                "power",
                                _numf(vt),
                                lbl_q,
                                "heat_stream_q_kw",
                                gaps,
                                ug_count,
                                ug_units,
                            )
                    elif k in (123, 124):
                        fld2 = "source" if k == 123 else "destination"
                        sv = _unquote(vt).strip()
                        if sv and sv != "*" and fld2 not in s.get("raw", {}):
                            s[fld2] = sv
        if (
            s["enthalpy_flow_kw"] is None
            and s["enthalpy_kjkg"] is not None
            and s["mass_flow_kgh"] is not None
        ):
            s["enthalpy_flow_kw"] = s["enthalpy_kjkg"] * s["mass_flow_kgh"] / 3600.0

        if ncc and "STRM_XY" in subd:
            vals = [_numf(vt) for vt, _ in _split_val_tags(subd["STRM_XY"][2])]
            tags = [tg for _, tg in _split_val_tags(subd["STRM_XY"][2])]
            if len(vals) >= 5 * ncc:
                for j, cn in enumerate(ncc_names):
                    mf_tag = tags[4 * ncc + j]
                    mf_label = unit_label(10, _unit_variant_for(10, mf_tag, unitset))
                    mf = _convert_vec(
                        "mass_flow",
                        vals[4 * ncc + j],
                        mf_label,
                        "composition_mass_flow",
                        gaps,
                        ug_count,
                        ug_units,
                    )
                    s["composition"].append(
                        {
                            "component": cn,
                            "x_liq": vals[j],
                            "y_vap": vals[3 * ncc + j],
                            "mass_flow_kgh": mf,
                        }
                    )
        if "STRM_UPP" in subd:
            # STRM_UPP 实测 26 槽位布局:0..3 为汽相 (PBUB,MUMX,CPMX,KMX),22..25 为液相同序四元组
            vals = _split_val_tags(subd["STRM_UPP"][2])
            if len(vals) == 26:
                vt_p, tag_p = vals[22]
                _pbub_liq = _convert_vec(
                    "pressure",
                    _numf(vt_p),
                    unit_label(20, _unit_variant_for(20, tag_p, unitset)),
                    "PBUB_liq",
                    gaps,
                    ug_count,
                    ug_units,
                )
                vt_l, tag_l = vals[23]
                _mu_liq = _convert_vec(
                    "viscosity",
                    _numf(vt_l),
                    unit_label(26, _unit_variant_for(26, tag_l, unitset)),
                    "MUMX_liq",
                    gaps,
                    ug_count,
                    ug_units,
                )
                vt_v, tag_v = vals[1]
                _mu_vap = _convert_vec(
                    "viscosity",
                    _numf(vt_v),
                    unit_label(26, _unit_variant_for(26, tag_v, unitset)),
                    "MUMX_vap",
                    gaps,
                    ug_count,
                    ug_units,
                )
        s["_pbub_liq"] = _pbub_liq
        s["_mu_liq"] = _mu_liq
        s["_mu_vap"] = _mu_vap
        streams.append(s)
        stream_by_name[sname] = s

    blocks: list[dict] = []
    connections: list[dict] = []
    conn_seen: set[tuple[str, str, str]] = set()
    htx_side_map: dict[str, dict[tuple[str, str], str]] = {}
    for bname, recs in block_recs.items():
        raw_type = recs[0][0]
        b: dict[str, Any] = {
            "name": bname,
            "type": _VEC_COMMON_BLOCK_TYPES.get(raw_type.upper(), raw_type.title()),
            "status": 0,
            "message": None,
            "power_source": None,
            "raw": {},
        }
        for col in (
            "duty_kw",
            "power_kw",
            "reb_duty_kw",
            "cond_duty_kw",
            "area_m2",
            "head_m",
            "flow_m3h",
            "pump_eff",
            "nstage",
            "dp_bar",
            "top_temp_c",
            "bottom_temp_c",
        ):
            b[col] = None
        # 展开并按对齐长度过滤后的子记录缓存,供优先级规则多次查询
        aligned: list[tuple[str, list[tuple[dict[str, Any], tuple[str, int | None]]]]] = []
        for _btype, sub, ex, inner, _lbl in recs:
            vals = _split_val_tags(inner)
            if sub == "BLKSTAT" and vals:
                st_v = _numf(vals[0][0])
                if st_v is not None:
                    b["status"] = int(st_v)
            elif sub == "BLKMSG":
                msgs = [_unquote(m) for m in re.findall(r'"[^"]*"', inner) if _unquote(m)]
                if msgs:
                    b["message"] = "; ".join(msgs)
            if sub in ("BLKIN", "BLKOUT"):
                direction = "in" if sub == "BLKIN" else "out"
                for vt, _ in vals:
                    st = _unquote(vt)
                    if st in stream_by_name and (bname, direction, st) not in conn_seen:
                        conn_seen.add((bname, direction, st))
                        connections.append(
                            {
                                "block": bname,
                                "direction": direction,
                                "stream": st,
                                "side": None,
                                "port": None,
                                "stage": None,
                                "source": "bkp",
                                "seq": len(connections),
                            }
                        )
            if ex is not None and len(ex) == len(vals):
                pairs = list(zip(ex, vals, strict=True))
                aligned.append((sub, pairs))
                if sub == "HTX_STRM":
                    for it, (vt, _tg) in pairs:
                        side_spec = (
                            _VEC_HTX_SIDE_KEYS.get(it["key"])
                            if isinstance(it["key"], int)
                            else None
                        )
                        if side_spec is None:
                            continue
                        st_name = _unquote(vt).strip()
                        if st_name and st_name != "*":
                            d_part, side_part = side_spec
                            htx_side_map.setdefault(bname, {})[(d_part, st_name)] = side_part
        for fld, qty, prop_id, dim_want, allowed_subs in _VEC_BLOCK_RULES:
            if b[fld] is not None:
                continue
            for sub, pairs in aligned:
                if allowed_subs is not None and sub not in allowed_subs:
                    continue
                found_v = False
                for item, (vt, tag) in pairs:
                    if item["key"] != prop_id or item["dim"] != dim_want:
                        continue
                    raw_v = _numf(vt)
                    if raw_v is None:
                        continue
                    dim = item["dim"]
                    lbl_u = unit_label(dim, _unit_variant_for(dim, tag, unitset)) if dim else None
                    b[fld] = _convert_vec(qty, raw_v, lbl_u, fld, gaps, ug_count, ug_units)
                    found_v = b[fld] is not None
                    if found_v and fld == "power_kw":
                        b["power_source"] = (
                            "BRAKE_POWER"
                            if prop_id == 16
                            else ("ELEC_POWER" if prop_id == 17 else None)
                        )
                    break
                if found_v:
                    break

        # 逐级剖面数组(RAD_PRO2 / RAD_PR2S 中每个子记录展开后同一 key 重复):31=B_TEMP 等
        series: dict[int, list[tuple[float | None, int | None, int | None]]] = {}
        for sub, pairs in aligned:
            if sub not in ("RAD_PRO2", "RAD_PR2S"):
                continue
            keys_only = {p[0]["key"] for p in pairs}
            if len(keys_only) != 1:
                continue
            key0 = next(iter(keys_only))
            spec_s = _VEC_STAGE_ARRAY_PROPS.get(key0) if isinstance(key0, int) else None
            if spec_s is None:
                continue
            # 优先 RAD_PRO2, RAD_PR2S 仅在该 key 还没有数组时补充
            if key0 in series and sub != "RAD_PRO2":
                continue
            if key0 in series and sub == "RAD_PRO2" and any(v[0] is not None for v in series[key0]):
                continue
            arr_v: list[tuple[float | None, int | None, int | None]] = []
            for it, (vt, tag) in pairs:
                arr_v.append((_numf(vt), tag, it["dim"]))
            series[key0] = arr_v
        t_series = series.get(31) or []
        if t_series:
            conv_t = [
                _convert_vec(
                    "temperature",
                    rv,
                    unit_label(dim, _unit_variant_for(dim, tg, unitset)) if dim else None,
                    "stage_temp_c",
                    gaps,
                    ug_count,
                    ug_units,
                )
                for rv, tg, dim in t_series
            ]
            nonnull_t = [x for x in conv_t if x is not None]
            if nonnull_t:
                b["top_temp_c"] = conv_t[0]
                b["bottom_temp_c"] = conv_t[-1]
        b["_series"] = series
        blocks.append(b)

    # 组装塔类逐板剖面 columns(与 COM read_column_profiles 输出结构一致)
    columns: list[dict[str, Any]] = []
    for b in blocks:
        series = b.pop("_series", {})
        if (b.get("type") or "") not in balance_rules.COLUMN_TYPES or not (series.get(31) or []):
            continue
        n_st = len(series[31])
        st_rows: list[dict[str, Any]] = []
        for i in range(n_st):
            row_s: dict[str, Any] = {"stage": i + 1}
            for key_p, (fld_s, qty_s) in _VEC_STAGE_ARRAY_PROPS.items():
                arr_s = series.get(key_p) or []
                if i >= len(arr_s):
                    row_s[fld_s] = None
                    continue
                rv, tg, dim = arr_s[i]
                if qty_s is None:
                    row_s[fld_s] = rv
                else:
                    lbl_u = unit_label(dim, _unit_variant_for(dim, tg, unitset)) if dim else None
                    row_s[fld_s] = _convert_vec(qty_s, rv, lbl_u, fld_s, gaps, ug_count, ug_units)
            st_rows.append(row_s)
        columns.append({"block": b["name"], "type": b.get("type"), "stages": st_rows})

    stream_names = set(stream_by_name)
    block_names = {b["name"] for b in blocks}
    valid_conns = [
        c for c in connections if c["block"] in block_names and c["stream"] in stream_names
    ]
    # HTX_STRM 出现在 BLKIN 之后也能回填(在循环结束后统一按 (direction, stream) 匹配 side)
    for c in valid_conns:
        s_map = htx_side_map.get(c["block"])
        if s_map:
            c["side"] = s_map.get((c["direction"], c["stream"]))
    if not valid_conns:
        _gap(gaps, {"code": "topology_missing"})
    for s in streams:
        if s.get("vap_frac") is not None and not (-1e-6 <= s["vap_frac"] <= 1 + 1e-6):
            warnings.append(f"流股 {s['name']}: vap_frac 超出 0-1 范围,请核对")

    # 泵 p_v / 进口粘度与进出口压力按连接取进口流股值(与 COM 读取口径一致:液相 PBUB 为 p_v)
    in_by_block: dict[str, list[str]] = {}
    out_by_block: dict[str, list[str]] = {}
    for c in valid_conns:
        if c["direction"] == "in":
            in_by_block.setdefault(c["block"], []).append(c["stream"])
        else:
            out_by_block.setdefault(c["block"], []).append(c["stream"])
    for b in blocks:
        if (b.get("type") or "").lower() == "pump":
            in_streams = [stream_by_name[n] for n in in_by_block.get(b["name"], [])]
            in_s = in_streams[0] if in_streams else None
            if in_s is not None:
                pv = in_s.get("_pbub_liq")
                if pv is not None:
                    b["pv_bar"] = pv
                    b["pv_source"] = "aspen_bkp"
                mu = in_s.get("_mu_liq")
                if mu is None:
                    mu = in_s.get("_mu_vap")
                if mu is not None:
                    b["mu_cp"] = mu
                if b.get("p_in_bar") is None:
                    b["p_in_bar"] = in_s.get("pressure_bar")
            out_s_list = [stream_by_name[n] for n in out_by_block.get(b["name"], [])]
            if out_s_list and b.get("p_out_bar") is None:
                b["p_out_bar"] = out_s_list[0].get("pressure_bar")

    # 运行状态码与 run 元数据(强制脱敏 USER,不写主机名)
    codes_found: dict[str, int] = {}
    single_codes: dict[str, int] = {}
    errtxt_parts: list[str] = []
    run: dict[str, Any] = {"USER": "user"}
    for _top, sub_name, inner, ex in run_records:
        if sub_name == "ERRTXT":
            errtxt_parts.extend(_unquote(x) for x in re.findall(r'"[^"]*"', inner))
            continue
        if sub_name == "RUNID" and "RUNID" not in run:
            toks = [t for t in _VEC_TOKEN_RE.findall(inner) if not t.startswith("<")]
            if toks:
                run["RUNID"] = _unquote(toks[0])
        elif sub_name == "VERS" and "VERNO" not in run:
            toks = [t for t in _VEC_TOKEN_RE.findall(inner) if not t.startswith("<")]
            if toks:
                run["VERNO"] = _unquote(toks[0])
        elif sub_name == "IT" and "ITDATE" not in run:
            toks = [t for t in _VEC_TOKEN_RE.findall(inner) if not t.startswith("<")]
            if toks:
                run["ITDATE"] = _unquote(toks[0])
        if ex is None or len(ex) != len(split_vals := _split_val_tags(inner)):
            continue
        keys_here = {it["key"] for it in ex}
        if keys_here == _VEC_STATUS_GROUP_KEYS:
            group_vals: dict[str, int] = {}
            ok = True
            for item, (vt, _tag) in zip(ex, split_vals, strict=True):
                v = _numf(vt)
                if v is None:
                    ok = False
                    break
                nm = _VEC_CODE_BY_PROP.get(item["key"])
                if nm:
                    group_vals[nm] = int(v)
            if ok:
                codes_found.update(group_vals)
            continue
        for item, (vt, _tag) in zip(ex, split_vals, strict=True):
            nm = _VEC_CODE_BY_PROP.get(item["key"])
            if nm and nm not in _VEC_STATUS_GROUP_KEYS:
                v = _numf(vt)
                if v is not None:
                    single_codes[nm] = int(v)
    merged_codes = {**single_codes, **codes_found}
    codes = {k: merged_codes[k] for k in RUN_STATUS_FIELDS if k in merged_codes}

    errtxt = " ".join(x for x in errtxt_parts if x).strip()
    verdict = judge(codes, errtxt, [], blocks)
    verdict = mark_empty(verdict, value_coverage(streams), run.get("RUNID"))
    convergence = {
        **verdict,
        "codes": codes,
        "errtxt": errtxt,
        "run": run,
        "tears": [],
    }

    for s in streams:
        s.pop("_pbub_liq", None)
        s.pop("_mu_liq", None)
        s.pop("_mu_vap", None)
    stages_by_block = {col["block"]: col["stages"] for col in columns if col.get("stages")}
    bal_res = balance_rules.compute(streams, blocks, valid_conns, stages=stages_by_block)
    for b in blocks:
        b["balance"] = bal_res.get(b["name"])

    warnings.append(
        "离线 .bkp 已解析流股标量/组成/焓、设备结果与压降、塔板温压与负荷剖面、连接与判据状态码;"
        "塔板组成剖面与换热器 L1 物性缓存未展开,可在 Aspen 在线补读。"
    )
    if len(gaps) >= MAX_GAP_ENTRIES:
        warnings.append(f"缺失项记录超过 {MAX_GAP_ENTRIES} 条,已截断")

    all_components = list(ncc_names)
    meta_list = [
        {
            "component": cn,
            "cas": cas_list[i] if i < len(cas_list) else None,
            "dbname": None,
        }
        for i, cn in enumerate(all_components)
    ]

    read_at = time.strftime("%Y-%m-%d %H:%M:%S")
    snapshot = normalize_snapshot(
        {
            "model": {
                "name": p.stem,
                "path": None,
                "file_name": p.name,
                "read_at": read_at,
            },
            "convergence": convergence,
            "balance": {},
            "unit_gaps": {"count": ug_count[0], "units": sorted(ug_units), "samples": []},
            "stats": {},
            "streams": streams,
            "blocks": blocks,
            "utilities": {},
            "columns": columns,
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
        extra={
            "parser": "bkp-vector",
            "unit_dict_status": UNIT_TABLE_VERIFIED_STATUS,
            "aspen_unit_table_version": "41.0",
        },
    )
    return SnapshotBundle(snapshot=snapshot, source=source, warnings=tuple(warnings))
