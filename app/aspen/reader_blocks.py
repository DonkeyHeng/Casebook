"""设备块、物流连接、公用工程与塔板剖面读取。"""

from __future__ import annotations

from . import units
from .reader_fields import (
    BLOCK_AREA_FIELDS,
    BLOCK_DUTY_FIELDS,
    BLOCK_POWER_FIELDS,
    BLOCK_TOWER_DUTY_FIELDS,
    HEATX_BLOCK_FIELDS,
    HEATX_BLOCK_TYPES,
    UTILITY_BLOCK_TYPES,
    UTILITY_FIELDS,
    UTILITY_ISOTHERMAL_DT,
    UTILITY_ROOT,
    UTILITY_TYPE_PATHS,
    Progress,
)
from .reader_nodes import (
    _looks_index,  # noqa: F401
    child_names,
    element_pairs,
    fetch,
    fetch_converted,
)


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
