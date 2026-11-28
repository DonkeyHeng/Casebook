"""单位归一:把 Aspen 里的原始单位和值,换算成项目固定单位。

项目固定单位:℃ / bar / kg·h⁻¹ / kmol·h⁻¹ / m³·h⁻¹ / kW / m²

为什么要做这一步
---------------
Aspen 的单位跟着模型的单位集走(本机是 `METCBAR`,但别的 bkp 可能是 `ENG`)。
实测同一个"热负荷":加热器给 `cal/sec`,泵给 `kW`。直接并排会误判,
所以**一律按节点自带的 UnitString 换算**,不假设单位集固定。
"""

from __future__ import annotations

TARGET = {
    "temperature": "C",
    "pressure": "bar",
    "mass_flow": "kg/hr",
    "mole_flow": "kmol/hr",
    "volume_flow": "m3/hr",
    "power": "kW",
    "area": "m2",
    "enthalpy": "kJ/kg",
    "enthalpy_molar": "kJ/kmol",
    "energy_flow": "kW",
    "length": "m",
    "molar_density": "kmol/m3",
    "ua": "W/K",
    "u_value": "W/(m2*K)",
    # 换热器 L2 传热计算用的三项物性(Phase 2)。粘度沿用泵侧的 cP,
    # 比热与导热系数进 SI(L1 只用来看"读到了没有",不参与 L1 结论)。
    "viscosity": "cP",
    "specific_heat": "J/(kg*K)",
    "conductivity": "W/(m*K)",
}

# 每个量纲:{单位: (系数, 偏移)}   目标值 = 原值 * 系数 + 偏移
_TABLES: dict[str, dict[str, tuple[float, float]]] = {
    "temperature": {
        "c": (1.0, 0.0),
        "degc": (1.0, 0.0),
        "k": (1.0, -273.15),
        "f": (5 / 9, -32 * 5 / 9),
        "degf": (5 / 9, -32 * 5 / 9),
        "r": (5 / 9, -491.67 * 5 / 9),
        "rankine": (5 / 9, -491.67 * 5 / 9),
    },
    "pressure": {
        "bar": (1.0, 0.0),
        "atm": (1.01325, 0.0),
        "pa": (1e-5, 0.0),
        "kpa": (1e-2, 0.0),
        "mpa": (10.0, 0.0),
        "psi": (0.0689475729, 0.0),
        "psia": (0.0689475729, 0.0),
        "mmhg": (0.001333224, 0.0),
        "torr": (0.001333224, 0.0),
        "kgf/cm2": (0.980665, 0.0),
    },
    "mass_flow": {
        "kg/hr": (1.0, 0.0),
        "kg/h": (1.0, 0.0),
        "kg/s": (3600.0, 0.0),
        "g/s": (3.6, 0.0),
        "lb/hr": (0.45359237, 0.0),
        "lb/s": (1632.932532, 0.0),
        "t/hr": (1000.0, 0.0),  # 公吨
        "tonne/hr": (1000.0, 0.0),  # 公吨;Aspen 用 tonne 明确区别于 ton
        "ton/hr": (907.18474, 0.0),  # 美制短吨(2000 lb);Aspen 的 ton 不是公吨
    },
    "mole_flow": {
        "kmol/hr": (1.0, 0.0),
        "kmol/h": (1.0, 0.0),
        "kmol/s": (3600.0, 0.0),
        "kmol/min": (60.0, 0.0),
        "mol/s": (3.6, 0.0),
        "lbmol/hr": (0.45359237, 0.0),
    },
    "volume_flow": {
        "m3/hr": (1.0, 0.0),
        "m3/h": (1.0, 0.0),
        "cum/hr": (1.0, 0.0),  # Aspen 里"立方米/小时"的另一种写法(实测到)
        "cum/h": (1.0, 0.0),
        "m3/s": (3600.0, 0.0),
        "l/min": (0.06, 0.0),
        "l/hr": (0.001, 0.0),
        "l/s": (3.6, 0.0),
        "gal/min": (0.2271247, 0.0),  # 美制加仑
        "ft3/hr": (0.02831685, 0.0),
        "cuft/hr": (0.02831685, 0.0),
    },
    "power": {
        "kw": (1.0, 0.0),
        "w": (0.001, 0.0),
        "mw": (1000.0, 0.0),
        # ⚠️ Aspen 的 cal 是 IT 卡(4.1868 J),不是热化学卡(4.184 J)。
        # 2026-11-01 实测:同一模型 MET 读 28.0 Gcal/hr、改 ENG 后读 111,112,980 Btu/hr,
        # 两者是同一物理量;按 Btu 换算得 32564.0 kW ⇒ 1 Gcal/hr = 1163.0 kW ⇒ 1 cal = 4.1868 J。
        # 用 1162.2222(即 4.184)会让所有热负荷偏低 0.067%。
        "cal/sec": (0.0041868, 0.0),
        "cal/s": (0.0041868, 0.0),
        "gcal/hr": (1163.0, 0.0),
        "gcal/s": (4186800.0, 0.0),
        "kcal/hr": (0.001163, 0.0),  # 与 IT 卡一致
        "kcal/s": (4.1868, 0.0),
        "btu/hr": (0.0002930711, 0.0),
        # kJ 系:Aspen 的 ENTHAL 与部分电力/热流节点会直接给 kJ/hr、kJ/s
        "kj/hr": (1.0 / 3600.0, 0.0),
        "kj/h": (1.0 / 3600.0, 0.0),
        "kj/s": (1.0, 0.0),
        "hp": (0.745699872, 0.0),
        "j/s": (0.001, 0.0),
    },
    "area": {
        "m2": (1.0, 0.0),
        "sqm": (1.0, 0.0),
        "sqft": (0.09290304, 0.0),
        "ft2": (0.09290304, 0.0),
        "cm2": (0.0001, 0.0),
    },
    # 质量焓 → kJ/kg。同样是 IT 卡(1 cal = 4.1868 J)。
    # 实测:流股 Output\HMX_MASS\MIXED 给的是 J/kg(数值很大,含生成焓基准)。
    "enthalpy": {
        "kj/kg": (1.0, 0.0),
        "j/kg": (0.001, 0.0),
        "j/g": (1.0, 0.0),
        "j/gm": (1.0, 0.0),
        "cal/g": (4.1868, 0.0),
        "cal/gm": (4.1868, 0.0),
        "kcal/kg": (4.1868, 0.0),
        "btu/lb": (2.3260, 0.0),
        "btu/lbm": (2.3260, 0.0),
        "cal/lb": (4.1868 / 0.45359237, 0.0),
    },
    # 摩尔焓 → kJ/kmol。实测:流股 Output\HMX\MIXED 给的是 J/kmol。
    "enthalpy_molar": {
        "kj/kmol": (1.0, 0.0),
        "j/kmol": (0.001, 0.0),
        "kj/mol": (1000.0, 0.0),
        "j/mol": (1.0, 0.0),
        "kcal/kmol": (4.1868, 0.0),
        "kcal/mol": (4186.8, 0.0),
        "cal/mol": (4186.8, 0.0),
        "btu/lbmol": (2.3260, 0.0),
        "btu/mol": (2326.0, 0.0),
    },
    # 这个量可以直接跨设备求和做 ΔH,不用再乘流量。
    "energy_flow": {
        "kw": (1.0, 0.0),
        "mw": (1000.0, 0.0),
        "w": (0.001, 0.0),
        "j/s": (0.001, 0.0),
        "hp": (745.699872, 0.0),
        "gcal/hr": (1163.0, 0.0),
        "gcal/s": (4186800.0, 0.0),
        "kcal/hr": (1.163, 0.0),
        "kcal/s": (4186.8, 0.0),
        "cal/sec": (0.0041868, 0.0),
        "cal/s": (0.0041868, 0.0),
        "btu/hr": (0.0002930711, 0.0),
    },
    # 长度 → m。目前只有泵的 HEAD_CAL 用。
    # 实测两种单位集写法:`meter`(METCBAR)与 `m-kgf/kg`(MET)。
    # 后者按定义就是"米液柱",数值即 m,不需要再乘任何东西。
    "length": {
        "m": (1.0, 0.0),
        "meter": (1.0, 0.0),
        "metre": (1.0, 0.0),
        "m-kgf/kg": (1.0, 0.0),
        "mkgf/kg": (1.0, 0.0),
        "ft-lbf/lbm": (0.3048, 0.0),  # ENG 单位集:1 ft 液柱 = 0.3048 m
        "ft-lbf/lb": (0.3048, 0.0),  # 实测 V15 ENG 给的写法就是 lb(不带 m),仍是 ft 液柱
        "ftlbf/lbm": (0.3048, 0.0),
        "ftlbf/lb": (0.3048, 0.0),
        "j/kg": (1 / 9.80665, 0.0),  # 比能形式:除以 g 才是米
        "mm": (0.001, 0.0),
        "cm": (0.01, 0.0),
        "km": (1000.0, 0.0),
        "in": (0.0254, 0.0),
        "ft": (0.3048, 0.0),
    },
    # 摩尔密度 → kmol/m³。⚠️ 泵的 RHO_LIQ 实测给的是 kmol/cum,不是 kg/m³;
    # 要质量密度还得乘 MW(kg/kmol),见 app/values.py 的 mass_density_kgm3()。
    "molar_density": {
        "kmol/m3": (1.0, 0.0),
        "kmol/cum": (1.0, 0.0),
        "kmol/l": (1000.0, 0.0),
        "mol/l": (1.0, 0.0),
        "mol/m3": (0.001, 0.0),
        "mol/cc": (1000.0, 0.0),  # 实测 MET 单位集给的是这个:1 mol/cc = 1000 kmol/m³
        "mol/ml": (1000.0, 0.0),
        "gmmol/cc": (1000.0, 0.0),
        "lbmol/ft3": (16.018463, 0.0),
        "lbmol/cuft": (16.018463, 0.0),  # 实测 V15 ENG 的 RHO_LIQ 用 cuft,不是 ft3
    },
    # UA → W/K。实测 V15 HeatX:HX_UA = 5407.44 cal/sec-K。
    "ua": {
        "w/k": (1.0, 0.0),
        "kw/k": (1000.0, 0.0),
        "cal/sec-k": (4.1868, 0.0),
        "cal/s-k": (4.1868, 0.0),
        "kcal/hr-k": (1.163, 0.0),
        "btu/hr-f": (0.527, 0.0),
    },
    # 传热系数 → W/(m²·K)。实测 V15 HeatX:HX_UAVD = 0.0203019 cal/sec-sqcm-K = 850 W/(m²·K)。
    "u_value": {
        "w/m2-k": (1.0, 0.0),
        "w/m2k": (1.0, 0.0),
        "w/sqcm-k": (10000.0, 0.0),
        "cal/sec-sqcm-k": (41868.0, 0.0),
        "cal/sec-cm2-k": (41868.0, 0.0),
        "cal/sec-m2-k": (4.1868, 0.0),
        "kcal/hr-m2-c": (1.163, 0.0),
        # 实测 V15 简捷 HeatX 的 HX_UAVD 用 kcal/hr-sqm-K(sqm 拼写 + 温标写 K)。
        # 漏掉这两条会让设计 U 静默变成 None,需求面积随之算不出来。
        "kcal/hr-sqm-k": (1.163, 0.0),
        "kcal/hr-sqm-c": (1.163, 0.0),
        "kcal/hr-m2-k": (1.163, 0.0),
        "kcal/hr-m2k": (1.163, 0.0),
        "btu/hr-ft2-f": (5.678, 0.0),
    },
    # 粘度 → cP。泵侧原来在 reader._to_cp 里手写这套换算,Phase 2 起统一走这里,
    # 让"同一个单位两种换算"只在 units 里发生一次。
    # 注意:normalize_unit 会把 "lb/(ft·s)" 变成 "lb/(fts)",把 "Pa·s" 变成 "pa-s",
    # 所以两种写法都要收;漏一个就等于静默返回 None。
    "viscosity": {
        "cp": (1.0, 0.0),
        "centipoise": (1.0, 0.0),
        "mpa-s": (1.0, 0.0),
        "mpas": (1.0, 0.0),
        "pa-s": (1000.0, 0.0),
        "pas": (1000.0, 0.0),
        "kg/m-s": (1000.0, 0.0),
        "kg/m/s": (1000.0, 0.0),
        "p": (100.0, 0.0),
        "poise": (100.0, 0.0),
        "g/cm-s": (100.0, 0.0),
        "g/cm/s": (100.0, 0.0),
        "lb/ft-hr": (0.4133789, 0.0),
        "lbm/ft-hr": (0.4133789, 0.0),
        "lb/ft-s": (1488.16394, 0.0),
        "lb/ft/sec": (1488.16394, 0.0),
        "lbm/ft-s": (1488.16394, 0.0),
        "lb/(fts)": (1488.16394, 0.0),
        "lbm/(fts)": (1488.16394, 0.0),
    },
    # 定压比热 → J/(kg·K)。**只收质量基**,摩尔基(cal/mol-K、J/mol-K)故意不收:
    # 那要再乘分子量,而分子量在模型里可能读不到 —— 与其猜,不如留空让用户手填。
    "specific_heat": {
        "j/kg-k": (1.0, 0.0),
        "j/kg-c": (1.0, 0.0),
        "j/(kgk)": (1.0, 0.0),
        "j/(kgc)": (1.0, 0.0),
        "j/kg/k": (1.0, 0.0),
        "j/g-k": (1000.0, 0.0),
        "j/g-c": (1000.0, 0.0),
        "kj/kg-k": (1000.0, 0.0),
        "kj/kg-c": (1000.0, 0.0),
        "kj/(kgk)": (1000.0, 0.0),
        "cal/g-k": (4186.8, 0.0),
        "cal/g-c": (4186.8, 0.0),
        "cal/gm-k": (4186.8, 0.0),
        "cal/gm-c": (4186.8, 0.0),
        "kcal/kg-k": (4186.8, 0.0),
        "kcal/kg-c": (4186.8, 0.0),
        "btu/lb-f": (4186.8, 0.0),
        "btu/lb-r": (4186.8, 0.0),
        "btu/(lbf)": (4186.8, 0.0),
    },
    # 导热系数 → W/(m·K)。实测 Aspen 的常见写法都在;认不出就返回 None。
    "conductivity": {
        "w/m-k": (1.0, 0.0),
        "w/mk": (1.0, 0.0),
        "w/(mk)": (1.0, 0.0),
        "w/(m*k)": (1.0, 0.0),
        "w/m/c": (1.0, 0.0),
        "j/s-m-k": (1.0, 0.0),
        "cal/sec-cm-c": (418.68, 0.0),
        "cal/s-cm-c": (418.68, 0.0),
        "kcal/hr-m-c": (1.163, 0.0),
        # 实测(2026-11-24 V15 全流程)KMX 节点单位是 `kcal-m/hr-sqm-K`:
        # 量纲等价于 kcal/(hr·m·K),折算仍是 1.163 → W/(m·K)。
        "kcal-m/hr-sqm-k": (1.163, 0.0),
        "kcal-m/hr-sqm-c": (1.163, 0.0),
        # kcal/(hr·m·K) 的直写形式。写成 `kcal-m/hr-m-k` 会多出一个长度量纲
        # (kcal·m/(hr·m·K) = kcal/(hr·K)),套 1.163 得到的是错的 W/(m·K)。
        "kcal/hr-m-k": (1.163, 0.0),
        "btu/hr-ft-f": (1.730735, 0.0),
        "btu/(hrftf)": (1.730735, 0.0),
    },
    # 摩尔基定压比热 → J/(mol·K)。**不直接当质量基用**:实测 CPMX 给的就是
    # `cal/mol-K`,要换成 J/(kg·K) 还得除分子量,由 reader 负责(见
    # `_cp_mass_from_molar`)。
    "molar_heat_capacity": {
        "j/mol-k": (1.0, 0.0),
        "j/mol-c": (1.0, 0.0),
        "j/(molk)": (1.0, 0.0),
        "kj/kmol-k": (1.0, 0.0),
        "kj/kmol-c": (1.0, 0.0),
        "cal/mol-k": (4.1868, 0.0),
        "cal/mol-c": (4.1868, 0.0),
        "kcal/kmol-k": (4.1868, 0.0),
        "kcal/kmol-c": (4.1868, 0.0),
        "kcal/mol-k": (4186.8, 0.0),
    },
}


def normalize_unit(unit: str) -> str:
    """把 'Cal/Sec'、'KW'、'm³/h' 这类写法统一成查表 key。"""
    if unit is None:
        return ""
    u = str(unit).strip().lower().replace("³", "3").replace("²", "2")
    return u.replace("·", "").replace(" ", "")


def convert(quantity: str, value, unit: str):
    """把 (value, unit) 换算到该量纲的目标单位。

    Returns:
        换算后的 float;值为 None 或单位不认识时返回 None(调用方据此标"单位未知")。
    """
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None

    if quantity == "fraction":  # 汽化率/分数:无量纲,原样返回
        return num

    table = _TABLES.get(quantity)
    if table is None:
        raise KeyError(f"未知量纲:{quantity}")

    key = normalize_unit(unit)
    if not key:
        # 无量纲量(汽化率、分数)本来就该是原值
        return num if quantity in ("fraction",) else None

    factor = table.get(key)
    if factor is None:
        return None

    k, offset = factor
    return num * k + offset


def target_unit(quantity: str) -> str:
    """该量纲的目标单位(用于展示)。"""
    return TARGET.get(quantity, "")
