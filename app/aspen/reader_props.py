"""流股物性(Cp/粘度/蒸气压/分子量)与换热器/泵参数字段读取。"""

from __future__ import annotations

import math

from ..values import MOTOR_EFF, TWO_PHASE_VAP_EPS, mass_density_kgm3, pick_motor, sanitize_pv_bar
from . import units
from .reader_fields import (
    _CP_SCAN_KEYS,  # noqa: F401
    _DESCEND_MAX_DEPTH,  # noqa: F401
    _DESCEND_NAMES,  # noqa: F401
    _K_SCAN_KEYS,  # noqa: F401
    CP_STREAM_NODES,
    HEATX_BLOCK_TYPES,
    K_STREAM_NODES,
    PV_STREAM_PATHS,
    UTILITY_BLOCK_TYPES,
    VISC_STREAM_PATHS,
)
from .reader_nodes import (
    child_names,
    fetch,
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
