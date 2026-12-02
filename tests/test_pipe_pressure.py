"""GB 50235-2010 §8.6 试压:纯函数 / 校验码 / 参数往返。

口径来源 `docs/v1-10-implementation-plan.md` §3;这里只断言**已经算出来的数**,
不重新实现公式。牌号力学性能取表 B.1(CSV),所以 20# 的 ReL 是 245 MPa。
"""

from __future__ import annotations

from tests._harness import REPO_ROOT, SYNTH_TABLES, check, check_close, check_eq

#: 只用于温度修正的合成许用应力表(真实表按 GB/T 20801.1 表 B.1 导入)
STRESS = {
    "20#": {20.0: 137.0, 100.0: 130.0, 150.0: 124.0},
    "S30408": {20.0: 137.0, 100.0: 130.0, 150.0: 124.0},
}

#: 只用于屈服校核的合成力学性能表(20# 取表 B.1 的 ReL = 245 MPa)。
#: 标准表原文不随仓库分发,干净克隆上没有 B.1 —— 不注入的话 rel 恒 None,
#: 钳制分支在 CI 上永远跑不到。铸铁(HT200)故意不录,和真实表一样按"未校核"走。
RELY = {"20#": 245.0}

BASE = {
    "stream": "S1",
    "material": "20#",
    "design_pressure_mpa": 1.0,
    "design_temp_c": 20.0,
    "od_mm": 108.0,
    "wall_mm": 4.0,
    "grade_code": "L1B",
    "is_vacuum": False,
}


def _row(**patch) -> dict:
    return dict(BASE, **patch)


def test_pipe_test_pressure_basic() -> None:
    """液压 1.5×、气压 1.15×、缺 P_d、真空 0.2、人工覆盖、泄漏性试验。"""
    from app.design.pipe import step_test

    r = step_test.test_pressure(_row(), stress_table=STRESS)
    check_eq("试压: 默认走液压", r["medium"], "hydraulic")
    check_close("试压: 液压 1.5 × P_d", r["p_test_mpa"], 1.5)
    check_close("试压: 温度修正比 1.0", r["ratio"], 1.0)
    check_eq("试压: 来源 auto", r["source"], "auto")
    check_close("试压: 泄漏性试验 = P_d", r["leak_test_mpa"], 1.0)

    p = step_test.test_pressure(
        _row(), medium="pneumatic", options={"pneumatic_ok": True}, stress_table=STRESS
    )
    check_close("试压: 气压 1.15 × P_d", p["p_test_mpa"], 1.15)

    missing = step_test.test_pressure(_row(design_pressure_mpa=None), stress_table=STRESS)
    check("试压: 缺 P_d 不给值", missing["p_test_mpa"] is None)
    check("试压: 缺 P_d 写明原因", "缺设计压力" in missing["note"])
    check_eq("试压: 缺 P_d 记码", "TEST_NO_PD" in missing["codes"], True)

    for med in ("hydraulic", "pneumatic"):
        v = step_test.test_pressure(_row(is_vacuum=True), medium=med, stress_table=STRESS)
        check_close(f"试压: 真空({med}) 取 0.2 MPa", v["p_test_mpa"], 0.2)
        check_eq(f"试压: 真空({med}) 来源", v["source"], "vacuum")

    m = step_test.test_pressure(
        _row(), options={"test_pressure_override_mpa": 3.0}, stress_table=STRESS
    )
    check_close("试压: 人工指定直取", m["p_test_mpa"], 3.0)
    check_eq("试压: 人工指定来源", m["source"], "manual")
    check("试压: 人工指定写进备注", "人工指定" in m["note"])


def test_pipe_test_pressure_ratio() -> None:
    """温度修正 [σ]T/[σ]t、同温不修正、缺表退 1.0、6.5 钳制、气压默认不乘。"""
    from app.design.pipe import step_test

    hot = step_test.test_pressure(_row(design_temp_c=100.0), test_temp_c=20.0, stress_table=STRESS)
    check_close("修正: 设计 100 ℃ 试验 20 ℃ 比值", hot["ratio"], 137.0 / 130.0, tol=1e-9)
    check_close("修正: 压力按比值放大", hot["p_test_mpa"], 1.5 * 137.0 / 130.0, tol=1e-9)

    same = step_test.test_pressure(
        _row(design_temp_c=100.0), test_temp_c=100.0, stress_table=STRESS
    )
    check_close("修正: 同温比值 1", same["ratio"], 1.0)

    cold = step_test.test_pressure(_row(design_temp_c=150.0), test_temp_c=20.0, stress_table=STRESS)
    check_close("修正: 试验温度更低时比值 > 1", cold["ratio"], 137.0 / 124.0, tol=1e-9)

    unknown = step_test.test_pressure(_row(material="Z9"), stress_table=STRESS)
    check_close("修正: 牌号不在表里退 1.0", unknown["ratio"], 1.0)
    check_eq("修正: 牌号不在表里记 V18 码", "TEST_NO_STRESS" in unknown["codes"], True)

    over = step_test.test_pressure(_row(design_temp_c=200.0), stress_table=STRESS)
    check_eq("修正: 超表最高温度记 V18 码", "TEST_NO_STRESS" in over["codes"], True)

    cap_table = {"CAP": {20.0: 1000.0, 100.0: 100.0}}
    cap = step_test.test_pressure(
        _row(material="CAP", design_temp_c=100.0), test_temp_c=20.0, stress_table=cap_table
    )
    check_close("修正: 比值 10 钳到 6.5", cap["ratio"], 6.5)
    check_eq("修正: 钳制标记", cap["ratio_capped"], True)
    check_close("修正: 钳制后压力", cap["p_test_mpa"], 1.5 * 1.0 * 6.5)

    pneu = step_test.test_pressure(
        _row(design_temp_c=100.0),
        medium="pneumatic",
        test_temp_c=20.0,
        options={"pneumatic_ok": True},
        stress_table=STRESS,
    )
    check_close("修正: 气压默认不乘温度修正", pneu["ratio"], 1.0)
    check_close("修正: 气压压力仍 1.15×", pneu["p_test_mpa"], 1.15)


def test_pipe_test_pressure_yield() -> None:
    """屈服钳制、钳前值、ReL 缺失(铸铁)、薄壁式复算。"""
    from app.design.pipe import step_test

    heavy = step_test.test_pressure(
        _row(design_pressure_mpa=15.0), stress_table=STRESS, yield_table=RELY
    )
    check_close("屈服: 钳前 22.5 MPa", heavy["p_test_unclamped_mpa"], 22.5)
    check_close("屈服: 降到 2t·ReL/(D−t)", heavy["p_test_mpa"], 2 * 4 * 245 / 104.0)
    check_eq("屈服: 钳制标记", heavy["clamped_by_yield"], True)
    check_close("屈服: 钳后应力回到 ReL", heavy["sigma_test_mpa"], 245.0, tol=1e-6)

    light = step_test.test_pressure(_row(), stress_table=STRESS, yield_table=RELY)
    check_eq("屈服: 低压不钳制", light["clamped_by_yield"], False)
    check_close("屈服: 薄壁式 σ=P(D−t)/(2t)", light["sigma_test_mpa"], 1.5 * 104 / 8.0)

    cast = step_test.test_pressure(_row(material="HT200"), stress_table=STRESS, yield_table=RELY)
    check("屈服: 铸铁无 ReL 不钳制", cast["p_test_mpa"] == 1.5 and cast["rel_mpa"] is None)
    check_eq("屈服: 铸铁记未校核码", "TEST_REL_UNKNOWN" in cast["codes"], True)
    check("屈服: 铸铁备注写须人工确认", "须人工确认" in cast["note"])

    thick = step_test.test_pressure(
        _row(od_mm=60.0, wall_mm=12.0), stress_table=STRESS, yield_table=RELY
    )
    check_eq("屈服: 厚壁记码", "TEST_THICK_WALL" in thick["codes"], True)
    check("屈服: 厚壁提示 GB/T 150.3", "GB/T 150.3" in thick["note"])


def test_pipe_test_pressure_gate() -> None:
    """气压 0.6 MPa 门禁、确认后放行、脆性材料禁止、真空气压放行、无 PN。"""
    from app.design.pipe import step_test

    edge = step_test.test_pressure(
        _row(design_pressure_mpa=0.6), medium="pneumatic", stress_table=STRESS
    )
    check_close("门禁: P_d=0.6 放行", edge["p_test_mpa"], 0.69)
    check_eq("门禁: 0.6 无未确认码", "TEST_PNEUMATIC_UNCONFIRMED" in edge["codes"], False)

    over = step_test.test_pressure(
        _row(design_pressure_mpa=0.61), medium="pneumatic", stress_table=STRESS
    )
    check("门禁: P_d=0.61 未确认不出值", over["p_test_mpa"] is None)
    check_eq("门禁: 记未确认码", "TEST_PNEUMATIC_UNCONFIRMED" in over["codes"], True)
    check("门禁: 备注写须确认", "确认" in over["note"])

    ok = step_test.test_pressure(
        _row(design_pressure_mpa=0.61),
        medium="pneumatic",
        options={"pneumatic_ok": True},
        stress_table=STRESS,
    )
    check_close("门禁: 确认后放行 1.15×0.61", ok["p_test_mpa"], 1.15 * 0.61, tol=1e-9)

    brittle = step_test.test_pressure(
        _row(material="HT200"), medium="pneumatic", stress_table=STRESS
    )
    check("门禁: 铸铁气压不出值", brittle["p_test_mpa"] is None)
    check_eq("门禁: 铸铁记禁止码", "TEST_BRITTLE_PNEUMATIC" in brittle["codes"], True)

    vac = step_test.test_pressure(
        _row(is_vacuum=True, design_pressure_mpa=0.9),
        medium="pneumatic",
        stress_table=STRESS,
    )
    check_close("门禁: 真空气压 0.2 放行", vac["p_test_mpa"], 0.2)

    no_pn = step_test.test_pressure(_row(grade_code=None), stress_table=STRESS)
    check("门禁: 无等级号仍给试压值", no_pn["p_test_mpa"] is not None)
    check_eq("门禁: 无等级号记 TEST_NO_PN", "TEST_NO_PN" in no_pn["codes"], True)


def test_pipe_test_pressure_static_and_validate() -> None:
    """静压计入最低点、V18–V22 的码与 field、V15 不重复、summary 计数。"""
    from app.design.pipe import step_test
    from app.design.pipe.validate import validate

    res = step_test.test_pressure(_row(), options={"static_head_m": 30.0}, stress_table=STRESS)
    check_close("静压: ρgH 约 0.294 MPa", res["static_head_m"], 30.0)
    check_close(
        "静压: 最低点 = 最高点 + ρgH",
        res["p_low_point_mpa"],
        1.5 + 1000 * 9.80665 * 30 / 1e6,
        tol=1e-9,
    )

    def row_of(**patch) -> dict:
        base = _row(**patch)
        r = step_test.test_pressure(base, stress_table=STRESS, yield_table=RELY)
        base.update(
            {
                "test_medium": r["medium"],
                "test_pressure_mpa": r["p_test_mpa"],
                "test_pressure_raw_mpa": r["p_test_unclamped_mpa"],
                "test_pressure_ratio": r["ratio"],
                "test_sigma_mpa": r["sigma_test_mpa"],
                "test_rel_mpa": r["rel_mpa"],
                "test_low_point_mpa": r["p_low_point_mpa"],
                "test_leak_mpa": r["leak_test_mpa"],
                "test_pressure_source": r["source"],
                "test_codes": r["codes"],
                "test_note": r["note"],
            }
        )
        return base

    v = validate([row_of()])
    codes = [f["code"] for f in v["findings"]]
    check_eq("校验: 1.5 MPa 超 L1B 的 PN1.0 → V22", "V22" in codes, True)
    f22 = next(f for f in v["findings"] if f["code"] == "V22")
    check_eq("校验: V22 落在试压列", f22["field"], "test_pressure_mpa")
    check_eq("校验: 出数行计入 summary", v["summary"]["test_pressure"], 1)

    gated = row_of(design_pressure_mpa=None)
    v15 = validate([gated])
    check_eq("校验: 缺 P_d 只报 V15", [f["code"] for f in v15["findings"]], ["V15"])
    check_eq("校验: 缺 P_d 不计试压出数", v15["summary"]["test_pressure"], 0)

    yield_row = row_of(design_pressure_mpa=15.0, grade_code="S1E")
    v21 = validate([yield_row])
    check_eq("校验: 屈服钳制 → V21", "V21" in [f["code"] for f in v21["findings"]], True)
    msg = next(f["message"] for f in v21["findings"] if f["code"] == "V21")
    check("校验: V21 报钳前压力", "22.50 MPa" in msg and "降至" in msg)

    no_stress = row_of(material="Z9")
    v18 = validate([no_stress])
    check_eq("校验: 缺许用应力 → V18", "V18" in [f["code"] for f in v18["findings"]], True)

    pneu = row_of(design_pressure_mpa=0.61)
    pneu.update(
        test_medium="pneumatic",
        test_pressure_mpa=None,
        test_pressure_raw_mpa=None,
        test_codes=["TEST_PNEUMATIC_UNCONFIRMED"],
    )
    v19 = validate([pneu])
    f19 = next(f for f in v19["findings"] if f["code"] == "V19")
    check_eq("校验: 气压未确认 → V19 error", f19["level"], "error")
    check_eq("校验: V19 落在试压列", f19["field"], "test_pressure_mpa")


def _synth_csvs() -> dict[str, str]:
    """`SYNTH_TABLES` → 表 1 / 表 4 / 表 B.1 三份最小 CSV(只为接口链路能跑)。"""
    pairs = [
        f"{od:g},{wall:g}" for od, walls in SYNTH_TABLES["od_to_walls"].items() for wall in walls
    ]
    tube = "\n".join(["D_mm,S_mm", *pairs])
    b1 = "\n".join(
        [
            "标准,牌号,母材类别,许用应力_20,Rm(MPa),ReL/Rp0.2(MPa)",
            "GB/T 8163,20,Fe-1,137,410,245",
            "GB/T 14976,06Cr19Ni10(304),Fe-8,137,520,205",
        ]
    )
    return {
        "t1-17395-table1.csv": tube,
        "t4-17395-table4.csv": tube,
        "t3-20801-tableB1.csv": b1,
    }


def _install_synth_standards(pipe_data, target) -> bool:
    """把合成表装进临时目录并立即生效;返回是否装上。"""
    ok, _errors, _status = pipe_data.import_standards(
        {"files": _synth_csvs()}, target_dir=target, reload=True
    )
    return bool(ok)


def test_pipe_test_pressure_http() -> None:
    """/pipes 回测试字段、越界 400、pipe-settings 往返保留新键。"""
    import json
    import shutil
    import tempfile
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer
    from pathlib import Path

    from app.api import server as srv
    from app.design.pipe import data as pipe_data

    tmp = tempfile.TemporaryDirectory(prefix="casebook-pipe-test-")
    db_copy = Path(tmp.name) / "case.db"
    shutil.copy(REPO_ROOT / "samples" / "case-23-error.db", db_copy)

    # 标准表原文不随仓库分发,干净克隆上 /pipes 会按设计回 409(缺表)。
    # 这里把 SYNTH_TABLES 拼成三份 CSV 临时装上,让接口链路本身在 CI 里也能跑到;
    # 跑完在 finally 里 reload 回本机目录,不把合成表留在进程里。
    installed = _install_synth_standards(pipe_data, Path(tmp.name) / "std")
    check("HTTP: 合成标准表可用", installed, "三份 CSV 没装上,/pipes 必然 409")
    handler_cls = type("PipePressureHandler", (srv.Handler,), {"db_path": str(db_copy)})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def call(method: str, path: str, body=None) -> tuple[int, dict]:
        headers = {"X-Casebook-Client": "1"}
        data = None
        if body is not None:
            data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
        req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    try:
        status, out = call("GET", "/api/cases/23/pipes?test_medium=pneumatic&test_temp=20")
        check_eq("HTTP: /pipes 200", status, 200)
        rows = out.get("rows") or []
        check("HTTP: /pipes 有行", bool(rows))
        check_eq(
            "HTTP: 行带回试验介质",
            any(r.get("test_medium") == "pneumatic" for r in rows),
            True,
        )
        check("HTTP: 行带回试压结论", all("test_pressure_mpa" in r for r in rows))

        status, _ = call("GET", "/api/cases/23/pipes?test_temp=900")
        check_eq("HTTP: 试验温度越界 400", status, 400)

        payload = {
            "options": {
                "test_medium": "pneumatic",
                "test_temp_c": 40.0,
                "pneumatic_ok": True,
                "pneumatic_temp_correction": True,
                "test_pressure_override_mpa": 2.5,
            }
        }
        status, saved = call("POST", "/api/cases/23/pipe-settings", payload)
        check_eq("HTTP: 保存试压参数 200", status, 200)
        opt = saved.get("options") or {}
        check_eq("HTTP: 保存后回传介质", opt.get("test_medium"), "pneumatic")
        check_eq("HTTP: 保存后回传确认位", opt.get("pneumatic_ok"), True)
        check_eq("HTTP: 保存后回传气压修正位", opt.get("pneumatic_temp_correction"), True)
        check_close("HTTP: 保存后回传试压值", opt.get("test_pressure_override_mpa"), 2.5)

        status, got = call("GET", "/api/cases/23/pipe-settings")
        check_eq("HTTP: 读回管道页参数 200", status, 200)
        got_opt = got.get("options") or {}
        check_eq("HTTP: 往返保留试压介质", got_opt.get("test_medium"), "pneumatic")
        check_close("HTTP: 往返保留试验温度", got_opt.get("test_temp_c"), 40.0)
    finally:
        httpd.shutdown()
        httpd.server_close()
        pipe_data.reload_standards()  # 退回本机目录(干净克隆上就是空表)
        tmp.cleanup()
