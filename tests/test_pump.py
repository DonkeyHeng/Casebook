"""泵:派生量、p_v 读取与存储、设备表泵列、分类导出。

用例由 pytest 与 `tests/_suite.py` 自动发现,无需手工登记清单。
"""

from __future__ import annotations

from app.aspen import reader
from tests._harness import (
    check,
    check_eq,
    scratch_dir,
)
from tools import fake_session


def test_pump() -> None:
    """design.pump:密度换算、扬程、NPSHₐ、电机档位。口径见 docs/aspen-field-map.md §13。"""
    from app.design import pump

    check_eq(
        "泵:摩尔密度 × 分子量 → 质量密度", round(pump.mass_density_kgm3(47.86, 19.79), 1), 947.1
    )
    check_eq("泵:缺分子量时密度为 None", pump.mass_density_kgm3(47.86, None), None)
    check_eq("泵:缺摩尔密度时密度为 None", pump.mass_density_kgm3(None, 19.79), None)

    head = pump.head_from_dp(1.785, 2.10, 947.0)
    check("泵:压差反算扬程 ≈ 3.39 m", head is not None and abs(head - 3.39) < 0.02, f"实际 {head}")
    check("泵:反向工况扬程为负", pump.head_from_dp(2.0, 1.0, 900.0) < 0)
    check_eq("泵:缺密度时扬程为 None", pump.head_from_dp(1.0, 2.0, None), None)

    npsh = pump.npsh_available_m(0.5, 0.2, 950.0)
    check("泵:NPSHₐ ≈ 3.22 m", npsh is not None and abs(npsh - 3.22) < 0.02, f"实际 {npsh}")
    check_eq("泵:缺 p_v 时 NPSHₐ 为 None", pump.npsh_available_m(0.5, None, 950.0), None)
    check_eq(
        "泵:两相进口(汽化率 0.05)不计算 NPSHₐ",
        pump.npsh_available_m(0.5, 0.2, 950.0, 0.05),
        None,
    )
    near = pump.npsh_available_m(0.5, 0.2, 950.0, 1e-5)
    check("泵:汽化率低于 1e-4 仍计算", near is not None and abs(near - 3.22) < 0.02, f"实际 {near}")
    # 阈值与管道相态判定是同一个常量:5e-4 在管道页判两相,泵侧也必须拒算
    check_eq(
        "泵:汽化率 5e-4 与管道同判两相 → 不计算",
        pump.npsh_available_m(0.5, 0.2, 950.0, 0.0005),
        None,
    )
    boundary = pump.npsh_available_m(0.5, 0.2, 950.0, 1e-4)
    check("泵:汽化率 =1e-4 边界为单相 → 照算", boundary is not None, f"实际 {boundary}")

    # p_v 闸门:0 / 负数 / 非数字都不是有效蒸气压(防止把目录标志位 1 当读数)
    check_eq("泵:p_v 为 0 视为无效", pump.sanitize_pv_bar(0), None)
    check_eq("泵:p_v 为负视为无效", pump.sanitize_pv_bar(-1.0), None)
    check_eq("泵:p_v 非数字视为无效", pump.sanitize_pv_bar("abc"), None)
    check_eq("泵:p_v 为 NaN 视为无效", pump.sanitize_pv_bar(float("nan")), None)
    check("泵:p_v 正常值原样返回", pump.sanitize_pv_bar(0.5338) == 0.5338)
    check_eq("泵:p_v 为正无穷视为无效", pump.sanitize_pv_bar(float("inf")), None)
    check_eq("泵:p_v 为负无穷视为无效", pump.sanitize_pv_bar(float("-inf")), None)

    # p_in 闸门:0 / 负数 / 非有限都不是有效绝压,不能代入 (p_in − p_v)
    for label, p_in in (("0", 0.0), ("负数", -1.0), ("NaN", float("nan"))):
        check_eq(
            f"泵:p_in 为 {label} 时 NPSHₐ 为 None",
            pump.npsh_available_m(p_in, 0.2, 950.0),
            None,
        )

    import math

    zero = pump.npsh_available_m(1.01325, 1.01325, 900.0)
    check(
        "泵:泡点进料 NPSHₐ 归零且不带负号",
        zero == 0.0 and math.copysign(1.0, zero) > 0,
        f"实际 {zero!r}",
    )
    tiny = pump.npsh_available_m(1.0, 1.000001, 1000.0)
    check(
        "泵:极小的负 NPSHₐ 按显示精度归零",
        tiny == 0.0 and math.copysign(1.0, tiny) > 0,
        f"实际 {tiny!r}",
    )

    kw, note = pump.pick_motor(131.466)
    check_eq("泵:131.47 kW 轴功率 → 160 kW 档", kw, 160.0)
    check("泵:推导说明里带档位数字", "160" in note, note)
    check_eq("泵:零功率不选电机", pump.pick_motor(0.0)[0], None)
    check_eq("泵:负功率(回收功)不选电机", pump.pick_motor(-3.4)[0], None)
    check_eq("泵:缺轴功率", pump.pick_motor(None)[0], None)
    check(
        "泵:超出档位表给出说明",
        pump.pick_motor(1000.0)[0] is None and "超出" in pump.pick_motor(1000.0)[1],
    )
    # 电机铭牌是轴输出功率:轴功率 → 档位只除传动效率(直联 1.0)、乘裕量
    check_eq("泵:140 kW × 1.10 = 154 → 160 kW 档", pump.pick_motor(140.0)[0], 160.0)
    check_eq(
        "泵:直联传动效率 1.0 不折减 → 仍是 160 kW",
        pump.pick_motor(140.0, transmission_eff=1.0)[0],
        160.0,
    )
    check_eq(
        "泵:皮带 0.95 才除传动效率 → 140/0.95×1.1=162 → 200 kW",
        pump.pick_motor(140.0, transmission_eff=0.95)[0],
        200.0,
    )
    check(
        "泵:推导说明里写明除的是传动效率",
        "÷ 1" in pump.pick_motor(140.0)[1],
        pump.pick_motor(140.0)[1],
    )
    small_kw, small_note = pump.pick_motor(1.0)
    check_eq("泵:1 kW 仍按工程档位选 1.5 kW", small_kw, 1.5)
    check("泵:低于 4 kW 给出标准提示", "最小可接受值 4 kW" in small_note, small_note)
    check("泵:低于 4 kW 提示买方批准", "买方批准" in small_note, small_note)


def test_pump_motor_margin_segments() -> None:
    """电机裕量按 API 610 分段;显式 margin 仍兼容旧口径。"""
    from app.design import pump

    for power, want in ((0.5, 1.25), (21.9, 1.25), (22.0, 1.15), (55.0, 1.15), (55.1, 1.10)):
        check_eq(f"电机裕量: {power:g} kW → {want}", pump.motor_margin(power), want)
    check_eq("电机裕量:缺功率按小功率档", pump.motor_margin(None), 1.25)
    check_eq("电机:20 kW × 1.25 = 25 → 30 kW 档", pump.pick_motor(20.0)[0], 30.0)
    check_eq(
        "电机:显式 1.10 兼容旧口径",
        pump.pick_motor(20.0, margin=1.10)[0],
        22.0,
    )
    check(
        "电机:推导说明写明实际裕量",
        "× 1.25" in pump.pick_motor(20.0)[1],
        pump.pick_motor(20.0)[1],
    )


def test_pump_pv_read() -> None:
    r"""reader.read_stream_vapor_pressure():p_v 的取法,不需要 Aspen。

    背景(2026-11-14 实测):`Output\PL` 是**目录节点**,读出来是标志位 `1` 且带 bar 单位;
    混合物泡点压力在 `STRM_UPP\PBUB\MIXED\TOTAL`。所以规则是:
    有子节点的节点跳过 → 必须有单位 → 换算成 bar → 必须 > 0。
    """

    def _session(nodes):
        """单点用例的迷你夹具:`{路径: {"v": 值, "u": 单位, "kids": [子节点]}}`。"""
        return fake_session.FakeSession({"case": "inline-pv", "nodes": nodes})

    base = r"\Data\Streams\0133\Output"
    pv_path = base + r"\STRM_UPP\PBUB\MIXED\TOTAL"

    got = reader.read_stream_vapor_pressure(
        _session({pv_path: {"v": 0.53383137, "u": "bar"}}), "0133"
    )
    check(
        "泵 p_v:泡点压力叶子读出 0.5338 bar",
        got is not None and abs(got - 0.5338) < 1e-3,
        f"实际 {got}",
    )

    got = reader.read_stream_vapor_pressure(
        _session({base + r"\PL": {"v": 1, "u": "bar", "kids": ["MIXED"]}}), "0133"
    )
    check_eq("泵 p_v:目录节点(PL 值恒 1)不当读数", got, None)

    got = reader.read_stream_vapor_pressure(_session({pv_path: {"v": 0.0, "u": "bar"}}), "0133")
    check_eq("泵 p_v:读数为 0 视为没有", got, None)

    got = reader.read_stream_vapor_pressure(_session({pv_path: {"v": 50.0, "u": "kpa"}}), "0133")
    check(
        "泵 p_v:单位按 pressure 换算(50 kPa → 0.5 bar)",
        got is not None and abs(got - 0.5) < 1e-9,
        f"实际 {got}",
    )

    got = reader.read_stream_vapor_pressure(_session({pv_path: {"v": 0.5}}), "0133")
    check_eq("泵 p_v:单位认不出时留空", got, None)

    # V11 布局(实测):PBUB 下面没有 TOTAL 层,值是 MIXED\LIQUID。
    # 只按 `...\MIXED\TOTAL` 取值会逐台返回 None,泵页 p_v 整列变空 —— 这条守住它。
    v11 = base + r"\STRM_UPP\PBUB\MIXED\LIQUID"
    got = reader.read_stream_vapor_pressure(_session({v11: {"v": 0.1875, "u": "bar"}}), "0133")
    check(
        "泵 p_v:V11 布局(PBUB\\MIXED\\LIQUID)也能读到",
        got is not None and abs(got - 0.1875) < 1e-3,
        f"实际 {got}",
    )

    # 从容器节点取:PBUB(值恒 1)→ MIXED → LIQUID,下钻命中真值
    got = reader.read_stream_vapor_pressure(
        _session(
            {
                base + r"\STRM_UPP\PBUB": {"v": 1, "u": "bar", "kids": ["MIXED"]},
                base + r"\STRM_UPP\PBUB\MIXED": {"v": 1, "u": "bar", "kids": ["LIQUID"]},
                base + r"\STRM_UPP\PBUB\MIXED\LIQUID": {"v": 3.33615131, "u": "bar"},
            }
        ),
        "0133",
    )
    check(
        "泵 p_v:容器 PBUB 按相下钻,不把标志位 1 当读数",
        got is not None and abs(got - 3.3362) < 1e-3,
        f"实际 {got}",
    )

    # PL 的液相叶子是按组分的分压,认不出组分名时必须放弃,不能拿第一个组分顶上
    got = reader.read_stream_vapor_pressure(
        _session(
            {
                base + r"\STRM_UPP\PL": {"v": 1, "u": "bar", "kids": ["MIXED"]},
                base + r"\STRM_UPP\PL\MIXED": {"v": 1, "u": "bar", "kids": ["LIQUID"]},
                base + r"\STRM_UPP\PL\MIXED\LIQUID": {"v": 1, "u": "bar", "kids": ["H2O"]},
                base + r"\STRM_UPP\PL\MIXED\LIQUID\H2O": {"v": 0.0424791, "u": "bar"},
            }
        ),
        "0133",
    )
    check_eq("泵 p_v:PL 的组分分压不当混合物 p_v", got, None)


def test_side_temperatures() -> None:
    """enrich_side_temperatures():进出/冷侧温度取自连接流股,不需要 Aspen。"""
    streams = [
        {"name": "S1", "temperature_c": 120.0, "vap_frac": 0.0},
        {"name": "S2", "temperature_c": 80.0, "vap_frac": 0.5},
        {"name": "CW1", "temperature_c": 25.0, "vap_frac": 0.0},
        {"name": "CW2", "temperature_c": 35.0, "vap_frac": 0.0},
    ]
    blocks = [{"name": "HX1"}, {"name": "H1"}, {"name": "ORPHAN"}]
    connections = [
        {"block": "HX1", "direction": "in", "stream": "S1", "side": "hot"},
        {"block": "HX1", "direction": "out", "stream": "S2", "side": "hot"},
        {"block": "HX1", "direction": "in", "stream": "CW1", "side": "cold"},
        {"block": "HX1", "direction": "out", "stream": "CW2", "side": "cold"},
        {"block": "H1", "direction": "in", "stream": "S1", "side": ""},
        {"block": "H1", "direction": "out", "stream": "S2", "side": ""},
    ]
    reader.enrich_side_temperatures(streams, blocks, connections)
    check_eq("设备温度:换热器热侧进 120 ℃", blocks[0]["inlet_temp_c"], 120.0)
    check_eq("设备温度:换热器热侧出 80 ℃", blocks[0]["outlet_temp_c"], 80.0)
    check_eq("设备温度:换热器冷侧进 25 ℃", blocks[0]["cold_in_temp_c"], 25.0)
    check_eq("设备温度:换热器冷侧出 35 ℃", blocks[0]["cold_out_temp_c"], 35.0)
    check_eq("设备温度:普通设备进出口温度", blocks[1]["inlet_temp_c"], 120.0)
    check_eq("设备温度:非换热设备冷侧留空", blocks[1]["cold_in_temp_c"], None)
    check_eq("设备温度:出口汽化率取主出口流股", blocks[0]["outlet_vap_frac"], 0.5)
    check_eq("设备温度:没有连接的设备全部留空", blocks[2]["inlet_temp_c"], None)


def test_family_export() -> None:
    """设备页「导出 Excel」:单分类工作簿的表名/列/NPSHₐ/未知分类报错。"""
    import io

    import openpyxl

    from app.export import family_xlsx as family_export
    from app.store import db

    scratch = scratch_dir("scratch") / "_selftest-family-export.db"
    scratch.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = db.open_db(str(scratch))
        case = {
            "model": {"path": "x.apw", "name": "x.apw", "read_at": "2026-11-14 00:00:00"},
            "convergence": {},
            "streams": [],
            "columns": [],
            "connections": [],
            "blocks": [
                {
                    "name": "P1",
                    "type": "Pump",
                    "status": 0,
                    "message": "",
                    "flow_m3h": 8.5,
                    "head_m": 41.5,
                    "pump_eff": 0.4,
                    "power_kw": 131.466,
                    "motor_kw": 160.0,
                    "p_in_bar": 1.8,
                    "p_out_bar": 2.1,
                    "dp_bar": 0.3,
                    "rho_kgm3": 900.0,
                    "mu_cp": 0.845,
                    "pump_vap_frac": 0.0,
                    "pv_bar": 0.3,
                    "raw": {},
                    "balance": {},
                },
                {
                    "name": "E1",
                    "type": "Heater",
                    "status": 1,
                    "message": "测试",
                    "duty_kw": 12.5,
                    "area_m2": 3.2,
                    "top_temp_c": 80.0,
                    "dh_kw": 12.4,
                    "ref_kw": 12.5,
                    "balance_state": "ok",
                    "balance_note": "通过",
                    "raw": {},
                    "balance": {},
                },
                {
                    "name": "T1",
                    "type": "RadFrac",
                    "status": 0,
                    "message": "",
                    "nstage": 20,
                    "top_temp_c": 40.0,
                    "bottom_temp_c": 120.0,
                    "cond_duty_kw": -500.0,
                    "reb_duty_kw": 700.0,
                    "raw": {},
                    "balance": {},
                },
            ],
            "stats": {
                "stream_count": 0,
                "block_count": 3,
                "column_count": 0,
                "connection_count": 0,
                "elapsed_sec": 0,
            },
            "unit_gaps": {},
        }
        cid = db.save_case(conn, case)

        data, label, fname = family_export.build_family_workbook(conn, cid, "pump")
        check_eq("分类导出:泵页表名", label, "泵")
        check("分类导出:文件名带分类", "_pump_" in fname, fname)
        ws = openpyxl.load_workbook(io.BytesIO(data)).active
        head = [c.value for c in ws[1]]
        check("分类导出:泵表头含 NPSHₐ", "NPSHₐ m" in head, str(head))
        row = [c.value for c in ws[2]]
        npsh_col = head.index("NPSHₐ m")
        check(
            "分类导出:NPSHₐ = (1.8-0.3)/(900g) ≈ 17.0 m",
            row[npsh_col] == 17.0,
            f"实际 {row[npsh_col]!r}",
        )
        check_eq("分类导出:泵行 p_v 取 4 位", row[head.index("p_v bar")], 0.3)
        check("分类导出:泵表头含粘度", "粘度 cP" in head, str(head))
        check_eq("分类导出:泵行粘度 0.845 cP", row[head.index("粘度 cP")], 0.845)

        # 泵分类多带一页选型提示词:与页面按钮、AI 包同一份正文
        from app.design import pump_prompt

        wb_pump = openpyxl.load_workbook(io.BytesIO(data))
        check_eq("分类导出:泵分类多带提示词页", wb_pump.sheetnames, ["泵", "选泵提示词"])
        sheet_lines = [
            "" if cell.value is None else str(cell.value)
            for (cell,) in wb_pump["选泵提示词"].iter_rows(min_col=1, max_col=1)
        ]
        check_eq(
            "分类导出:提示词页逐行等于常量",
            "\n".join(sheet_lines).rstrip("\n"),
            pump_prompt.PUMP_SELECTION_PROMPT.rstrip("\n"),
        )

        data, label, _ = family_export.build_family_workbook(conn, cid, "heat")
        ws = openpyxl.load_workbook(io.BytesIO(data)).active
        head = [c.value for c in ws[1]]
        check_eq("分类导出:换热页表名", label, "换热")
        check("分类导出:换热表头含热负荷与状态", "热负荷 kW" in head and "状态" in head, str(head))
        check_eq(
            "分类导出:非泵分类不带提示词页",
            openpyxl.load_workbook(io.BytesIO(data)).sheetnames,
            ["换热"],
        )
        check(
            "分类导出:换热表头含面积与冷热侧温度",
            "面积 m²" in head and "冷侧进 ℃" in head and "进口 ℃" in head,
            str(head),
        )
        check_eq("分类导出:换热只导本分类(1 行)", ws.max_row, 2)

        data, label, _ = family_export.build_family_workbook(conn, cid, "column")
        ws = openpyxl.load_workbook(io.BytesIO(data)).active
        head = [c.value for c in ws[1]]
        check_eq("分类导出:塔页表名", label, "塔")
        check(
            "分类导出:塔表头含冷凝器/再沸器负荷",
            "冷凝器 kW" in head and "再沸器 kW" in head,
            str(head),
        )
        check_eq("分类导出:塔只导本分类(1 行)", ws.max_row, 2)

        try:
            family_export.build_family_workbook(conn, cid, "nope")
            ok = False
        except ValueError:
            ok = True
        check("分类导出:未知分类抛 ValueError", ok)

        try:
            family_export.build_family_workbook(conn, 999999, "pump")
            ok = False
        except LookupError:
            ok = True
        check("分类导出:不存在的工况抛 LookupError", ok)
        conn.close()
    finally:
        try:
            scratch.unlink(missing_ok=True)
        except OSError:
            pass


def test_pump_prompt() -> None:
    """选泵提示词:一份正文、三个出口(页面按钮 / Excel 工作表 / AI 包)。

    最要紧的是字段覆盖断言 —— 导出加了列而提示词没提,AI 会把那列当没看见,
    而这种漏改在页面上完全看不出来(上一轮加粘度列就差点漏掉提示词)。
    """
    from pathlib import Path as _P

    from app.design import pump_prompt
    from app.export import family_xlsx as family_export

    text = pump_prompt.PUMP_SELECTION_PROMPT
    check("提示词:正文非空", len(text) > 1500, f"实际 {len(text)} 字符")
    check("提示词:开头是角色设定", text.startswith("# 角色与任务"), text[:16])

    missing = [h for h in family_export.PUMP_HEADERS if h not in text]
    check(
        "提示词:覆盖泵表每一列",
        not missing,
        f"没提到 {missing};导出加列时同步改 app/design/pump_prompt.py",
    )

    html = _P("app/web/index.html").read_text(encoding="utf-8")
    check("提示词:泵页有复制按钮", 'id="pumpPromptCopy"' in html)
    check("提示词:有操作指引浮层", 'id="pumpPromptTip"' in html)
    check(
        "提示词:浮层文案含三段要点",
        "AI 选泵提示词已复制" in html
        and "上传导出的 Excel 并粘贴提示词" in html
        and "剧毒介质(如 HCN)" in html,
    )
    from tests._harness import frontend_js

    js = frontend_js()  # 提示词相关代码在 views/pump.js,统一扫全部前端 JS
    check(
        "提示词:前端从接口取正文",
        "fetchPumpPromptText" in js and "/api/pump-prompt" in js,
        "前端不许内置第二份",
    )
    from app.api import routes as route_table

    check(
        "提示词:接口已注册",
        any(
            item.method == "GET" and item.pattern.pattern.endswith("/api/pump-prompt")
            for item in route_table.ROUTES
        ),
        "路由表里没有 GET /api/pump-prompt",
    )


def test_block_columns() -> None:
    """blocks 表:新库建表必须带第二期泵列(老库补列在同一条 _BLOCK_ADDED_COLUMNS 上)。"""

    from app.store import db

    need = {
        "head_m",
        "flow_m3h",
        "pump_eff",
        "p_in_bar",
        "p_out_bar",
        "rho_kgm3",
        "pump_vap_frac",
        "motor_kw",
        "pv_bar",
        "pv_source",
        "inlet_temp_c",
        "outlet_temp_c",
        "cold_in_temp_c",
        "cold_out_temp_c",
        "outlet_vap_frac",
        "cond_duty_kw",
        "reb_duty_kw",
    }
    # 临时库落在系统临时目录并由 scratch_dir 在退出时清理,不碰仓库 data/。
    scratch = scratch_dir("scratch") / "_selftest-block-columns.db"
    scratch.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = db.open_db(str(scratch))
        cols = {row[1] for row in conn.execute("PRAGMA table_info(blocks)")}
        conn.close()
    finally:
        # Windows 上库文件句柄偶尔还没释放,删不掉不影响结论(目录已 gitignore)
        try:
            scratch.unlink(missing_ok=True)
        except OSError:
            pass
    check("设备表:新库带泵列", need <= cols, f"缺 {sorted(need - cols)}")
    added = {name for name, _ddl in db._BLOCK_ADDED_COLUMNS}
    check("设备表:老库补列清单覆盖泵列", need <= added, f"缺 {sorted(need - added)}")


def test_pump_pv_store() -> None:
    """pv_bar / pv_source:逐台存、读得回、清得掉,来源分得清。"""

    from app.store import db

    scratch = scratch_dir("scratch") / "_selftest-pv.db"
    scratch.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = db.open_db(str(scratch))
        case = {
            "model": {"path": "x.apw", "name": "x.apw", "read_at": "2026-11-08 00:00:00"},
            "convergence": {},
            "streams": [],
            "columns": [],
            "connections": [],
            "blocks": [
                {
                    "name": "P1",
                    "type": "Pump",
                    "power_kw": 131.466,
                    "head_m": 41.5,
                    "flow_m3h": 8.5,
                    "pump_eff": 0.4,
                    "p_in_bar": 1.8,
                    "p_out_bar": 2.1,
                    "rho_kgm3": 947.0,
                    "pump_vap_frac": 0.0,
                    "power_source": "ELEC_POWER",
                    "motor_kw": 160.0,
                    "status": 0,
                    "message": "",
                    "raw": {},
                    "balance": {},
                },
                {
                    "name": "P2",
                    "type": "Pump",
                    "status": 0,
                    "message": "",
                    "pv_bar": 0.5338,
                    "pv_source": "aspen",
                    "raw": {},
                    "balance": {},
                },
            ],
            "stats": {
                "stream_count": 0,
                "block_count": 1,
                "column_count": 0,
                "connection_count": 0,
                "elapsed_sec": 0,
            },
            "unit_gaps": {},
        }
        cid = db.save_case(conn, case)
        check_eq("pv:初始为空", dict(db.read_blocks(conn, cid)[0])["pv_bar"], None)
        check("pv:读入时来源记为 aspen", dict(db.read_blocks(conn, cid)[1])["pv_source"] == "aspen")
        check("pv:写入返回 True", db.set_pump_pv(conn, cid, "P1", 3.2) is True)
        check_eq("pv:读回 3.2", dict(db.read_blocks(conn, cid)[0])["pv_bar"], 3.2)
        check_eq(
            "pv:手填来源记为 manual", dict(db.read_blocks(conn, cid)[0])["pv_source"], "manual"
        )
        check_eq("pv:设备名写错返回 False", db.set_pump_pv(conn, cid, "NOPE", 1.0), False)
        db.set_pump_pv(conn, cid, "P1", None)
        check_eq("pv:可以清空", dict(db.read_blocks(conn, cid)[0])["pv_bar"], None)
        check_eq("pv:清空时来源一并清掉", dict(db.read_blocks(conn, cid)[0])["pv_source"], None)
        check_eq(
            "功率来源:电功率回退入库",
            dict(db.read_blocks(conn, cid)[0])["power_source"],
            "ELEC_POWER",
        )
        conn.close()
    finally:
        try:
            scratch.unlink(missing_ok=True)
        except OSError:
            pass


def test_pump_pv_inherit() -> None:
    """pv_bar 沿用:只填同模型更早工况的空格子,不覆盖手填值,不跨模型搬。"""

    from app.store import db

    scratch = scratch_dir("scratch") / "_selftest-pv-inherit.db"
    scratch.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = db.open_db(str(scratch))

        def make(model, names):
            case = {
                "model": {"path": model, "name": model, "read_at": "2026-11-08 00:00:00"},
                "convergence": {},
                "streams": [],
                "columns": [],
                "connections": [],
                "blocks": [
                    {
                        "name": n,
                        "type": "Pump",
                        "status": 0,
                        "message": "",
                        "raw": {},
                        "balance": {},
                    }
                    for n in names
                ],
                "stats": {
                    "stream_count": 0,
                    "block_count": len(names),
                    "column_count": 0,
                    "connection_count": 0,
                    "elapsed_sec": 0,
                },
                "unit_gaps": {},
            }
            return db.save_case(conn, case)

        old = make("m.apw", ["P1", "P2"])
        db.set_pump_pv(conn, old, "P1", 3.2)
        db.set_pump_pv(conn, old, "P2", 1.0)

        new = make("m.apw", ["P1", "P2", "P3"])
        db.set_pump_pv(conn, new, "P2", 9.9)  # 手填过,不能被覆盖
        got = db.inherit_pump_pv(conn, new)
        check_eq("p_v 沿用:来源工况", got["source_case_id"], old)
        check_eq("p_v 沿用:拷贝 1 台(P1)", got["copied"], 1)
        check_eq("p_v 沿用:跳过 1 台(目标已手填)", got["skipped"], 1)
        rows = {r["name"]: r["pv_bar"] for r in db.read_blocks(conn, new)}
        check_eq("p_v 沿用:P1 拿到 3.2", rows["P1"], 3.2)
        check_eq("p_v 沿用:P2 保持手填 9.9", rows["P2"], 9.9)
        check_eq("p_v 沿用:P3 仍为空", rows["P3"], None)

        other = make("other.apw", ["P1"])
        check_eq("p_v 沿用:不同模型不搬", db.inherit_pump_pv(conn, other)["source_case_id"], None)
        conn.close()
    finally:
        try:
            scratch.unlink(missing_ok=True)
        except OSError:
            pass


def test_pump_export_two_phase_npsh() -> None:
    """两相进口:Excel / AI 包 / 工作簿三条导出的 NPSHₐ 都为空。"""
    import io

    import openpyxl

    from app.export import aipack, family_xlsx, workbook
    from app.store import db

    scratch = scratch_dir("scratch") / "_selftest-two-phase-export.db"
    scratch.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = db.open_db(str(scratch))
        case = {
            "model": {"path": "x.apw", "name": "x.apw", "read_at": "2026-11-21 00:00:00"},
            "convergence": {},
            "streams": [],
            "columns": [],
            "connections": [],
            "blocks": [
                {
                    "name": "P1",
                    "type": "Pump",
                    "status": 0,
                    "message": "",
                    "flow_m3h": 8.5,
                    "head_m": 41.5,
                    "pump_eff": 0.4,
                    "power_kw": 131.466,
                    "motor_kw": 160.0,
                    "p_in_bar": 1.8,
                    "p_out_bar": 2.1,
                    "rho_kgm3": 900.0,
                    "pump_vap_frac": 0.05,
                    "pv_bar": 0.3,
                    "raw": {},
                    "balance": {},
                }
            ],
            "stats": {
                "stream_count": 0,
                "block_count": 1,
                "column_count": 0,
                "connection_count": 0,
                "elapsed_sec": 0,
            },
            "unit_gaps": {},
        }
        cid = db.save_case(conn, case)

        data, _, _ = family_xlsx.build_family_workbook(conn, cid, "pump")
        ws = openpyxl.load_workbook(io.BytesIO(data)).active
        head = [c.value for c in ws[1]]
        row = [c.value for c in ws[2]]
        check("两相导出:Excel NPSHₐ 为空", row[head.index("NPSHₐ m")] is None)

        rows = [dict(r) for r in db.read_blocks(conn, cid)]
        lines = aipack._pumps_csv(rows).decode("utf-8-sig").splitlines()
        hdr = lines[0].split(",")
        check("两相导出:AI 包 NPSHa 为空", lines[1].split(",")[hdr.index("NPSHa m")] == "")

        wb = openpyxl.load_workbook(io.BytesIO(workbook.build_workbook(conn, cid)))
        ws2 = wb["泵"]
        heads = [c.value for c in ws2[1]]
        vals = [c.value for c in ws2[2]]
        check("两相导出:工作簿 NPSHₐ 为空", vals[heads.index("NPSHₐ m")] is None)

        conn.close()
    finally:
        try:
            scratch.unlink(missing_ok=True)
        except OSError:
            pass


def test_pump_ledger_roundtrips_all_exports(tmp_path) -> None:
    """台账型号/材质/台数/配套电机进入分类 Excel、整本 Excel、AI 包 pumps.csv 与泵选型 Word。"""
    import io
    import shutil
    import zipfile
    from pathlib import Path

    import openpyxl
    from docx import Document

    from app.export import aipack, family_xlsx, pump_schedule, workbook
    from app.store import db

    src = Path(__file__).resolve().parents[1] / "samples" / "case-23-error.db"
    dst = tmp_path / "ledger-export.db"
    shutil.copyfile(src, dst)
    conn = db.open_db(str(dst))
    try:
        cid = (
            db.get_case(conn, 23)["id"]
            if db.get_case(conn, 23)
            else conn.execute("SELECT id FROM cases ORDER BY id LIMIT 1").fetchone()[0]
        )
        pump_row = conn.execute(
            "SELECT name FROM blocks WHERE case_id=? AND type='Pump' ORDER BY name LIMIT 1",
            (cid,),
        ).fetchone()
        check("样本库应有 Pump 设备", pump_row is not None)
        pname = pump_row["name"]
        key = db.model_key(conn, cid)
        db.save_pump_selection(
            conn,
            key,
            pname,
            {
                "model_no": "TEST-MODEL-65X",
                "pump_name": "测试给料泵",
                "qty": 2,
                "material": "S30408",
                "motor_kw": 18.5,
            },
        )

        fdata, _, _ = family_xlsx.build_family_workbook(conn, cid, "pump")
        ws_f = openpyxl.load_workbook(io.BytesIO(fdata))["泵"]
        hf = [c.value for c in ws_f[1]]
        rf = next([c.value for c in r] for r in ws_f.iter_rows(min_row=2) if r[0].value == pname)
        check_eq("分类 Excel 带出已选型号", rf[hf.index("已选型号")], "TEST-MODEL-65X")
        check_eq("分类 Excel 带出台数", rf[hf.index("台数")], 2)
        check_eq("分类 Excel 带出台账材质", rf[hf.index("主体材质")], "S30408")
        check("分类 Excel 含设计扬程与综合核对列", "设计扬程 m" in hf and "综合核对" in hf)

        wdata = workbook.build_workbook(conn, cid)
        ws_w = openpyxl.load_workbook(io.BytesIO(wdata))["泵"]
        hw = [c.value for c in ws_w[1]]
        rw = next([c.value for c in r] for r in ws_w.iter_rows(min_row=2) if r[0].value == pname)
        check_eq("整本 Excel 泵页带出已选型号", rw[hw.index("已选型号")], "TEST-MODEL-65X")

        zbytes, _ = aipack.build_zip(conn, cid)
        with zipfile.ZipFile(io.BytesIO(zbytes)) as zf:
            csv_text = zf.read("pumps.csv").decode("utf-8-sig").splitlines()
        check("AI 包 pumps.csv 表头含已选型号", "已选型号" in csv_text[0])
        check("AI 包 pumps.csv 数据含已选型号", "TEST-MODEL-65X" in "\n".join(csv_text[1:]))

        doc_bytes, _fname = pump_schedule.build_pump_docx(conn, cid)
        doc = Document(io.BytesIO(doc_bytes))
        full_text = "\n".join(p.text for p in doc.paragraphs) + "\n".join(
            cell.text for t in doc.tables for row in t.rows for cell in row.cells
        )
        check("Word 泵选型一览表包含已选型号", "TEST-MODEL-65X" in full_text)
        check("Word 泵选型一览表表格行数正确", len(doc.tables[-1].rows) >= 2)

        init_bytes, init_fname = pump_schedule.build_pump_initial_docx(conn, cid)
        idoc = Document(io.BytesIO(init_bytes))
        itables = [t for t in idoc.tables if len(t.columns) == len(pump_schedule.INITIAL_HEADERS)]
        check_eq("泵初算简表有且仅有一张 12 列表", len(itables), 1)
        iheaders = [c.text.replace("\n", " ") for c in itables[0].rows[0].cells]
        check_eq("泵初算简表首列位号", iheaders[0], "位号")
        check(
            "泵初算简表含流量/建议电机/型号/配套电机",
            all(h in iheaders for h in ("流量 m³/h", "建议电机 kW", "型号", "配套电机 kW")),
        )
        check("泵初算简表末列是综合状态", iheaders[-1] == "综合状态")
        model_idx, motor_idx = iheaders.index("型号"), iheaders.index("配套电机 kW")
        saved_rows = [r for r in itables[0].rows[1:] if r.cells[model_idx].text == "TEST-MODEL-65X"]
        check_eq("泵初算简表带出已保存型号对应行", len(saved_rows), 1)
        check_eq("泵初算简表带出已保存配套电机", saved_rows[0].cells[motor_idx].text, "18.5")
        check(
            "泵初算简表无台账的型号与配套电机写 —",
            all(
                r.cells[model_idx].text != "—" or r.cells[motor_idx].text == "—"
                for r in itables[0].rows[1:]
            ),
        )
        check("泵初算简表行数覆盖泵设备", len(itables[0].rows) - 1 >= 1)
        check("泵初算简表文件名为 docx", init_fname.endswith(".docx"))
        paras = [p.text.strip() for p in idoc.paragraphs if p.text.strip()]
        check(
            "泵初算简表无大段说明文字",
            all(len(t) <= 80 for t in paras),
            f"最长段落 {max(map(len, paras))} 字",
        )
    finally:
        conn.close()


def test_pump_live_detail_update() -> None:
    """泵详细数据批量读取:写回实时泵字段、保护手填 p_v、不拿 None 擦掉旧粘度。"""
    import shutil

    from app.api import detail_read
    from app.export import pump_schedule
    from app.store import db

    empty_row = pump_schedule._initial_row_values(
        {"block": {"name": "P_EMPTY"}, "saved": {}, "view": {}}
    )
    check_eq("无台账初算简表行共 12 列", len(empty_row), 12)
    check_eq("无台账时型号与配套电机写 —", (empty_row[1], empty_row[8]), ("—", "—"))

    src = scratch_dir("pump-live-detail") / "case.db"
    shutil.copyfile("samples/case-23-error.db", src)
    conn = db.open_db(str(src))
    try:
        case = db.get_case(
            conn, conn.execute("SELECT id FROM cases ORDER BY id LIMIT 1").fetchone()["id"]
        )
        cid = case["id"]
        brow = conn.execute(
            "SELECT * FROM blocks WHERE case_id=? AND type='Pump' ORDER BY name LIMIT 1", (cid,)
        ).fetchone()
        if brow is None:
            check("样本库有泵设备可做实时回写测试", False)
            return
        name = brow["name"]
        db.set_pump_pv(conn, cid, name, 0.33)
        check_eq(
            "测试前置:手填 p_v 已写入",
            tuple(
                conn.execute(
                    "SELECT pv_bar, pv_source FROM blocks WHERE case_id=? AND name=?", (cid, name)
                ).fetchone()
            ),
            (0.33, "manual"),
        )

        class FakeReader:
            @staticmethod
            def read_pump_fields(session, streams, blocks, conns):
                b = blocks[0]
                b["head_m"] = 31.5
                b["flow_m3h"] = 88.0
                b["pv_bar"] = 0.99
                b["mu_cp"] = None

        streams = [dict(s) for s in db.read_streams(conn, cid)]
        conns = [dict(c) for c in db.read_connections(conn, cid)]
        detail_read._read_pumps_live(None, FakeReader, conn, cid, [dict(brow)], streams, conns)
        after = conn.execute(
            "SELECT head_m, pv_bar, pv_source, mu_cp FROM blocks WHERE case_id=? AND name=?",
            (cid, name),
        ).fetchone()
        check_eq("批量泵读取回写扬程", after["head_m"], 31.5)
        check_eq("批量泵读取保留手填 p_v", after["pv_bar"], 0.33)
        check_eq("手填 p_v 来源不被改成 aspen", after["pv_source"], "manual")
        check_eq("None 粘度不擦掉已有读数(原值保留)", after["mu_cp"], brow["mu_cp"])

        # 非手填 p_v 允许被新 Aspen 泡点压力更新
        db.set_pump_pv(conn, cid, name, 0.5, source="aspen")

        class FakeReaderPv:
            @staticmethod
            def read_pump_fields(session, streams, blocks, conns):
                blocks[0]["pv_bar"] = 0.77
                blocks[0]["mu_cp"] = 1.2

        detail_read._read_pumps_live(None, FakeReaderPv, conn, cid, [dict(brow)], streams, conns)
        after2 = conn.execute(
            "SELECT pv_bar, pv_source, mu_cp FROM blocks WHERE case_id=? AND name=?", (cid, name)
        ).fetchone()
        check_eq("Aspen 来源 p_v 可被批量重读更新", after2["pv_bar"], 0.77)
        check_eq("批量重读写入新粘度", after2["mu_cp"], 1.2)
    finally:
        conn.close()
