"""L2 几何初选 + 水力估算(纯函数,不碰 Aspen / 不读盘)。

只做**简捷级**估计,不代替 EDR rating(方案 §5、§9):
* 管程:Dittus-Boelter 膜系数、Darcy 压降复用 `app.design.hydraulics`;
* 壳程:Kern 口径(横向流面积 + 当量直径 + Nu=0.36Re^0.55Pr^1/3);
* 标准系列行来自 `standards.snapshot()`;缺表时不枚举,只给 A_req 与经验范围。

三条硬约束
----------
1. **不编数据**:物性缺失(尤其 cp / λ)就不算膜系数,候选只留几何与 A_std;
2. **不越界**:只算单相显热 —— 相变、多股、温度交叉已由 L1 拦截,这里不重复判;
3. **单位**:mm / kg/h / kW 进,计算内部一律 SI(m、kg/s、W),输出再还原。
"""

from __future__ import annotations

import math

from app.design import hydraulics

from . import data, params, standards, utility_props

# ---------------------------------------------------------------- 口径常量

#: 管程流速建议区间(m/s,方案 §5.8)。超出只告警,不判失败。
TUBE_VELOCITY_RANGE = (0.5, 1.5)
#: 接管目标流速(m/s):液体 1.5、气体 15(只用于估算接管口径)
NOZZLE_VELOCITY = {"liquid": 1.5, "gas": 15.0}
#: 折流板间距默认 = 0.30×壳体内径,夹在 0.20~1.00 D 之间(方案 §5.10)
BAFFLE_RATIO = 0.30
BAFFLE_RATIO_RANGE = (0.20, 1.00)
#: 折流板间距绝对值下限(mm):小壳径按 0.3D 会落到 30~40 mm,制造与检修都不现实
BAFFLE_MIN_MM = 50.0
#: 管壁粗糙度(mm)。换热管是新管,取 0.03;与管道默认 0.05 区分开。
TUBE_ROUGHNESS_MM = 0.03
#: 管壁导热系数默认值(W/(m·K)):碳钢 / 低合金钢(Q245R 等)0~200 ℃ 取 45;
#: 不锈钢(304/316)约 16,如需按材质改,由调用方把 `wall_lambda` 传进来。
WALL_LAMBDA_WMK = 45.0
#: 膜系数合理区间(W/(m²·K))。超出说明物性/几何有错,给告警而不是照发。
H_RANGE = (20.0, 20000.0)
#: 反算 U 与几何算的 U 相差超过这个比例 → 告警(方案 §7.2)
U_SELF_CONSISTENCY = 0.30
#: 管程 Re 分区:Dittus-Boelter 只在 Re ≥ 1e4 有效
RE_LAMINAR = 2300.0
RE_TURBULENT = 10000.0
#: 壳程 Re 下限:Kern 传热式拟合下限 2e3,摩擦因子拟合下限 400
SHELL_RE_MIN_H = 2000.0
SHELL_RE_MIN_DP = 400.0

WARN_TEXT = {
    "TUBE_VELOCITY": "管程流速超出建议区间 0.5–1.5 m/s(可能冲蚀或偏流)",
    "DP_ALLOW_UNKNOWN": "允许压降未确定(缺操作压力或人工允许压降):压降校核未完成",
    "PASS_COMBINATION": "管程数不在允许的单壳程/管程组合表内",
    "SHELL_PASSES": "壳体非单壳程(E):F_T 与 Kern 壳程关联式仅按单壳程粗算",
    "H_OUT_OF_RANGE": "膜系数超出 20–20000 W/(m²·K):物性或几何可能异常",
    "U_MISMATCH": "反算 U 与几何计算 U 偏差超过 30%",
    "NOZZLE_ESTIMATED": "接管口径按目标流速估算并圆整:未做接管压降核算",
    "PITCH_NOT_STANDARD": "管心距非标准值(φ19 取 25、φ25 取 32)",
    "LOW_RE": "Re 低于关联式适用下限(管程 <1e4 / 壳程 <2e3):膜系数为简捷估计,结论只作参考",
    "U_BASIS": "缺管内径 / 壁厚:U 未按 d_o/d_i 折算",
    "UTILITY_ISOTHERMAL": "公用工程侧等温相变:单相膜系数不适用",
    "CONDENSING_SHORTCUT": "蒸汽侧按 Nusselt 冷凝估算:壁温取工艺侧平均温度,压降未核算",
    "CONDENSING_DT_INVALID": "冷凝侧温差 ≤1 K:Nusselt 式失效",
}

BLOCK_HINT = {
    "NO_PROPS": "缺 cp / λ / μ:无法计算 Re、Pr、Nu",
    "NO_FLOW": "缺体积或质量流量:无法计算流速",
    "NO_DUTY": "缺热负荷",
    "NO_DT": "缺有效平均温差 ΔTm",
    "NO_U": "缺反算 U 或 Aspen 设计 U",
    "NO_STD": "未加载标准系列表",
    "UTILITY_ISOTHERMAL": "公用工程侧为等温相变:单相 Dittus-Boelter / Kern 不适用",
}


def _num(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


# ---------------------------------------------------------------- 单项水力


def baffle_spacing_mm(shell_id_mm: float | None) -> float | None:
    """折流板间距默认值 = 0.30×D_s,按 10 mm 取整,夹在 max(0.2D, 50 mm)~1.0D。"""
    ds = _num(shell_id_mm)
    if ds is None or ds <= 0:
        return None
    b = round(ds * BAFFLE_RATIO / 10.0) * 10.0
    lo, hi = ds * BAFFLE_RATIO_RANGE[0], ds * BAFFLE_RATIO_RANGE[1]
    b = max(b, lo, BAFFLE_MIN_MM)
    return round(min(b, hi), 1)


def equivalent_diameter_mm(
    tube_od_mm: float, pitch_mm: float, arrangement: str = "triangular"
) -> float | None:
    """壳程当量直径(Kern)。正三角形:1.10/d_o·(P²−0.917d_o²);正方形:正方形流道。

    只用两种最常见的布管;`rotated_*` 与本型同值(Kern 只区分三角形/正方形)。
    """
    do = _num(tube_od_mm)
    p = _num(pitch_mm)
    if not do or not p or p <= do:
        return None
    if arrangement in ("square", "rotated_square"):
        return round(4 * (p * p - math.pi * do * do / 4) / (math.pi * do), 3)
    return round(1.10 / do * (p * p - 0.917 * do * do), 3)


def tube_nusselt(
    reynolds: float, prandtl: float, di_mm: float, length_mm: float | None, heating: bool
) -> tuple[float | None, str]:
    """管程 Nu 与所用关联式分区。

    * `Re ≥ 1e4` → Dittus-Boelter `Nu = 0.023·Re^0.8·Pr^n`(n=0.4 加热 / 0.3 冷却);
    * `2300 ≤ Re < 1e4` → Gnielinski(过渡区,Re 2300~5e4、Pr 0.5~2000);
    * `Re < 2300` → Sieder-Tate 层流式,缺管长时退回 `Nu = 3.66`(恒壁温下限)。
    """
    if not reynolds or not prandtl or not di_mm:
        return None, "none"
    if reynolds < RE_LAMINAR:
        if length_mm and length_mm > 0:
            nu = 1.86 * (reynolds * prandtl * di_mm / length_mm) ** (1.0 / 3.0)
        else:
            nu = 3.66
        return max(nu, 3.66), "laminar"
    if reynolds < RE_TURBULENT:
        # Gnielinski:摩擦因子用 Petukhov 式,避免再调一次 Colebrook
        f = (0.790 * math.log(reynolds) - 1.64) ** -2
        nu = (
            (f / 8.0)
            * (reynolds - 1000.0)
            * prandtl
            / (1.0 + 12.7 * math.sqrt(f / 8.0) * (prandtl ** (2.0 / 3.0) - 1.0))
        )
        return (nu if nu > 0 else None), "transition"
    n_exp = 0.4 if heating else 0.3
    return 0.023 * reynolds**0.8 * prandtl**n_exp, "turbulent"


def tube_side_flow(
    row: dict,
    side: dict,
    props: dict,
    tube_fluid: str | None,
    heating: bool | None = None,
) -> dict:
    """管程:流速、Re、Pr、Nu、h、压降。

    `row` 是标准行 dict(或手填几何,字段同名),`side` 是 L1 的侧记录。
    任何一项算不出就返回 None 并写 `missing`,不拿默认物性补。
    """
    di = _num(row.get("tube_id_mm")) or (
        (_num(row.get("tube_od_mm")) or 0) - 2 * (_num(row.get("tube_wall_mm")) or 0)
    )
    n = _num(row.get("tube_count"))
    np_ = _num(row.get("tube_passes")) or 1
    length_mm = _num(row.get("tube_length_mm"))
    out = {
        "tube_id_mm": round(di, 3) if di else None,
        "flow_area_m2": None,
        "velocity_ms": None,
        "reynolds": None,
        "prandtl": None,
        "nusselt": None,
        "nusselt_regime": None,
        "h_wm2k": None,
        "dp_bar": None,
        "friction_factor": None,
        "density_kgm3": None,
        "missing": [],
        "warnings": [],
    }
    if not di or di <= 0 or not n or n <= 0:
        out["missing"].append("几何")
        return out

    area = n / np_ * math.pi * (di / 1000.0) ** 2 / 4.0
    out["flow_area_m2"] = round(area, 5)

    mass = _num(side.get("mass_flow_kgh")) or _num(props.get("mass_flow_kgh"))
    vol = _num(side.get("vol_flow_m3h")) or _num(props.get("vol_flow_m3h"))
    # 公用工程侧没有物料流股,体积流量由物性表密度折算(m = ρV);
    # 有实测体积流量时仍以实测为准。
    rho = (mass / vol) if (mass and vol and vol > 0) else _num(props.get("rho_kgm3"))
    if rho and mass and not vol:
        vol = mass / rho
    out["density_kgm3"] = round(rho, 3) if rho else None
    if vol and area > 0:
        out["velocity_ms"] = round((vol / 3600.0) / area, 3)

    mu = _num(props.get("mu_cp"))
    cp = _num(props.get("cp_jkgk"))
    k = _num(props.get("k_wmk"))
    if mu and mu > 0 and mass:
        # Re = 4·(m/N_p)/(π·d·μ):质量流量按程数分摊,与流速是否算出无关
        out["reynolds"] = round(
            4 * (mass / 3600.0) * np_ / (n * math.pi * (di / 1000.0) * (mu / 1000.0)), 1
        )
    if mu and cp and k:
        out["prandtl"] = round(mu * cp / (1000.0 * k), 3)

    if out["reynolds"] and out["prandtl"] and k:
        is_heating = side_is_cold(tube_fluid) if heating is None else bool(heating)
        nu, regime = tube_nusselt(out["reynolds"], out["prandtl"], di, length_mm, is_heating)
        out["nusselt_regime"] = regime
        if nu:
            out["nusselt"] = round(nu, 2)
            h = nu * k / (di / 1000.0)
            out["h_wm2k"] = round(h, 1)
            if not H_RANGE[0] <= h <= H_RANGE[1]:
                out["warnings"].append("H_OUT_OF_RANGE")
        if out["reynolds"] < RE_TURBULENT:
            # Dittus-Boelter 只覆盖 Re ≥ 1e4;过渡区 / 层流用别的式子算,结论只能参考
            out["warnings"].append("LOW_RE")
    else:
        # 按"到底缺哪一个"拆开:cp 与 λ 的补法不同(CPMX/CPMASS 与 KMX),
        # 以前并成 "cp/λ" 时用户不知道该补哪一项。
        if out["reynolds"] is None:
            out["missing"].append("μ")
        if out["prandtl"] is None:
            if cp is None:
                out["missing"].append("cp")
            if k is None:
                out["missing"].append("λ")

    v = out["velocity_ms"]
    if v and v > 0 and not TUBE_VELOCITY_RANGE[0] <= v <= TUBE_VELOCITY_RANGE[1]:
        out["warnings"].append("TUBE_VELOCITY")

    if out["reynolds"] and rho and out["velocity_ms"] and length_mm:
        # Darcy 摩擦因子(说明书 11.5 符号 f_D,区别于导热系数 λ)
        lam = hydraulics.friction_factor(out["reynolds"], TUBE_ROUGHNESS_MM, di)
        out["friction_factor"] = round(lam, 5) if lam else None
        if lam:
            # 局部损失:进口 1.5 + 出口 1.0 + 每程回弯 1.5(方案 §5.9)
            zeta = 1.5 + 1.0 + 1.5 * (np_ - 1)
            hf = hydraulics.head_loss_m(length_mm / 1000.0 * np_, di, zeta, lam, out["velocity_ms"])
            if hf is not None:
                out["dp_bar"] = round(rho * hydraulics.G * hf / 1e5, 3)
    else:
        # 压降要 Re、密度、流速、管长四样;拆开报,别让人只看到一句"流量/几何"
        if vol is None:
            out["missing"].append("体积流量")
        if rho is None:
            out["missing"].append("密度")
        if not length_mm:
            out["missing"].append("几何")
        if out["reynolds"] is None:
            out["missing"].append("μ")
    out["missing"] = list(dict.fromkeys(out["missing"]))
    return out


def side_is_cold(side_key: str | None) -> bool:
    """被加热的一侧(cold)用 Dittus-Boelter 的 n=0.4,被冷却的(n=0.3)。"""
    return (side_key or "") == "cold"


def shell_side_flow(row: dict, side: dict, props: dict, baffle_mm: float | None) -> dict:
    """壳程:Kern 口径的横向流面积、质量流速、Re、Pr、Nu、h 与压降。"""
    ds = _num(row.get("shell_id_mm"))
    do = _num(row.get("tube_od_mm"))
    pitch = _num(row.get("tube_pitch_mm"))
    length_mm = _num(row.get("tube_length_mm"))
    arrangement = str(row.get("arrangement") or "triangular")
    out = {
        "shell_id_mm": ds,
        "baffle_mm": baffle_mm,
        "baffles": None,
        "cross_area_m2": None,
        "de_mm": None,
        "g_kgm2s": None,
        "reynolds": None,
        "prandtl": None,
        "nusselt": None,
        "h_wm2k": None,
        "dp_bar": None,
        "friction_factor": None,
        "missing": [],
        "warnings": [],
    }
    de = equivalent_diameter_mm(do, pitch, arrangement)
    out["de_mm"] = de
    if not ds or not de or not baffle_mm or not length_mm:
        out["missing"].append("几何")
        return out

    clearance = (pitch - do) if (pitch and do) else None
    if not clearance or clearance <= 0:
        out["missing"].append("管心距")
        return out
    area = (ds / 1000.0) * (clearance / 1000.0) * (baffle_mm / 1000.0) / (pitch / 1000.0)
    out["cross_area_m2"] = round(area, 5)

    mass = _num(side.get("mass_flow_kgh")) or _num(props.get("mass_flow_kgh"))
    if not mass or mass <= 0 or area <= 0:
        out["missing"].append("壳程流量")
        return out
    g = mass / 3600.0 / area
    out["g_kgm2s"] = round(g, 3)

    mu = _num(props.get("mu_cp"))
    cp = _num(props.get("cp_jkgk"))
    k = _num(props.get("k_wmk"))
    vol = _num(side.get("vol_flow_m3h")) or _num(props.get("vol_flow_m3h"))
    rho = (mass / vol) if (mass and vol and vol > 0) else _num(props.get("rho_kgm3"))
    if mu and mu > 0:
        out["reynolds"] = round((de / 1000.0) * g / (mu / 1000.0), 1)
    if mu and cp and k:
        out["prandtl"] = round(mu * cp / (1000.0 * k), 3)
    if out["reynolds"] and out["prandtl"] and k:
        nu = 0.36 * out["reynolds"] ** 0.55 * out["prandtl"] ** (1.0 / 3.0)
        out["nusselt"] = round(nu, 2)
        h = nu * k / (de / 1000.0)
        out["h_wm2k"] = round(h, 1)
        if not H_RANGE[0] <= h <= H_RANGE[1]:
            out["warnings"].append("H_OUT_OF_RANGE")
        if out["reynolds"] < SHELL_RE_MIN_H:
            # Kern 的 Nu 拟合下限 2e3:低于它只能当量级估计
            out["warnings"].append("LOW_RE")
    else:
        # 按"到底缺哪一个"拆开:cp 与 λ 的补法不同(CPMX/CPMASS 与 KMX),
        # 以前并成 "cp/λ" 时用户不知道该补哪一项。
        if out["reynolds"] is None:
            out["missing"].append("μ")
        if out["prandtl"] is None:
            if cp is None:
                out["missing"].append("cp")
            if k is None:
                out["missing"].append("λ")

    if out["reynolds"] and rho:
        nb = max(1, int(round(length_mm / baffle_mm)) - 1)
        out["baffles"] = nb
        f_s = math.exp(0.576 - 0.19 * math.log(out["reynolds"]))
        out["friction_factor"] = round(f_s, 5)
        dp_pa = f_s * g * g * (nb + 1) * (ds / 1000.0) / (2 * rho * (de / 1000.0))
        out["dp_bar"] = round(dp_pa / 1e5, 3)
        if out["reynolds"] < SHELL_RE_MIN_DP and "LOW_RE" not in out["warnings"]:
            # 摩擦因子拟合下限 400:更低时 Δp 只作量级参考
            out["warnings"].append("LOW_RE")
    else:
        out["missing"].append("密度")
    out["missing"] = list(dict.fromkeys(out["missing"]))
    return out


# ---------------------------------------------------------------- 接管圆整


def round_nozzle(required_id_mm: float | None, pipe_table: dict | None = None) -> dict | None:
    """按 GB/T 17395 的钢管规格把估算内径圆整上去(取最小可达外径)。

    `pipe_table` 是 `{外径: (壁厚, ...)}`;标准表没导入时返回 None(由页面标"未圆整")。
    """
    req = _num(required_id_mm)
    if not req or req <= 0:
        return None
    table = pipe_table if pipe_table is not None else _pipe_table()
    if not table:
        return None
    best = None
    for od in sorted(table):
        for wall in sorted(table[od], reverse=True):  # 同外径下壁厚越薄、内径越大
            id_mm = od - 2 * wall
            if id_mm >= req:
                best = (od, wall, id_mm)
                break
        if best:
            break
    if not best:
        return None
    return {
        "dn_mm": best[0],
        "wall_mm": best[1],
        "id_mm": round(best[2], 1),
        "required_id_mm": round(req, 1),
    }


def _pipe_table() -> dict:
    try:
        from app.design.pipe import data as pipe_data

        return pipe_data.OD_TO_WALLS or {}
    except Exception:  # 管道标准表坏了不该把换热器抽屉打挂
        return {}


def nozzle_size(vol_m3h: float | None, phase: str = "liquid") -> dict | None:
    """接管内径估算 + 圆整;液体 1.5 m/s、气体 15 m/s。"""
    vol = _num(vol_m3h)
    if not vol or vol <= 0:
        return None
    v = NOZZLE_VELOCITY.get(str(phase or "liquid"), NOZZLE_VELOCITY["liquid"])
    d_req = math.sqrt(4 * (vol / 3600.0) / (v * math.pi)) * 1000.0
    rounded = round_nozzle(d_req)
    if rounded:
        rounded["target_velocity_ms"] = v
        return rounded
    return {
        "dn_mm": None,
        "wall_mm": None,
        "id_mm": round(d_req, 1),
        "required_id_mm": round(d_req, 1),
        "target_velocity_ms": v,
    }


# ---------------------------------------------------------------- 候选组装


def _side_phase(side: dict) -> str:
    # 公用工程侧没有 vap 读数:饱和蒸汽冷凝按气相接管口径估,别按液体缩成小口
    if side.get("utility_id") and (side.get("medium") or "").upper() == "STEAM":
        return "gas"
    vap = _num(side.get("vap_in"))
    if vap is not None and vap >= 0.5:
        return "gas"
    return "liquid"


def area_basis_ratio(d_o: float | None, d_i: float | None) -> float:
    """面积基准折算比 β = d_o / d_i。

    标准公称面积按**外径**基准,而管程膜系数按**内径**基准算,必须乘这个比值
    才能相加。几何不成立(d_i 缺失或 ≥ d_o)时返回 1.0,并由 `basis_ok=False` 报出来。
    """
    do, di = _num(d_o), _num(d_i)
    if not do or not di or di <= 0 or do <= 0 or do < di:
        return 1.0
    return do / di


def wall_resistance(
    d_o: float | None, d_i: float | None, wall_lambda: float | None = None
) -> float:
    """管壁导热热阻 R_wall = d_o·ln(d_o/d_i) / (2λ),已折算到外表面(m²·K/W)。

    材质缺省按碳钢 45 W/(m·K)(见 `WALL_LAMBDA_WMK`);几何不成立时返回 0。
    """
    do, di = _num(d_o), _num(d_i)
    lam = _num(wall_lambda) or WALL_LAMBDA_WMK
    if not do or not di or di <= 0 or do <= di or lam <= 0:
        return 0.0
    # d_o 进的是 mm,先换 m:R_wall = d_o·ln(d_o/d_i)/(2λ) 才是 m²·K/W
    return (do / 1000.0) * math.log(do / di) / (2.0 * lam)


def thermal_resistance(
    h_i: float | None, h_o: float | None, ratio: float = 1.0, r_wall: float = 0.0
) -> float | None:
    """1/U_clean(不含污垢):管内侧按 β=d_o/d_i 折到外表面,再串管壁导热。"""
    if not h_i or not h_o or h_i <= 0 or h_o <= 0:
        return None
    return ratio / h_i + (r_wall or 0.0) + 1.0 / h_o


def u_from_h(
    h_i: float | None,
    h_o: float | None,
    r_tube,
    r_shell,
    d_o: float | None = None,
    d_i: float | None = None,
    wall_lambda: float | None = None,
) -> dict:
    """由两侧膜系数与污垢算 U_clean / U_dirty。缺 h 就返回 None,不猜。

    口径(全部折算到**管外表面**,与标准公称面积 A1 同基准):

    >>> 1/U_dirty = (1/h_tube + R_tube)·d_o/d_i + R_wall + R_shell + 1/h_shell
    >>> 1/U_clean = (1/h_tube)·d_o/d_i + R_wall + 1/h_shell
    """
    ratio = area_basis_ratio(d_o, d_i)
    r_wall = wall_resistance(d_o, d_i, wall_lambda)
    basis_ok = bool(_num(d_o) and _num(d_i) and (_num(d_i) or 0) > 0 and _num(d_o) >= _num(d_i))
    clean = thermal_resistance(h_i, h_o, ratio, r_wall)
    if clean is None:
        return {
            "u_clean_wm2k": None,
            "u_dirty_wm2k": None,
            "r_total": None,
            "r_basis": round(ratio, 4),
            "r_wall": round(r_wall, 6),
            "basis_ok": basis_ok,
        }
    rt = _num(r_tube) or 0.0
    rs = _num(r_shell) or 0.0
    dirty = clean + ratio * rt + rs
    return {
        "u_clean_wm2k": round(1.0 / clean, 1),
        "u_dirty_wm2k": round(1.0 / dirty, 1),
        "r_total": round(dirty, 6),
        "r_basis": round(ratio, 4),
        "r_wall": round(r_wall, 6),
        "basis_ok": basis_ok,
    }


def _row_geometry(row) -> dict:
    if isinstance(row, standards.SeriesRow):
        return row.as_dict()
    return dict(row)


def check_combination(
    shell_passes: int | None,
    tube_passes: int | None,
    combos=None,
) -> str | None:
    """核对壳程/管程组合是否在组合表且允许使用;合法返回 None,否则返回原因。

    支持 dict 或标准表 `PassCombo` 行;组合表未给时回退内置默认四行。
    """
    combos = list(combos) if combos else data.pass_combinations()
    sp = int(shell_passes or 1)
    tp = int(tube_passes or 0)

    def _cfield(obj, key, default=None):
        return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)

    for item in combos:
        if (
            int(_cfield(item, "shell_passes", 0) or 0) == sp
            and int(_cfield(item, "tube_passes", 0) or 0) == tp
        ):
            allowed = int(_cfield(item, "allowed", 0) or 0) == 1
            return None if allowed else f"组合 {sp}/{tp} 在组合表中被禁用"
    return f"组合 {sp}/{tp} 不在允许组合表内"


def candidates(
    case: dict,
    side_props: dict | None = None,
    snap: standards.Snapshot | None = None,
    limit: int | None = 8,
) -> dict:
    """枚举标准行候选并做水力估算。

    Args:
        case: `assemble.build_row()["row"]["case"]`(含 sides / lmtd / area / u / fouling)
        side_props: `hx_props.get()` 的 `sides` 段({hot: {mu_cp,...}});缺省时按无物性处理
        snap: 标准表快照;缺省取当前生效快照
        limit: 返回候选条数上限(默认 8;传 None 返回全量供先判后截断)

    返回:
        {
          "std_skipped": bool, "a_req_m2": float|None, "estimate": dict|None,
          "candidates": [...], "props_missing": [...], "notes": [...], "blocked": bool
        }
    """
    source = snap or standards.snapshot()
    side_props = side_props or {}
    a_req = _num((case.get("area") or {}).get("required_m2"))
    duty = _num(case.get("duty_kw"))
    lmtd = case.get("lmtd") or {}
    dt = _num(lmtd.get("used_c"))
    f = _num(lmtd.get("f")) or 1.0
    dt_eff = (dt * f) if dt else None  # L1 口径(Aspen F),只作对照
    u_back = _num((case.get("u") or {}).get("back_calc_wm2k")) or _num(
        (case.get("u") or {}).get("aspen_wm2k")
    )

    notes: list[str] = []
    props_missing: list[str] = []
    for key, info in side_props.items():
        for item in info.get("missing") or []:
            label = f"{key}:{item}"
            if label not in props_missing:
                props_missing.append(label)

    base = {
        "std_skipped": source.skipped,
        "a_req_m2": a_req,
        "dt_eff_c": round(dt_eff, 2) if dt_eff else None,
        "duty_kw": duty,
        "u_back_wm2k": u_back,
        "candidates": [],
        "props_missing": props_missing,
        "notes": notes,
        "std_state": "ok" if source.usable else source.state,
    }

    if source.skipped:
        base["estimate"] = standards.estimate_ranges(a_req, source)
        notes.append(
            f"标准表状态 {source.state}:{source.reason or '未加载'};不枚举标准规格,"
            "只给理论需求面积与经验推荐范围"
        )
        return base

    if duty is None:
        notes.append(BLOCK_HINT["NO_DUTY"])
        return base
    if dt is None:
        notes.append(BLOCK_HINT["NO_DT"])
        return base
    if a_req is None:
        notes.append("缺需求面积 A_req(需要 U 或经验 U)")

    tube_fluid = case.get("tube_fluid")
    (case.get("sides") or {}).get(tube_fluid) if tube_fluid else None
    shell_key = None
    for key in ("hot", "cold", "process", "utility"):
        if key in (case.get("sides") or {}) and key != tube_fluid:
            shell_key = key
            break
    (case.get("sides") or {}).get(shell_key) if shell_key else None

    combos = data.pass_combinations(source.passes or None)
    rows = [
        r
        for r in _filter_rows(source, a_req)
        if check_combination(1, getattr(r, "tube_passes", None), combos) is None
    ]
    if not rows:
        notes.append("组合表中允许的单壳程管程规格在标准系列表里无匹配行")
        return base

    shell_code = str(
        (case.get("design") or {}).get("shell_code") or (case.get("shell_code") or "E")
    ).upper()
    built = []
    for st in rows:
        geom = _row_geometry(st)
        cand = _build_candidate(
            case,
            geom,
            side_props,
            tube_fluid,
            shell_key,
            a_req,
            duty,
            dt,
            std_row_key=geom.get("key"),
        )
        if shell_code != "E":
            cand["warnings"] = list(dict.fromkeys([*(cand.get("warnings") or []), "SHELL_PASSES"]))
            cand["shell_passes_supported"] = False
        else:
            cand["shell_passes_supported"] = True
        built.append(cand)

    base["candidates"] = _rank(built, limit)
    kept = len(base["candidates"])
    if kept < len(built):
        notes.append(
            f"共 {len(built)} 条标准行符合管程组合条件,按面积需求比接近 1 排序返回前 {kept} 条"
        )
    return base


def manual_candidate(case: dict, geom: dict, side_props: dict | None = None) -> dict | None:
    """把人工覆盖的几何算成一条候选(与标准行同口径,便于对照)。

    `geom` 字段与 `hx_design` 的 `geom_*` 对应(zip 后去掉前缀):
    shell_id_mm / tube_od_mm / tube_wall_mm / tube_length_mm / tube_passes /
    tube_pitch_mm / tube_count / arrangement / area_nominal_m2
    """
    do = _num(geom.get("tube_od_mm"))
    if not do:
        return None
    tube_fluid = case.get("tube_fluid")
    shell_key = None
    for key in ("hot", "cold", "process", "utility"):
        if key in (case.get("sides") or {}) and key != tube_fluid:
            shell_key = key
            break
    a_req = _num((case.get("area") or {}).get("required_m2"))
    duty = _num(case.get("duty_kw"))
    dt = _num((case.get("lmtd") or {}).get("used_c"))
    if not dt:
        return None
    wall = _num(geom.get("tube_wall_mm")) or 0.0
    length_mm = _num(geom.get("tube_length_mm"))
    count = int(_num(geom.get("tube_count")) or 0) or None
    area = _num(geom.get("area_nominal_m2"))
    if area is None and length_mm and length_mm > 60 and count:
        # 未手填公称面积时按管外表面积估算:π·d_o·(L − 60 mm 管板)·n,不拿 0 顶替
        area = round(math.pi * (do / 1000.0) * ((length_mm - 60.0) / 1000.0) * count, 2)
    full = {
        "std_row_key": None,
        "dn_mm": _num(geom.get("shell_id_mm")),
        "shell_id_mm": _num(geom.get("shell_id_mm")),
        "tube_od_mm": do,
        "tube_wall_mm": wall,
        "tube_id_mm": do - 2 * wall,
        "tube_length_mm": length_mm,
        # 管心距留空按 1.25·d_o 估,与标准表常见间距量级一致
        "tube_pitch_mm": _num(geom.get("tube_pitch_mm")) or round(do * 1.25, 1),
        "tube_passes": int(_num(geom.get("tube_passes")) or 1),
        "tube_count": count,
        "area_m2": area,
        "arrangement": geom.get("arrangement") or "triangular",
        "baffle_mm": _num(geom.get("baffle_mm") or geom.get("baffle_spacing_mm")),
        "geom_source": "manual",
    }
    return _build_candidate(case, full, side_props or {}, tube_fluid, shell_key, a_req, duty, dt)


def _build_candidate(
    case: dict,
    geom: dict,
    side_props: dict,
    tube_fluid: str | None,
    shell_key: str | None,
    a_req: float | None,
    duty: float | None,
    dt_base: float | None,
    std_row_key: str | None = None,
) -> dict:
    """把一条几何(标准行或人工填)算成候选:两侧水力 + U + 接管 + F_T。

    平均温差按**本条几何自己的管程数**算 F_T:单程 F=1(逆流即精确),
    多程按 1-2 / 1-2n 的 F_T(R,S)。不再沿用 L1 的 Aspen F —— 那个 F 属于
    设备实际结构,与候选行的程数无关。
    """
    tube_side = (case.get("sides") or {}).get(tube_fluid) if tube_fluid else None
    shell_side = (case.get("sides") or {}).get(shell_key) if shell_key else None
    passes = int(_num(geom.get("tube_passes")) or 1)
    sides = case.get("sides") or {}
    hot = case.get("hot") or sides.get("hot") or {}
    cold = case.get("cold") or sides.get("cold") or {}
    if passes <= 1:
        f_t, f_note = 1.0, "single_pass"
    else:
        f_t, f_note = params.ft_correction(
            hot.get("t_in_c"), hot.get("t_out_c"), cold.get("t_in_c"), cold.get("t_out_c")
        )
    dt_eff = round(dt_base * f_t, 3) if (dt_base and f_t) else None

    b = _num(geom.get("baffle_mm")) or baffle_spacing_mm(geom.get("shell_id_mm"))
    t_in = _num((tube_side or {}).get("t_in_c"))
    t_out = _num((tube_side or {}).get("t_out_c"))
    heating = (t_out > t_in) if (t_in is not None and t_out is not None) else None
    t = tube_side_flow(
        geom, tube_side or {}, side_props.get(tube_fluid or "", {}), tube_fluid, heating=heating
    )
    s = shell_side_flow(geom, shell_side or {}, side_props.get(shell_key or "", {}), b)

    # 公用工程侧是等温相变(饱和蒸汽)时,单相 Dittus-Boelter / Kern 不适用:
    # 改用 Nusselt 冷凝式(壁温近似取工艺侧平均温度)。焓差/几何不齐时仍退回
    # 「不给膜系数 + L2 边界」,由判定层给"转 EDR"的结论。
    limit = None
    util = case.get("utility") or {}
    if util.get("isothermal"):
        util_props = side_props.get("utility") or {}
        process_side = (case.get("sides") or {}).get("process") or {}
        t_process = None
        if process_side.get("t_in_c") is not None and process_side.get("t_out_c") is not None:
            t_process = (float(process_side["t_in_c"]) + float(process_side["t_out_c"])) / 2.0
        for key, side_out in ((tube_fluid, t), (shell_key, s)):
            if key != "utility":
                continue
            if util_props.get("condensing"):
                rec = utility_props.condensing_record(
                    geom,
                    util_props,
                    util.get("t_in_c"),
                    t_process,
                    inside_tubes=(tube_fluid == "utility"),
                )
                if rec.get("h_wm2k"):
                    side_out.update(rec)
                    continue
            side_out["h_wm2k"] = None
            side_out["nusselt"] = None
            side_out["dp_bar"] = None
            if "公用工程等温相变" not in side_out["missing"]:
                side_out["missing"].append("公用工程等温相变")
            limit = "UTILITY_ISOTHERMAL"

    u = u_from_h(
        t["h_wm2k"],
        s["h_wm2k"],
        (case.get("fouling") or {}).get("tube"),
        (case.get("fouling") or {}).get("shell"),
        geom.get("tube_od_mm"),
        geom.get("tube_id_mm"),
    )
    warnings = list(dict.fromkeys(t["warnings"] + s["warnings"]))
    if u["basis_ok"] is False:
        warnings.append("U_BASIS")
    item = {
        **geom,
        "std_row_key": std_row_key if std_row_key is not None else geom.get("std_row_key"),
        "area_std_m2": _num(geom.get("area_m2")),
        "area_req_m2": a_req,
        "area_ratio": round(_num(geom.get("area_m2")) / a_req, 3)
        if (a_req and _num(geom.get("area_m2")))
        else None,
        "f_t": f_t,
        "f_t_note": f_note,
        "dt_eff_c": dt_eff,
        "area_physical_m2": (
            round(duty * 1000.0 / (u["u_dirty_wm2k"] * dt_eff), 1)
            if (u["u_dirty_wm2k"] and dt_eff and dt_eff > 0 and duty)
            else None
        ),
        "area_needed_m2": (
            round(
                duty
                * 1000.0
                / (u["u_dirty_wm2k"] * dt_eff)
                * (1.0 + max(0.0, _num((case.get("area") or {}).get("margin")) or 0.0)),
                1,
            )
            if (u["u_dirty_wm2k"] and dt_eff and dt_eff > 0 and duty)
            else None
        ),
        "tube": t,
        "shell": s,
        **u,
        "nozzle": {
            "tube_in": nozzle_size(
                (tube_side or {}).get("vol_flow_m3h")
                or (side_props.get(tube_fluid or "") or {}).get("vol_flow_m3h"),
                _side_phase(tube_side or {}),
            ),
            "shell_in": nozzle_size(
                (shell_side or {}).get("vol_flow_m3h")
                or (side_props.get(shell_key or "") or {}).get("vol_flow_m3h"),
                _side_phase(shell_side or {}),
            ),
        },
        "baffle_mm": b,
        "geom_source": geom.get("geom_source") or "standard",
        "l2_limit": limit,
        "warnings": warnings,
    }
    item["area_need_ratio"] = (
        round(item["area_needed_m2"] / item["area_std_m2"], 3)
        if (item["area_needed_m2"] and item["area_std_m2"])
        else None
    )
    return item


def _filter_rows(source: standards.Snapshot, a_req: float | None = None) -> list:
    """返回全部标准行:不按 L1 经验 U 估出的 A_req 预筛,避免挤掉按 L2 自算 U 可行的行。"""
    return sorted(source.rows, key=lambda r: (r.area_m2, r.key))


def _rank(items: list[dict], limit: int | None) -> list[dict]:
    """按「需求面积 / 公称面积」最接近 1 排序;limit=None 时返回全量(供先判后截断)。"""
    return (
        sorted(items, key=_closeness_key)[:limit]
        if limit is not None
        else sorted(items, key=_closeness_key)
    )


def _closeness_key(item: dict):
    ratio = item.get("area_need_ratio")
    if ratio is None:
        ratio = item.get("area_ratio")
    distance = abs(ratio - 1.0) if isinstance(ratio, (int, float)) else 1e9
    return (
        distance,
        ratio if isinstance(ratio, (int, float)) else 1e9,
        item.get("area_std_m2") or 1e9,
    )
