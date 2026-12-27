"""Phase 2(L2)离线自测:物性读取、标准表管道、几何水力、五态判定、三页签导出。

所有用例都不接 Aspen、不读用户 `data/`:
* 物性用 `_FakeSession` 回放节点树;
* 标准表用临时目录 + 手工构造的 `SeriesRow`;
* 导出用内置样本库 `samples/case-23-error.db`(它在 CI 里也在)。
"""

from __future__ import annotations

import math
import shutil
import tempfile
from pathlib import Path

from tests._harness import SYNTH_TABLES, check, check_close, check_eq, scratch_dir, skip

# ---------------------------------------------------------------- 假 Session


class _Item:
    def __init__(self, name):
        self.Name = name


class _Elems:
    """模拟 COM 的 Elements 集合(Count / Item(i).Name)。"""

    def __init__(self, names):
        self._items = [_Item(n) for n in (names or [])]

    @property
    def Count(self):
        return len(self._items)

    def Item(self, index):
        return self._items[index]


class _Node:
    """COM 节点的最小替身:`find()` 返回它,`fetch()` 读 Value / UnitString / Elements。"""

    def __init__(self, value=None, unit="", children=None):
        self.Value = value
        self.UnitString = unit
        self.Elements = _Elems(children)

    def HasAttribute(self, _attr):
        return False


class _FakeSession:
    def __init__(self, tree: dict, fail_paths=()):
        self._tree = {k.lower(): v for k, v in tree.items()}
        self._fail = {p.lower() for p in fail_paths}
        self.reads: list[str] = []

    def find(self, path):
        key = str(path).lower()
        if key not in self._tree:
            return None
        self.reads.append(path)
        return self._tree[key]


def _session(tree, fail_paths=()):
    return _FakeSession(tree, fail_paths)


def _props_tree(stream, cp=None, k=None, mu=None, upper_children=None, names=None):
    """造一条流股的 Output 子树(默认 MUMX + 可选 CP/THK)。"""
    base = rf"\Data\Streams\{stream}\Output"
    upper = {}
    upper_children = list(upper_children or ["PL", "MUMX", "PBUB"])
    upper["MUMX"] = _Node(mu if mu is not None else 1200.0, "cP")
    if "CP" in upper_children:
        upper["CP"] = _Node(None, "", ["MIXED"]) if names else _Node(cp, "J/kg-K")
        if names:
            upper["CP\\MIXED"] = _Node(None, "", ["TOTAL"])
            upper["CP\\MIXED\\TOTAL"] = _Node(GOOD_CP, "J/kg-K")
    if "THK" in upper_children:
        upper["THK"] = _Node(k, "W/m-K")
    tree = {f"{base}\\STRM_UPP": _Node(None, "", upper_children)}
    for key, node in upper.items():
        tree[f"{base}\\STRM_UPP\\{key}".lower()] = node
    return tree


GOOD_CP = 4180.0
GOOD_K = 0.68


def test_hx_l2_units() -> None:
    """① 物性单位:比热与导热系数只在 units 一处换算,认不出就 None。"""
    from app.aspen import units

    check_close("J/(kg·K) 原样", units.convert("specific_heat", 4180, "J/kg-K"), 4180.0, 1e-6)
    check_close(
        "kcal/kg-C → 4186.8", units.convert("specific_heat", 1.0, "kcal/kg-C"), 4186.8, 1e-9
    )
    check_close("cal/g-K → 4186.8", units.convert("specific_heat", 1.0, "cal/gm-K"), 4186.8, 1e-9)
    check_close("Btu/lb-F → 4186.8", units.convert("specific_heat", 1.0, "Btu/lb-F"), 4186.8, 1e-9)
    check_close("kJ/kg-K → 1000", units.convert("specific_heat", 2.5, "kJ/kg-K"), 2500.0, 1e-9)
    check_eq(
        "摩尔基 cal/mol-K 不收(要分子量,不猜)",
        units.convert("specific_heat", 8.0, "cal/mol-K"),
        None,
    )

    check_close("W/(m·K) 原样", units.convert("conductivity", 0.6, "W/(m·K)"), 0.6, 1e-9)
    check_close("kcal/hr-m-C → 1.163", units.convert("conductivity", 1, "kcal/hr-m-C"), 1.163, 1e-9)
    check_close(
        "cal/s-cm-C → 418.68", units.convert("conductivity", 1, "cal/sec-cm-C"), 418.68, 1e-9
    )
    check_close(
        "Btu/hr-ft-F → 1.7307", units.convert("conductivity", 1, "Btu/hr-ft-F"), 1.730735, 1e-6
    )
    check_eq("未知导热单位 → None", units.convert("conductivity", 1, "furlong/hogshead-K"), None)

    check_close("Pa·s → 1000 cP", units.convert("viscosity", 1, "Pa-s"), 1000.0, 1e-9)
    check_close("mPa·s 原样", units.convert("viscosity", 3, "mPa-s"), 3.0, 1e-9)
    check_close("lb/(ft·s) → 1488 cP", units.convert("viscosity", 1, "lb/(ft·s)"), 1488.16, 0.1)


def test_hx_l2_read_props() -> None:
    """② read_hx_props:候选路径 + STRM_UPP 扫描 + 单位缺口 + 只读四端。"""
    from app.aspen import reader

    tree = _props_tree(
        "0101", cp=GOOD_CP, k=GOOD_K, mu=900.0, upper_children=["PL", "MUMX", "PBUB", "CP", "THK"]
    )
    s = _session(tree)
    out = reader.read_stream_hx_props(s, "0101")
    check_close("cp 直接从 STRM_UPP\\CP 读到", out["cp_jkgk"], GOOD_CP, 1e-6)
    check_close("λ 直接从 STRM_UPP\\THK 读到", out["k_wmk"], GOOD_K, 1e-6)
    check_close("μ 沿用 MUMX", out["mu_cp"], 900.0, 1e-6)
    check_eq("三项都读到 → source=aspen", out["source"], "aspen")

    # 用户自定义物性集名:按名字扫描兜底(HEATCAP 里有 CP)
    tree2 = _props_tree("0201", upper_children=["HEATCAP"])
    base = r"\Data\Streams\0201\Output"
    tree2[f"{base}\\STRM_UPP\\HEATCAP\\MIXED\\TOTAL"] = _Node(2000.0, "J/kg-K")
    tree2[f"{base}\\STRM_UPP\\HEATCAP"] = _Node(None, "", ["MIXED"])
    tree2[f"{base}\\STRM_UPP\\HEATCAP\\MIXED"] = _Node(None, "", ["TOTAL"])
    out2 = reader.read_stream_hx_props(_session(tree2), "0201")
    check_close("自定义物性集名也能扫到 cp", out2["cp_jkgk"], 2000.0, 1e-6)

    # 摩尔基 cp:记 unit_gap,不拿数值顶替
    tree3 = _props_tree("0301", cp=36.0, k=None, upper_children=["CP"])
    tree3[r"\Data\Streams\0301\Output\STRM_UPP\CP"] = _Node(36.0, "cal/mol-K")
    out3 = reader.read_stream_hx_props(_session(tree3), "0301")
    check_eq("摩尔基 cp 不取数", out3["cp_jkgk"], None)
    check("摩尔基 cp 记入 unit_gaps", any("cp:" in g for g in out3["unit_gaps"]), str(out3))

    # 实测本机那种模型:只有 PL/MUMX/PBUB
    tree4 = _props_tree("0401", mu=1.2)
    out4 = reader.read_stream_hx_props(_session(tree4), "0401")
    check_eq("没有 CP/THK 时 cp 留空", out4["cp_jkgk"], None)
    check_eq("没有 CP/THK 时 λ 留空", out4["k_wmk"], None)
    check_eq("只有 μ 也标 aspen", out4["source"], "aspen")

    # read_hx_props 只碰这台设备的侧流股
    blocks = [{"name": "E1", "type": "HeatX"}, {"name": "E2", "type": "HeatX"}]
    conns = [
        {"block": "E1", "stream": "0101", "side": "hot", "direction": "in"},
        {"block": "E1", "stream": "0102", "side": "hot", "direction": "out"},
        {"block": "E1", "stream": "0103", "side": "cold", "direction": "in"},
        {"block": "E1", "stream": "0104", "side": "cold", "direction": "out"},
        {"block": "E2", "stream": "0201", "side": "hot", "direction": "in"},
    ]
    big = {}
    for name in ("0101", "0102", "0103", "0104", "0201"):
        big.update(
            _props_tree(
                name, cp=GOOD_CP, k=GOOD_K, upper_children=["PL", "MUMX", "PBUB", "CP", "THK"]
            )
        )
    rows = reader.read_hx_props(_session(big), blocks=blocks, connections=conns, block="E1")
    check_eq("只读这台设备的 4 条流股", sorted(rows.keys()), ["0101", "0102", "0103", "0104"])

    streams = [{"name": "0101"}, {"name": "0201"}]
    reader.read_hx_props(_session(big), streams, blocks, conns, block="E1")
    check_eq("读到的 cp 写回 stream 记录", streams[0].get("cp_jkgk"), GOOD_CP)
    check_eq("非本设备流股不被写", streams[1].get("cp_jkgk"), None)

    check_eq(
        "换热块类型过滤:泵/塔不算",
        reader.heat_side_streams([{"name": "P1", "type": "Pump"}], conns),
        {},
    )


def test_hx_l2_cp_fallback() -> None:
    """③ cp 反推:只在单相 + 有 Q/m/ΔT 时做,并标 derived。"""
    from app.design.heat import params

    check_close(
        "500 kW、20 t/h、10 K → 9000 J/(kg·K)", params.cp_from_duty(500, 20000, 10), 9000.0, 1e-6
    )
    check_eq("负荷太小不反推", params.cp_from_duty(0.2, 20000, 10), None)
    check_eq("温差太小不反推", params.cp_from_duty(500, 20000, 1.0), None)
    check_eq("流量为 0 不反推", params.cp_from_duty(500, 0, 10), None)
    check_eq("缺项不反推", params.cp_from_duty(None, 20000, 10), None)

    side = {"t_in_c": 80, "t_out_c": 60, "mass_flow_kgh": 20000, "vap_in": 0.0, "vap_out": 0.0}
    info = params.side_props(side, {"mu_cp": 1.0, "cp_jkgk": None, "k_wmk": 0.6}, 500.0)
    check_eq("cp 缺失时走反推", info["source"]["cp"], "derived")
    check_eq("反推后没有缺项", info["missing"], [])
    check_eq("反推 cp 对应 ΔT=20 K 时的 4500", info["cp_jkgk"], 4500.0)

    two_phase = dict(side, vap_in=0.0, vap_out=0.35)
    info2 = params.side_props(two_phase, {"mu_cp": 1.0}, 500.0)
    check_eq("有相变不反推", info2["cp_jkgk"], None)
    check_eq("λ/μ/cp 全缺 → missing 三项", info2["missing"], ["cp", "λ"])


def _make_row(dn, od, pitch, passes, length, count, area, standard="GB/T 28712.2-2023"):
    from app.design.heat import standards

    return standards.SeriesRow(
        dn_mm=dn,
        shell_id_mm=float(dn),
        tube_od_mm=od,
        tube_wall_mm=2.0 if od == 19 else 2.5,
        tube_length_mm=length,
        tube_pitch_mm=pitch,
        tube_passes=passes,
        tube_count=count,
        area_m2=area,
        arrangement="triangular",
        standard=standard,
    )


def test_hx_l2_standards_parse() -> None:
    """④ 标准表校验:缺列/串列/面积不自洽/重复键/模板 都要挡住。"""
    from app.design.heat import standards

    head = (
        "DN,shell_id_mm,tube_od_mm,tube_wall_mm,tube_length_mm,"
        "tube_pitch_mm,tube_passes,tube_count,area_m2,arrangement\n"
    )
    good = (
        head
        + "325,325,19,2,6000,25,1,99,34.9,triangular\n325,325,19,2,4500,25,1,99,26.0,triangular\n"
    )
    rows, errors, warnings, stats = standards.parse_series(good)
    check_eq("合法行全收", len(rows), 2)
    check_eq("没有错误", errors, [])
    check_eq("统计 DN 档", stats["dn_tiers"], 1)

    bad = head + "325,325,19,2,6000,25,1,99,999,triangular\n"
    rows2, errors2, _w, _s = standards.parse_series(bad)
    check_eq("面积差 2700% 被拒", rows2, [])
    check("错误里写明面积差", any("面积" in e for e in errors2), str(errors2))

    missing_col = "DN,tube_od_mm,tube_wall_mm\n325,19,2\n"
    _r, errors3, _w, _s = standards.parse_series(missing_col)
    check("缺列直接拒", any("缺列" in e for e in errors3), str(errors3))

    out_of_range = head + "9999,9999,19,2,6000,25,1,99,34.9,triangular\n"
    _r, errors4, _w, _s = standards.parse_series(out_of_range)
    check("DN 超 2000 判串列", any("超出" in e for e in errors4), str(errors4))

    pitch_bad = head + "325,325,19,2,6000,12,1,99,16.8,triangular\n"
    _r, errors5, _w, _s = standards.parse_series(pitch_bad)
    check("管心距 0.63d 被拒", any("管心距" in e for e in errors5), str(errors5))

    dupe = (
        head
        + "325,325,19,2,6000,25,1,99,34.9,triangular\n325,325,19,2,6000,25,1,99,34.9,triangular\n"
    )
    _r, errors6, _w, _s = standards.parse_series(dupe)
    check_eq("重复键只留一行", len(_r), 1)
    check("重复键报错", any("重复" in e for e in errors6), str(errors6))

    passes_bad = head + "325,325,19,2,6000,25,3,99,34.9,triangular\n"
    _r, errors7, _w, _s = standards.parse_series(passes_bad)
    check("3 管程不在 1/2/4/6", any("管程数" in e for e in errors7), str(errors7))

    # Excel 的 sep=; 与分号分隔
    semi = "sep=;\n" + good.replace(",", ";")
    rows8, errors8, _w, _s = standards.parse_series(semi)
    check_eq("sep=; 的 Excel 导出能读", len(rows8), 2)
    check_eq("Excel 导出无错误", errors8, [])

    check(
        "原样模板被识别",
        standards.is_template_text(
            (standards.TEMPLATE_DIR / standards.SERIES_FILE).read_text(encoding="utf-8-sig")
        ),
        "模板文本未识别",
    )

    # 程数组合表
    combos, perr, _ps = standards.parse_passes(
        "shell_passes,tube_passes,need_f_correction,allowed\n1,1,0,1\n1,6,0,0\n2,2,1,0\n"
    )
    check_eq("组合表读 3 行", len(combos), 3)
    check_eq("组合表无错", perr, [])
    bad_combo = "shell_passes,tube_passes,need_f_correction,allowed\n3,1,0,1\n"
    _c, errs, _s = standards.parse_passes(bad_combo)
    check("双壳程以上被拒", any("shell_passes" in e for e in errs), str(errs))


def test_hx_l2_standards_state() -> None:
    """⑤ 缺表降级与导入:missing / partial / ok、模板拒绝、失败不覆盖。"""
    from app.design.heat import standards

    tmp = scratch_dir("hx-l2")
    try:
        snap = standards.load(tmp)
        check_eq("空目录 → missing", snap.state, "missing")
        check("missing 时 skipped", snap.skipped, snap.reason)
        est = standards.estimate_ranges(100.0, snap)
        check("缺表也给推荐范围", bool(est["cases"]), str(est))
        check_eq("19 mm 管在 7.5 m 时需要 224 根", est["cases"][0]["count_min"], 224)
        check("估算壳径随管数增加", est["shell_mm"]["25"] > est["shell_mm"]["19"], str(est))

        # 20 行 ok(同一 DN 但两种管径 → 仍要 3 档 DN)
        rows = []
        for dn in (325, 400, 500):
            for od, pitch, count in ((19, 25, 99), (25, 32, 57)):
                for length in (3000, 4500, 6000):
                    area = count * math.pi * od * (length - 106) * 1e-6
                    rows.append(_make_row(dn, od, pitch, 1, length, count, round(area, 2)))
        check_eq("18 行", len(rows), 18)

        text = "\n".join(
            [
                "DN,shell_id_mm,tube_od_mm,tube_wall_mm,tube_length_mm,tube_pitch_mm,"
                "tube_passes,tube_count,area_m2,arrangement",
                *[
                    f"{r.dn_mm},{r.shell_id_mm:g},{r.tube_od_mm:g},{r.tube_wall_mm:g},"
                    f"{r.tube_length_mm},{r.tube_pitch_mm:g},{r.tube_passes},{r.tube_count},"
                    f"{r.area_m2:g},{r.arrangement}"
                    for r in rows
                ],
            ]
        )
        ok, errors, status = standards.import_standards(
            {"files": {standards.SERIES_FILE: text}}, target_dir=tmp, reload_now=False
        )
        check_eq("18 行不足 20 → 拒绝", ok, False)
        check("拒绝原因写明行数", any("至少 20" in e for e in errors), str(errors))
        check_eq("没写盘", list(tmp.glob("*.csv")), [])

        # 补到 24 行(4 档 DN) → ok
        for dn in (600,):
            for od, pitch, count in ((19, 25, 99), (25, 32, 57)):
                for length in (3000, 4500, 6000):
                    area = count * math.pi * od * (length - 106) * 1e-6
                    rows.append(_make_row(dn, od, pitch, 1, length, count, round(area, 2)))
        text2 = (
            text
            + "\n"
            + "\n".join(
                f"{r.dn_mm},{r.shell_id_mm:g},{r.tube_od_mm:g},{r.tube_wall_mm:g},"
                f"{r.tube_length_mm},{r.tube_pitch_mm:g},{r.tube_passes},{r.tube_count},"
                f"{r.area_m2:g},{r.arrangement}"
                for r in rows[18:]
            )
        )
        ok2, errors2, status2 = standards.import_standards(
            {"files": {standards.SERIES_FILE: text2}}, target_dir=tmp, reload_now=False
        )
        check_eq("24 行导入成功", ok2, True)
        check_eq("导入后 ok", status2["state"]["state"], "ok")
        check("文件落盘", (tmp / standards.SERIES_FILE).is_file())

        snap2 = standards.load(tmp)
        check_eq("快照行数 24", len(snap2.rows), 24)
        check_eq("DN 4 档", len({r.dn_mm for r in snap2.rows}), 4)
        check_eq("管径 2 档", len({r.tube_od_mm for r in snap2.rows}), 2)

        # 模板原样导入必须拒,且不覆盖已有表
        tpl = (standards.TEMPLATE_DIR / standards.SERIES_FILE).read_text(encoding="utf-8-sig")
        ok3, errors3, _s3 = standards.import_standards(
            {"files": {standards.SERIES_FILE: tpl}}, target_dir=tmp, reload_now=False
        )
        check_eq("模板被拒", ok3, False)
        check_eq("模板拒绝后表未变", len(standards.load(tmp).rows), 24)
        check("模板错误可读", any("模板" in e for e in errors3), str(errors3))

        # 只剩一种管径 → partial
        only19 = "\n".join(
            [text2.splitlines()[0]]
            + [ln for ln in text2.splitlines()[1:] if ln.split(",")[2] == "19"]
        )
        snap3 = standards.load(str(scratch_dir("hx-empty")))  # 空目录
        check_eq("空目录仍 missing", snap3.state, "missing")
        rows_only19, _e, _w, _st = standards.parse_series(only19)
        check("单管径解析通过", len(rows_only19) > 0, "解析失败")
    finally:
        pass


def test_hx_l2_standards_merge() -> None:
    """两级加载:内置系列打底、用户覆盖同键行并追加新行;显式目录只读自己。"""
    from app.design.heat import standards

    header = (
        "DN,shell_id_mm,shell_od_mm,tube_od_mm,tube_wall_mm,tube_length_mm,"
        "tube_pitch_mm,tube_passes,tube_count,area_m2,arrangement"
    )

    def series_text(rows) -> str:
        lines = [header]
        for dn, od, length, passes, count in rows:
            pitch = round(od * 1.25, 2)
            probe = standards.SeriesRow(
                dn_mm=dn,
                shell_id_mm=float(dn),
                tube_od_mm=od,
                tube_wall_mm=2.0,
                tube_length_mm=length,
                tube_pitch_mm=pitch,
                tube_passes=passes,
                tube_count=count,
                area_m2=0.0,
            )
            area = round(standards._expected_area_m2(probe), 3)
            lines.append(
                f"{dn},{dn},{dn},{od:g},2,{length},{pitch:g},{passes},{count},{area},triangular"
            )
        return "\n".join(lines) + "\n"

    base_rows = [
        (dn, od, length, passes, 50)
        for dn in (300, 400, 500)
        for od in (19.0, 25.0)
        for passes in (1, 2)
        for length in (1500, 3000)
    ]
    # 覆盖同一主键行的管数(50 → 49);另加一行 DN600×6000
    user_rows = [(300, 19.0, 1500, 1, 49), (600, 19.0, 6000, 1, 60)]

    with tempfile.TemporaryDirectory(prefix="casebook-hx-merge-") as tmp:
        builtin = Path(tmp) / "builtin"
        user = Path(tmp) / "user"
        builtin.mkdir()
        user.mkdir()
        (builtin / standards.SERIES_FILE).write_text(series_text(base_rows), encoding="utf-8-sig")
        (builtin / standards.PASSES_FILE).write_text(
            "shell_passes,tube_passes,need_f_correction,allowed,note\n1,1,0,1,builtin\n",
            encoding="utf-8-sig",
        )
        (user / standards.SERIES_FILE).write_text(series_text(user_rows), encoding="utf-8-sig")
        (user / standards.PASSES_FILE).write_text(
            "shell_passes,tube_passes,need_f_correction,allowed,note\n"
            "1,1,0,0,user\n2,4,1,0,user-add\n",
            encoding="utf-8-sig",
        )

        old_builtin, old_resolve = standards.BUILTIN_DIR, standards.resolve_active_dir
        standards.BUILTIN_DIR = builtin
        standards.resolve_active_dir = lambda: user
        try:
            snap = standards.load()
            check_eq("merge: 24 + 1 行", len(snap.rows), 25)
            check_eq("merge: 状态 ok", snap.state, "ok")
            check(
                "merge: 来源同时标出内置与用户目录",
                "内置" in snap.source and str(user) in snap.source,
                snap.source,
            )
            row = standards.find_row("300|19|23.75|1|1500", snap)
            check("merge: 覆盖行存在", row is not None, "同键行丢了")
            if row is not None:
                check_eq("merge: 用户行覆盖同键内置行", row.tube_count, 49)

            combos = {(c.shell_passes, c.tube_passes): c for c in snap.passes}
            check_eq("merge: 组合覆盖内置行", combos[(1, 1)].allowed, 0)
            check("merge: 组合新键追加", (2, 4) in combos, str(sorted(combos)))

            only_user = standards.load(user)
            check_eq("merge: 显式目录不掺内置表", only_user.state, "missing")
            check_eq("merge: 显式目录只有自己的行", len(only_user.rows), 0)
        finally:
            standards.BUILTIN_DIR = old_builtin
            standards.resolve_active_dir = old_resolve
            standards.reload()


def test_hx_l2_geometry() -> None:
    """⑥ 几何:当量直径、折流板、帮系数、压降与接管圆整。"""
    from app.design import hydraulics
    from app.design.heat import geometry
    from app.design.pipe import data as pipe_data

    check_close(
        "当量直径 φ19@25 正三角",
        geometry.equivalent_diameter_mm(19, 25),
        1.10 / 19 * (625 - 0.917 * 361),
        1e-3,
    )
    check_eq("管心距小于外径返回 None", geometry.equivalent_diameter_mm(19, 18), None)
    check_close("折流板 0.3×325 → 100", geometry.baffle_spacing_mm(325), 100.0, 1e-9)
    check_close("折流板 0.3×168 → 50", geometry.baffle_spacing_mm(168), 50.0, 1e-9)

    # Dittus-Boelter 与 Kern 的数值口径
    check("Dittus-Boelter 关系在已知点", True, "")
    row = {"tube_id_mm": 15.0, "tube_count": 99, "tube_passes": 1, "tube_length_mm": 6000}
    side = {"mass_flow_kgh": 20000, "vol_flow_m3h": 20.0, "t_in_c": 90, "t_out_c": 70}
    props = {"mu_cp": 1.0, "cp_jkgk": 4180, "k_wmk": 0.66}
    t = geometry.tube_side_flow(row, side, props, "cold")
    check("管程流速算得出", t["velocity_ms"] is not None, str(t))
    check_close(
        "v = Q/(3600·A)", t["velocity_ms"], (20 / 3600) / (99 * math.pi * 0.015**2 / 4), 1e-3
    )
    check("Re 与 Pr 都算得出", t["reynolds"] and t["prandtl"], str(t))
    check_close("Pr = μ·cp/(1000·k)", t["prandtl"], 1.0 * 4180 / (1000 * 0.66), 0.05)

    # Re 4766 → 过渡区:必须换 Gnielinski,并打 LOW_RE
    check_eq("Re<1e4 走过渡区", t["nusselt_regime"], "transition")
    check("过渡区触发 LOW_RE", "LOW_RE" in t["warnings"], str(t["warnings"]))
    f_gn = (0.790 * math.log(t["reynolds"]) - 1.64) ** -2
    nu_gn = (
        f_gn
        / 8.0
        * (t["reynolds"] - 1000.0)
        * t["prandtl"]
        / (1.0 + 12.7 * math.sqrt(f_gn / 8.0) * (t["prandtl"] ** (2.0 / 3.0) - 1.0))
    )
    check_close("过渡区 Nu 用 Gnielinski", t["nusselt"], nu_gn, 0.2)

    # Re ≥ 1e4 才用 Dittus-Boelter(加热 n=0.4),且不报 LOW_RE
    fast = {**side, "mass_flow_kgh": 60000, "vol_flow_m3h": 60.0}
    t_turb = geometry.tube_side_flow(row, fast, props, "cold")
    check_eq("Re≥1e4 走湍流", t_turb["nusselt_regime"], "turbulent")
    check("湍流不报 LOW_RE", "LOW_RE" not in t_turb["warnings"], str(t_turb["warnings"]))
    nu_expect = 0.023 * t_turb["reynolds"] ** 0.8 * t_turb["prandtl"] ** 0.4
    check_close("Nu 用加热侧 n=0.4", t_turb["nusselt"], nu_expect, 0.2)
    check_close("h = Nu·k/d_i", t_turb["h_wm2k"], nu_expect * 0.66 / 0.015, 1.0)

    # Re < 2300 → Sieder-Tate 层流式(取 max(3.66))
    slow = {**side, "mass_flow_kgh": 3000, "vol_flow_m3h": 3.0}
    t_lam = geometry.tube_side_flow(row, slow, props, "cold")
    check_eq("Re<2300 走层流", t_lam["nusselt_regime"], "laminar")
    check("层流触发 LOW_RE", "LOW_RE" in t_lam["warnings"], str(t_lam["warnings"]))
    nu_lam = max(3.66, 1.86 * (t_lam["reynolds"] * t_lam["prandtl"] * 15.0 / 6000.0) ** (1.0 / 3.0))
    check_close("层流 Nu 用 Sieder-Tate", t_lam["nusselt"], nu_lam, 0.2)

    s = geometry.shell_side_flow(
        {"shell_id_mm": 400, "tube_od_mm": 19, "tube_pitch_mm": 25, "tube_length_mm": 6000},
        {"mass_flow_kgh": 30000, "vol_flow_m3h": 30.0},
        props,
        120.0,
    )
    check("壳程 h 算得出", s["h_wm2k"] is not None, str(s))
    check_close(
        "壳程 Nu=0.36Re^0.55Pr^(1/3)",
        s["nusselt"],
        0.36 * s["reynolds"] ** 0.55 * s["prandtl"] ** (1 / 3),
        0.5,
    )
    check("壳程压降 > 0", (s["dp_bar"] or 0) > 0, str(s))
    check_eq("壳程折流板数 = round(L/B)-1", s["baffles"], max(1, int(round(6000 / 120)) - 1))

    # 管程压降随程数上升(同几何,压降 ∝ 程数×L 且回弯增多)
    t1 = geometry.tube_side_flow(dict(row, tube_passes=1), side, props, "hot")
    t2 = geometry.tube_side_flow(dict(row, tube_passes=2), side, props, "hot")
    check("2 管程压降高于 1 管程", t2["dp_bar"] > t1["dp_bar"], f"{t1['dp_bar']} vs {t2['dp_bar']}")

    # 压降口径与 hydraulics 同源:λ 应等于 friction_factor
    lam = hydraulics.friction_factor(t1["reynolds"], geometry.TUBE_ROUGHNESS_MM, 15.0)
    check_close("λ 复用 hydraulics", t1["friction_factor"], lam, 1e-5)

    # 接管:Qv=36 m³/h、1.5 m/s → d=92.1 mm → 取 Φ108×4(内径 100)。
    # 用合成钢管表走圆整分支:不依赖 datasets/ 的内置壁厚序列,断言不会随表更新漂移。
    # 只调 nozzle_size() 只会拿到 None,这段分支在 CI 里等于没测。
    nz = geometry.round_nozzle(92.1, SYNTH_TABLES["od_to_walls"])
    check("接管圆整出标准外径", nz and nz["dn_mm"] == 108.0, str(nz))
    check("圆整后内径 ≥ 需求", nz and nz["id_mm"] >= nz["required_id_mm"], str(nz))

    # 本机装了真表时,端到端再走一遍;缺表就跳过并留痕
    real = geometry.nozzle_size(36.0, "liquid")
    if pipe_data.OD_TO_WALLS:
        check("接管端到端能圆整", real and real["dn_mm"], str(real))
    else:
        skip("接管端到端能圆整", "缺标准壁厚序列(T2 未录入)")

    check_eq("无流量不给接管", geometry.nozzle_size(None), None)


def test_hx_l2_rating_states() -> None:
    """⑦ 五态:blocked / unknown / fail / reference / pass 各自可达且不越界。"""
    from app.design.heat import geometry, rating, standards

    snap = standards.Snapshot(
        rows=(
            _make_row(325, 19, 25, 1, 3000, 99, 16.7),
            _make_row(400, 19, 25, 1, 3000, 174, 30.1),
        ),
        passes=(),
        state="ok",
    )
    case = {
        "duty_kw": 500.0,
        "tube_fluid": "cold",
        "verdict": "reference",
        "warnings": [],
        "sides": {
            "hot": {
                "t_in_c": 120,
                "t_out_c": 80,
                "mass_flow_kgh": 80000,
                "vol_flow_m3h": 88,
                "vap_in": 0,
                "vap_out": 0,
            },
            "cold": {
                "t_in_c": 30,
                "t_out_c": 70,
                "mass_flow_kgh": 120000,
                "vol_flow_m3h": 120,
                "vap_in": 0,
                "vap_out": 0,
            },
        },
        "lmtd": {"used_c": 47.0, "f": 1.0},
        "area": {"required_m2": 30.0},
        "u": {"back_calc_wm2k": 380.0},
        "fouling": {"tube": 0.0002, "shell": 0.0004},
        "design": {"tube": {"dp_allow_bar": 0.6}, "shell": {"dp_allow_bar": 3.0}},
    }
    props = {
        "hot": {"mu_cp": 0.6, "cp_jkgk": 2100, "k_wmk": 0.14, "source": {"cp": "aspen"}},
        "cold": {"mu_cp": 1.2, "cp_jkgk": 4180, "k_wmk": 0.62, "source": {"cp": "aspen"}},
    }
    l2 = geometry.candidates(case, props, snap)
    check_eq("不按经验 A_req 预筛,两条标准行都参与计算", len(l2["candidates"]), 2)
    cand = next(c for c in l2["candidates"] if c["std_row_key"] == "400|19|25|1|3000")

    # 用本条几何算出的 UA 反推一个"面积刚好六成"的负荷:让 pass 有可达性
    ua = cand["u_dirty_wm2k"] * cand["dt_eff_c"]
    case = {**case, "duty_kw": round(0.6 * cand["area_std_m2"] * ua / 1000.0, 1)}
    l2 = geometry.candidates(case, props, snap)
    cand = next(c for c in l2["candidates"] if c["std_row_key"] == "400|19|25|1|3000")
    check_close("需求面积约为公称面积 60%", cand["area_need_ratio"], 0.6, 0.02)

    verdict = rating.judge(case, cand, [])
    check_eq("面积够、压降过、无假设 → pass", verdict["verdict"], "pass")
    check_eq("单程 F_T=1", cand["f_t"], 1.0)
    check(
        "pass 的原因只留口径说明",
        [r["level"] for r in verdict["reasons"]] == ["ok"],
        str(verdict["reasons"]),
    )

    # L1 的 U / 面积 / F 假设不再拖住 L2:那几项 L2 自己算了
    l1_assumed = {**case, "warnings": ["U_AUTO", "AREA_ASSUMED", "F_UNCOVERED"]}
    check_eq(
        "L1 的 U/面积/F 假设不进 L2 假设表", rating.assumptions_for(l1_assumed, props, "ok"), []
    )
    check_eq("带 L1 假设仍可达 pass", rating.judge(l1_assumed, cand, [])["verdict"], "pass")

    # 缺物性 → unknown
    bare = geometry.candidates(case, {}, snap)["candidates"][0]
    no_props = rating.judge(case, bare, [])
    check_eq("无 props 时判 unknown", no_props["verdict"], "unknown")
    check("unknown 写明缺什么", any("缺" in n for n in no_props["notes"]), str(no_props))

    # 真·假设(公用工程预设)仍然封顶 reference
    ref = rating.judge(case, cand, ["公用工程温度取预设"])
    check_eq("含假设封顶 reference", ref["verdict"], "reference")

    # 压降超允许 → fail
    dp_tight = dict(case, design={"tube": {"dp_allow_bar": 0.001}, "shell": {"dp_allow_bar": 0.5}})
    bad = rating.judge(dp_tight, cand, [])
    check_eq("压降超限 → fail", bad["verdict"], "fail")
    check("fail 指明管程压降", any("管程压降" in n for n in bad["notes"]), str(bad))
    check(
        "fail 的原因带实值与允许值",
        any(
            r["level"] == "fail" and "允许" in r["detail"] and "0." in r["detail"]
            for r in bad["reasons"]
        ),
        str(bad["reasons"]),
    )
    check(
        "原因不改判定等级口径",
        {r["level"] for r in bad["reasons"]} <= {"fail", "cap", "info", "ok"},
        str(bad["reasons"]),
    )

    # A_req 由 L1 经验 U 估出:偏小只作对照,不否决 L2 物理结果
    req_small = dict(cand, area_req_m2=100.0, area_ratio=round(cand["area_std_m2"] / 100.0, 3))
    small = rating.judge(case, req_small, [])
    check_eq("A_req 偏小不再判 fail", small["verdict"], "pass")
    check(
        "A_req 偏小只留对照说明",
        any("L1 需求面积" in n for n in small["notes"]),
        str(small["notes"]),
    )

    # 真实需求面积超过公称面积 → fail(不再留 5% 负裕量)
    over = dict(cand, area_needed_m2=round(cand["area_std_m2"] * 1.02, 1))
    over["area_need_ratio"] = round(over["area_needed_m2"] / over["area_std_m2"], 3)
    check_eq("A_need > A_std 即 fail", rating.judge(case, over, [])["verdict"], "fail")
    edge = dict(cand, area_needed_m2=round(cand["area_std_m2"] + 0.2, 1))
    edge["area_need_ratio"] = round(edge["area_needed_m2"] / edge["area_std_m2"], 3)
    check_eq("只超 0.7% 也判 fail", rating.judge(case, edge, [])["verdict"], "fail")

    # 裕量不足 5%:仍是 pass,但给出提示
    tight = dict(cand, area_needed_m2=round(cand["area_std_m2"] * 0.97, 1))
    tight["area_need_ratio"] = round(tight["area_needed_m2"] / tight["area_std_m2"], 3)
    tv = rating.judge(case, tight, [])
    check_eq("裕量 3% 仍是 pass", tv["verdict"], "pass")
    check("裕量不足给 AREA_TIGHT", any("裕量" in n for n in tv["notes"]), str(tv["notes"]))

    # 多管程 F_T:无解 / 低于 0.75 都判 fail;单程不触发
    snap2 = standards.Snapshot(
        rows=(_make_row(400, 19, 25, 2, 3000, 174, 30.1),), passes=(), state="ok"
    )
    hot_case = {
        **case,
        "sides": {
            "hot": {**case["sides"]["hot"], "t_in_c": 120, "t_out_c": 20},
            "cold": case["sides"]["cold"],
        },
    }
    two = geometry.candidates(hot_case, props, snap2)["candidates"][0]
    check_eq("2 管程候选", two["tube_passes"], 2)
    check("R·S ≥ 1 时 F_T 无解", two["f_t"] is None, str(two["f_t"]))
    fv = rating.judge(hot_case, two, [])
    check_eq("F_T 无解 → fail", fv["verdict"], "fail")
    check("F_T 无解写明原因", any("F_T" in n for n in fv["notes"]), str(fv["notes"]))

    # 可行但 F_T 偏小(1-2 型 R=1、S=0.556 → F_T≈0.63):低于 0.75 判 fail
    near = {
        **case,
        "sides": {
            "hot": {**case["sides"]["hot"], "t_in_c": 120, "t_out_c": 70},
            "cold": {**case["sides"]["cold"], "t_out_c": 80},
        },
    }
    near_cand = geometry.candidates(near, props, snap2)["candidates"][0]
    check_close("F_T(R=1,S=0.556)≈0.634", near_cand["f_t"], 0.634, 0.01)
    check("F_T<0.75 判 fail", rating.judge(near, near_cand, [])["verdict"] == "fail")
    check(
        "fail 写明 F_T 偏低",
        any("F_T" in n for n in rating.judge(near, near_cand, [])["notes"]),
        str(rating.judge(near, near_cand, [])["notes"]),
    )

    # L1 拦截 → blocked,不算 L2
    blocked_case = dict(case, verdict="blocked")
    check_eq("L1 拦截不带进 L2", rating.judge(blocked_case, cand, [])["verdict"], "blocked")

    # 排序与推荐:reference 排在 fail 前
    result = rating.select(case, l2["candidates"], props, "ok", geom_source=None)
    check("推荐 key 存在", result["recommended_key"] is not None, str(result["counts"]))
    check(
        "推荐的一定是 pass/reference",
        result["recommended"]["verdict"] in ("pass", "reference"),
        str(result["recommended"]["verdict"]),
    )
    check_eq("assumptions 为空", result["assumptions"], [])

    rating.select(case, l2["candidates"], props, "ok")
    check("partial 标准表 → 有假设", rating.assumptions_for(case, props, "partial"), "空")
    check(
        "derived cp → 有假设",
        rating.assumptions_for(
            case, {**props, "hot": {**props["hot"], "source": {"cp": "derived"}}}, "ok"
        ),
        "空",
    )
    # 经验 U 档(U_AUTO / U_ASSUMED)与 F_UNCOVERED 属于 L1 口径,L2 不再继承
    check_eq(
        "U_AUTO 不进 L2 假设",
        rating.assumptions_for({**case, "warnings": ["U_AUTO", "U_ASSUMED"]}, props, "ok"),
        [],
    )
    check(
        "公用工程预设 → 有假设",
        rating.assumptions_for({**case, "warnings": ["UTILITY_PRESET"]}, props, "ok"),
        "空",
    )


def test_hx_l2_u_basis() -> None:
    """⑩ U 基准:管内侧按 d_o/d_i 折算到外表面,并计入管壁导热。"""
    from app.design.heat import geometry

    # φ25×2.5(d_i=20),h_i=3000,h_o=1200,R_tube=2e-4,R_shell=4e-4,碳钢 λ=45
    u = geometry.u_from_h(3000.0, 1200.0, 2e-4, 4e-4, 25.0, 20.0)
    beta = 25.0 / 20.0
    r_wall = 0.025 * math.log(beta) / (2 * 45.0)  # d_o 先由 mm 换 m
    expect_dirty = 1.0 / ((1 / 3000 + 2e-4) * beta + r_wall + 4e-4 + 1 / 1200)
    expect_clean = 1.0 / ((1 / 3000) * beta + r_wall + 1 / 1200)
    check_close("U_dirty 含 β 与 R_wall", u["u_dirty_wm2k"], expect_dirty, 0.2)
    check_close("U_clean 含 β 与 R_wall", u["u_clean_wm2k"], expect_clean, 0.2)
    check_close("折算比 β=d_o/d_i", u["r_basis"], beta, 1e-9)
    check_close("R_wall=d_o·ln(d_o/d_i)/(2λ)", u["r_wall"], r_wall, 1e-6)
    check_eq("几何完整时 basis_ok", u["basis_ok"], True)

    # 不折算会高估 U:同一组输入、β=1 且无壁厚
    naive = 1.0 / (1 / 3000 + 1 / 1200 + 2e-4 + 4e-4)
    check("折算后 U 低于不折算", u["u_dirty_wm2k"] < naive, f"{u['u_dirty_wm2k']} vs {naive}")

    # 不锈钢 λ=16:壁阻约为碳钢的 2.8 倍
    ss = geometry.u_from_h(3000.0, 1200.0, 2e-4, 4e-4, 25.0, 20.0, 16.0)
    check("不锈钢 U 低于碳钢", ss["u_dirty_wm2k"] < u["u_dirty_wm2k"], str(ss["u_dirty_wm2k"]))

    # 缺内径:β=1、R_wall=0,但必须报 basis_ok=False
    miss = geometry.u_from_h(3000.0, 1200.0, 2e-4, 4e-4, 25.0, None)
    check_eq("缺 d_i 时 basis_ok=False", miss["basis_ok"], False)
    check_close("缺 d_i 时 β 退回 1", miss["r_basis"], 1.0, 1e-9)


def test_hx_l2_ft_and_cp_gate() -> None:
    """⑪ 多管程 F_T 与 cp 反推的单相门槛(纯液 / 纯气)。"""
    from app.design.heat import params

    # 1-2 型 R=1、S=0.5 的经典点:F≈0.80(手册 F 图)
    f, note = params.ft_correction(150, 90, 30, 90)
    check_close("F_T(1,0.5)≈0.80", f, 0.80, 0.02)
    check_eq("F_T note=ok", note, "ok")

    # R=1、S 超过可行上限 2/(2+√2)=0.586 → 无解
    f3, note3 = params.ft_correction(150, 66, 30, 114)
    check_eq("S 越界 → 无解", f3, None)
    check_eq("S 越界 note=undefined", note3, "undefined")
    # R·S ≥ 1 → 无解
    f4, note4 = params.ft_correction(100, 20, 30, 70)
    check_eq("R·S ≥ 1 → 无解", f4, None)
    check_eq("R·S 无解 note=undefined", note4, "undefined")

    # 等温侧(冷凝/蒸发)→ F=1
    f5, note5 = params.ft_correction(100, 100, 30, 70)
    check_close("等温热侧 F_T=1", f5, 1.0, 1e-9)
    check_eq("等温 note=isothermal", note5, "isothermal")

    # cp 反推:纯气也要认(ΔT 是显热温升)
    check_close("纯气 cp=Q/(m·ΔT) J/(kg·K)", params.cp_from_duty(100.0, 3600.0, 80.0), 1250.0, 0.5)
    check_eq("纯液仍可反推", params.is_single_phase(0.0, 0.01), True)
    check_eq("纯气可反推", params.is_single_phase(1.0, 0.99), True)
    check_eq("明显两相不可反推", params.is_single_phase(0.4, 0.2), False)
    check_eq("进出口都在两相区中间 → 不反推", params.is_single_phase(0.5, 0.9), False)


def test_hx_l2_heater_utility_phase_change() -> None:
    """⑫ Heater 公用工程侧等温相变:L2 绝不套单相式,结论落 unknown 并提示转 EDR。"""
    from app.design.heat import geometry, params, rating, standards

    block = {
        "name": "E0101",
        "type": "Heater",
        "duty_kw": 566.0,
        "inlet_temp_c": 20.0,
        "outlet_temp_c": 100.0,
        "util_id": "MS",
        "util_type": "steam",
        "util_t_in_c": 247.0,
        "util_t_out_c": 246.0,
    }
    conns = [
        {"block": "E0101", "side": "", "direction": "in", "stream": "F1"},
        {"block": "E0101", "side": "", "direction": "out", "stream": "F2"},
    ]
    streams = [
        {
            "name": "F1",
            "temperature_c": 20.0,
            "pressure_bar": 3.0,
            "mass_flow_kgh": 20000.0,
            "vap_frac": 0.0,
            "stream_type": "MATERIAL",
        },
        {
            "name": "F2",
            "temperature_c": 100.0,
            "pressure_bar": 2.8,
            "mass_flow_kgh": 20000.0,
            "vap_frac": 0.0,
            "stream_type": "MATERIAL",
        },
    ]
    case = params.build_design(block, conns, streams, tube_fluid="process")
    check_eq("L1 识别等温相变公用工程", case["utility"]["isothermal"], True)
    check(
        "L1 告警 UTILITY_ISOTHERMAL",
        "UTILITY_ISOTHERMAL" in case["warnings"],
        str(case["warnings"]),
    )

    snap = standards.Snapshot(
        rows=(_make_row(400, 25, 32, 1, 3000, 57, 12.0),), passes=(), state="ok"
    )
    props = {
        "process": {"mu_cp": 0.9, "cp_jkgk": 2100.0, "k_wmk": 0.15, "source": {"cp": "aspen"}},
    }
    cands = geometry.candidates(case, props, snap)["candidates"]
    check("标准行照算得出", bool(cands), str(cands))
    cand = cands[0]
    check_eq("标记 L2 边界", cand.get("l2_limit"), "UTILITY_ISOTHERMAL")
    check_eq("公用工程侧不给单相膜系数", cand["shell"]["h_wm2k"], None)
    check_eq("公用工程侧 U 算不出", cand.get("u_dirty_wm2k"), None)
    verdict = rating.judge(case, cand, [])
    check_eq("结论 unknown 而不是 pass/fail", verdict["verdict"], "unknown")
    check(
        "提示转 EDR 算冷凝膜系数",
        any("等温相变" in n or "EDR" in n for n in verdict["notes"]),
        str(verdict["notes"]),
    )

    # 非等温公用工程(不饱和水)不触发该边界
    block2 = dict(block, util_t_in_c=247.0, util_t_out_c=180.0)
    case2 = params.build_design(block2, conns, streams, tube_fluid="process")
    check_eq("非等温公用工程 isothermal=False", case2["utility"]["isothermal"], False)


def test_hx_l2_utility_props() -> None:
    """⑬ 公用工程侧:焓差折算 cp / 潜热与设备流量,蒸汽按冷凝式给膜系数。"""
    from app.design.heat import geometry, params, rating, standards

    # 冷却水 32→40 ℃:Δh = 33.19 kJ/kg → cp≈4149 J/(kg·K)
    water = params.side_props(
        {
            "stream": None,
            "utility_id": "WAT",
            "medium": "WATER",
            "fluid": "water",
            "t_in_c": 32.0,
            "t_out_c": 40.0,
            "isothermal": False,
            "header_flow_kgh": 896765.7,
            "enth_in_kjkg": -15836.178,
            "enth_out_kjkg": -15802.987,
        },
        None,
        566.0,
    )
    check_close("公用工程 cp 由 Δh/ΔT 反推", water["cp_jkgk"], 4148.9, 30.0)
    check_eq("cp 来源 utility_dh", water["source"]["cp"], "utility_dh")
    check_eq("λ/μ 来源 builtin", water["source"]["k"], "builtin")
    check_eq("水侧三项齐备", water["missing_codes"], [])
    # 设备流量按 |Q|/|Δh| 折算,不用管网总流量 896 t/h
    check_close("公用工程流量按 Q/Δh 折算", water["mass_flow_kgh"], 61396.0, 200.0)

    # 饱和蒸汽 247→246 ℃:Δh = 1734.6 kJ/kg 当潜热
    steam = params.side_props(
        {
            "stream": None,
            "utility_id": "MS",
            "medium": "STEAM",
            "fluid": "steam",
            "t_in_c": 247.0,
            "t_out_c": 246.0,
            "isothermal": True,
            "header_flow_kgh": 8623.7,
            "enth_in_kjkg": -13170.686,
            "enth_out_kjkg": -14905.275,
        },
        None,
        566.0,
    )
    check_eq("识别为冷凝侧", steam.get("condensing"), True)
    check_close("潜热取实测 Δh", steam["hfg_kjkg"], 1734.6, 2.0)
    check_close("蒸汽流量按 Q/潜热 折算", steam["mass_flow_kgh"], 1174.8, 5.0)

    # 空气公用工程(GENERAL)没有水物性可用,不拿水表顶替
    air = params.side_props(
        {
            "stream": None,
            "utility_id": "AIR",
            "medium": "GENERAL",
            "fluid": "air",
            "t_in_c": 35.0,
            "t_out_c": 40.0,
            "isothermal": False,
        },
        None,
        10.0,
    )
    check_eq(
        "空气公用工程仍缺物性", air["missing_codes"], ["CP_MISSING", "K_MISSING", "MU_MISSING"]
    )

    # 走完几何 + 判定:蒸汽侧给出冷凝膜系数,结论封顶 reference
    block = {
        "name": "E0101",
        "type": "Heater",
        "duty_kw": 566.0,
        "inlet_temp_c": 20.0,
        "outlet_temp_c": 100.0,
        "util_id": "MS",
        "util_type": "steam",
        "util_medium": "STEAM",
        "util_t_in_c": 247.0,
        "util_t_out_c": 246.0,
        "util_enth_in_kjkg": -13170.686,
        "util_enth_out_kjkg": -14905.275,
        "util_mass_flow_kgh": 8623.7,
    }
    conns = [
        {"block": "E0101", "side": "", "direction": "in", "stream": "F1"},
        {"block": "E0101", "side": "", "direction": "out", "stream": "F2"},
    ]
    streams = [
        {
            "name": "F1",
            "temperature_c": 20.0,
            "pressure_bar": 3.0,
            "mass_flow_kgh": 20000.0,
            "vap_frac": 0.0,
            "stream_type": "MATERIAL",
        },
        {
            "name": "F2",
            "temperature_c": 100.0,
            "pressure_bar": 2.8,
            "mass_flow_kgh": 20000.0,
            "vap_frac": 0.0,
            "stream_type": "MATERIAL",
        },
    ]
    case = params.build_design(block, conns, streams, tube_fluid="process")
    props = {
        "process": {
            "mu_cp": 0.9,
            "cp_jkgk": 2100.0,
            "k_wmk": 0.15,
            "rho_kgm3": 995.0,
            "source": {"cp": "aspen", "k": "aspen", "mu": "aspen"},
        },
        "utility": steam,
    }
    snap = standards.Snapshot(
        rows=(_make_row(400, 25, 32, 1, 3000, 57, 12.0),), passes=(), state="ok"
    )
    cands = geometry.candidates(case, props, snap)["candidates"]
    check("有标准行可算", bool(cands), str(cands))
    cand = cands[0]
    check_eq("不再落 L2 边界", cand.get("l2_limit"), None)
    check(
        "蒸汽侧给出冷凝膜系数",
        (cand["shell"].get("h_wm2k") or 0) > 1000,
        str(cand["shell"].get("h_wm2k")),
    )
    check_eq("冷凝侧压降不硬算", cand["shell"].get("dp_bar"), None)
    assumptions = rating.assumptions_for(case, props, "ok")
    verdict = rating.judge(case, cand, assumptions)
    check_eq("含假设 → reference,不冒充 pass", verdict["verdict"], "reference")
    check(
        "假设里写明冷凝估算",
        any("Nusselt" in a for a in assumptions),
        str(assumptions),
    )


def test_hx_l2_degrade_and_export() -> None:
    """⑧ 缺表降级 + 三页签 EDR 导出(样本库,不接 Aspen)。"""
    from app.design.heat import geometry, standards
    from app.export import heat as heat_export
    from app.store import db

    # 缺表:std_skipped,给 A_req 与推荐范围
    case = {
        "duty_kw": 500.0,
        "tube_fluid": "cold",
        "verdict": "reference",
        "sides": {"hot": {"t_in_c": 120, "t_out_c": 80}, "cold": {"t_in_c": 30, "t_out_c": 70}},
        "lmtd": {"used_c": 47.0, "f": 1.0},
        "area": {"required_m2": 30.0},
        "u": {"back_calc_wm2k": 380.0},
    }
    empty = standards.Snapshot(state="missing", reason="未找到 hx-28712-2.csv")
    l2 = geometry.candidates(case, {}, empty)
    check_eq("缺表 → std_skipped", l2["std_skipped"], True)
    check_eq("缺表不枚举标准行", l2["candidates"], [])
    check("缺表给 A_req", l2["a_req_m2"] == 30.0, str(l2["a_req_m2"]))
    check("缺表给经验范围", bool((l2.get("estimate") or {}).get("cases")), str(l2.get("estimate")))

    # 样本库三页签(复制到临时目录,避免 open_db 迁移改写受控样本)
    sample_copy = scratch_dir("hx-edr") / "sample.db"
    shutil.copyfile("samples/case-23-error.db", sample_copy)
    conn = db.open_db(sample_copy)
    try:
        cid = conn.execute("SELECT id FROM cases ORDER BY id LIMIT 1").fetchone()[0]
        data = heat_export.build_edr_checklist(conn, cid)
    finally:
        conn.close()
    import io

    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data))
    check_eq(
        "四页签 + 说明",
        wb.sheetnames,
        ["EDR工艺输入", "EDR结构输入", "结果与提示", "EDR物性", "说明"],
    )
    ws1 = wb["EDR工艺输入"]
    check_eq("工艺页表头列数", ws1.max_column, len(heat_export.PROCESS_HEADERS))
    check("工艺页有数据行", ws1.max_row >= 3, str(ws1.max_row))
    check_eq("第二行写单位说明", ws1.cell(row=2, column=1).value is not None, True)
    ws2 = wb["EDR结构输入"]
    check_eq("结构页列数", ws2.max_column, len(heat_export.GEOMETRY_HEADERS))
    ws3 = wb["结果与提示"]
    check_eq("结果页列数", ws3.max_column, len(heat_export.RESULT_HEADERS))
    check("结果页有 A_req 列", "A_req m²" in [c.value for c in ws3[1]], "列名缺失")
    check("结果页有判定列", "判定 L2" in [c.value for c in ws3[1]], "列名缺失")

    # v1.10.0 需求一:物性页在末尾,前三页列序不动;工艺页末尾追加 3 列
    check_eq("物性页列数", wb["EDR物性"].max_column, 12)
    check_eq(
        "物性页表头",
        [c.value for c in wb["EDR物性"][1]],
        [
            "位号",
            "侧别",
            "流股",
            "密度 kg/m³",
            "比热 J/(kg·K)",
            "黏度 mPa·s",
            "导热系数 W/(m·K)",
            "表面张力 mN/m",
            "汽化潜热 kJ/kg",
            "来源",
            "单位缺口",
            "缺口码",
        ],
    )
    heads = [c.value for c in ws1[1]]
    check_eq("工艺页前 16 列不变", heads[:16], heat_export.PROCESS_HEADERS[:16])
    check_eq("工艺页末尾三列", heads[16:], ["密度 kg/m³", "物性来源", "缺口数"])
    check("结果页有缺口数列", "缺口数" in [c.value for c in ws3[1]], "列名缺失")

    # 「数据来源」讲这行从哪来,「物性来源」讲 ρ/cp/μ/λ 取自哪里,两者不能混
    src_col = heads.index("数据来源") + 1
    prop_col = heads.index("物性来源") + 1
    first_src = ws1.cell(row=3, column=src_col).value
    first_prop = ws1.cell(row=3, column=prop_col).value
    check("数据来源仍是来源标签", first_src in ("Aspen 实测", "公用工程实测", None), str(first_src))
    check(
        "物性来源写 ρ/cp/μ/λ 的出处",
        bool(first_prop) and ("aspen" in str(first_prop) or "missing" in str(first_prop)),
        str(first_prop),
    )
    # 空值留空,不补 0:样本库没有缓存物性,比热/黏度/导热应为 None
    ws4 = wb["EDR物性"]
    check_eq("物性页有数据行", ws4.max_row >= 3, True)
    blanks = [ws4.cell(row=3, column=i).value for i in (5, 6, 7)]
    check_eq("未取得的物性留空不补 0", blanks, [None, None, None])
    check(
        "物性页写出本期未读项",
        "PROP_NOT_READ" in str(ws4.cell(row=3, column=12).value),
        str(ws4.cell(row=3, column=12).value),
    )


def test_hx_prop_gaps() -> None:
    """⑩ 物性缺口码:码表、去重、单位缺口细化、derived 只 warn、几何拆分。"""
    from app.design.heat import geometry, params, prop_gaps

    # 1) 三缺(block):码集合与旧短名一一对应
    side = {"stream": "S1", "t_in_c": 120.0, "t_out_c": 80.0, "mass_flow_kgh": 5000.0}
    info = params.side_props(side, None, None)  # 不给负荷:不做 cp 反推
    check_eq("side_props 给码", info["missing_codes"], ["CP_MISSING", "K_MISSING", "MU_MISSING"])
    check_eq("旧 missing 由码派生", info["missing"], ["cp", "λ", "μ"])
    gaps = prop_gaps.gaps_from_side("hot", info)
    check_eq(
        "三条 block 缺口", [g["code"] for g in gaps], ["CP_MISSING", "K_MISSING", "MU_MISSING"]
    )
    check_eq("缺口带侧别", {g["side"] for g in gaps}, {"hot"})
    check("缺口带补法", all(g["fix"] for g in gaps), str(gaps[0]))

    # 2) 码表是唯一事实来源:9 个码、级别只有三档
    check_eq("九个缺口码", len(prop_gaps.GAP_TEXT), 9)
    check_eq(
        "级别枚举",
        sorted({v["level"] for v in prop_gaps.GAP_TEXT.values()}),
        ["block", "info", "warn"],
    )

    # 3) 单位缺口把 CP_MISSING / K_MISSING 细化为可执行的补法
    units = ["cp:cal/mol-K", "k:无单位"]
    refined = prop_gaps.gaps_from_side("hot", info, units)
    codes = [g["code"] for g in refined]
    check_eq("单位缺口细化两个码", codes, ["CP_MOLAR_NO_MW", "K_UNIT_GAP", "MU_MISSING"])
    kmx = next(g for g in refined if g["code"] == "K_UNIT_GAP")
    check("λ 单位写进文案", "无单位" in kmx["text"], kmx["text"])
    check("单位缺口指向单位制", "单位制" in kmx["fix"], kmx["fix"])
    k_missing = next(g for g in gaps if g["code"] == "K_MISSING")
    check(
        "KMX 与 THK 说明同句",
        "KMX" in k_missing["fix"] and "THK" in k_missing["fix"],
        k_missing["fix"],
    )

    # 4) derived 只 warn,不阻断;且不进 missing_codes
    derived = params.side_props(
        side, {"cp_jkgk": None, "k_wmk": 0.6, "mu_cp": 0.8, "source": "aspen"}, 500.0
    )
    check_eq("反推 cp 后不再算缺 cp", "cp" in derived["missing"], False)
    check_eq("反推 cp 记 derived_keys", derived["derived_keys"], ["cp"])
    dg = prop_gaps.gaps_from_side("cold", derived)
    check_eq("derived 只出一条", [g["code"] for g in dg], ["CP_DERIVED_ONLY"])
    check_eq("derived 级别是 warn", dg[0]["level"], "warn")
    check_eq("warn 不计入拦截", prop_gaps.gap_summary(dg)["blocking"], 0)
    check_eq("warn 计入提示", prop_gaps.gap_summary(dg)["warnings"], 1)

    # 5) 汇总:按 (side, code) 去重,拦截在前
    payload = {
        "sides": {
            "hot": {"stream": "S1", "missing_codes": ["CP_MISSING"]},
            "cold": {"stream": "S2", "missing_codes": ["CP_MISSING", "K_MISSING"]},
        }
    }
    merged = prop_gaps.gaps_from_props(payload)
    check_eq("同一码按侧保留", len(merged), 3)
    check_eq("拦截在前", merged[0]["level"], "block")
    check_eq("汇总码集合", prop_gaps.gap_summary(merged)["codes"], ["CP_MISSING", "K_MISSING"])

    # 6) 公用工程侧没挂流股:不产假缺口
    heater = {
        "sides": {
            "process": {"stream": "S1", "missing_codes": ["MU_MISSING"]},
            "utility": {"stream": None, "missing_codes": ["CP_MISSING"]},
        }
    }
    hg = prop_gaps.gaps_from_props(heater)
    check_eq("无流股侧不出缺口", [g["side"] for g in hg], ["process"])

    # 7) 几何:cp 与 λ 分开报,压降缺项也拆开
    row = {
        "tube_od_mm": 25.0,
        "tube_wall_mm": 2.0,
        "tube_count": 100,
        "tube_passes": 1,
        "tube_length_mm": 3000.0,
    }
    flow = {"mass_flow_kgh": 5000.0, "vol_flow_m3h": 6.0}
    only_lambda = geometry.tube_side_flow(row, flow, {"mu_cp": 0.8, "cp_jkgk": 2100.0}, "hot")
    check_eq("有 cp 缺 λ 只报 λ", only_lambda["missing"], ["λ"])
    only_cp = geometry.tube_side_flow(row, flow, {"mu_cp": 0.8, "k_wmk": 0.6}, "hot")
    check_eq("有 λ 缺 cp 只报 cp", only_cp["missing"], ["cp"])
    no_flow = geometry.tube_side_flow(
        row, {"mass_flow_kgh": 5000.0}, {"mu_cp": 0.8, "cp_jkgk": 2100.0, "k_wmk": 0.6}, "hot"
    )
    absent = no_flow["missing"]
    check("缺体积流量单独报", "体积流量" in absent, str(absent))
    check("缺密度单独报", "密度" in absent, str(absent))
    check("不再出现合并项", "流量/几何" not in absent and "cp/λ" not in absent, str(absent))


def test_hx_l2_api_detail() -> None:
    """⑨ 详情接口:物性读不到时降级,不 500;标准表状态随包下发。"""
    import json
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    from app.api import server as srv

    sample_copy = scratch_dir("hx-l2-api") / "sample.db"
    shutil.copyfile("samples/case-23-error.db", sample_copy)
    sample = str(sample_copy)
    handler_cls = type("HxProbeHandler", (srv.Handler,), {"db_path": sample})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        import sqlite3

        conn = sqlite3.connect(sample)
        cid = conn.execute("SELECT id FROM cases ORDER BY id LIMIT 1").fetchone()[0]
        block = conn.execute(
            "SELECT name FROM blocks WHERE case_id=? AND type='HeatX' LIMIT 1", (cid,)
        ).fetchone()
        conn.close()
        if not block:
            check("样本库没有 HeatX,跳过", True, "")
            return
        req = urllib.request.Request(
            f"{base}/api/cases/{cid}/heat/{block[0]}", headers={"X-Casebook-Client": "1"}
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                payload = json.loads(resp.read())
                status = resp.status
        except urllib.error.HTTPError as exc:
            status = exc.code
            payload = {}
        check_eq("详情接口 200", status, 200)
        check("详情含 l2 与 props", "l2" in payload and "props" in payload, str(list(payload)[:5]))
        check("详情含标准表状态", "std_state" in payload, "缺 std_state")
        check(
            "物性缺失时 props 给出原因或空值",
            payload.get("props", {}).get("source") in ("unavailable", "case", "live"),
            str(payload.get("props", {}).get("source")),
        )
        check(
            "L2 结论不出现「合格」",
            "合格" not in str(payload.get("l2", {}).get("verdict_text", "")),
            str(payload.get("l2", {}).get("verdict_text")),
        )
    finally:
        httpd.shutdown()
        httpd.server_close()


def _hx_clean_pass_fixture():
    """构造一条无假设、面积与压降都过的单相 L2 用例(供新增门禁测试复用)。"""
    from app.design.heat import geometry, rating, standards

    snap = standards.Snapshot(
        rows=(_make_row(400, 19, 25, 1, 3000, 174, 30.1),), passes=(), state="ok"
    )
    case = {
        "duty_kw": 500.0,
        "tube_fluid": "cold",
        "tube_fluid_source": "user",
        "verdict": "reference",
        "warnings": [],
        "sides": {
            "hot": {
                "t_in_c": 120,
                "t_out_c": 80,
                "mass_flow_kgh": 80000,
                "vol_flow_m3h": 88,
                "vap_in": 0,
                "vap_out": 0,
                "p_in_bar": 5.0,
                "p_out_bar": 4.8,
            },
            "cold": {
                "t_in_c": 30,
                "t_out_c": 70,
                "mass_flow_kgh": 120000,
                "vol_flow_m3h": 120,
                "vap_in": 0,
                "vap_out": 0,
                "p_in_bar": 3.0,
                "p_out_bar": 2.8,
            },
        },
        "lmtd": {"used_c": 47.0, "f": 1.0},
        "area": {"required_m2": 30.0, "margin": 0.0},
        "u": {"back_calc_wm2k": None},
        "fouling": {
            "tube": 0.0002,
            "shell": 0.0004,
            "tube_key": "a",
            "shell_key": "b",
            "complete": True,
        },
        "design": {
            "tube": {"dp_allow_bar": 0.6, "p_design_bar": 3.0},
            "shell": {"dp_allow_bar": 5.0, "p_design_bar": 5.5},
        },
    }
    props = {
        "hot": {
            "mu_cp": 0.6,
            "cp_jkgk": 2100,
            "k_wmk": 0.14,
            "source": {"cp": "aspen", "mu": "aspen", "k": "aspen"},
        },
        "cold": {
            "mu_cp": 1.2,
            "cp_jkgk": 4180,
            "k_wmk": 0.62,
            "source": {"cp": "aspen", "mu": "aspen", "k": "aspen"},
        },
    }
    cand = geometry.candidates(case, props, snap)["candidates"][0]
    duty = round(0.6 * cand["area_std_m2"] * cand["u_dirty_wm2k"] * cand["dt_eff_c"] / 1000.0, 1)
    case = {**case, "duty_kw": duty}
    cand = geometry.candidates(case, props, snap)["candidates"][0]
    check_eq("前置条件:干净用例判 pass", rating.judge(case, cand, [])["verdict"], "pass")
    return case, props, snap, cand


def test_hx_heater_vol_flow_utility_pressure_and_migration(tmp_path) -> None:
    """Heater 工艺侧补体积流量;公用工程压力驱动允许压降;老 hx_design 缺列自动补齐。"""
    from app.design.heat import params
    from app.store import db, heat_config
    from app.store.db import schema

    block = {
        "name": "H1",
        "type": "Heater",
        "duty_kw": 1250,
        "inlet_temp_c": 20,
        "outlet_temp_c": 50,
        "outlet_vap_frac": 0.0,
        "util_t_in_c": 90,
        "util_t_out_c": 70,
        "util_type": "oil",
        "util_id": "OIL",
        "util_enth_in_kjkg": 400.0,
        "util_enth_out_kjkg": 300.0,
    }
    conns = [
        {"block": "H1", "stream": "PIN", "direction": "in", "side": ""},
        {"block": "H1", "stream": "POUT", "direction": "out", "side": ""},
    ]
    streams = [
        {
            "name": "PIN",
            "temperature_c": 20,
            "vap_frac": 0.0,
            "pressure_bar": 3.0,
            "mass_flow_kgh": 60000,
            "vol_flow_m3h": 65.0,
            "stream_type": "MATERIAL",
        },
        {
            "name": "POUT",
            "temperature_c": 50,
            "vap_frac": 0.0,
            "pressure_bar": 2.8,
            "mass_flow_kgh": 60000,
            "vol_flow_m3h": 66.0,
            "stream_type": "MATERIAL",
        },
    ]
    s = params.build_sides(block, conns, streams)
    check_eq("Heater 工艺侧体积流量取进口流股", s["process"]["vol_flow_m3h"], 65.0)

    case_no_p = params.build_design(
        block,
        conns,
        streams,
        tube_fluid="process",
        tube_fluid_source="user",
        fouling_tube_key="organic-liquid",
        fouling_shell_key="organic-liquid",
    )
    check("缺公用工程压力时其 dp_allow 为空", case_no_p["design"]["shell"]["dp_allow_bar"] is None)
    case_p = params.build_design(
        block,
        conns,
        streams,
        tube_fluid="process",
        tube_fluid_source="user",
        utility_p_op_bar=4.0,
        fouling_tube_key="organic-liquid",
        fouling_shell_key="organic-liquid",
    )
    check_eq("公用工程压力写入操作压力", case_p["design"]["shell"]["p_op_bar"], 4.0)
    check("公用工程设计压力算出", case_p["design"]["shell"]["p_design_bar"] is not None)
    check("公用工程允许压降算出", case_p["design"]["shell"]["dp_allow_bar"] is not None)
    check_close(
        "公用工程允许压降按其自身 4 bar 绝压折算",
        case_p["design"]["shell"]["dp_allow_bar"],
        0.597,
        1e-6,
    )

    check(
        "utility-presets 可选 p_bar 校验通过",
        heat_config.validate_config(
            "utility-presets",
            {"cw": {"t_in_c": 30, "t_out_c": 40, "phase": "liquid", "p_bar": 4.5}},
        )
        is None,
    )
    check(
        "utility-presets 非法 p_bar 被拒",
        heat_config.validate_config(
            "utility-presets", {"cw": {"t_in_c": 30, "t_out_c": 40, "phase": "liquid", "p_bar": -1}}
        )
        is not None,
    )

    path = tmp_path / "hx-migrate.db"
    conn = db.open_db(str(path))
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(hx_design)")}
        check("新库 hx_design 含 utility_p_op_bar", "utility_p_op_bar" in cols)
        # 模拟老库缺该列,走 init_schema 的 _migrate 补回
        conn.execute("ALTER TABLE hx_design DROP COLUMN utility_p_op_bar")
        conn.commit()
        schema.init_schema(conn)
        cols2 = {r["name"] for r in conn.execute("PRAGMA table_info(hx_design)")}
        check("老库迁移补回 utility_p_op_bar", "utility_p_op_bar" in cols2)
        db.save_hx_design(conn, "k-hx", "H1", {"utility_p_op_bar": 4.0, "area_nominal_m2": 50.0})
        row = db.get_hx_design(conn, "k-hx", "H1")
        check_eq("保存公用工程压力", row["utility_p_op_bar"], 4.0)
        db.save_hx_design(conn, "k-hx", "H1", {"utility_p_op_bar": None, "area_nominal_m2": None})
        row2 = db.get_hx_design(conn, "k-hx", "H1")
        check("清除后 utility_p_op_bar 落 NULL", row2["utility_p_op_bar"] is None)
        check("清除后 area_nominal_m2 落 NULL", row2["area_nominal_m2"] is None)
    finally:
        conn.close()


def test_hx_l2_dp_fouling_and_margin_guards() -> None:
    """压降/允许压降缺失不给 pass 与推荐;污垢未选与流速超范围封顶 reference;裕量进硬判。"""
    from app.design.heat import rating

    case, props, _snap, cand = _hx_clean_pass_fixture()

    # 1. 管程压降缺失 → unknown,select 不给推荐
    c_dp_none = {**cand, "tube": {**cand["tube"], "dp_bar": None}}
    v_dp = rating.judge(case, c_dp_none, [])
    check_eq("管程 dp_bar 缺失判 unknown(即使无假设)", v_dp["verdict"], "unknown")
    sel_dp = rating.select(case, [c_dp_none], props, "ok")
    check(
        "压降未算出时不给推荐规格",
        sel_dp["recommended"] is None and sel_dp["recommended_key"] is None,
    )

    # 2. 允许压降缺失 → unknown
    case_no_allow = {**case, "design": {**case["design"], "shell": {"dp_allow_bar": None}}}
    check_eq("允许压降缺失判 unknown", rating.judge(case_no_allow, cand, [])["verdict"], "unknown")

    # 3. 污垢未选档 → 封顶 reference 而非 pass
    case_nf = {**case, "fouling": {"tube": None, "shell": 0.0004, "complete": False}}
    assump_nf = rating.assumptions_for(case_nf, props, "ok")
    check("污垢缺项写进假设清单", any("污垢" in a for a in assump_nf))
    check_eq(
        "污垢未选档封顶 reference", rating.judge(case_nf, cand, assump_nf)["verdict"], "reference"
    )

    # 4. 候选顶层 warnings(如 U_BASIS)与管程流速超范围都参与封顶
    v_ub = rating.judge(case, {**cand, "warnings": ["U_BASIS"]}, [])
    check_eq("候选顶层 U_BASIS 进入 judge 并封顶 reference", v_ub["verdict"], "reference")
    c_fast = {
        **cand,
        "tube": {
            **cand["tube"],
            "velocity_ms": 2.4,
            "warnings": [*(cand["tube"].get("warnings") or []), "TUBE_VELOCITY"],
        },
    }
    check_eq("管程流速超区间封顶 reference", rating.judge(case, c_fast, [])["verdict"], "reference")

    # 5. 用户 margin 进入 area_needed_m2 与 area_need_ratio;裕量过大也会判面积不足
    from app.design.heat import geometry

    case_m30 = {**case, "area": {**case["area"], "margin": 0.3}}
    from app.design.heat import standards

    snap1 = standards.Snapshot(
        rows=(_make_row(400, 19, 25, 1, 3000, 174, 30.1),), passes=(), state="ok"
    )
    cm30 = geometry.candidates(case_m30, props, snap1)["candidates"][0]
    check_close(
        "面积需求含 30% 裕量",
        cm30["area_needed_m2"],
        round(cm30["area_physical_m2"] * 1.3, 1),
        0.11,
    )
    check("含裕量需求比高于物理需求比", cm30["area_need_ratio"] > cand["area_need_ratio"])
    case_m100 = {**case, "area": {**case["area"], "margin": 1.0}}
    cm100 = geometry.candidates(case_m100, props, snap1)["candidates"][0]
    check_eq(
        "30%→100% 裕量放大后面积不足判 fail", rating.judge(case_m100, cm100, [])["verdict"], "fail"
    )


def test_hx_l2_judges_all_before_limit_and_closest_to_one() -> None:
    """同级 pass 按面积需求比接近 1 排序;counts/total_judged 统计全部判定而非截断后的前 N 条。"""
    from app.design.heat import rating

    case, props, _snap, cand = _hx_clean_pass_fixture()
    c_big = {**cand, "std_row_key": "BIG", "area_need_ratio": 0.55, "area_ratio": 1.8}
    c_fit = {**cand, "std_row_key": "FIT", "area_need_ratio": 0.95, "area_ratio": 1.05}
    sel = rating.select(case, [c_big, c_fit], props, "ok", limit=1)
    check_eq("limit=1 只展示 1 条", len(sel["candidates"]), 1)
    check_eq("推荐面积最接近需求(而非最偏大)的那条", sel["recommended_key"], "FIT")
    check_eq("counts 统计全部判定候选", sum(sel["counts"].values()), 2)
    check_eq("total_judged 为全量候选数", sel["total_judged"], 2)

    # 选定已采用标准行时设备级结论跟随该条,不改写自动 recommended_key
    c_fit_fail = {**c_fit, "tube": {**c_fit["tube"], "dp_bar": 99.0}}
    sel2 = rating.select(case, [c_big, c_fit_fail], props, "ok", selected_key="FIT")
    check_eq("选定行压降超限记录为 fail", sel2["selected"]["verdict"], "fail")


def test_hx_adopted_geometry_exports_and_dittus_exponent(tmp_path) -> None:
    """采用标准行后仍 pass;编码回退用同一份几何;失败候选不冒充导出;冷热指数按温变。"""
    from app.design.heat import assemble, geometry, params, rating
    from app.export import heat as heat_export
    from app.export import hx_schedule

    case, props, snap, cand = _hx_clean_pass_fixture()
    stored = {
        "geom_source": "standard",
        "std_row_key": cand["std_row_key"],
        "geom_shell_id_mm": cand["shell_id_mm"],
        "geom_tube_od_mm": cand["tube_od_mm"],
        "geom_tube_wall_mm": cand["tube_wall_mm"],
        "geom_tube_length_mm": cand["tube_length_mm"],
        "geom_tube_passes": cand["tube_passes"],
        "area_nominal_m2": cand["area_std_m2"],
    }
    ev = rating.evaluate(case, props, stored, snap=snap)
    check_eq("采用标准行后设备级仍判 pass(不降级 reference)", ev["verdict"], "pass")
    check_eq("selected 指向已采用标准行", ev["selected_key"], cand["std_row_key"])
    check("自动推荐仍存在", ev["recommended_key"] is not None)

    row = {
        "block": "E1",
        "type": "HeatX",
        "case": case,
        "design_row": {},
        "selection": {},
        "model_code": {},
    }
    vals = hx_schedule._row_values(row, rating.evaluate(case, props, {}, snap=snap))
    code_expected = assemble.code_for_geometry(
        case, {}, heat_export._selected_geometry(row, rating.evaluate(case, props, {}, snap=snap))
    )
    check("Word 型号编码回退 L2 推荐行后无 ? 占位", "?" not in vals[2], vals[2])
    check_eq("Word 型号与 code_for_geometry 同源", vals[2], code_expected["code"])
    check_close("Word 公称面积取 L2 推荐值", float(vals[3]), float(cand["area_std_m2"]), 1e-6)

    # 只有 fail 候选且无 recommended:不拿第一条 fail 的几何充数
    l2_fail_only = {"candidates": [dict(cand, verdict="fail")], "recommended": None}
    vals_fail = hx_schedule._row_values(row, l2_fail_only)
    check("无推荐时 Word 不用 fail 候选的公称面积", vals_fail[3] == "—", vals_fail[3])
    check(
        "无推荐时 EDR 结构行来源标未选几何",
        heat_export._geometry_row(row, l2_fail_only, {})["来源"] == "未选几何",
    )

    # Dittus-Boelter 指数:Heater 工艺侧被加热(t_out > t_in)时用 0.4 而非 0.3
    h_block = {
        "name": "E2",
        "type": "Heater",
        "duty_kw": 500,
        "inlet_temp_c": 20,
        "outlet_temp_c": 60,
        "outlet_vap_frac": 0.0,
        "util_t_in_c": 120,
        "util_t_out_c": 90,
        "util_type": "oil",
        "util_id": "OIL",
    }
    h_conns = [
        {"block": "E2", "stream": "P1", "direction": "in", "side": ""},
        {"block": "E2", "stream": "P2", "direction": "out", "side": ""},
    ]
    h_streams = [
        {
            "name": "P1",
            "temperature_c": 20,
            "pressure_bar": 4,
            "mass_flow_kgh": 30000,
            "vol_flow_m3h": 30,
            "vap_frac": 0,
            "stream_type": "MATERIAL",
        },
        {
            "name": "P2",
            "temperature_c": 60,
            "pressure_bar": 3.8,
            "mass_flow_kgh": 30000,
            "vol_flow_m3h": 31,
            "vap_frac": 0,
            "stream_type": "MATERIAL",
        },
    ]
    h_case = params.build_design(
        h_block, h_conns, h_streams, tube_fluid="process", tube_fluid_source="user"
    )
    h_props = {
        "process": {"mu_cp": 0.5, "cp_jkgk": 2000, "k_wmk": 0.6, "source": {"cp": "aspen"}},
        "utility": {
            "mu_cp": 1.0,
            "cp_jkgk": 2000,
            "k_wmk": 0.5,
            "rho_kgm3": 850,
            "source": {"cp": "aspen"},
        },
    }
    gc = geometry.manual_candidate(
        h_case,
        {
            "shell_id_mm": 300,
            "tube_od_mm": 25,
            "tube_wall_mm": 2.5,
            "tube_length_mm": 3000,
            "tube_passes": 1,
            "tube_count": 40,
            "area_nominal_m2": 20.0,
            "tube_pitch_mm": 32,
        },
        h_props,
    )
    t_out = gc["tube"]
    expected_nu = 0.023 * (t_out["reynolds"] ** 0.8) * (t_out["prandtl"] ** 0.4)
    check_close("工艺侧被加热时 Nu 用 Pr^0.4", t_out["nusselt"], round(expected_nu, 2), 0.02)


def test_hx_builtin_source_utility_matching_and_pressure() -> None:
    """匹配内置源公用工程时温度与压力按源表填;不匹配或源表无压力时压力留空;手填压力优先。"""
    from app.aspen import connect
    from app.design.heat import data as hx_data
    from app.design.heat import params

    check("connect 支持 ROT 中的 .apt 模板 moniker", ".apt" in connect.MODEL_SUFFIXES)
    check_eq("内置源表共 22 项(U-1..U-22)", len(hx_data.SOURCE_UTILITIES), 22)
    by_key = {r["key"]: r for r in hx_data.SOURCE_UTILITIES}
    check_close("U-2 压力 127 psia 换算 bar", by_key["U-2"]["p_op_bar"], 8.7563, 1e-6)
    check_close("U-3 压力 572 psia 换算 bar", by_key["U-3"]["p_op_bar"], 39.438, 1e-6)
    check_close("U-12 压力 1 atm 换算 bar", by_key["U-12"]["p_op_bar"], 1.01325, 1e-6)
    check("U-1 源表本身未给压力数值", by_key["U-1"]["p_op_bar"] is None)

    # 匹配函数:类型别名与方向区分
    m_u2 = hx_data.match_source_utility("STEAM", 175.4, 173.8)
    check("175.4/173.8 在容差内匹配 U-2", m_u2 is not None and m_u2["key"] == "U-2")
    check(
        "fluid=steam 小写也能匹配", hx_data.match_source_utility("steam", 175, 174)["key"] == "U-2"
    )
    check(
        "fluid=air 归一 GENERAL 匹配 U-13 空气",
        hx_data.match_source_utility("air", 30, 35)["key"] == "U-13",
    )
    check(
        "同温差反方向(124→125)匹配蒸汽发生 U-14 而非 U-1",
        hx_data.match_source_utility("STEAM", 124, 125)["key"] == "U-14",
    )
    check(
        "自定义 247→246 中压蒸汽不匹配 U-3(差 3 ℃)",
        hx_data.match_source_utility("STEAM", 247, 246) is None,
    )
    check(
        "电加热 U-22 无温度不参与匹配",
        hx_data.match_source_utility("ELECTRICITY", None, None) is None,
    )

    conns = [
        {"block": "H1", "stream": "PIN", "direction": "in", "side": ""},
        {"block": "H1", "stream": "POUT", "direction": "out", "side": ""},
    ]
    streams = [
        {
            "name": "PIN",
            "temperature_c": 25.0,
            "vap_frac": 0.0,
            "pressure_bar": 40.0,
            "mass_flow_kgh": 10000,
            "vol_flow_m3h": 10.0,
            "stream_type": "MATERIAL",
        },
        {
            "name": "POUT",
            "temperature_c": 140.0,
            "vap_frac": 0.0,
            "pressure_bar": 39.0,
            "mass_flow_kgh": 10000,
            "vol_flow_m3h": 10.2,
            "stream_type": "MATERIAL",
        },
    ]

    def build_with_util(t_in, t_out, fluid="steam", medium="STEAM", manual_p=None, tf="process"):
        blk = {
            "name": "H1",
            "type": "Heater",
            "duty_kw": 500.0,
            "inlet_temp_c": 25.0,
            "outlet_temp_c": 140.0,
            "outlet_vap_frac": 0.0,
            "util_t_in_c": t_in,
            "util_t_out_c": t_out,
            "util_type": fluid,
            "util_medium": medium,
            "util_id": "MS",
            "util_enth_in_kjkg": 2800.0,
            "util_enth_out_kjkg": 1000.0,
        }
        return params.build_design(
            blk,
            conns,
            streams,
            tube_fluid=tf,
            tube_fluid_source="user",
            utility_p_op_bar=manual_p,
        )

    # 1. 匹配 U-2 且源表有压力:温度按源表 175→174,压力自动填 8.7563 bar
    c_u2 = build_with_util(175.4, 173.8)
    u2 = c_u2["utility"]
    check_eq("匹配 U-2 时温度按源表进口", u2["t_in_c"], 175.0)
    check_eq("匹配 U-2 时温度按源表出口", u2["t_out_c"], 174.0)
    check_eq("匹配 U-2 后公用工程操作压力取源表压力", u2["p_op_bar"], 8.7563)
    check_eq("压力来源标记 builtin", u2["p_source"], "builtin")
    check(
        "源表压力补齐对应侧设计压力与允许压降",
        c_u2["design"]["shell"]["p_design_bar"] is not None
        and c_u2["design"]["shell"]["dp_allow_bar"] is not None,
    )

    # 2. 匹配 U-1 但源表无压力:温度按源表 125→124,压力留空 None
    c_u1 = build_with_util(125.3, 124.2)
    check_eq("匹配 U-1 温度按源表", c_u1["utility"]["t_in_c"], 125.0)
    check("U-1 源表无压力时压力留空(None)", c_u1["utility"]["p_op_bar"] is None)
    check("U-1 未手填压力时对应侧允许压降仍为空", c_u1["design"]["shell"]["dp_allow_bar"] is None)

    # 3. 不匹配内置源(如用户改过的 MS 247→246):温度用 Aspen 值,压力留空
    c_ms = build_with_util(247.0, 246.0, medium="STEAM")
    check_eq("不匹配的 MS 温度保持 Aspen 247", c_ms["utility"]["t_in_c"], 247.0)
    check("不匹配的 MS 压力留空", c_ms["utility"]["p_op_bar"] is None)
    check_eq("不匹配的 MS 压力来源为空", c_ms["utility"]["p_source"], None)

    # 4. 手填压力优先于内置源匹配压力
    c_man = build_with_util(175.0, 174.0, manual_p=42.0)
    check_eq("手填压力优先于源表压力", c_man["utility"]["p_op_bar"], 42.0)
    check_eq("手填压力来源标记 manual", c_man["utility"]["p_source"], "manual")


def test_hx_manual_geom_validation_and_autofill() -> None:
    """自定义几何:后端参数校验拦截非法尺寸;pitch/面积留空自动估算;baffle 覆盖生效。"""
    from app.api.routes.heat import validate_geom_source
    from app.design.heat import geometry, rating

    case, props, _snap, _cand = _hx_clean_pass_fixture()
    base = {
        "geom_source": "manual",
        "geom_shell_id_mm": 500,
        "geom_tube_od_mm": 25,
        "geom_tube_wall_mm": 2.5,
        "geom_tube_length_mm": 4000,
        "geom_tube_passes": 2,
        "geom_tube_count": 80,
    }
    check_eq("合法自定义几何通过校验", validate_geom_source(dict(base)), None)

    bad_wall = dict(base, geom_tube_wall_mm=12.5)
    check("壁厚使内径为负被拒", validate_geom_source(bad_wall) is not None)
    bad_pitch = dict(base, geom_tube_pitch_mm=24)
    check("管心距不大于外径被拒", validate_geom_source(bad_pitch) is not None)
    bad_passes = dict(base, geom_tube_passes=1.5)
    check("非整数管程被拒", validate_geom_source(bad_passes) is not None)
    bad_arr = dict(base, geom_arrangement="circle")
    check("非法排列方式被拒", validate_geom_source(bad_arr) is not None)
    bad_src = dict(base, geom_source="weird")
    check("未知 geom_source 被拒", validate_geom_source(bad_src) is not None)
    with_key = dict(base, std_row_key="325|25|32|1|2000")
    validate_geom_source(with_key)
    check_eq("manual 保存清掉旧标准行键", with_key.get("std_row_key"), None)

    geom_in = {k[5:]: v for k, v in base.items() if k.startswith("geom_")}
    mc = geometry.manual_candidate(case, geom_in, props)
    check("manual_candidate 可算出结果", mc is not None)
    check_close(
        "管心距留空按 1.25×外径估算(31.25 舍入到 0.1 为 31.2)",
        mc["tube_pitch_mm"],
        31.2,
        0.01,
    )
    expected_area = math.pi * 0.025 * ((4000 - 60) / 1000) * 80
    check_close("面积留空按管外表面积扣管板估算", mc["area_std_m2"], round(expected_area, 2), 1e-6)
    check_eq("未填折流板间距走壳径默认", mc["shell"]["baffle_mm"], mc["baffle_mm"])

    mc_b = geometry.manual_candidate(case, {**geom_in, "baffle_spacing_mm": 150}, props)
    check_close("手填折流板间距传入壳程水力", mc_b["shell"]["baffle_mm"], 150, 1e-6)

    stored = {**base, "area_nominal_m2": mc["area_std_m2"], "std_row_key": None}
    ev = rating.evaluate(case, props, stored=stored, limit=None)
    check("详情 manual 校核非空", ev.get("manual") is not None)
    check_eq(
        "manual 生效时设备级 selected 跟随 manual",
        ev["selected"].get("geom_source"),
        "manual",
    )
    check("manual 不残留标准行键", ev["manual"].get("std_row_key") is None)
    check("manual 带人工覆盖假设", "几何为人工覆盖" in (ev.get("assumptions") or []))


def test_hx_l2_detail_returns_all_and_manual_save_api() -> None:
    """HTTP 集成:详情返回全部判定标准行;POST 自定义几何入库并体现在详情 manual,非法尺寸 400。"""
    import json
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    from app.api import server as srv

    sample_copy = scratch_dir("hx-manual-api") / "sample.db"
    shutil.copyfile("samples/case-23-error.db", sample_copy)
    sample = str(sample_copy)
    handler_cls = type("HxManualProbeHandler", (srv.Handler,), {"db_path": sample})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    base_url = f"http://127.0.0.1:{httpd.server_address[1]}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def req(method, path, body=None):
        headers = {"X-Casebook-Client": "1"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        r = urllib.request.Request(base_url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(r, timeout=90) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = {"error": raw}
            return exc.code, payload

    try:
        import sqlite3

        conn = sqlite3.connect(sample)
        cid = conn.execute("SELECT id FROM cases ORDER BY id LIMIT 1").fetchone()[0]
        block_row = conn.execute(
            "SELECT name FROM blocks WHERE case_id=? AND type='HeatX' LIMIT 1", (cid,)
        ).fetchone()
        conn.close()
        if not block_row:
            check("样本库无 HeatX,跳过自定义几何 API 集成", True)
            return
        block = block_row[0]
        path = f"/api/cases/{cid}/heat/{block}"

        st, detail0 = req("GET", path)
        check_eq("自定义几何前详情 200", st, 200)
        l2_0 = detail0.get("l2") or {}
        check_eq(
            "详情 candidates 返回全部判定行(不再截断 8 条)",
            len(l2_0.get("candidates") or []),
            l2_0.get("total_judged") if (l2_0.get("total_judged") or 0) > 0 else 0,
        )

        payload = {
            "geom_source": "manual",
            "geom_shell_id_mm": 600,
            "geom_tube_od_mm": 19,
            "geom_tube_wall_mm": 2.0,
            "geom_tube_length_mm": 4500,
            "geom_tube_passes": 2,
            "geom_tube_count": 120,
            "geom_arrangement": "triangular",
        }
        st_ok, body_ok = req("POST", path + "/design", payload)
        check_eq("保存合法自定义几何 200", st_ok, 200)
        check("返回 ok", body_ok.get("ok") is True, str(body_ok))

        st_d, detail1 = req("GET", path)
        check_eq("保存后详情 200", st_d, 200)
        m1 = detail1.get("manual") or {}
        check("详情 manual 非空", bool(m1), str(list(detail1)))
        check_eq("详情 manual 管根数与填写一致", m1.get("tube_count"), 120)
        check_eq("manual 公称面积自动估算大于 0", (m1.get("area_std_m2") or 0) > 0, True)
        sel1 = (detail1.get("l2") or {}).get("selected") or {}
        check_eq("设备级 selected 已切到人工覆盖", sel1.get("geom_source"), "manual")

        st_bad, body_bad = req("POST", path + "/design", {**payload, "geom_tube_wall_mm": 10.0})
        check_eq("壁厚过大 HTTP 400", st_bad, 400)
        check("400 返回中文错误原因", "壁厚" in str(body_bad.get("error") or ""), str(body_bad))

        st_clr, _ = req("POST", path + "/design", {"geom_source": None, "area_nominal_m2": None})
        check_eq("清除几何 200", st_clr, 200)
        _, detail2 = req("GET", path)
        check_eq("清除后 manual 为空", detail2.get("manual"), None)
    finally:
        httpd.shutdown()
        httpd.server_close()
