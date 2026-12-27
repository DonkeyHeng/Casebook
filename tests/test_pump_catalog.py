"""用户自备厂商曲线库:CSV 校验、插值不外推、选型判定、事务替换与 HTTP 闭环。

全部为合成虚构曲线数据,不读取也不修改仓库样本库原文件。
"""

from __future__ import annotations

import json
import shutil
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

from app.design import pump as pump_rules
from app.design import pump_catalog as pc
from app.store import db
from tests._harness import REPO_ROOT, check, check_close, check_eq, scratch_dir


def _sample_curve_csv(model="SYN-ISO-80", rpm=2900, q0=10.0, q1=60.0, h_top=50.0) -> str:
    lines = ["model_no,rpm,flow_m3h,head_m,eff,npshr_m"]
    # 5 个点覆盖 q0..q1 的流量区间,扬程随流量递减
    qs = [q0 + (q1 - q0) * i / 4.0 for i in range(5)]
    hs = [h_top, h_top - 3, h_top - 8, h_top - 15, h_top - 25]
    effs = [0.55, 0.68, 0.75, 0.70, 0.55]
    npshrs = [2.0, 2.5, 3.0, 4.0, 5.5]
    for q, h, e, n in zip(qs, hs, effs, npshrs, strict=True):
        rpm_cell = str(rpm) if rpm is not None else ""
        lines.append(f"{model},{rpm_cell},{q:.3f},{h:.2f},{e:.2f},{n:.2f}")
    return "\n".join(lines) + "\n"


def test_pump_catalog_parse_and_validation() -> None:
    """模板可解析;中英文表头、百分比效率、Tab 分隔与乱序点归一;非法整份拒绝。"""
    curves, nrows = pc.parse_catalog_csv(pc.TEMPLATE_CSV)
    check_eq("模板含 2 条演示曲线", len(curves), 2)
    check_eq("模板数据行数 8", nrows, 8)
    check(
        "模板演示曲线 eff 已归一为小数(关死点可为 0)",
        all(0 <= p["eff"] < 1 for c in curves for p in c["points"]),
    )

    cn_csv = (
        "型号,转速,流量(m³/h),扬程,效率%,NPSHᵣ m\n"
        "CN-P-1,1450,40,20,72,3.5\n"
        "CN-P-1,1450,10,26,60,2.1\n"
        "CN-P-1,1450,25,23,68,2.8\n"
    )
    cs, _ = pc.parse_catalog_csv(cn_csv)
    check_eq("中文别名表头识别 1 条曲线", len(cs), 1)
    pts = cs[0]["points"]
    check_eq("乱序点按流量升序排列", pts[0]["flow_m3h"], 10.0)
    check_close("效率 72% 归一为 0.72", pts[1]["eff"], 0.68, 1e-9)
    check("中文 NPSHᵣ 列识别", pts[1]["npshr_m"] == 2.8)

    tab_csv = "model_no\tflow_m3h\thead_m\nP-TAB\t10\t20\nP-TAB\t20\t18\n"
    ts, _ = pc.parse_catalog_csv(tab_csv)
    check_eq("Tab 分隔必需表头也可解析", ts[0]["model_no"], "P-TAB")
    check("未填转速列时 rpm 为 None", ts[0]["rpm"] is None)

    bad_cases = {
        "缺必需扬程列": "model_no,flow_m3h\nP1,10\nP1,20\n",
        "同曲线重复流量": "model_no,flow_m3h,head_m\nP1,10,20\nP1,10,22\n",
        "效率越界 100%": "model_no,flow_m3h,head_m,eff\nP1,10,20,100\nP1,20,18,101\n",
        "单点曲线": "model_no,flow_m3h,head_m\nP1,10,20\n",
        "负转速": "model_no,rpm,flow_m3h,head_m\nP1,-1,10,20\nP1,-1,20,18\n",
        "负 NPSHr": "model_no,flow_m3h,head_m,npshr_m\nP1,10,20,-1\nP1,20,18,2\n",
        "空文本": "",
    }
    for label, text in bad_cases.items():
        rejected = False
        try:
            pc.parse_catalog_csv(text)
        except ValueError:
            rejected = True
        check(f"非法 CSV 被拒:{label}", rejected)


def test_pump_catalog_interp_and_selection_states() -> None:
    """线性插值精确且不外推;ok/reference/fail 三态、域外剔除与全量计数排序正确。"""
    curve, _ = pc.parse_catalog_csv(_sample_curve_csv(h_top=60.0))
    pts = curve[0]["points"]
    # 在 Q=35 处线性插值(10..60 首两点 Q=10,22.5:H=60,57)
    h35 = pc.interp_field(pts, 35.0, "head_m")
    check("线性插值落在相邻样本扬程之间", h35 is not None and 48.0 < h35 < 57.0, str(h35))
    check("流量低于样本最小值不外推", pc.interp_field(pts, 5.0, "head_m") is None)
    check("流量高于样本最大值不外推", pc.interp_field(pts, 65.0, "head_m") is None)
    check("已知 BEP 流量取最大效率点 Q", pc.bep_flow(curve[0]) == 35.0)

    # 造三条对比曲线:适配目标(Q=30, target=44)、超高扬程(>30% 富余)与低扬程(<目标)
    good_csv = (
        "model_no,rpm,flow_m3h,head_m,eff,npshr_m\n"
        "GOOD-P,2900,10,60,0.6,2.0\nGOOD-P,2900,30,48,0.75,3.0\nGOOD-P,2900,50,30,0.6,6.0\n"
    )
    over_csv = (
        "model_no,rpm,flow_m3h,head_m,eff,npshr_m\n"
        "OVER-P,2900,10,120,0.5,2.0\nOVER-P,2900,30,80,0.7,3.0\nOVER-P,2900,50,40,0.5,6.0\n"
    )
    low_csv = (
        "model_no,rpm,flow_m3h,head_m,eff,npshr_m\n"
        "LOW-P,2900,10,40,0.6,2.0\nLOW-P,2900,30,30,0.7,3.0\nLOW-P,2900,50,20,0.6,6.0\n"
    )
    far_q_csv = (
        "model_no,rpm,flow_m3h,head_m,eff,npshr_m\n"
        "FAR-P,2900,100,60,0.6,2.0\nFAR-P,2900,120,50,0.7,3.0\n"
    )
    curves = [pc.parse_catalog_csv(s)[0][0] for s in (good_csv, over_csv, low_csv, far_q_csv)]
    check_eq("分别解析共 4 条曲线(含域外 1 条)", len(curves), 4)
    duty = {
        "flow_m3h": 30.0,
        "design_head_m": 40.0,
        "head_margin": 0.10,  # target = 44 m
        "npsh_a_m": 12.0,
        "npsh_margin_m": 0.5,
        "rho_kgm3": 1000.0,
    }
    res = pc.evaluate_catalog(curves, duty, limit=10)
    check("evaluate_catalog 正常返回 ok=True", res["ok"] is True)
    check_eq("域外曲线单独计数不外推", res["out_of_domain_count"], 1)
    check_eq("样本域内匹配 3 条", res["domain_matched"], 3)
    check_eq("counts 覆盖全部域内候选", sum(res["counts"].values()), 3)
    by_model = {c["model_no"]: c for c in res["candidates"]}
    check_eq("GOOD-P 判 ok", by_model["GOOD-P"]["verdict"], "ok")
    check_eq("OVER-P 扬程富余超 30% 判 reference", by_model["OVER-P"]["verdict"], "reference")
    check_eq("LOW-P 扬程不足判 fail", by_model["LOW-P"]["verdict"], "fail")
    check_eq("best_key 指向 ok 优选曲线", res["best_key"], by_model["GOOD-P"]["key"])
    check(
        "fail 候选不排第一且展示顺序 ok>reference>fail",
        [c["verdict"] for c in res["candidates"]] == ["ok", "reference", "fail"],
    )

    # NPSHr 缺失 → reference 不冒充 ok;汽蚀余量不够 → fail
    no_npsh_csv = (
        "model_no,flow_m3h,head_m,eff\nNONPSH,10,55,0.7\nNONPSH,30,50,0.78\nNONPSH,50,40,0.6\n"
    )
    nc = pc.parse_catalog_csv(no_npsh_csv)[0][0]
    r_nc = pc.evaluate_catalog([nc], duty)
    check_eq("缺 NPSHr 曲线最高只能判 reference", r_nc["candidates"][0]["verdict"], "reference")
    r_cav = pc.evaluate_catalog(curves[:3], {**duty, "npsh_a_m": 3.2, "npsh_margin_m": 0.5})
    good_res = next(c for c in r_cav["candidates"] if c["model_no"] == "GOOD-P")
    check_eq("有效 NPSH 裕量不足时 GOOD-P 因汽蚀判 fail", good_res["verdict"], "fail")

    # 轴功率公式核对 P = ρQHg/(3.6e6 η)
    c0 = by_model["GOOD-P"]
    expected_kw = (
        1000.0 * 30.0 * c0["head_curve_m"] * pump_rules.G / (3.6e6 * (c0["eff_pct"] / 100.0))
    )
    check_close("曲线轴功率按插值 H/效率计算", c0["shaft_kw"], round(expected_kw, 2), 0.05)

    # 手工覆盖流量超域或缺设计扬程:不给伪结论
    miss_h = pc.evaluate_catalog(curves, {**duty, "design_head_m": None})
    check("缺设计扬程时 ok=False 且不推荐", miss_h["ok"] is False and not miss_h["candidates"])


def test_pump_catalog_store_transaction_and_rollback(tmp_path) -> None:
    """单事务整体替换;中途 SQL 失败触发回滚时旧曲线库完整保留;rpm 空值往返不变。"""
    conn = db.open_db(str(tmp_path / "cat.db"))
    try:
        st0 = db.pump_catalog_status(conn)
        check(
            "新库未导入时默认回退内置中联选型库",
            st0["available"] is True
            and st0["builtin"] is True
            and st0["source_kind"] == "zhonglian",
            str({k: st0.get(k) for k in ("available", "builtin", "source_kind")}),
        )
        db.clear_pump_catalog(conn)
        check(
            "清空内置库后 available=False 且不自动塞回",
            db.pump_catalog_status(conn)["available"] is False,
        )
        curves1, n1 = pc.parse_catalog_csv(_sample_curve_csv("OLD-P"))
        curves1_no_rpm = [
            {
                **curves1[0],
                "rpm": None,
                "key": "OLD-P|",
                "points": [dict(p) for p in curves1[0]["points"]],
            }
        ]
        db.save_pump_catalog(conn, "first.csv", curves1_no_rpm, n1)
        got1 = db.read_pump_catalog(conn)
        check_eq("保存来源文件名", got1["source_name"], "first.csv")
        check("rpm 为 NULL 往返后仍为 None", got1["curves"][0]["rpm"] is None)
        check_eq("保存后曲线点数一致", len(got1["curves"][0]["points"]), n1)

        # 触发器模拟第二条插入失败,验证旧库不被半截替换破坏
        conn.execute(
            "CREATE TRIGGER _test_boom BEFORE INSERT ON pump_catalog_point "
            "WHEN NEW.model_no = 'BOOM' BEGIN SELECT RAISE(ABORT, 'forced failure'); END;"
        )
        conn.commit()
        bad_curves, _ = pc.parse_catalog_csv(_sample_curve_csv("BOOM"))
        raised = False
        try:
            db.save_pump_catalog(conn, "bad.csv", bad_curves, 5)
        except Exception:
            raised = True
        check("触发器注入写入异常", raised)
        got_after = db.read_pump_catalog(conn)
        check_eq("失败回滚后来源仍是 first.csv", got_after["source_name"], "first.csv")
        check_eq("失败回滚后旧型号 OLD-P 完整保留", got_after["curves"][0]["model_no"], "OLD-P")

        curves2, n2 = pc.parse_catalog_csv(_sample_curve_csv("NEW-P"))
        db.save_pump_catalog(conn, "second.csv", curves2, n2)
        got2 = db.read_pump_catalog(conn)
        check_eq("整体替换后只剩新模型 NEW-P", got2["curves"][0]["model_no"], "NEW-P")
        check_eq("整体替换后曲线数 1", got2["curve_count"], 1)
        db.clear_pump_catalog(conn)
        db.clear_pump_catalog(conn)
        check("重复清空曲线库幂等成功", db.pump_catalog_status(conn)["available"] is False)
    finally:
        conn.close()


def test_pump_catalog_http_endpoints(tmp_path) -> None:
    """HTTP 状态/模板/导入/匹配/非法导入不覆盖旧库/清空 全链路(样本临时副本)。"""
    from app.api import server as srv

    sample = scratch_dir("pump-cat-http") / "sample.db"
    shutil.copyfile(REPO_ROOT / "samples" / "case-23-error.db", sample)
    conn = db.open_db(str(sample))
    try:
        cid = conn.execute("SELECT id FROM cases ORDER BY id LIMIT 1").fetchone()["id"]
        prow = conn.execute(
            "SELECT name FROM blocks WHERE case_id=? AND type='Pump' ORDER BY name LIMIT 1", (cid,)
        ).fetchone()
        pump_name = prow["name"]
    finally:
        conn.close()

    handler_cls = type("PumpCatHandler", (srv.Handler,), {"db_path": str(sample)})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def req(method: str, path: str, payload=None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"X-Casebook-Client": "1"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        r = urllib.request.Request(base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(r, timeout=60) as resp:
                return resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)

    try:
        code, body, _ = req("GET", "/api/pump-catalog")
        check_eq("GET 初始曲线库 200", code, 200)
        d_init = json.loads(body)
        check(
            "初始未导入返回内置中联库",
            d_init["available"] is True and d_init["source_kind"] == "zhonglian",
        )

        code, body, hdr = req("GET", "/api/pump-catalog-template")
        check_eq("下载曲线 CSV 模板 200", code, 200)
        check("模板 Content-Type 为 text/csv", "text/csv" in hdr.get("Content-Type", ""))
        text = body.decode("utf-8-sig")
        check(
            "模板带 BOM 且可解析",
            text.startswith("model_no,rpm,flow_m3h") and len(pc.parse_catalog_csv(text)[0]) == 2,
        )

        match_url = f"/api/cases/{cid}/pumps/{urllib.parse.quote(pump_name)}/catalog-match"
        code, _b, _ = req("DELETE", "/api/pump-catalog")
        check_eq("先清空内置回退库 200", code, 200)
        code, body, _ = req("GET", match_url)
        check_eq("清空后 catalog-match 200", code, 200)
        check("清空后未导入 catalog-match available=False", json.loads(body)["available"] is False)

        # 按这台泵真实流量/设计扬程构造一定落在区间内的曲线
        _c, b_sel, _ = req(
            "GET", f"/api/cases/{cid}/pumps/{urllib.parse.quote(pump_name)}/selection"
        )
        sel = json.loads(b_sel)
        flow = float(sel.get("flow_m3h") or 20.0)
        design_h = sel.get("design_head_m")
        target_h = float(design_h) if design_h and design_h > 1 else 30.0
        q_lo, q_hi = max(0.1, flow * 0.3), flow * 2.5
        h_mid = target_h * 1.35
        csv_ok = (
            f"model_no,rpm,flow_m3h,head_m,eff,npshr_m\n"
            f"VENDOR-OK-1,2950,{q_lo:.3f},{h_mid * 1.4:.2f},0.65,1.5\n"
            f"VENDOR-OK-1,2950,{flow:.3f},{h_mid:.2f},0.76,2.2\n"
            f"VENDOR-OK-1,2950,{q_hi:.3f},{h_mid * 0.55:.2f},0.62,4.8\n"
        )
        code, body, _ = req(
            "POST", "/api/pump-catalog", {"csv_text": csv_ok, "source_name": "vendor-a.csv"}
        )
        check_eq("导入有效曲线 CSV 200", code, 200)
        check_eq("导入后曲线库记录 1 条曲线", json.loads(body)["curve_count"], 1)

        # 样本未填两侧管段,设计扬程默认空;用手工覆盖指定设计扬程匹配
        code, body, _ = req(
            "GET",
            match_url + f"?flow_m3h={flow:.3f}&design_head_m={target_h:.2f}",
        )
        m = json.loads(body)
        check_eq("带手工扬程覆盖匹配接口 200", code, 200)
        check("带手工覆盖后 ok=True", m.get("ok") is True, str(m.get("note")))
        check(
            "域内匹配到 VENDOR-OK-1",
            m.get("domain_matched") == 1 and m["candidates"][0]["model_no"] == "VENDOR-OK-1",
        )
        check("曲线库候选带建议电机档位", m["candidates"][0].get("motor_kw_suggested") is not None)

        code, body, _ = req(
            "GET",
            match_url
            + "?flow_m3h="
            + urllib.parse.quote(str(round(flow * 1.2, 3)))
            + "&design_head_m=5&head_margin=0",
        )
        mo = json.loads(body)
        check_eq("手工覆盖 design_head_m=5 生效", mo["duty"]["design_head_m"], 5.0)

        # 非法导入不覆盖旧库
        code, body, _ = req(
            "POST",
            "/api/pump-catalog",
            {"csv_text": "model_no,flow_m3h\nX,10\n", "source_name": "bad.csv"},
        )
        check_eq("非法 CSV 导入返回 400", code, 400)
        code, body, _ = req("GET", "/api/pump-catalog")
        check_eq(
            "非法导入后旧来源 vendor-a.csv 未被覆盖",
            json.loads(body)["source_name"],
            "vendor-a.csv",
        )

        code, _body, _ = req("DELETE", "/api/pump-catalog")
        check_eq("DELETE 清空曲线库 200", code, 200)
        code, body, _ = req("GET", "/api/pump-catalog")
        check("清空后 available=False", json.loads(body)["available"] is False)
    finally:
        httpd.shutdown()
        httpd.server_close()


_ZL_HEADER = [
    "产品类型",
    "产品型号",
    "流量 (M³/h)",
    "流量 (L/s)",
    "扬程 (m)",
    "转速 (r/min)",
    "轴功率 (kw)",
    "电机功率 (kw)",
    "效率 (%)",
    "汽蚀余量 (m)",
    "产品系列",
    "详情链接",
]


def _zl_rows_values():
    """自构造模拟中联官网 12 列行(数值仅为测试构造,非官网真实参数)。"""
    return [
        [
            "单级泵",
            "TEST-IS50",
            50.0,
            13.9,
            50.0,
            2950,
            10.8,
            15.0,
            63.0,
            2.5,
            "TEST-IS型",
            "https://example.com/1",
        ],
        [
            "单级泵",
            "TEST-IS50",
            25.0,
            6.9,
            12.5,
            1480,
            1.49,
            2.2,
            57.0,
            2.0,
            "TEST-IS型",
            "https://example.com/1",
        ],
        ["化工泵", "TEST-NPSH0", 20.0, 5.6, 30.0, 2950, 2.4, 4.0, 50.0, 0.0, "TEST-IH型", ""],
        ["化工泵", "TEST-BADH", 10.0, 2.8, None, 2950, 1.0, 2.0, 50.0, 2.0, "TEST-IH型", ""],
        ["单级泵", "TEST-IS50", 50.0, 13.9, 48.0, 2950, 10.0, 11.0, 62.0, 2.4, "TEST-IS型", ""],
        ["多级泵", "TEST-M3", 40.0, 11.1, 30.0, 2900, 4.4, 5.5, 74.0, 3.0, "TEST-D型", ""],
        ["多级泵", "TEST-M3", 50.0, 13.9, 27.0, 2900, 4.6, 5.5, 80.0, 3.5, "TEST-D型", ""],
        ["多级泵", "TEST-M3", 60.0, 16.7, 20.0, 2900, 4.3, 5.5, 76.0, 4.5, "TEST-D型", ""],
        [
            "双吸中开泵",
            "TEST-BADSLOPE",
            49.0,
            13.6,
            49.0,
            1480,
            10.0,
            15.0,
            84.0,
            4.0,
            "TEST-GS",
            "",
        ],
        [
            "双吸中开泵",
            "TEST-BADSLOPE",
            52.0,
            14.4,
            52.0,
            1480,
            11.2,
            15.0,
            86.0,
            4.0,
            "TEST-GS",
            "",
        ],
        [
            "双吸中开泵",
            "TEST-BADSLOPE",
            58.0,
            16.1,
            58.0,
            1480,
            12.0,
            15.0,
            81.0,
            4.0,
            "TEST-GS",
            "",
        ],
        ["多级泵", "TEST-NORPM", 12.0, 3.3, 15.0, None, 0.9, 1.5, 55.0, 2.1, "TEST-D型", ""],
    ]


def test_pump_catalog_zhonglian_csv_xlsx_parse_and_rules() -> None:
    """中联 12 列 CSV 与 XLSX 解析等价;脏行/重复/串列组处理;单点与多点匹配和厂商电机优先。"""
    import io

    import openpyxl

    rows = [_ZL_HEADER, *_zl_rows_values()]
    # 1) CSV(UTF-8 BOM)解析
    buf = io.StringIO()
    import csv as _csv

    _csv.writer(buf).writerows(rows)
    csv_bytes = ("﻿" + buf.getvalue()).encode("utf-8")
    res_csv = pc.parse_catalog_upload("中联泵业_水泵选型数据.csv", csv_bytes)
    check_eq("识别为中联选型表来源", res_csv["source_kind"], "zhonglian")
    # 入库组:IS50@2950, IS50@1480, NPSH0, M3, NORPM 共 5 组
    check_eq("剔除脏行与串列组后共 5 组型号规格", len(res_csv["curves"]), 5)
    # skipped = 1(缺扬程) + 1(重复流量) + 3(正斜率串列组) = 5
    check_eq("跳过与合并行合计 5 行", res_csv["skipped_count"], 5)
    check_eq("row_count 为原始数据行 12 行", res_csv["row_count"], 12)
    total_pts = sum(len(c["points"]) for c in res_csv["curves"])
    check_eq("入库点数 = row_count - skipped_count", total_pts, 12 - 5)

    by_key = {c["key"]: c for c in res_csv["curves"]}
    check("缺扬程行 TEST-BADH 已剔除", all(c["model_no"] != "TEST-BADH" for c in res_csv["curves"]))
    check(
        "正斜率串列组 TEST-BADSLOPE 整组剔除",
        all(c["model_no"] != "TEST-BADSLOPE" for c in res_csv["curves"]),
    )
    c_fast = by_key["TEST-IS50|2950.0"]
    check_eq("同型号重复流量保留首条(扬程 50 而非 48)", c_fast["points"][0]["head_m"], 50.0)
    check_eq("单点组 point_mode 标为 single", c_fast["point_mode"], "single")
    check(
        "NPSHᵣ=0 按缺失置 None 不判 0 合格",
        by_key["TEST-NPSH0|2950.0"]["points"][0]["npshr_m"] is None,
    )
    check("缺转速组 rpm 保留为 None", by_key["TEST-NORPM|"]["rpm"] is None)
    check_eq("M3 为多点插值组", by_key["TEST-M3|2900.0"]["point_mode"], "interp")

    # 2) XLSX 解析结果与 CSV 完全等价
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    xbuf = io.BytesIO()
    wb.save(xbuf)
    wb.close()
    res_xlsx = pc.parse_catalog_upload("中联泵业_水泵选型数据.xlsx", xbuf.getvalue())
    check_eq("XLSX 解析曲线组数与 CSV 一致", len(res_xlsx["curves"]), len(res_csv["curves"]))
    check_eq(
        "XLSX 与 CSV 的 key 集合一致",
        sorted(c["key"] for c in res_xlsx["curves"]),
        sorted(c["key"] for c in res_csv["curves"]),
    )
    for cc, cx in zip(
        sorted(res_csv["curves"], key=lambda c: c["key"]),
        sorted(res_xlsx["curves"], key=lambda c: c["key"]),
        strict=True,
    ):
        check_eq(
            f"双格式组 {cc['key']} 点扬程一致",
            [p["head_m"] for p in cc["points"]],
            [p["head_m"] for p in cx["points"]],
        )

    # 3) GB18030 编码的中文 CSV 兼容
    gb_bytes = buf.getvalue().encode("gb18030")
    res_gb = pc.parse_catalog_upload("gbk样例.csv", gb_bytes)
    # 文件名不含中联但含系列列仍会识别为 zhonglian 格式;关键是 GBK 不炸且型号中文/字母正确
    check_eq("GB18030 编码 CSV 组数一致", len(res_gb["curves"]), 5)

    # 4) 匹配规则:单点在 ±5% 内且 Q<=Q_pt 给 ok,电机/轴功率用厂商值
    curves = res_csv["curves"]
    r_ok = pc.evaluate_catalog(
        curves,
        {
            "flow_m3h": 49.5,
            "design_head_m": 40.0,
            "head_margin": 0.10,
            "npsh_a_m": 5.0,
            "npsh_margin_m": 0.5,
            "rho_kgm3": 1000.0,
        },
        limit=10,
    )
    top = r_ok["candidates"][0]
    check_eq("最优候选是 TEST-IS50(2950 单点)", top["key"], "TEST-IS50|2950.0")
    check_eq("单点紧贴标称点判 ok", top["verdict"], "ok")
    check_close("轴功率用厂商样本 10.8 kW", top["shaft_kw"], 10.8, 1e-6)
    check_close("电机用厂商样本 15 kW", top["motor_kw_suggested"], 15.0, 1e-6)
    check("候选带系列与官网链接", bool(top["series"]) and top["source_url"].startswith("https://"))

    # 需求流量高于标称点(55 > 50 但在 0.85~1.15 窗口内)封顶 reference
    r_high = pc.evaluate_catalog(
        curves,
        {
            "flow_m3h": 55.0,
            "design_head_m": 40.0,
            "head_margin": 0.10,
            "npsh_a_m": 5.0,
            "npsh_margin_m": 0.5,
            "rho_kgm3": 1000.0,
        },
        limit=10,
    )
    is50_single = next(c for c in r_high["candidates"] if c["key"] == "TEST-IS50|2950.0")
    check_eq("需求流量高于单点标称值封顶 reference", is50_single["verdict"], "reference")
    check("理由写明扬程随流量增大可能下降", "扬程" in is50_single["reason_text"])

    # 超出单点窗口(70 > 50*1.15=57.5)时单点不入选,而多点曲线 M3 在区间外(100>60)也不外推
    r_out = pc.evaluate_catalog(
        curves,
        {
            "flow_m3h": 70.0,
            "design_head_m": 15.0,
            "head_margin": 0.10,
            "npsh_a_m": 10.0,
            "npsh_margin_m": 0.5,
            "rho_kgm3": 1000.0,
        },
        limit=10,
    )
    check(
        "超出流量范围的规格不计入 domain_matched",
        all(c["key"] not in ("TEST-IS50|2950.0", "TEST-M3|2900.0") for c in r_out["candidates"]),
    )


def test_pump_catalog_migration_and_b64_http_upload(tmp_path) -> None:
    """老库 pump_catalog 表缺新列自动补齐;POST file_b64 导入 XLSX 并可匹配;非法 b64 不破坏旧库。"""
    import base64
    import io
    import json
    import urllib.error
    import urllib.request

    import openpyxl

    from app.api import server as srv
    from app.store.db import schema

    db_path = tmp_path / "zl-migrate.db"
    conn = db.open_db(str(db_path))
    try:
        # 模拟旧版建表无新列,走 init_schema 自动迁移
        conn.execute("ALTER TABLE pump_catalog_meta DROP COLUMN source_kind")
        conn.execute("ALTER TABLE pump_catalog_point DROP COLUMN series")
        conn.commit()
        schema.init_schema(conn)
        cols_m = {r["name"] for r in conn.execute("PRAGMA table_info(pump_catalog_meta)")}
        cols_p = {r["name"] for r in conn.execute("PRAGMA table_info(pump_catalog_point)")}
        check("老 meta 表补回 source_kind 列", "source_kind" in cols_m)
        check("老 point 表补回 series 列", "series" in cols_p)
    finally:
        conn.close()

    # 内存生成 xlsx 文件字节,通过 HTTP file_b64 上传
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in [_ZL_HEADER, *_zl_rows_values()[:2]]:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    xbytes = buf.getvalue()

    handler_cls = type("ZlUploadHandler", (srv.Handler,), {"db_path": str(db_path)})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def post(path, payload):
        data = json.dumps(payload).encode("utf-8")
        r = urllib.request.Request(
            base + path,
            data=data,
            method="POST",
            headers={"X-Casebook-Client": "1", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    try:
        code, st = post(
            "/api/pump-catalog",
            {
                "file_b64": base64.b64encode(xbytes).decode("ascii"),
                "filename": "中联泵业_水泵选型数据.xlsx",
            },
        )
        check_eq("上传中联 xlsx base64 返回 200", code, 200)
        check_eq("返回 source_kind=zhonglian", st["source_kind"], "zhonglian")
        check_eq("入库 2 组规格", st["curve_count"], 2)

        # 重新打开连接验证持久化扩展列完整读回
        conn2 = db.open_db(str(db_path))
        try:
            got = db.read_pump_catalog(conn2)
            c0 = next(c for c in got["curves"] if c["key"] == "TEST-IS50|2950.0")
            check_eq("读回 series 字段完整", c0["series"], "TEST-IS型")
            check_close("读回厂商电机功率 15 kW", c0["points"][0]["motor_kw"], 15.0, 1e-6)
            check_eq("meta 记录 source_kind", got["source_kind"], "zhonglian")
        finally:
            conn2.close()

        # 非法上传(空字节)返回 400 且旧库保留
        code_bad, _ = post("/api/pump-catalog", {"file_b64": "", "filename": "bad.xlsx"})
        check_eq("空文件上传被拒 400", code_bad, 400)
        conn3 = db.open_db(str(db_path))
        try:
            check_eq("失败后原中联库仍为 2 组", db.pump_catalog_status(conn3)["curve_count"], 2)
        finally:
            conn3.close()
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_pump_catalog_match_falls_back_to_head_cal(tmp_path) -> None:
    """管段未填齐导致设计扬程 None 时,catalog-match 回退用压升扬程 HEAD_CAL 并给出明确提示。"""
    from app.api import server as srv

    sample = scratch_dir("pump-cat-fallback") / "sample.db"
    shutil.copyfile(REPO_ROOT / "samples" / "case-23-error.db", sample)
    conn = db.open_db(str(sample))
    try:
        cid = conn.execute("SELECT id FROM cases ORDER BY id LIMIT 1").fetchone()["id"]
        brow = conn.execute(
            "SELECT name FROM blocks WHERE case_id=? AND type='Pump' "
            "AND head_m IS NOT NULL ORDER BY name LIMIT 1",
            (cid,),
        ).fetchone()
        check("样本库中有带 HEAD_CAL 的泵", brow is not None)
        pname = brow["name"]
        curves, n = pc.parse_catalog_csv(_sample_curve_csv("FB-P"))
        db.save_pump_catalog(conn, "fb.csv", curves, n)
    finally:
        conn.close()

    handler_cls = type("FbHandler", (srv.Handler,), {"db_path": str(sample)})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        url = f"{base}/api/cases/{cid}/pumps/{pname}/catalog-match"
        with urllib.request.urlopen(url, timeout=30) as r:
            data = json.loads(r.read())
        check_eq("未填管段时仍返回 ok=True(可匹配)", data["ok"], True)
        check("duty 扬程回退为 Aspen HEAD_CAL(>0)", (data["duty"]["design_head_m"] or 0) > 0)
        check(
            "basis 中注明回退压升扬程原因",
            "HEAD_CAL" in (data["basis"].get("head_used_note") or ""),
        )
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_pump_catalog_builtin_zhonglian_fallback(tmp_path) -> None:
    """内置中联官网表:全新库只读回退不写库;清空写停用标记不复活;自定义导入覆盖内置。"""
    catalog_file = _builtin_csv_path()
    raw = catalog_file.read_bytes()
    parsed = pc.parse_catalog_upload(catalog_file.name, raw)
    check_eq("内置中联 CSV 解析 7221 组", len(parsed["curves"]), 7221)
    check_eq("内置中联 CSV 原始行数 9011", parsed["row_count"], 9011)
    check_eq("内置中联 CSV 清洗跳过/合并 93 行", parsed["skipped_count"], 93)
    check("内置中联 CSV 来源类型为 zhonglian", parsed["source_kind"] == "zhonglian")

    conn = db.open_db(str(tmp_path / "builtin.db"))
    try:
        st = db.pump_catalog_status(conn)
        check_eq("status 返回内置可用", st["available"], True)
        check_eq("status 内置组数与文件解析一致", st["curve_count"], len(parsed["curves"]))
        check_eq("status 标记 builtin=True", st.get("builtin"), True)
        full = db.read_pump_catalog(conn)
        check(
            "read_pump_catalog 返回内置全量曲线",
            full is not None and len(full["curves"]) == len(parsed["curves"]),
        )
        n_meta = conn.execute("SELECT COUNT(*) FROM pump_catalog_meta").fetchone()[0]
        n_pt = conn.execute("SELECT COUNT(*) FROM pump_catalog_point").fetchone()[0]
        check_eq("只读回退不写 pump_catalog_meta 表", n_meta, 0)
        check_eq("只读回退不写 pump_catalog_point 表", n_pt, 0)

        # 同一进程内第二次读取命中缓存,结果一致
        full2 = db.read_pump_catalog(conn)
        check_eq("缓存读取结果组数稳定", len(full2["curves"]), len(parsed["curves"]))

        db.clear_pump_catalog(conn)
        check("清空后 read_pump_catalog 为 None", db.read_pump_catalog(conn) is None)
        check("清空后 status.available=False", db.pump_catalog_status(conn)["available"] is False)
        db.clear_pump_catalog(conn)
        check("重复清空后仍不回退内置", db.read_pump_catalog(conn) is None)

        # 导入自定义曲线后覆盖内置,来源变 generic
        curves_c, nrows_c = pc.parse_catalog_csv(_sample_curve_csv("CUSTOM-1"))
        db.save_pump_catalog(conn, "custom.csv", curves_c, nrows_c, "generic")
        st_c = db.pump_catalog_status(conn)
        got_c = db.read_pump_catalog(conn)
        check("自定义导入后 status 非内置", st_c["available"] and st_c["builtin"] is False)
        check_eq("自定义导入后 curve_count 为自定义数量", st_c["curve_count"], len(curves_c))
        check("自定义导入后 read 回自定义型号", got_c["curves"][0]["model_no"] == "CUSTOM-1")
        check_eq(
            "自定义导入后 clear 回到空库",
            db.clear_pump_catalog(conn) and db.read_pump_catalog(conn) is None,
            True,
        )
    finally:
        conn.close()


def _builtin_csv_path():
    return REPO_ROOT / "datasets" / "pump" / "zhonglian-pumps.csv"
