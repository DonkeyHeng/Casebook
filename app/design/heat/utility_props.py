"""公用工程侧的物性:内置饱和水物性表 + 由 Aspen 焓差反推。

为什么单独一层
--------------
Heater 的公用工程在 Aspen 里**不是物料流股**:`\\Data\\Utilities\\<U>` 只有
TIN / TOUT / VFRAC、`UTL_ENTH_IN/OUT`(cal/gm)与 `UTL_TRATE`(kg/hr),
没有组分、没有物性集,所以 `\\Data\\Streams` 那条路根本拿不到 cp / λ / μ。

口径(2026-12-02 定)
-------------------
* 显热公用工程(冷却水 / 低温水):cp 由**实测焓差**反推 `cp = Δh/ΔT`,
  标 `utility_dh`;λ、μ、ρ 取内置饱和水物性表(按平均温度插值),标 `builtin`。
* 等温相变(饱和蒸汽冷凝):不用 cp;潜热优先取实测 Δh,物性取膜温下的
  饱和水值,冷凝膜系数按 Nusselt 竖管 / 水平管束式估。壁温取工艺侧平均温度 ——
  这是简捷假设,判定封顶 `reference`,不给 `pass`。
* 电 / 燃料 / 一般公用工程:没有焓差,物性一律留空,不猜。

这张表只做**物性插值**,不参与任何判定;判定由 `rating` 按来源封顶。
"""

from __future__ import annotations

import math

G = 9.80665
#: 内置表覆盖范围(℃)。超界返回 None,不外推 —— 近临界区的水物性变化剧烈,
#: 线性插值的误差比"缺数据"更危险。
TABLE_MIN_C = 0.0
TABLE_MAX_C = 360.0

#: 饱和水(液相)物性:T ℃ / ρ kg·m⁻³ / cp kJ·kg⁻¹·K⁻¹ / λ W·m⁻¹·K⁻¹ /
#: μ mPa·s / hfg kJ·kg⁻¹。来源:IAPWS-IF97 饱和线,按 10 K 取点后圆整;
#: 350 ℃ 以上接近临界,只作数量级用,插值结果会标 `near_critical`。
_SATURATED_WATER = (
    (0.0, 999.8, 4.217, 0.5610, 1.792, 2500.9),
    (10.0, 999.7, 4.193, 0.5800, 1.307, 2477.7),
    (20.0, 998.2, 4.182, 0.5980, 1.002, 2453.5),
    (30.0, 995.7, 4.178, 0.6150, 0.798, 2429.8),
    (40.0, 992.2, 4.179, 0.6310, 0.653, 2406.0),
    (50.0, 988.1, 4.181, 0.6440, 0.547, 2381.0),
    (60.0, 983.2, 4.185, 0.6540, 0.467, 2357.7),
    (70.0, 977.8, 4.190, 0.6630, 0.404, 2333.0),
    (80.0, 971.8, 4.198, 0.6700, 0.355, 2308.3),
    (90.0, 965.3, 4.208, 0.6750, 0.315, 2283.0),
    (100.0, 958.4, 4.216, 0.6790, 0.282, 2256.4),
    (110.0, 950.7, 4.229, 0.6820, 0.255, 2230.0),
    (120.0, 943.1, 4.250, 0.6850, 0.232, 2201.6),
    (130.0, 934.8, 4.271, 0.6860, 0.212, 2173.0),
    (140.0, 926.1, 4.287, 0.6840, 0.197, 2143.9),
    (150.0, 917.0, 4.313, 0.6820, 0.183, 2113.3),
    (160.0, 907.4, 4.346, 0.6810, 0.171, 2082.0),
    (170.0, 897.3, 4.380, 0.6780, 0.160, 2049.9),
    (180.0, 886.9, 4.426, 0.6730, 0.153, 2014.9),
    (190.0, 876.0, 4.478, 0.6670, 0.145, 1978.5),
    (200.0, 864.7, 4.534, 0.6630, 0.139, 1940.7),
    (210.0, 852.8, 4.600, 0.6560, 0.133, 1901.0),
    (220.0, 840.3, 4.684, 0.6470, 0.128, 1858.9),
    (230.0, 827.3, 4.770, 0.6370, 0.124, 1814.4),
    (240.0, 813.6, 4.895, 0.6280, 0.120, 1766.5),
    (250.0, 799.0, 5.045, 0.6180, 0.117, 1715.0),
    (260.0, 783.9, 5.192, 0.6050, 0.113, 1659.5),
    (270.0, 767.9, 5.400, 0.5900, 0.110, 1599.0),
    (280.0, 750.8, 5.630, 0.5770, 0.108, 1533.0),
    (290.0, 732.3, 5.940, 0.5600, 0.106, 1460.0),
    (300.0, 712.1, 6.320, 0.5450, 0.104, 1404.0),
    (310.0, 689.0, 6.800, 0.5230, 0.102, 1325.0),
    (320.0, 666.5, 7.500, 0.5070, 0.101, 1240.0),
    (330.0, 640.0, 8.400, 0.4800, 0.100, 1130.0),
    (340.0, 609.9, 10.000, 0.4570, 0.099, 1020.0),
    (350.0, 574.7, 12.500, 0.4200, 0.098, 890.0),
    (360.0, 528.0, 20.000, 0.3950, 0.098, 720.0),
)
#: 高于这个温度的点视为近临界:物性只作数量级参考。
NEAR_CRITICAL_C = 340.0


def _num(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def props_at(t_c: float | None) -> dict | None:
    """饱和水物性插值。超界或非数值返回 None(不猜)。

    返回 {rho_kgm3, cp_jkgk, k_wmk, mu_cp, hfg_kjkg, near_critical}。
    """
    t = _num(t_c)
    if t is None or not (TABLE_MIN_C <= t <= TABLE_MAX_C):
        return None
    table = _SATURATED_WATER
    if t <= table[0][0]:
        row = table[0]
        nxt = table[0]
        frac = 0.0
    elif t >= table[-1][0]:
        row = table[-1]
        nxt = table[-1]
        frac = 0.0
    else:
        for i in range(len(table) - 1):
            if table[i][0] <= t <= table[i + 1][0]:
                row, nxt = table[i], table[i + 1]
                span = nxt[0] - row[0]
                frac = (t - row[0]) / span if span else 0.0
                break

    def lerp(index: int) -> float:
        return row[index] + (nxt[index] - row[index]) * frac

    return {
        "rho_kgm3": round(lerp(1), 2),
        "cp_jkgk": round(lerp(2) * 1000.0, 1),
        "k_wmk": round(lerp(3), 4),
        "mu_cp": round(lerp(4), 4),
        "hfg_kjkg": round(lerp(5), 1),
        "near_critical": t >= NEAR_CRITICAL_C,
    }


def _enthalpy_drop(side: dict) -> float | None:
    """公用工程侧的单位质量焓降 kJ/kg(取绝对值)。读不到返回 None。"""
    h_in = _num(side.get("enth_in_kjkg"))
    h_out = _num(side.get("enth_out_kjkg"))
    if h_in is None or h_out is None:
        return None
    drop = abs(h_in - h_out)
    return drop if drop > 0 else None


def utility_side_props(side: dict | None, duty_kw: float | None = None) -> dict:
    """公用工程侧的物性组装(不读盘、不碰 Aspen)。

    返回结构与 `params.side_props()` 一致,另加 `rho_kgm3` / `hfg_kjkg` /
    `condensing` / `mass_flow_kgh` 几个键,供几何与判定使用。

    流量口径:**不用 `UTL_TRATE` 当设备流量**。那是公用工程管网的总循环量
    (实测 MS 8623 kg/h,而 E0101 只冷凝约 1175 kg/h),直接代进流速会把
    h 和压降放大好几倍。设备消耗量按 `m = |Q| / |Δh|` 折算;有管网流量时
    只作交叉校核(`header_flow_kgh`)。
    """
    side = side or {}
    out = {
        "mu_cp": None,
        "cp_jkgk": None,
        "k_wmk": None,
        "rho_kgm3": None,
        "hfg_kjkg": None,
        "mass_flow_kgh": None,
        "condensing": False,
        "source": {"mu": "missing", "cp": "missing", "k": "missing"},
        "missing_codes": [],
        "derived_keys": [],
        "missing": [],
        "notes": [],
    }
    if not side.get("utility_id"):
        return out

    t_in = _num(side.get("t_in_c"))
    t_out = _num(side.get("t_out_c"))
    dt = None
    if t_in is not None and t_out is not None:
        dt = abs(t_in - t_out)
    t_mean = (t_in + t_out) / 2.0 if (t_in is not None and t_out is not None) else t_in
    table = props_at(t_mean)
    if table is None:
        out["missing_codes"] = ["CP_MISSING", "K_MISSING", "MU_MISSING"]
        out["missing"] = ["cp", "λ", "μ"]
        out["notes"].append("公用工程平均温度超出内置水物性表范围,不插值")
        return out

    medium = str(side.get("medium") or side.get("fluid") or "").lower()
    fluid = str(side.get("fluid") or "").lower()
    # 内置表只覆盖水与蒸汽。空气 / 燃料 / 电没有水物性可用,不拿水的数顶替。
    if medium not in ("steam", "water") and fluid not in ("steam", "water"):
        out["missing_codes"] = ["CP_MISSING", "K_MISSING", "MU_MISSING"]
        out["missing"] = ["cp", "λ", "μ"]
        out["notes"].append("公用工程介质不是水/蒸汽:没有内置物性,不猜")
        return out
    isothermal = side.get("isothermal")
    if isothermal is None and t_in is not None and t_out is not None:
        # 物性组装的调用方(抽屉 / 导出)拿的是 build_sides 的原始侧,没有
        # resolve_utility 的 isothermal;按同一判据(温差 ≤1 ℃)自己认一次。
        isothermal = abs(t_in - t_out) <= 1.0
    isothermal = bool(isothermal)
    drop = _enthalpy_drop(side)

    if isothermal and medium == "steam":
        out["condensing"] = True
        out["hfg_kjkg"] = round(drop, 1) if drop and drop > 50 else table["hfg_kjkg"]
        out["notes"].append(
            "公用工程侧为饱和蒸汽冷凝:潜热取 "
            + ("实测 Δh" if drop and drop > 50 else "内置饱和水表")
        )
    elif drop is not None and dt is not None and dt >= 0.5:
        cp = drop * 1000.0 / dt
        if 500.0 <= cp <= 10000.0:
            out["cp_jkgk"] = round(cp, 1)
            out["source"]["cp"] = "utility_dh"
            out["notes"].append("cp 由公用工程实测 Δh/ΔT 反推")

    if out["cp_jkgk"] is None:
        out["cp_jkgk"] = table["cp_jkgk"]
        out["source"]["cp"] = "builtin"
    out["k_wmk"] = table["k_wmk"]
    out["mu_cp"] = table["mu_cp"]
    out["rho_kgm3"] = table["rho_kgm3"]
    out["source"]["k"] = "builtin"
    out["source"]["mu"] = "builtin"
    if table["near_critical"]:
        out["notes"].append("公用工程温度接近临界区,水物性只作数量级参考")

    mass = _num(side.get("mass_flow_kgh"))
    duty = _num(duty_kw)
    if drop and duty and side.get("enth_in_kjkg") is not None:
        mass = abs(duty) * 3600.0 / drop
        out["notes"].append("公用工程流量按 |Q|/|Δh| 折算为设备消耗量")
    out["mass_flow_kgh"] = round(mass, 1) if mass else None
    if mass and out["rho_kgm3"]:
        out["vol_flow_m3h"] = round(mass / out["rho_kgm3"], 3)
    return out


def condensing_record(
    geom: dict,
    props: dict,
    t_cond_c: float | None,
    t_process_c: float | None,
    inside_tubes: bool,
) -> dict:
    """蒸汽冷凝侧的膜系数(Nusselt 简捷式),返回与 `tube_side_flow` 同形的记录。

    竖管(蒸汽走管程):`h = 0.943·[ρ²gλ³hfg /(μ·L·ΔT)]^0.25`;
    水平管束(蒸汽走壳程):`h = 0.729·[ρ²gλ³hfg /(μ·N·d_o·ΔT)]^0.25`。

    ΔT 用"饱和温度 − 工艺侧平均温度",即把壁温近似成工艺侧平均温度。
    这是简捷假设,不代替 EDR 的逐段冷凝计算;判定层据此把结论封顶 `reference`。
    """
    out = {
        "flow_area_m2": None,
        "velocity_ms": None,
        "reynolds": None,
        "prandtl": None,
        "nusselt": None,
        "nusselt_regime": "condensing",
        "h_wm2k": None,
        "dp_bar": None,
        "friction_factor": None,
        "density_kgm3": props.get("rho_kgm3"),
        "missing": [],
        "warnings": ["CONDENSING_SHORTCUT"],
        "condensing": True,
        "hfg_kjkg": props.get("hfg_kjkg"),
    }
    t_sat = _num(t_cond_c)
    t_process = _num(t_process_c)
    if t_sat is None or t_process is None:
        out["missing"].append("冷凝温差")
        return out
    dt = t_sat - t_process
    if dt < 1.0:
        out["missing"].append("冷凝温差")
        out["warnings"].append("CONDENSING_DT_INVALID")
        return out
    out["dt_film_c"] = round(dt, 2)

    d_o = _num(geom.get("tube_od_mm"))
    d_i = _num(geom.get("tube_id_mm")) or d_o
    length_mm = _num(geom.get("tube_length_mm"))
    count = _num(geom.get("tube_count"))
    if not length_mm or not count or not d_o:
        out["missing"].append("几何")
        return out

    film = props_at((t_sat + t_process) / 2.0) or {}
    rho = _num(film.get("rho_kgm3")) or _num(props.get("rho_kgm3"))
    lam = _num(film.get("k_wmk"))
    mu_cp = _num(film.get("mu_cp"))
    hfg = _num(props.get("hfg_kjkg")) or _num(film.get("hfg_kjkg"))
    if not (rho and lam and mu_cp and hfg):
        out["missing"].append("冷凝液物性")
        return out

    mu = mu_cp / 1000.0
    hfg_j = hfg * 1000.0
    if inside_tubes:
        # 竖管内冷凝:每根管独立,特征长度取单管长度,不除管数
        characteristic = length_mm / 1000.0
        coeff = 0.943
    else:
        characteristic = max(count, 1.0) * (d_o / 1000.0)
        coeff = 0.729
    group = (rho * rho * G * lam**3 * hfg_j) / (mu * characteristic * dt)
    if group <= 0:
        out["missing"].append("冷凝膜系数")
        return out
    h = coeff * group**0.25
    out["h_wm2k"] = round(h, 1)

    mass = _num(props.get("mass_flow_kgh"))
    if inside_tubes and d_i:
        area = count * math.pi * (d_i / 1000.0) ** 2 / 4.0
        out["flow_area_m2"] = round(area, 5)
        if mass and rho and area:
            out["velocity_ms"] = round((mass / rho) / 3600.0 / area, 3)
    return out
