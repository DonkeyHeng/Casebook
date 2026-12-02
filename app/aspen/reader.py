"""从 Aspen 数据树里读取工况数据。

所有路径都来自实测(见 `docs/aspen-field-map.md`),不要改名字。

一次 `read_case()` 产出:
  - model:模型信息
  - convergence:收敛/运行状态 + 撕裂流 + Aspen 原始提示文本
  - streams:流股表(已换算到固定单位)
  - blocks:设备表(已换算到固定单位,含 `balance` 焓平衡自检结果)
  - connections:设备 ↔ 流股连接关系(拓扑)
  - components:组分清单
  - component_meta:组分字典(CAS 号 + Aspen 数据库名),页面显示中文名、AI 包按 CAS 导出都要用

规模提示:1000 条流股约 6000 次 COM 调用,必须放后台线程并给 `progress` 回调。

两个进度回调(都是可选的):
  * `progress(done, total, label)` —— 每读完一条流股/一个设备调一次,
    用于"读取设备 45/77"这种细粒度进度。
  * `on_phase(阶段名)` —— 阶段切换时调一次(读流股 → 读设备 → 判收敛 …),
    给网页进度条一个"现在在干什么"的粗粒度说明。
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable

from .. import component_names as names
from ..values import (
    MOTOR_EFF,
    TWO_PHASE_VAP_EPS,
    mass_density_kgm3,
    pick_motor,
    sanitize_pv_bar,
)
from . import balance as balance_rules
from . import units

# (输出键, Aspen 字段, 量纲)
STREAM_FIELDS = [
    ("temperature_c", "RES_TEMP", "temperature"),
    ("pressure_bar", "RES_PRES", "pressure"),
    ("mass_flow_kgh", "RES_MASSFLOW", "mass_flow"),
    ("mole_flow_kmolh", "RES_MOLEFLOW", "mole_flow"),
    ("vap_frac", "RES_VFRAC", "fraction"),
    ("vol_flow_m3h", "RES_VOLFLOW", "volume_flow"),
]

# 流股焓。实测(2026-11-01,见 data/probe_topology.txt):
#   * `\Data\Streams\<流>\Output\HMX` 是**目录**,值在 `HMX\MIXED`(J/kmol);
#     直接读 `HMX` 拿到的是 `1` 这种标志位,所以必须先解析到叶子。
#   * `HMX_MASS\MIXED` = J/kg、`HMX_FLOW\MIXED` = MW(现成的 m·h,可直接相加)。
#   * `ENTH_CYCLE` / `L1_ENTH` / `LIQ_ENTH` 这些是自定义/分相/统计量,不能当流股焓。
# 三个量纲都按 UnitString 换算,不假设单位集(MET 与 ENG 都验证过)。
ENTHALPY_FIELDS = (
    ("enthalpy_kjkg", "HMX_MASS", "enthalpy"),
    ("enthalpy_kjkmol", "HMX", "enthalpy_molar"),
    ("enthalpy_flow_kw", "HMX_FLOW", "energy_flow"),
)

# 设备上的标量结果字段(不同设备类型用不同字段)
BLOCK_DUTY_FIELDS = ("QCALC", "QNET", "HX_DUTY")  # cal/sec
BLOCK_POWER_FIELDS = ("BRAKE_POWER", "ELEC_POWER")  # kW
BLOCK_AREA_FIELDS = ("HX_AREAC", "HX_AREAC2", "HX_AREAP")  # sqm;实测前者常空,后两个有值
# HeatX 的 L1 常用输出(实测 2026-11-23, V15, Shortcut 模式):
#   HX_UA   cal/sec-K     -> W/K
#   HX_DTLM °C            (Aspen 自己算的对数平均温差;含不含 F 未验证)
#   HX_FMTD 无量纲         F 修正系数(Shortcut 单壳程恒 1.0)
#   HX_UAVD cal/sec-cm²-K -> W/(m²·K)(实测恒 850,是设计假设 U,不是 rating 结果)
# 取不到就是 None,绝不补 0 —— 面积来源判定要靠"有没有值"。
HEATX_BLOCK_FIELDS = (
    ("ua_wk", "HX_UA", "ua"),
    ("hx_dtlm_c", "HX_DTLM", "temperature"),
    ("hx_f_factor", "HX_FMTD", "fraction"),
    ("hx_u_design_wm2k", "HX_UAVD", "u_value"),
)
HEATX_BLOCK_TYPES = ("HeatX", "MHeatX")
# Heater / HeaterX 的公用工程引用(Input 侧的 UTILITY_ID,文本,如 'MS')
UTILITY_BLOCK_TYPES = ("Heater", "HeaterX")
# 塔的冷凝器 / 再沸器负荷(实测 2026-11-14:1 个塔一对,单位 cal/sec,冷凝为负)
BLOCK_TOWER_DUTY_FIELDS = (("cond_duty_kw", ("COND_DUTY",)), ("reb_duty_kw", ("REB_DUTY",)))

# 泵块上的标量结果(输出键, Aspen 字段, 量纲)。单位认不出来时 head_m / rho_kgm3
# 会是 None —— 所以 unit_gaps 要拿这张表一起查,别让它静默变空。
PUMP_BLOCK_FIELDS = (
    ("head_m", "HEAD_CAL", "length"),
    ("flow_m3h", "VFLOW", "volume_flow"),
    ("dp_bar", "IN_PRES", "pressure"),
    ("rho_kgm3", "RHO_LIQ", "molar_density"),
)

RUN_STATUS_FIELDS = (
    "RSTAT",
    "CVSTAT",
    "CSSTAT",
    "UOSSTAT",
    "PPSTAT",
    "SENSSTAT",
    "ITSTAT",
    "PER_ERROR",
)

Progress = Callable[[int, int, str], None]
PhaseHook = Callable[[str], None]


# ---------------------------------------------------------------- 底层取值


def _unit_of(node) -> str:
    """UnitString 有时是属性、有时是方法,两种都要兼容。"""
    if node is None:
        return ""
    try:
        u = node.UnitString
        return str(u() if callable(u) else u)
    except Exception:
        return ""


def fetch(session, path: str) -> tuple[object, str]:
    """返回 (值, 单位);节点不存在返回 (None, '')。"""
    node = session.find(path)
    if node is None:
        return None, ""
    try:
        value = node.Value
    except Exception:
        value = None
    return value, _unit_of(node)


def fetch_converted(session, path: str, quantity: str):
    """取值并按量纲换算;单位不认识时返回 None(宁缺勿错)。"""
    value, unit = fetch(session, path)
    if value is None:
        return None, None
    return units.convert(quantity, value, unit), unit


def child_names(node) -> list[str]:
    if node is None:
        return []
    out = []
    try:
        els = node.Elements
        for i in range(els.Count):
            try:
                out.append(str(els.Item(i).Name))
            except Exception:
                pass
    except Exception:
        pass
    return out


# ---------------------------------------------------------------- 收敛状态


def read_convergence(session, blocks: list[dict] | None = None) -> dict:
    """读取运行状态(Aspen 的 Run-Status 页)、撕裂流误差、模块级状态。

    注意:Run-Status 里**没有** ERRTXT 节点(Aspen 把提示文本写在 .sum 文件里),
    真正有用的错误信息在模块的 `Output\\BLKMSG`。所以这里必须结合 blocks 才能给结论。
    """
    base = r"\Data\Results Summary\Run-Status\Output"

    codes = {}
    for key in RUN_STATUS_FIELDS:
        value, _ = fetch(session, f"{base}\\{key}")
        codes[key] = value

    errtxt, _ = fetch(session, f"{base}\\ERRTXT")  # 实测 V15 没有这个节点,读不到就是 None
    run = {}
    for key in ("RUNID", "ITDATE", "USER", "VERNO", "MACHINE", "NODENAME"):
        value, _ = fetch(session, f"{base}\\{key}")
        run[key] = value

    tears = _read_tears(session)
    verdict = judge(codes, errtxt, tears, blocks)

    return {
        "codes": codes,
        "errtxt": str(errtxt) if errtxt else "",
        "run": run,
        "tears": tears,
        **verdict,
    }


def _read_tears(session) -> list[dict]:
    """撕裂流误差表(按编号展开的数组)。"""
    base = r"\Data\Results Summary\Conv-Sum\TEAR-SUMMARY\Output"
    ids = child_names(session.find(f"{base}\\STREAMID"))
    out = []
    for i in ids:
        stream, _ = fetch(session, f"{base}\\STREAMID\\{i}")
        var, _ = fetch(session, f"{base}\\VARID\\{i}")
        err, _ = fetch(session, f"{base}\\ERR\\{i}")
        tol, _ = fetch(session, f"{base}\\ERR_TOL\\{i}")
        out.append({"stream": stream, "variable": var, "error": err, "tolerance": tol})
    return out


def judge(codes: dict, errtxt, tears: list[dict], blocks: list[dict] | None = None) -> dict:
    """根据状态码 + 模块级 BLKSTAT/BLKMSG + 撕裂流误差,判定这次运行能不能用。

    实测经验(2026-10-31 起,2026-11-01 修正):
      * 正常收敛: RSTAT=0 CVSTAT=0 UOSSTAT=0 PER_ERROR=0,但 CSSTAT/PPSTAT 可能是 2 —— 2 不代表失败
      * 模块状态 BLKSTAT:0=正常、1=错误、2=告警;错误原文在 `Output\\BLKMSG`
      * 有模块报错时 CVSTAT/UOSSTAT 会变成 1,但**撕裂流误差可能依然很小**,
        所以"撕裂流收敛"不等于"整条流程可用",必须看模块级状态

    **UOSSTAT / PER_ERROR 不能单独当作"错误"**(2026-11-01 实测修正):
    读入一个样本模型,7 个模块只有 status=2 的告警(相稳定性检查)、**没有一个 status=1**,
    但 UOSSTAT=1、PER_ERROR=1 —— 旧规则据此判成"有错误",横幅直接说"不建议用它算收率",
    这是误报。对照之前那个真出错的模型(T0202/T0205 是 status=1),这两组状态码**都是 1**,
    说明 UOSSTAT/PER_ERROR 只表示"有东西非零",区分不了告警和错误。

    所以现在分两档:
      * **硬错误**(判 error):模块 status=1、CVSTAT 非 0(收敛块自己出错)、撕裂流超容差
      * **软信号**(最多判 warning):UOSSTAT / PER_ERROR / RSTAT 非 0、模块 status=2
    """
    hard: list[str] = []  # 真·错误
    soft: list[str] = []  # 值得提示,但数据仍可用

    text = str(errtxt or "")
    if "completed with errors" in text:
        hard.append("Aspen 报告有模块/收敛块报错")

    # CVSTAT = 收敛块状态:它非 0 才是真出错(CVSTAT=1 时 .sum 里会出现 $OLVER 报错)
    if codes.get("CVSTAT") not in (0, None):
        hard.append(f"CVSTAT={codes.get('CVSTAT')}(收敛块出错)")

    block_errors, block_warnings = [], []
    for b in blocks or []:
        status = b.get("status")
        if status == 1:
            block_errors.append(b)
        elif status == 2:
            block_warnings.append(b)

    for b in block_errors:
        hard.append(f"{b['name']} 报错:{b.get('message') or '未知原因'}")
    for b in block_warnings:
        soft.append(f"{b['name']} 告警:{b.get('message') or '未知原因'}")

    # 有模块状态非零,却一个都没定位到 —— 这种"有情况但没细节"才值得提示
    if codes.get("UOSSTAT") not in (0, None) and not block_warnings:
        soft.append(f"UOSSTAT={codes.get('UOSSTAT')} —— 有模块状态非零,但没读到具体是哪个模块")

    # 注意:RSTAT / PER_ERROR **只记录、不参与判定**。
    # 实测(2026-11-01):一个 CVSTAT=0、UOSSTAT=0、78 个模块全 status=0 的样本模型,
    # PER_ERROR 仍然是 1;而真有模块报错的模型 PER_ERROR 也是 1 —— 完全没有区分度。

    # 撕裂流:只作提示,**不判 error**。
    # 实测(2026-11-01,某 128 流股样本):
    # T3 的 INFO-VAR 误差 1.656 > 容差 0.0393,而 Aspen 控制面板只报
    # "The following Unit Operation blocks were completed with warnings: M0302 E0204 R0301",
    # CVSTAT=0 —— **Aspen 自己不认为这条回路没收敛**。
    # 原因大概率是 ERR/ERR_TOL 的可比性随变量类型变化(INFO-VAR 这种"信息变量"尤其),
    # 所以只能列出原始数值让人自己判断,不能替 Aspen 下结论。
    for tear in tears:
        err, tol = tear.get("error"), tear.get("tolerance")
        if isinstance(err, (int, float)) and tol and err > tol:
            soft.append(
                f"撕裂流 {tear.get('stream')}({tear.get('variable')})误差 {err} > 容差 {tol}"
                " —— Aspen 控制面板没有报错,请自行核对这条回路的收敛设置"
            )

    reasons = hard + soft
    if hard:
        severity = "error"
    elif reasons:
        severity = "warning"
    else:
        severity = "ok"

    return {
        "severity": severity,  # ok / warning / error
        # 有告警的数据仍然可用(只是引用时要注明),所以 converged 只排除 error。
        # 名字沿用 converged(库里已有列),语义是"能不能拿去分析"。
        "converged": severity != "error",
        "reasons": reasons,
        "block_errors": [b["name"] for b in block_errors],
        "block_warnings": [b["name"] for b in block_warnings],
    }


# ---------------------------------------------------------------- 流股


def stream_type(session, sid: str) -> str:
    """Aspen 流股节点的可读类型(实测属性 6):MATERIAL / HEAT / WORK。

    用 `AttributeValue(6)` —— 与设备 `AttributeValue(6)` 拿到 Heater / Pump 是
    同一个属性。读不到就返回空串(不猜),由下游 `pipe.is_material_stream()` 决定
    怎么处理。只读,不改模型(§19.1)。
    """
    node = session.find(rf"\Data\Streams\{sid}")
    if node is None:
        return ""
    try:
        if node.HasAttribute(6):
            return str(node.AttributeValue(6) or "").strip().upper()
    except Exception:
        pass
    return ""


def read_streams(
    session, progress: Progress | None = None, include_composition: bool = False
) -> list[dict]:
    ids = child_names(session.find(r"\Data\Streams"))
    total = len(ids)
    out: list[dict] = []
    for n, sid in enumerate(ids, 1):
        base = rf"\Data\Streams\{sid}\Output"
        rec: dict = {"name": sid, "composition": None, "stream_type": stream_type(session, sid)}
        raw = {}
        for key, field, quantity in STREAM_FIELDS:
            value, unit = fetch(session, rf"{base}\{field}")
            rec[key] = units.convert(quantity, value, unit)
            raw[field] = {"value": value, "unit": unit}

        # 焓:HMX 是目录,值在 HMX\MIXED,所以统一走 _enthalpy_leaf 解析到叶子
        for key, field, quantity in ENTHALPY_FIELDS:
            value, unit, leaf = _enthalpy_leaf(session, base, field)
            rec[key] = units.convert(quantity, value, unit)
            if value is not None:
                raw[leaf] = {"value": value, "unit": unit}
        # 没有 HMX_FLOW、但有质量焓时,用 m·h 现算一个能量流(kW),让 ΔH 口径统一
        if rec.get("enthalpy_flow_kw") is None:
            rec["enthalpy_flow_kw"] = _flow_kw_from_mass(
                rec.get("enthalpy_kjkg"), rec.get("mass_flow_kgh")
            )

        # 上下游:连接关系的通用来源(设备侧 IN_STRMID 常常不存在)
        upstream, _ = fetch(session, rf"{base}\SOURCE")
        downstream, _ = fetch(session, rf"{base}\DESTINATION")
        rec["source"] = str(upstream).strip() if upstream not in (None, "") else ""
        rec["destination"] = str(downstream).strip() if downstream not in (None, "") else ""

        rec["raw"] = raw
        if include_composition:
            rec["composition"] = read_composition(session, sid)
        out.append(rec)
        if progress:
            progress(n, total, sid)
    return out


def _enthalpy_leaf(session, base: str, field: str) -> tuple[object, str, str]:
    """读一个焓字段,并把目录解析到叶子(HMX → HMX\\MIXED)。

    实测:直接读 `HMX` 拿到的是 `1` 这种标志位,真正的值(和单位)在 `HMX\\MIXED`。

    Returns:
        (值, 单位, 叶子路径后缀);读不到时 (None, "", field)。
    """
    node = session.find(rf"{base}\{field}")
    if node is None:
        return None, "", field
    children = child_names(node)
    if not children:
        return (*fetch(session, rf"{base}\{field}"), field)
    child = "MIXED" if "MIXED" in children else (children[0] if len(children) == 1 else None)
    if child is None:  # 分相目录(LIQ/VAP 多个子节点),没有"混合"值,不猜
        return None, "", field
    leaf = f"{field}\\{child}"
    return (*fetch(session, rf"{base}\{leaf}"), leaf)


def _flow_kw_from_mass(enthalpy_kjkg, mass_flow_kgh):
    """质量焓(kJ/kg)× 质量流量(kg/h)→ kW。"""
    if enthalpy_kjkg is None or mass_flow_kgh is None:
        return None
    return enthalpy_kjkg * mass_flow_kgh / 3600.0


def _looks_index(text: str) -> bool:
    return bool(re.fullmatch(r"\d+(\.\d+)?", str(text or "").strip()))


def element_pairs(session, path: str) -> list[tuple[str, object]]:
    """读数组节点的 (元素名, 元素值)。节点不存在或不是数组返回 []。"""
    node = session.find(path)
    if node is None:
        return []
    pairs = []
    try:
        els = node.Elements
        for i in range(int(els.Count)):
            try:
                el = els.Item(i)
            except Exception:
                continue
            try:
                name = str(el.Name)
            except Exception:
                name = ""
            try:
                value = el.Value
            except Exception:
                value = None
            pairs.append((name, value))
    except Exception:
        return []
    return pairs


# ---------------------------------------------------------------- 连接关系


def read_connections(session, streams: list[dict], blocks: list[dict] | None = None) -> list[dict]:
    """读"设备 ↔ 流股"的连接关系:一行 = (设备, 方向 in/out, 流股)。

    为什么不能只用 IN_STRMID
    -----------------------
    实测(2026-11-01,见 data/probe_topology.txt):67 台设备里**只有 8 台塔**有
    `Output\\IN_STRMID`,其余 59 台根本没有这个字段。真正通用的来源是流股侧的
    `\\Data\\Streams\\<流>\\Output\\SOURCE / DESTINATION`(值是块名,94/98 与 89/98 有值)。

    所以按三级来源合并,同一 (设备, 方向, 流股) 只留一行,并记下来自哪里:
      1. source="stream"   —— 流股 SOURCE / DESTINATION(主来源,最通用)
      2. source="strmid"   —— 设备 IN_STRMID / OUT_STRMID(塔上有,用它与流股侧互校)
      3. source="hx"       —— HeatX 分侧字段(Input FCOLD/FHOT,Output COLDIN/COLDOUT/HOTIN/HOTOUT)
    塔的 `Input\\FEED_STAGE`(Name=流股名、Value=板号)合并成行里的 stage。
    """
    known = {str(s["name"]).lower(): s["name"] for s in streams}
    rows: list[dict] = []
    index: dict[tuple[str, str, str], dict] = {}

    def add(
        block,
        direction: str,
        stream,
        *,
        side: str = "",
        port: str = "",
        stage=None,
        source: str = "stream",
    ) -> None:
        block = str(block or "").strip()
        stream = str(stream or "").strip()
        if not block or not stream:
            return
        key = (block, direction, stream)
        row = index.get(key)
        if row is None:
            row = {
                "block": block,
                "direction": direction,
                "stream": stream,
                "side": "",
                "port": "",
                "stage": None,
                "source": source,
                "seq": 0,
            }
            index[key] = row
            rows.append(row)
        if side and not row["side"]:
            row["side"] = side
        if port and not row["port"]:
            row["port"] = str(port)
        if stage is not None and row["stage"] is None:
            row["stage"] = stage

    # ---- 1) 流股侧 SOURCE / DESTINATION(通用来源)
    for stream in streams:
        sid = stream["name"]
        upstream = (stream.get("source") or "").strip()
        downstream = (stream.get("destination") or "").strip()
        if downstream:
            add(downstream, "in", sid, source="stream")
        if upstream:
            add(upstream, "out", sid, source="stream")

    block_names = [b["name"] for b in (blocks or [])]
    if not block_names:
        block_names = child_names(session.find(r"\Data\Blocks"))

    # ---- 2) 设备 IN_STRMID / OUT_STRMID(存在的设备合并进来)
    for bid in block_names:
        base = rf"\Data\Blocks\{bid}\Output"
        for direction, field in (("in", "IN_STRMID"), ("out", "OUT_STRMID")):
            for port, value in element_pairs(session, rf"{base}\{field}"):
                text = str(value or "").strip()
                stream = known.get(text.lower()) or known.get(port.strip().lower())
                if not stream:
                    continue
                add(
                    bid, direction, stream, port=port if _looks_index(port) else "", source="strmid"
                )

    # ---- 3) HeatX 分侧字段 + 塔进料板号
    for bid in block_names:
        base = rf"\Data\Blocks\{bid}"
        for direction, side, paths in (
            ("in", "cold", ("Output\\COLDIN", "Input\\FCOLD")),
            ("out", "cold", ("Output\\COLDOUT", "Input\\FCOLD")),
            ("in", "hot", ("Output\\HOTIN", "Input\\FHOT")),
            ("out", "hot", ("Output\\HOTOUT", "Input\\FHOT")),
        ):
            for path in paths:
                value, _unit = fetch(session, rf"{base}\{path}")
                stream = known.get(str(value or "").strip().lower())
                if stream:
                    add(bid, direction, stream, side=side, source="hx")
                    break
        for stream_name, stage in element_pairs(session, rf"{base}\Input\FEED_STAGE"):
            target = known.get(str(stream_name).strip().lower())
            if not target:
                continue
            try:
                stage_no = int(float(stage))
            except (TypeError, ValueError):
                continue
            add(bid, "in", target, stage=stage_no, source="feed_stage")

    for i, row in enumerate(rows):
        row["seq"] = i
    return rows


def read_composition(session, stream: str) -> list[dict]:
    """液相 X / 气相 Y 摩尔分数 + 组分质量流量(按组分展开)。

    质量流量来自 `Output` 下的 `MASSFLOW3/<组分>`(kg/hr,实测见
    docs/aspen-field-map.md §4.2)。注意别踩同名的标志位:`MASSFRAC` /
    `MOLEFRAC` 目录下只有 `MIXED` 一个子节点、值恒为 1,那个不是组成。

    取不到就留空(None),不补 0 —— 物料平衡表里「没读到」与「确实是 0」
    必须能分开,否则表会好看但错。
    """
    base = rf"\Data\Streams\{stream}\Output"
    comps = child_names(session.find(f"{base}\\X")) or child_names(session.find(f"{base}\\Y"))
    rows = []
    for comp in comps:
        x, _ = fetch(session, f"{base}\\X\\{comp}")
        y, _ = fetch(session, f"{base}\\Y\\{comp}")
        mass, _ = fetch(session, f"{base}\\MASSFLOW3\\{comp}")
        rows.append({"component": comp, "x_liq": x, "y_vap": y, "mass_flow_kgh": mass})
    return rows


# 组分属性挂在哪个父节点下:实测(2026-11-15,case49)`\Data\Components` 的直接子节点是
# Aspen 的**分组**(Assay/Blend、Attr-Comps、Comp-Lists、Henry-Comps、Pseudocomponents …),
# 不是组分本身。所以按候选父路径逐个试,哪个能 find 到 `<父>\<组分>` 就用哪个,都不中就留空。
_COMPONENT_PARENTS = (
    r"\Data\Components\Attr-Comps",
    r"\Data\Components\Comp-Lists",
    r"\Data\Components\Pseudocomponents",
    r"\Data\Components\Input",
    r"\Data\Components\Comp-Groups",
    r"\Data\Components",
)

# 字段名比较前统一成"小写、去掉空格/下划线/连字符/斜杠",所以下面写成哪种写法都能命中
_CAS_FIELDS = {"cas", "casno", "casnumber", "casnum", "casregistrynumber"}
_DBNAME_FIELDS = {"dbname1", "dbname", "databankname"}


def _squash(text: str) -> str:
    return re.sub(r"[\s_\-/]", "", str(text or "")).lower()


def _find_component_base(session, comp: str) -> str:
    """找一个能 find 到 `<父>\\<组分>` 的父路径;找不到返回空串。"""
    for parent in _COMPONENT_PARENTS:
        base = rf"{parent}\{comp}"
        if session.find(base) is not None:
            return base
    return ""


def _leaf_fields(session, base: str, depth: int = 2) -> list[tuple[str, str]]:
    """枚举 base 下最多两层的叶子,返回 [(字段名, 完整路径)]。

    允许两层是因为 CAS 有可能挂在 `...\\<组分>\\Alias\\CAS` 这种子目录下。
    """
    out = []
    for name in child_names(session.find(base)):
        path = rf"{base}\{name}"
        kids = child_names(session.find(path))
        if kids and depth > 1:
            out.extend(_leaf_fields(session, path, depth - 1))
        else:
            out.append((name, path))
    return out


def _meta_from_model_file(model_path, comps: list[str]) -> list[dict]:
    """离线兜底:直接解析模型文件里的 COMPONENTS MAIN + DSET CASN。

    Aspen 的 COM 树里 CAS 还没定位到(见 docs/aspen-field-map.md §3.1),而模型文件里
    这份信息是实测存在的,所以"COM 读不到就翻文件"。两条路都失败时返回空列表,
    调用方保持 cas=None,页面按约定只显示 Aspen 原名 —— 不猜。
    """
    try:
        from . import bkp_components

        parsed = {row["component"]: row for row in bkp_components.parse_model_file(model_path)}
    except Exception:
        return []
    if not parsed:
        return []
    return [
        {
            "component": comp,
            "cas": (parsed.get(comp) or {}).get("cas"),
            "dbname": (parsed.get(comp) or {}).get("dbname"),
        }
        for comp in comps
    ]


def read_component_meta(session, comps: list[str]) -> list[dict]:
    """读组分字典:CAS 号 + Aspen 数据库名。

    组分名从流股的 `Output\\X` 子节点来(那才是模型里定义的组分 ID)。
    **不能拿 `\\Data\\Components` 的子节点当组分名** —— 实测那一层是分组名,
    直接照抄会将 14 个分组写入组分字典(2026-11-15 已确认)。

    字段名与父节点都还没有唯一实测答案,所以走"候选父路径 + 两层叶子名匹配":
    名字规范化后等于 cas / casno / casnumber… 的当 CAS,等于 dbname1 的当数据库名。
    匹配不到就把 cas 留空 —— 猜一个 CAS 比没有更坏,页面会按"没识别"只显示 Aspen 原名。
    CAS 允许来自 "CAS 64-19-7" 这种带前缀的字符串(见 component_names.extract_cas)。

    COM 调用约 1 + 4 次/组分,30 个组分约 0.5 s,相对读全流程的 9 s 可忽略。
    """
    if not comps:
        return []
    out = []
    for comp in comps:
        base = _find_component_base(session, comp)
        cas = ""
        dbname = ""
        if base:
            for field, path in _leaf_fields(session, base):
                key = _squash(field)
                if not cas and key in _CAS_FIELDS:
                    raw, _ = fetch(session, path)
                    cas = names.clean_cas(raw)
                elif not dbname and key in _DBNAME_FIELDS:
                    raw, _ = fetch(session, path)
                    dbname = str(raw or "").strip().strip('"')
        out.append({"component": comp, "cas": cas or None, "dbname": dbname or None})

    # COM 一路一个 CAS 都没拿到时,退回解析模型文件(实测 .bkp 里有 CASN 列表)
    if out and not any(row["cas"] for row in out):
        fallback = _meta_from_model_file(getattr(session, "model_path", ""), comps)
        if fallback:
            by_name = {row["component"]: row for row in fallback}
            out = [
                {
                    "component": row["component"],
                    "cas": row["cas"] or (by_name.get(row["component"]) or {}).get("cas"),
                    "dbname": row["dbname"] or (by_name.get(row["component"]) or {}).get("dbname"),
                }
                for row in out
            ]
    return out


# ---------------------------------------------------------------- 设备


def read_blocks(session, progress: Progress | None = None) -> list[dict]:
    nodes = []
    root = session.find(r"\Data\Blocks")
    if root is not None:
        try:
            els = root.Elements
            for i in range(els.Count):
                nodes.append(els.Item(i))
        except Exception:
            pass

    total = len(nodes)
    out = []
    for n, node in enumerate(nodes, 1):
        try:
            bid = str(node.Name)
        except Exception:
            continue
        out.append(read_block(session, bid, node))
        if progress:
            progress(n, total, bid)
    return out


def read_block(session, bid: str, node=None) -> dict:
    base = rf"\Data\Blocks\{bid}"

    btype = None
    if node is not None:
        try:
            btype = str(node.AttributeValue(6))  # 6 = 可读类型名,如 'Heater'
        except Exception:
            btype = None

    rec: dict = {"name": bid, "type": btype, "raw": {}}

    # 热负荷 / 功率 / 面积:按候选字段取第一个有值的
    rec["duty_kw"] = _first_converted(session, base, BLOCK_DUTY_FIELDS, "power", rec["raw"])
    rec["power_kw"] = _first_converted(session, base, BLOCK_POWER_FIELDS, "power", rec["raw"])
    # 回退读的是电功率时,电机选档不能再除一次电机效率(否则重复折减)
    rec["power_source"] = (
        "BRAKE_POWER"
        if "BRAKE_POWER" in rec["raw"]
        else ("ELEC_POWER" if "ELEC_POWER" in rec["raw"] else None)
    )
    rec["area_m2"] = _first_converted(session, base, BLOCK_AREA_FIELDS, "area", rec["raw"])
    # 塔没有单一 qcalc:冷凝器 / 再沸器各一块负荷(冷凝为负值,原样保留)
    for key, fields in BLOCK_TOWER_DUTY_FIELDS:
        rec[key] = _first_converted(session, base, fields, "power", rec["raw"])

    # 换热器特有线量:只有 HeatX 有;其它设备留 None(不是 0)
    for key, _field, _quantity in HEATX_BLOCK_FIELDS:
        rec[key] = None
    if btype in HEATX_BLOCK_TYPES:
        for key, field, quantity in HEATX_BLOCK_FIELDS:
            rec[key] = _first_converted(session, base, (field,), quantity, rec["raw"])

    # Heater 引用的公用工程名(文本)。空字符串归一成 None,免得下游把 '' 当可用
    rec["util_id"] = None
    if btype in UTILITY_BLOCK_TYPES:
        value, _ = fetch(session, rf"{base}\Input\UTILITY_ID")
        if isinstance(value, str) and value.strip():
            rec["util_id"] = value.strip()

    # 理论级数
    nstage, _ = fetch(session, rf"{base}\Input\NSTAGE")
    rec["nstage"] = int(nstage) if isinstance(nstage, (int, float)) else None

    # 顶/底温度:塔是数组(B_TEMP\1 ... B_TEMP\n),其它设备是标量
    btemp = session.find(rf"{base}\Output\B_TEMP")
    stages = child_names(btemp)
    if stages:
        top, _ = fetch_converted(session, rf"{base}\Output\B_TEMP\{stages[0]}", "temperature")
        bottom, _ = fetch_converted(session, rf"{base}\Output\B_TEMP\{stages[-1]}", "temperature")
        rec["top_temp_c"], rec["bottom_temp_c"] = top, bottom
    elif btemp is not None:
        top, _ = fetch_converted(session, rf"{base}\Output\B_TEMP", "temperature")
        rec["top_temp_c"], rec["bottom_temp_c"] = top, None
    else:
        rec["top_temp_c"] = rec["bottom_temp_c"] = None

    # 模块自身状态(0=正常,1=错误,2=告警)与提示原文
    rec["status"], _ = fetch(session, rf"{base}\Output\BLKSTAT")
    rec["message"], _ = fetch(session, rf"{base}\Output\BLKMSG")
    return rec


UTILITY_ROOT = r"\Data\Utilities"
# 公用工程侧温度/流量(Output 标量)。UTL_DUTY 是标志位(实测读回 1 cal/sec),禁止参与计算。
UTILITY_FIELDS = (
    ("t_in_c", "UTL_IN_TEMP", "temperature"),
    ("t_out_c", "UTL_OUT_TEMP", "temperature"),
    ("t_bubble_c", "UTL_B_TEMP", "temperature"),
    ("mass_flow_kgh", "UTL_TRATE", "mass_flow"),
    # 单位质量焓(实测 V15 给 cal/gm = kcal/kg)。有它才能反推显热 cp、
    # 取冷凝潜热 —— 公用工程没有物料流股,这三项是唯一的物性线索。
    ("enth_in_kjkg", "UTL_ENTH_IN", "enthalpy"),
    ("enth_out_kjkg", "UTL_ENTH_OUT", "enthalpy"),
)
# 公用工程类型代码的候选位置(不同版本落点不一致)
UTILITY_TYPE_PATHS = (
    r"Output\UTILITY_TYPE",
    r"Input\UTILITY_TYPE",
    r"Input\UTL_TYPE",
)
# 温度差小于这个值就当等温(℃)。饱和蒸汽冷凝、制冷剂蒸发都落在这里。
UTILITY_ISOTHERMAL_DT = 1.0


def read_utilities(session) -> dict:
    r"""读 \Data\Utilities 下的全部公用工程,返回 {名字: 记录}。

    只读,不推算:没有温度的(实测 LS / HS)就留 None,由预设或手填补足并标来源。
    记录字段:
        name / type / t_in_c / t_out_c / t_bubble_c / mass_flow_kgh
        enth_in_kjkg / enth_out_kjkg(单位质量焓,公用工程侧唯一的物性线索)
        isothermal(两侧温度都读到且差 <= 1 ℃)
        fluid(steam / water / electricity / fuel / air / unknown)
    """
    root = session.find(UTILITY_ROOT)
    if root is None:
        return {}
    out = {}
    for name in child_names(root):
        base = f"{UTILITY_ROOT}\\{name}"
        rec = {"name": name, "type": None, "isothermal": False, "fluid": "unknown"}
        for key, field, quantity in UTILITY_FIELDS:
            rec[key], _ = fetch_converted(session, f"{base}\\Output\\{field}", quantity)
        for path in UTILITY_TYPE_PATHS:
            value, _ = fetch(session, f"{base}\\{path}")
            if isinstance(value, str) and value.strip():
                rec["type"] = value.strip()
                break
        rec["fluid"] = _utility_fluid(rec["type"], name)
        rec["isothermal"] = (
            rec["t_in_c"] is not None
            and rec["t_out_c"] is not None
            and abs(rec["t_in_c"] - rec["t_out_c"]) <= UTILITY_ISOTHERMAL_DT
        )
        out[name] = rec
    return out


def _utility_fluid(type_code: str | None, name: str) -> str:
    """把公用工程类型代码归一成粗分类,只为选口径用,不参与热力计算。"""
    text = f"{type_code or ''} {name}".upper()
    if (
        "STEAM" in text
        or text.startswith("MS ")
        or text.startswith("LS ")
        or text.startswith("HS ")
    ):
        return "steam"
    if "WATER" in text:
        return "water"
    if "ELEC" in text:
        return "electricity"
    if "FUEL" in text:
        return "fuel"
    if "AIR" in text:
        return "air"
    return "unknown"


def enrich_heat_utilities(blocks: list[dict], utilities: dict) -> None:
    """把 Heater / HeaterX 引用的公用工程温度挂到块上,顺便标来源与相态。

    utility_source:
        aspen    —— 公用工程节点上读到了进出口温度
        missing  —— 引用了公用工程但温度读不到(实测 LS / HS),要靠预设/手填
        undefined —— 设备没有 UTILITY_ID(实测 B3 / E0403),连引用都没有
    """
    for block in blocks:
        block.setdefault("util_type", None)
        block.setdefault("util_medium", None)
        block.setdefault("util_t_in_c", None)
        block.setdefault("util_t_out_c", None)
        block.setdefault("util_isothermal", None)
        block.setdefault("util_source", None)
        block.setdefault("util_enth_in_kjkg", None)
        block.setdefault("util_enth_out_kjkg", None)
        block.setdefault("util_mass_flow_kgh", None)
        if block.get("type") not in UTILITY_BLOCK_TYPES:
            continue
        uid = block.get("util_id")
        if not uid:
            block["util_source"] = "undefined"
            continue
        util = utilities.get(uid)
        if util is None:
            block["util_source"] = "missing"
            continue
        block["util_type"] = util.get("fluid")
        block["util_medium"] = util.get("type")  # Aspen 原始类型码:STEAM / WATER / ...
        block["util_t_in_c"] = util.get("t_in_c")
        block["util_t_out_c"] = util.get("t_out_c")
        block["util_enth_in_kjkg"] = util.get("enth_in_kjkg")
        block["util_enth_out_kjkg"] = util.get("enth_out_kjkg")
        block["util_mass_flow_kgh"] = util.get("mass_flow_kgh")
        block["util_isothermal"] = (
            bool(util.get("isothermal")) if util.get("t_in_c") is not None else None
        )
        block["util_source"] = (
            "aspen"
            if util.get("t_in_c") is not None and util.get("t_out_c") is not None
            else "missing"
        )


def _first_converted(session, base: str, fields, quantity: str, raw: dict):
    for field in fields:
        value, unit = fetch(session, f"{base}\\Output\\{field}")
        if value is None:
            continue
        node = session.find(f"{base}\\Output\\{field}")
        if child_names(node):  # 数组节点(如塔的 DUTY\1..n),不是标量
            continue
        raw[field] = {"value": value, "unit": unit}
        converted = units.convert(quantity, value, unit)
        if converted is not None:
            return converted
    return None


# ---------------------------------------------------------------- 塔板剖面


def read_stage_duty_ends(session, blocks: list[dict] | None = None) -> dict[str, list[dict]]:
    """只读塔的首级与末级 duty —— 给焓平衡做塔的对照值,不做完整剖面。

    为什么不直接读完整剖面:剖面是每级 5 次调用,93 座塔要两千多次;而焓平衡
    只用到**首级(冷凝器)+ 末级(再沸器)**,每座塔 1 次 find + 2 次取值就够。
    实测 93 座塔的中间级 duty 全为 0,所以这个口径不丢项。
    """
    out: dict[str, list[dict]] = {}
    for col in [b for b in (blocks or []) if b.get("type") in ("RadFrac", "Absorber", "Extract")]:
        base = rf"\Data\Blocks\{col['name']}\Output"
        names = child_names(session.find(rf"{base}\DUTY"))
        if not names:
            continue
        rows = []
        for stage in (names[0], names[-1]) if len(names) > 1 else (names[0],):
            value, unit = fetch(session, rf"{base}\DUTY\{stage}")
            rows.append(
                {
                    "stage": int(stage) if stage.isdigit() else stage,
                    "duty_kw": units.convert("power", value, unit),
                }
            )
        out[col["name"]] = rows
    return out


def read_column_profiles(session, blocks: list[dict] | None = None) -> list[dict]:
    """读所有塔类的逐板剖面(二期功能,数据量很小)。

    路径:`\\Data\\Blocks\\<塔>\\Output\\{B_TEMP,B_PRES,LIQ_FLOW,VAP_FLOW,DUTY}\\<级>`
    """
    columns = [b for b in (blocks or []) if b.get("type") in ("RadFrac", "Absorber")]
    out = []
    for col in columns:
        bid = col["name"]
        base = rf"\Data\Blocks\{bid}\Output"
        stages = child_names(session.find(rf"{base}\B_TEMP"))
        if not stages:
            continue
        rows = []
        for st in stages:
            row = {"stage": int(st) if st.isdigit() else st}
            for key, field, quantity in (
                ("temperature_c", "B_TEMP", "temperature"),
                ("pressure_bar", "B_PRES", "pressure"),
                ("liq_flow", "LIQ_FLOW", None),
                ("vap_flow", "VAP_FLOW", None),
                ("duty_kw", "DUTY", "power"),
            ):
                value, unit = fetch(session, rf"{base}\{field}\{st}")
                if quantity:
                    row[key] = units.convert(quantity, value, unit)
                    row[key + "_unit"] = unit
                else:
                    try:
                        row[key] = float(value) if value is not None else None
                    except (TypeError, ValueError):
                        row[key] = None
                    row[key + "_unit"] = unit
            rows.append(row)
        out.append({"block": bid, "type": col.get("type"), "stages": rows})
    return out


# ---------------------------------------------------------------- 结果完整性

# 流股上"有结果才会有值"的字段
STREAM_VALUE_KEYS = (
    "temperature_c",
    "pressure_bar",
    "mass_flow_kgh",
    "mole_flow_kmolh",
    "vap_frac",
    "vol_flow_m3h",
)

# 低于这个覆盖率就当"模型没有结果"(实测未运行的模型是 0%)
EMPTY_COVERAGE = 0.1


def value_coverage(streams: list[dict]) -> float:
    """流股数值的填空率:0 = 一条值都没有(模型没跑过)。"""
    total = len(streams) * len(STREAM_VALUE_KEYS)
    if not total:
        return 1.0
    filled = sum(1 for s in streams for k in STREAM_VALUE_KEYS if s.get(k) is not None)
    return filled / total


def mark_empty(convergence: dict, coverage: float, run_id=None) -> dict:
    """没 Run 过的模型:单独判成 "empty",不能给绿勾。

    2026-11-01 实测:打开一个从没 Run 过的 .bkp 直接读 ——
    Run-Status 的 8 个状态码全 None、run_id 拿不到、630 个流股字段 **0% 有值**,
    但旧逻辑是"没有信号 = 没有问题",于是判成 ok / 可用于定量分析:
    一张全空的表配一个"收敛"的绿勾,比报错更误导人。
    """
    if convergence.get("severity") == "error":
        return convergence  # 已经有硬错误,不用再叠一层
    if coverage >= EMPTY_COVERAGE:
        return convergence

    hint = "Run-Status 为空" if not str(run_id or "").strip() else "Run-Status 有值但数值读不到"
    convergence["severity"] = "empty"
    convergence["converged"] = False
    convergence["reasons"] = [
        f"模型没有结果(流股数值只有 {coverage:.0%} 可读,{hint})"
        " —— 请先在 Aspen 里 Run 一次,再重新读取"
    ] + list(convergence.get("reasons") or [])
    return convergence


# ---------------------------------------------------------------- 单位诊断


def unit_gaps(streams: list[dict], blocks: list[dict]) -> dict:
    """统计"有原始值、但单位不认识导致换算不出来"的字段。

    为什么单独统计:老模型的单位集未必是 `METCBAR`(可能是 ENG:℉ / psia / lb·h⁻¹ / Btu·h⁻¹)。
    `units.convert` 遇到不认识的单位一律返回 None(宁缺勿错),表格上就是一列 `—`。
    用户看到大片空值时,必须能分清是"模型没结果"还是"工具不认识这个单位" ——
    这两件事的处置完全不同。
    """
    gaps: list[dict] = []

    for s in streams:
        raw = s.get("raw") or {}
        for key, field, _quantity in STREAM_FIELDS:
            item = raw.get(field)
            if item and item.get("value") is not None and s.get(key) is None:
                gaps.append(
                    {
                        "scope": "stream",
                        "name": s["name"],
                        "field": field,
                        "unit": item.get("unit") or "",
                    }
                )
        # 焓的原始键是叶子路径(如 HMX\MIXED),所以按前缀找
        for key, field, _quantity in ENTHALPY_FIELDS:
            if s.get(key) is not None:
                continue
            for raw_key, item in raw.items():
                if raw_key == field or raw_key.startswith(field + "\\"):
                    if item and item.get("value") is not None:
                        gaps.append(
                            {
                                "scope": "stream",
                                "name": s["name"],
                                "field": raw_key,
                                "unit": item.get("unit") or "",
                            }
                        )
                    break

    for b in blocks:
        raw = b.get("raw") or {}
        for key, fields in (
            ("duty_kw", BLOCK_DUTY_FIELDS),
            ("power_kw", BLOCK_POWER_FIELDS),
            ("area_m2", BLOCK_AREA_FIELDS),
            # 设计 U 换算失败原先不进缺口表 → 换热页"缺面积"但无提示。
            ("hx_u_design_wm2k", ("HX_UAVD",)),
        ):
            if b.get(key) is not None:
                continue
            for field in fields:
                item = raw.get(field)
                if item and item.get("value") is not None:
                    gaps.append(
                        {
                            "scope": "block",
                            "name": b["name"],
                            "field": field,
                            "unit": item.get("unit") or "",
                        }
                    )
                    break

        # 泵的标量字段同样要统计:单位集换了写法(meter → m-kgf/kg、kmol/cum → mol/cc)
        # 时,这里会把认不出的单位报出来,而不是让泵页静默变成一片「—」。
        if str(b.get("type") or "").strip().lower() == "pump":
            for key, field, _quantity in PUMP_BLOCK_FIELDS:
                if b.get(key) is not None:
                    continue
                item = raw.get(field)
                if item and item.get("value") is not None:
                    gaps.append(
                        {
                            "scope": "block",
                            "name": b["name"],
                            "field": field,
                            "unit": item.get("unit") or "",
                        }
                    )

    return {
        "count": len(gaps),
        "units": sorted({g["unit"] for g in gaps if g["unit"]}),
        "samples": gaps[:20],
    }


# ---------------------------------------------------------------- 泵参数

# 进口流股 p_v(蒸气压)的读取路径。同一属性在不同版本下**叶子层数不一样**:
#   * 2026-11-14(V12.1):`STRM_UPP\PBUB\MIXED\TOTAL`,泵进口流股都有值;
#   * 2026-11-18(V11):写成 `STRM_UPP\PBUB\MIXED\LIQUID`,泵进口流股都有值,
#     少了 TOTAL 这一层 —— 只按 TOTAL 取值会逐台返回 None(泵页 p_v 整列变空)。
# 所以容器路径也列进来,取值统一交给 `_lower_leaf` 按 TOTAL → MIXED → LIQUID 下钻,
# 两种布局都能读到,也不用为一个版本再加一条硬编码路径。
# ⚠️ 不要读 `Output\PL`:它是**目录节点**(值恒为 1,还带单位,极像读数);
#   真正的分压在 `PL\MIXED\LIQUID\<组分>`,没有混合物总压叶子 —— 下钻到组分名
#   时认不出,自动返回 None,不会把标志位当读数。
#   最后仍用 app/values.py 的 sanitize_pv_bar 挡住 0/负值。
PV_STREAM_PATHS = (
    r"STRM_UPP\PBUB\MIXED\TOTAL",
    r"PBUB\MIXED\TOTAL",
    r"STRM_UPP\PBUB\MIXED\LIQUID",  # V11 实测布局
    r"PBUB\MIXED\LIQUID",
    r"STRM_UPP\PBUB",
    r"PBUB",
    r"STRM_UPP\PL\MIXED\TOTAL",
)


def read_stream_vapor_pressure(session, stream_name: str):
    """进口流股的 p_v(bar)。读不到返回 None —— 绝不拿 0 或进口压力顶替。"""
    base = rf"\Data\Streams\{stream_name}\Output"
    for rel in PV_STREAM_PATHS:
        # 有子节点的是目录(PBUB / PL 的值恒为 1),按相下钻到真值叶子;
        # 钻不到叶子时 _lower_leaf 返回 (None, ""),自然跳到下一条候选路径。
        value, unit = _lower_leaf(session, rf"{base}\{rel}")
        if value is None:
            continue
        pv = sanitize_pv_bar(units.convert("pressure", value, unit))
        if pv is not None:
            return pv
    return None


# 进口流股粘度的候选路径。实测(2026-11-15):用户把 VISC 挂进物性集后,结果出现在
# **Output\STRM_UPP\VISC** —— 和 p_v 的 PBUB 同在一个 STRM_UPP 容器里(那是 Aspen
# 放"物性集结果"的地方)。第一版漏了 STRM_UPP 前缀,所以模型算出来了也读不到。
VISC_STREAM_PATHS = (
    # **首选 MUMX**:Aspen 里"混合物粘度"的属性名是 MUMX(VISC 只是纯组分方法名)。
    # 实测(2026-11-24,V15 全流程)真实结构是 `MUMX\MIXED\{VAPOR|LIQUID}` ——
    # 相态在 MIXED **后面**;液相流股给 LIQUID,气相流股给 VAPOR,另一支为空。
    r"STRM_UPP\MUMX\MIXED\TOTAL",
    r"STRM_UPP\MUMX\MIXED\VAPOR",
    r"STRM_UPP\MUMX\MIXED\LIQUID",
    r"STRM_UPP\MUMX\MIXED",
    r"STRM_UPP\MUMX",
    r"STRM_UPP\VISC\MIXED\TOTAL",
    r"STRM_UPP\VISC\MIXED",
    r"STRM_UPP\VISC\LIQUID\MIXED",
    r"STRM_UPP\VISC\MIXED\LIQUID",
    r"STRM_UPP\VISC\VAPOR\MIXED",
    r"STRM_UPP\VISCOSITY\MIXED",
    r"STRM_UPP\VISCOSITY\LIQUID\MIXED",
    r"STRM_UPP\MU\MIXED",
    r"STRM_UPP\VISC",
    r"STRM_UPP\VISCOSITY",
    r"VISCOSITY\MIXED",
    r"VISCOSITY",
    r"VISC\MIXED",
    r"VISC",
    r"MU_LIQ",
    r"MU_VAP",
    r"LIQUID-VISC",
)


def _to_cp(value, unit) -> float | None:
    """把粘度统一成 cP;认不出单位就返回 None(宁缺勿错)。"""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num <= 0:
        return None
    converted = units.convert("viscosity", value, unit)
    if converted is not None:
        return converted
    text = (
        str(unit or "")
        .strip()
        .lower()
        .replace(" ", "")
        .replace("·", "-")
        # 括号去掉:"lb/(ft·s)" 与 "lb/ft-s" 才有同一个 key
        .replace("(", "")
        .replace(")", "")
    )
    # 常见写法都收:cp / centipoise → ×1;mPa·s → ×1;Pa·s、kg/(m·s) → ×1000;
    # poise(P、g/(cm·s)) = 0.1 Pa·s → ×100;lb/(ft·hr) → ×0.4133789;lb/(ft·s) → ×1488.16394
    if "cp" in text or "centipoise" in text:
        return num
    if "mpa-s" in text or "mpas" in text:
        return num
    if "pa-s" in text or "pas" in text or "kg/m-s" in text or "kg/m/s" in text:
        return num * 1000.0
    if text in ("p", "poise", "g/cm-s", "g/cm/s"):
        return num * 100.0
    if "lb/ft-hr" in text or "lb/ft/h" in text or "lbm/ft-hr" in text:
        return num * 0.4133789
    # lb/(ft·s):1 lb = 453.59237 g、1 ft = 30.48 cm ⇒ 1 lb/(ft·s) = 1488.16394 cP
    if "lb/ft-s" in text or "lbm/ft-s" in text or "lb/ft/sec" in text:
        return num * 1488.16394
    return None


# 目录里再往下找时优先看的子节点名:Aspen 的 TOTAL 就是"混合物总物性",
# MIXED 是混合相,LIQUID / LIQ 是液相,VAPOR / VAP / GAS 是气相。
# 顺序有讲究 —— 单相液相流股优先取液相值,气相流股接着往下试 VAPOR。
# 粘度(MUMX)、比热(CPMX)、热导(KMX)共用这一套下钻规则,见 `_lower_leaf`。
_DESCEND_NAMES = ("total", "mixed", "liquid", "liq", "vapor", "vap", "gas")

# 一次最多下钻几层:Output\STRM_UPP\VISC\MIXED\TOTAL 是 4 层,再留 1 层余量
_DESCEND_MAX_DEPTH = 5


def _lower_leaf(session, path: str, depth: int = _DESCEND_MAX_DEPTH):
    r"""从 path 往下钻到叶子,返回 (值, 单位);钻不到或认不出返回 (None, "")。

    为什么要钻:实测 STRM_UPP\PL\MIXED 与 STRM_UPP\PBUB\MIXED 直接取值都是
    **1 且带 bar 单位** —— 那是 Aspen 的目录/标志节点,极像读数。真正的值在叶子上,
    但不同版本层数不同(V12.1 是 MIXED\TOTAL,V11 是 MIXED\LIQUID),
    所以看到有子节点不能直接当读数,也不能直接放弃,得按名字往下找。
    组分名(PL\MIXED\LIQUID\<组分>)认不出,返回 None —— 正好挡住 PL。
    """
    if depth <= 0:
        return None, ""
    kids = child_names(session.find(path))
    if not kids:
        value, unit = fetch(session, path)
        return value, unit
    lowered = {str(k).lower(): k for k in kids}
    # 逐分支尝试,取首个**实际读到值**的分支。2026-11-24 实测:气相流股的
    # `CPMX\MIXED` 下同时挂 VAPOR 与 LIQUID,仅 VAPOR 有值;
    # 若命中 LIQUID 即返回,气相 cp/λ/μ 将全为空。
    for want in _DESCEND_NAMES:
        if want in lowered:
            value, unit = _lower_leaf(session, rf"{path}\{lowered[want]}", depth - 1)
            if value is not None:
                return value, unit
    return None, ""


def read_stream_viscosity(session, stream_name: str):
    """进口流股粘度(cP)。读不到返回 None —— 不拿水的粘度之类的常见值顶替。"""
    base = rf"\Data\Streams\{stream_name}\Output"
    for rel in VISC_STREAM_PATHS:
        value, unit = _lower_leaf(session, rf"{base}\{rel}")
        cp = _to_cp(value, unit)
        if cp is not None:
            return cp
    return None


# ---------------------------------------------------------------- 换热器物性(Phase 2)
#
# 为什么按"候选名扫描"而不是写死一条路径:
#   * `CP`(定压比热)与导热系数只有在 Aspen 的**物性集**里勾上才会出现在
#     `Output\STRM_UPP` 下,节点名就是物性集条目的名字,用户可能写成
#     CP / CPMASS / THK / KMX / KTH …… 版本间也不一致;
#   * 实测(2026-11-24,V15 全流程,`STRM_UPP` 节点探针)结构是
#     `CPMX\MIXED\{VAPOR|LIQUID}`、`KMX\MIXED\{VAPOR|LIQUID}` —— 相态在 MIXED 后面,
#     且气相流股只有 VAPOR 有值;`CPMX` 单位是 `cal/mol-K`(摩尔基),
#     `KMX` 是 `kcal-m/hr-sqm-K`。所以候选路径按这个实测结构写,单位另做换算。
#   * 认不出的单位一律留 None 并计入 `unit_gaps`,不拿常见值顶替。
CP_STREAM_NODES = (
    # CPMX 才是"混合物"热容;裸 CP 在部分物性集里给的是纯组分值,排在后面
    "STRM_UPP\\CPMX\\MIXED\\VAPOR",
    "STRM_UPP\\CPMX\\MIXED\\LIQUID",
    "STRM_UPP\\CPMX\\MIXED\\TOTAL",
    "STRM_UPP\\CPMX\\MIXED",
    "STRM_UPP\\CPMX",
    "STRM_UPP\\CP\\MIXED\\VAPOR",
    "STRM_UPP\\CP\\MIXED\\LIQUID",
    "STRM_UPP\\CP\\MIXED\\TOTAL",
    "STRM_UPP\\CP\\MIXED",
    "STRM_UPP\\CPMASS\\MIXED\\TOTAL",
    "STRM_UPP\\CPMASS\\MIXED",
    "STRM_UPP\\CPMASS",
    "STRM_UPP\\CP\\LIQUID\\MIXED",
    "STRM_UPP\\CP",
    "CPMASS",
    "CP\\MIXED\\TOTAL",
    "CP",
)
K_STREAM_NODES = (
    # **KMX 是流股混合物热导的节点名**;THK 是物性方法名,不是 Output 下的结果节点
    # (2026-11-24 用户确认:模型里根本没有 THK)。KMX 放最前,免得每次空走 THK 分支。
    "STRM_UPP\\KMX\\MIXED\\VAPOR",
    "STRM_UPP\\KMX\\MIXED\\LIQUID",
    "STRM_UPP\\KMX\\MIXED\\TOTAL",
    "STRM_UPP\\KMX\\MIXED",
    "STRM_UPP\\KMX",
    "STRM_UPP\\KTH\\MIXED\\TOTAL",
    "STRM_UPP\\KTH",
    "STRM_UPP\\KVMX\\MIXED",
    "STRM_UPP\\LAMBDA\\MIXED",
    "STRM_UPP\\THK\\MIXED\\TOTAL",
    "STRM_UPP\\THK\\MIXED",
    "STRM_UPP\\THK\\LIQUID\\MIXED",
    "STRM_UPP\\THK",
    "THK",
    "KMX",
    "KTH",
)
# 扫描 STRM_UPP 子项时用的关键字(兜住用户自定义物性集名)
_CP_SCAN_KEYS = ("CP", "HEATCAP", "CPMASS")
_K_SCAN_KEYS = ("THK", "KMX", "KTH", "KVMX", "LAMBDA", "COND")


def _scan_prop(session, base: str, nodes, scan_keys) -> tuple[object, str, str]:
    """在流股 Output 下按候选名找物性节点,返回 (值, 单位, 命中路径)。

    先按候选路径试(命中概率最高),再扫 `STRM_UPP` 子项名兜底。
    只认钻到的叶子真值 —— 目录节点(值恒为 1)会被 `_lower_leaf` 过滤掉。
    """
    for rel in nodes:
        path = rf"{base}\{rel}"
        value, unit = _lower_leaf(session, path)
        if value is not None:
            return value, unit, path
    upper = session.find(rf"{base}\STRM_UPP")
    for name in child_names(upper):
        text = str(name).upper()
        if not any(key in text for key in scan_keys):
            continue
        path = rf"{base}\STRM_UPP\{name}"
        value, unit = _lower_leaf(session, path)
        if value is not None:
            return value, unit, path
    return None, "", ""


def _stream_mw(session, base: str) -> float | None:
    """流股平均分子量(g/mol)。读不到返回 None —— 摩尔基物性就不做质量基换算。"""
    for rel in ("MW", "MWMX", "MW_GAS", "MW_LIQ"):
        value, _unit = fetch(session, rf"{base}\{rel}")
        try:
            num = float(value)
        except (TypeError, ValueError):
            continue
        if num > 0:
            return num
    return None


def _cp_mass_from_molar(session, base: str, value, unit) -> float | None:
    """摩尔基比热 → J/(kg·K):1 J/(mol·K) ÷ (MW/1000) kg/mol = ×1000/MW。

    实测(2026-11-24)CPMX 节点单位是 `cal/mol-K`,属摩尔基;没有分子量就留 None,
    不从别处猜一个值。
    """
    molar = units.convert("molar_heat_capacity", value, unit)
    if molar is None or molar <= 0:
        return None
    mw = _stream_mw(session, base)
    if not mw:
        return None
    return molar * 1000.0 / mw


def read_stream_hx_props(session, stream_name: str) -> dict:
    """按需读一条流股的 cp / λ / μ(**只读**)。读不到就留 None,不猜。

    返回:
        stream / cp_jkgk / k_wmk / mu_cp
        source        aspen(读到至少一项) / none
        paths         命中的节点路径(排查"为什么读不到"用)
        unit_gaps     单位认不出来或数值不合理的项(如 "cp:cal/mol-K")
    """
    base = rf"\Data\Streams\{stream_name}\Output"
    out = {
        "stream": stream_name,
        "cp_jkgk": None,
        "k_wmk": None,
        "mu_cp": None,
        "source": None,
        "paths": {},
        "unit_gaps": [],
    }

    cp_raw, cp_unit, cp_path = _scan_prop(session, base, CP_STREAM_NODES, _CP_SCAN_KEYS)
    if cp_raw is not None:
        cp = units.convert("specific_heat", cp_raw, cp_unit)
        if cp is None:
            # 实测 CPMX 给的是摩尔基(cal/mol-K),按流股分子量折成质量基
            cp = _cp_mass_from_molar(session, base, cp_raw, cp_unit)
        if cp is not None and cp > 0:
            out["cp_jkgk"] = cp
            out["paths"]["cp"] = cp_path
        elif cp is None:
            # 质量基/摩尔基都换不了 —— 明确记一笔,页面提示手填
            out["unit_gaps"].append(f"cp:{cp_unit or '无单位'}")

    k_raw, k_unit, k_path = _scan_prop(session, base, K_STREAM_NODES, _K_SCAN_KEYS)
    if k_raw is not None:
        k = units.convert("conductivity", k_raw, k_unit)
        if k is not None and k > 0:
            out["k_wmk"] = k
            out["paths"]["k"] = k_path
        elif k is None:
            out["unit_gaps"].append(f"k:{k_unit or '无单位'}")

    mu = read_stream_viscosity(session, stream_name)
    if mu is not None:
        out["mu_cp"] = mu

    if any(out[key] is not None for key in ("cp_jkgk", "k_wmk", "mu_cp")):
        out["source"] = "aspen"
    return out


def heat_side_streams(
    blocks, connections, block: str | None = None, material_names: set | None = None
) -> dict[str, list[str]]:
    """换热设备 → 侧流股名(按 hot / cold / process 分组,去重保序)。

    只走连接关系,不猜:Heater 的公用工程侧不是流股,自然不在这里出现。
    实测(2026-11-24):Heater 的连接 **side 是空字符串**(不像 HeatX 写 hot/cold),
    空侧就是工艺侧,统一归到 "process" 键;老代码只认 hot/cold,Heater 于是一条都读不到。

    material_names 给了就只留物料流股:HEAT 热流股(如 Q1~Q4)没有 cp/λ/μ 节点,
    混进去只会读出一堆空值。
    """
    type_of: dict[str, str] = {}
    for b in blocks or []:
        if (b.get("type") or "") in HEATX_BLOCK_TYPES + UTILITY_BLOCK_TYPES:
            type_of[b.get("name")] = b.get("type") or ""
    heat_names = set(type_of)
    if block:
        heat_names &= {block}
    sides: dict[str, list[str]] = {}
    for row in connections or []:
        blk = row.get("block")
        if blk not in heat_names:
            continue
        side = row.get("side") or ""
        if side in ("hot", "cold"):
            key = side
        elif side == "" and type_of.get(blk) in UTILITY_BLOCK_TYPES:
            key = "process"
        else:
            continue
        name = row.get("stream")
        if not name:
            continue
        if material_names is not None and name not in material_names:
            continue
        bucket = sides.setdefault(key, [])
        if name not in bucket:
            bucket.append(name)
    return sides


def read_hx_props(
    session, streams: list[dict] | None = None, blocks=None, connections=None, block=None
) -> dict:
    """按需读换热器四端流股的物性(单台,打开抽屉时用),返回 {流股名: props}。

    **不扩全表**:只对这台设备(pass `block`)或本次传入的 heat 块读,
    4 条侧流股 × 3 个物性 ≈ 12 次 COM 调用。

    第二个副作用:若传入 `streams`(read_streams() 的记录),把 `cp_jkgk` /
    `k_wmk` 就地写进对应记录,方便调用方直接拿去拼 L1 结果;不传就只返回字典。
    """
    material_names = (
        {
            rec.get("name")
            for rec in streams
            if rec.get("stream_type") in (None, "MATERIAL") and rec.get("name")
        }
        if streams
        else None
    )
    wanted = heat_side_streams(blocks, connections, block, material_names=material_names)
    names: list[str] = []
    for side in wanted:  # hot / cold / process(Heater 空侧)
        names.extend(wanted[side])
    rows: dict[str, dict] = {}
    for name in names:
        if name in rows:
            continue
        rows[name] = read_stream_hx_props(session, name)

    if streams:
        for rec in streams:
            props = rows.get(rec.get("name"))
            if props is None:
                continue
            rec["cp_jkgk"] = props.get("cp_jkgk")
            rec["k_wmk"] = props.get("k_wmk")
    return rows


def enrich_side_temperatures(streams, blocks, connections) -> None:
    """给每台设备补 进口/出口流股温度,换热器另补冷侧;**纯数据、不碰 COM**。

    为什么不用设备自己的 `B_TEMP`:
      * 塔是逐级数组(顶/底温好用,保留在 top/bottom 两列);
      * 换热器(HeatX)没有 `B_TEMP`;
      * 反应器 RPlug 的 `B_TEMP` 读作标志位 `1.0`(与 `HMX` 读作 `1` 同类)。
    流股温度为实测量,所有设备通用,故统一取连接流股的 `temperature_c`。

    口径:
      * 主进口 / 主出口:换热器优先 `hot` 侧,其余设备取第一个进/出流股;
      * `cold_*` 两列只有 `side=cold` 的连接才有值;
      * 出口汽化率同样取主出口流股。
    """
    by_stream = {s["name"]: s for s in streams}
    inflow: dict[str, list] = {}
    outflow: dict[str, list] = {}
    for row in connections or []:
        bucket = inflow if row.get("direction") == "in" else outflow
        bucket.setdefault(row.get("block"), []).append(row)

    def pick(rows, side=None):
        for r in rows:
            sid = r.get("stream")
            if sid in by_stream and (side is None or (r.get("side") or "") == side):
                return by_stream[sid]
        return None

    for block in blocks:
        name = block["name"]
        ins, outs = inflow.get(name, []), outflow.get(name, [])
        main_in = pick(ins, "hot") or pick(ins)
        main_out = pick(outs, "hot") or pick(outs)
        cold_in, cold_out = pick(ins, "cold"), pick(outs, "cold")
        block["inlet_temp_c"] = main_in.get("temperature_c") if main_in else None
        block["outlet_temp_c"] = main_out.get("temperature_c") if main_out else None
        block["cold_in_temp_c"] = cold_in.get("temperature_c") if cold_in else None
        block["cold_out_temp_c"] = cold_out.get("temperature_c") if cold_out else None
        block["outlet_vap_frac"] = main_out.get("vap_frac") if main_out else None


def read_pump_fields(session, streams, blocks, connections) -> None:
    r"""给 Pump 块补 扬程/流量/效率/进口压力/密度/p_v/建议电机 —— **就地写进 blocks**。

    实测(2026-11-08 / 11-14,V12.1,见 docs/aspen-field-map.md §13):
      `HEAD_CAL`(meter) / `VFLOW`(cum/hr) / `CEFF` / `IN_PRES`(bar) /
      `RHO_LIQ`(kmol/cum) + `MW_LIQ`(kg/kmol);
      进口流股 `STRM_UPP\PBUB\MIXED\TOTAL` = 泡点压力(bar),当 p_v 用。

    读不到的一律留 None,不拿计算值顶替 —— 页面显示「—」比编一个数好。
    只对 Pump 块多花这几次 COM 调用,不扩大全表读取成本。
    """
    inflow: dict[str, list[str]] = {}
    outflow: dict[str, list[str]] = {}
    for row in connections or []:
        bucket = inflow if row.get("direction") == "in" else outflow
        bucket.setdefault(row.get("block"), []).append(row.get("stream"))

    by_name = {s["name"]: s for s in streams}
    for block in blocks or []:
        if str(block.get("type") or "").strip().lower() != "pump":
            continue
        base = rf"\Data\Blocks\{block['name']}\Output"
        raw = block.setdefault("raw", {})

        def grab(field: str, quantity: str, base=base, raw=raw):
            """返回 (换算值, 原始值, 单位);原始值单独留一份进 raw,便于追溯。"""
            value, unit = fetch(session, f"{base}\\{field}")
            if value is None:
                return None, None, unit
            raw[field] = {"value": value, "unit": unit}
            if quantity in ("fraction", "number"):
                try:
                    return float(value), value, unit
                except (TypeError, ValueError):
                    return None, value, unit
            return units.convert(quantity, value, unit), value, unit

        head, _h_raw, _h_unit = grab("HEAD_CAL", "length")
        flow, _f_raw, _f_unit = grab("VFLOW", "volume_flow")
        # ⚠️ 这个节点叫 `IN_PRES`,但实测是**压升 ΔP**(bar),不是进口压力:
        #    dp ÷ (ρ·g) 与 `HEAD_CAL` 逐台吻合到 0.00 m(2026-11-08,21 台全对)。
        # 真正的进口压力在进口流股上,见下面的 p_in_bar。
        dp, _dp_raw, _dp_unit = grab("IN_PRES", "pressure")
        eff, _e_raw, _e_unit = grab("CEFF", "number")
        rho_molar, _rho_raw, _rho_unit = grab("RHO_LIQ", "molar_density")
        mw, _mw_raw, _mw_unit = grab("MW_LIQ", "number")

        inlet = next((by_name[s] for s in inflow.get(block["name"], []) if s in by_name), None)
        outlet = next((by_name[s] for s in outflow.get(block["name"], []) if s in by_name), None)

        block["head_m"] = head
        block["flow_m3h"] = flow
        block["pump_eff"] = eff
        block["dp_bar"] = dp
        block["p_in_bar"] = inlet.get("pressure_bar") if inlet else None
        block["p_out_bar"] = outlet.get("pressure_bar") if outlet else None
        # p_v:直接取进口流股的泡点压力(实测都有值);读不到才留 None,页面可手填。
        pv = read_stream_vapor_pressure(session, inlet["name"]) if inlet else None
        block["pv_bar"] = pv
        block["pv_source"] = "aspen" if pv is not None else None
        # 密度口径(2026-11-08 定):**优先用进口流股的质量流量÷体积流量** ——
        # 单相时它就是实测密度,与流量守恒自洽。实测有一台泵的 RHO_LIQ×MW 与它差 24%,
        # 说明泵块那个值不是按进口条件给的。两相时 m/V 是混合密度,不能用,退回泵块值。
        block["pump_vap_frac"] = inlet.get("vap_frac") if inlet else None
        # 粘度只给泵算 Re/Σhf 用;模型没挂 VISC 时读不到,前端会让人手填
        block["mu_cp"] = read_stream_viscosity(session, inlet["name"]) if inlet else None
        rho_from_flow = None
        vap = block["pump_vap_frac"]
        # 阈值与管道相态判定、泵 NPSH 门禁同一个常量(见 app/values.py)
        if inlet and (vap is None or float(vap) <= TWO_PHASE_VAP_EPS):
            mass = inlet.get("mass_flow_kgh")
            vol = inlet.get("vol_flow_m3h")
            if mass is not None and vol is not None:
                try:
                    mass_f = float(mass)
                    vol_f = float(vol)
                except (TypeError, ValueError):
                    pass
                else:
                    if math.isfinite(mass_f) and math.isfinite(vol_f) and mass_f > 0 and vol_f > 0:
                        rho_from_flow = mass_f / vol_f
        block["rho_kgm3"] = (
            rho_from_flow if rho_from_flow is not None else mass_density_kgm3(rho_molar, mw)
        )
        # 电机选档只吃轴功率:BRAKE_POWER 本身就是轴功率(铭牌标的也是轴输出,
        # 不再除电机效率);只有回退读到的 ELEC_POWER 是电功率,先乘效率折回轴功率。
        shaft_kw = block.get("power_kw")
        if shaft_kw is not None and block.get("power_source") == "ELEC_POWER":
            shaft_kw = float(shaft_kw) * MOTOR_EFF
        block["motor_kw"], _note = pick_motor(shaft_kw)


# ---------------------------------------------------------------- 总入口


def read_case(
    session,
    include_composition: bool = False,
    include_profiles: bool = True,
    progress: Progress | None = None,
    on_phase: PhaseHook | None = None,
) -> dict:
    """读一整个工况,返回可直接入库的 dict。"""
    t0 = time.time()

    def phase(name: str) -> None:
        if on_phase:
            try:
                on_phase(name)
            except Exception:
                pass  # 进度回调出错不能连累读取

    phase("读取流股")
    streams = read_streams(session, progress=progress, include_composition=include_composition)
    phase("读取设备")
    blocks = read_blocks(session, progress=progress)
    # 收敛判定要用到模块级状态,所以必须放在 blocks 之后
    phase("判定收敛状态")
    convergence = read_convergence(session, blocks)
    # 再补一刀:模型可能根本没运行过 —— 那种情况"没有任何信号",不能当 ok
    mark_empty(convergence, value_coverage(streams), convergence.get("run", {}).get("RUNID"))
    phase("读取连接关系")
    connections = read_connections(session, streams, blocks)
    phase("读取公用工程")
    utilities = read_utilities(session)
    enrich_heat_utilities(blocks, utilities)
    phase("补设备进出温度")
    enrich_side_temperatures(streams, blocks, connections)
    phase("读取泵参数")
    read_pump_fields(session, streams, blocks, connections)
    phase("焓平衡自检")
    stage_ends = read_stage_duty_ends(session, blocks)
    results = balance_rules.compute(streams, blocks, connections, stages=stage_ends)
    for block in blocks:
        block["balance"] = results.get(block["name"])
    phase("读取塔板剖面")
    profiles = read_column_profiles(session, blocks) if include_profiles else []

    phase("整理结果")
    components = []
    if streams:
        components = child_names(session.find(rf"\Data\Streams\{streams[0]['name']}\Output\X"))
    phase("读取组分字典")
    # 组分名只能取流股里的组分 ID:\Data\Components 的第一层是分组名,不是组分
    component_meta = read_component_meta(session, components)

    return {
        "model": {
            "path": session.model_path,
            "name": _model_name(session.model_path),  # 文件名,不是 COM 服务名
            "server": _doc_name(session),  # 'Aspen Plus 41.0 OLE 服务'
            "process_id": session.process_id,
            "read_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        },
        "convergence": convergence,
        "streams": streams,
        "blocks": blocks,
        "utilities": utilities,
        "columns": profiles,
        "connections": connections,
        "balance": results,
        "components": components,
        "component_meta": component_meta,
        "unit_gaps": unit_gaps(streams, blocks),
        "stats": {
            "stream_count": len(streams),
            "block_count": len(blocks),
            "column_count": len(profiles),
            "connection_count": len(connections),
            "balance_summary": balance_rules.summarize(results),
            "elapsed_sec": round(time.time() - t0, 1),
        },
    }


def _doc_name(session) -> str:
    try:
        return str(session.doc.Name)
    except Exception:
        return ""


def _model_name(path: str) -> str:
    """从路径取文件名(去掉目录),用作工况显示名。"""
    try:
        return str(path).replace("/", "\\").rsplit("\\", 1)[-1]
    except Exception:
        return str(path)
