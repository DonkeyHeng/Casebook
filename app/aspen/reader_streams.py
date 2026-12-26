"""流股数值、类型、组成读取与单位缺口统计。"""

from __future__ import annotations

from . import units
from .reader_fields import (
    BLOCK_AREA_FIELDS,
    BLOCK_DUTY_FIELDS,
    BLOCK_POWER_FIELDS,
    ENTHALPY_FIELDS,
    PUMP_BLOCK_FIELDS,
    STREAM_FIELDS,
    Progress,
)
from .reader_nodes import (
    child_names,
    fetch,
)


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
