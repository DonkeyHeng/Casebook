"""工具脚本:塔剖面诊断、示例库安装、设备家族。

用例由 pytest 与 `tests/_suite.py` 自动发现,无需手工登记清单。
"""

from __future__ import annotations

import shutil

import pytest

from app.store import db
from tests._harness import REPO_ROOT, check, check_eq


def test_probe_smoke() -> None:
    """探针脚本:离线也能导入与看帮助(不连 Aspen、不需要 pywin32)。

    探针是双击 .bat / ``python -m`` 跑的一次性诊断工具。pywin32 缺失只该在
    **真探测**时才报错,而不是导入期炸掉 —— CI 与纯计算环境没有 pythoncom,
    导入期炸会让"改了探针要冒烟验证"变成一句空话。pywin32 在时 probe_common
    也不连 Aspen(attach 只在 main 里调),所以这里全程离线。
    """
    import importlib
    import subprocess
    import sys

    modules = [
        "probe_aspen",
        "probe_common",
        "probe_blocks",
        "probe_components",
        "probe_pump",
        "probe_pv",
        "probe_topology",
        "probe_viscosity",
    ]
    for name in modules:
        check(f"探针 {name} 可导入(离线)", importlib.import_module(f"tools.{name}") is not None)

    scripts = [
        "probe_blocks",
        "probe_components",
        "probe_pump",
        "probe_pv",
        "probe_topology",
        "probe_viscosity",
    ]
    for name in scripts:
        run = subprocess.run(
            [sys.executable, "-m", f"tools.{name}", "--help"],
            check=False,  # --help 的退出码本身就是要检查的断言,不能让 run 先抛
            capture_output=True,
            text=True,
            timeout=60,
            cwd=REPO_ROOT,
        )
        check_eq(f"探针 {name} --help 退出码", run.returncode, 0)
        check(f"探针 {name} --help 有 usage", "usage" in run.stdout, run.stdout[:120])


def test_standards_tools_help() -> None:
    """标准表维护脚本:不装 openpyxl / Poppler 也能看帮助(依赖只在 main 里导入)。"""
    import subprocess
    import sys

    for name in ("xlsx_to_csv", "pdf_page_strip"):
        run = subprocess.run(
            [sys.executable, "-m", f"tools.std_transcribe.{name}", "--help"],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
            cwd=REPO_ROOT,
        )
        check_eq(f"{name} --help 退出码", run.returncode, 0)
        check(f"{name} --help 有 usage", "usage" in run.stdout, run.stdout[:120])


def test_column_diag() -> None:
    """塔剖面诊断:低温越界时,标题里的级号与温度都要指向低温那一侧。"""
    from tools import column_diag

    profile = {"vars": {"B_TEMP": [80.0, 60.0, -120.0, 90.0], "LIQ_FLOW": [], "VAP_FLOW": []}}
    titles = [i["title"] for i in column_diag.check(profile, {"feed_info": []})]
    hit = [t for t in titles if "超出物理可能范围" in t]
    check("剖面:低温越界会报出来", bool(hit), str(titles))
    check(
        "剖面:标题指向最低温那一级(第 3 级 -120℃)", any("第 3 级 -120" in t for t in hit), str(hit)
    )


def test_install_sample() -> None:
    """内置示例库:能装进空库;覆盖前把原库备份成带时间戳的 .bak。"""
    from app.api import server

    root = REPO_ROOT
    tmp = root / "data" / "preview" / "_selftest-sample"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        db_path = tmp / "cases.db"
        ok, msg = server._install_sample(str(db_path), alert=False)
        check_eq("示例:装库成功", ok, True)
        check("示例:提示里有流股数", "121" in msg)

        conn = db.open_db(str(db_path))
        try:
            cases = db.list_cases(conn)
        finally:
            conn.close()
        check_eq("示例:工况条数", len(cases), 1)
        check_eq("示例:工况 id", cases[0]["id"], 23)
        check_eq("示例:流股数", cases[0]["stream_count"], 121)

        ok2, msg2 = server._install_sample(str(db_path), alert=False)
        check_eq("示例:重复装载也成功", ok2, True)
        backups = sorted(tmp.glob("cases.db.*.bak"))
        check(
            "示例:覆盖前已备份(带时间戳)",
            len(backups) == 1,
            f"实际备份 {[b.name for b in backups]}",
        )
        if backups:
            # 备份不是"顺手抄的文件",得是能打开的完整库
            conn = db.open_db(str(backups[0]))
            try:
                check_eq("示例:备份是可读的完整库", len(db.list_cases(conn)), 1)
            finally:
                conn.close()
        check("示例:没留下临时文件", not list(tmp.glob("*.installing*")))
        check("示例:提示里写了备份", "备份" in msg2)
        conn = db.open_db(str(db_path))
        try:
            check_eq("示例:覆盖后仍是同一条工况", len(db.list_cases(conn)), 1)
        finally:
            conn.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_block_family() -> None:
    """block_family:把几十种 Aspen 类型收敛成 7 个页签,未知类型不能丢。"""
    from app.design import block_family as fam

    check_eq("家族:RadFrac → 塔", fam.family_of("RadFrac"), "column")
    check_eq("家族:Pump → 泵(独立一族)", fam.family_of("Pump"), "pump")
    check_eq("家族:Turbine → 涡轮机", fam.family_of("Turbine"), "turbine")
    check_eq("家族:Pump + 位号 K → 涡轮机", fam.family_of("Pump", "K0101"), "turbine")
    check_eq("家族:Pump + 位号 P → 泵", fam.family_of("Pump", "P0101"), "pump")
    check_eq("家族:Pump 不给位号时按泵算", fam.family_of("Pump"), "pump")
    check_eq("家族:k 开头小写也认", fam.family_of("pump", "k0201"), "turbine")
    check_eq("家族:未知类型 → 其他", fam.family_of("Welding"), "other")
    check_eq("家族:空类型 → 其他", fam.family_of(None), "other")
    check_eq("家族:大小写不敏感", fam.family_of("radfrac"), "column")

    blocks = [{"type": "Pump"}, {"type": "Pump"}, {"type": "RadFrac"}]
    check_eq("默认家族:有塔落塔", fam.pick_default(blocks), "column")
    check_eq(
        "家族计数:透平不算泵",
        fam.counts([{"type": "Pump", "name": "P0101"}, {"type": "Pump", "name": "K0101"}]),
        {"pump": 1, "turbine": 1},
    )
    check_eq(
        "默认家族:无塔落第一个非空",
        fam.pick_default([{"type": "Pump"}, {"type": "Heater"}]),
        "heat",
    )
    check_eq("默认家族:空清单回落塔", fam.pick_default([]), "column")
    check_eq("家族计数", fam.counts(blocks), {"pump": 2, "column": 1})
    check_eq(
        "家族表顺序",
        [f["key"] for f in fam.describe()],
        ["column", "heat", "flash", "react", "pump", "turbine", "move", "mix", "other"],
    )


def test_selftest_db_only_skips_pytest_and_checks_temp_copy():
    """--db-only 只做发现核对与临时副本库检查,不重复调 pytest。"""
    from tools import selftest

    calls = []
    orig_main = pytest.main
    pytest.main = lambda *a, **kw: calls.append((a, kw))
    try:
        rc = selftest.main(["--db-only", "--db", "samples/case-23-error.db"])
    finally:
        pytest.main = orig_main
    check("--db-only 对样本库应通过", rc == 0)
    check("--db-only 不应调用 pytest.main", calls == [])


def test_selftest_db_only_requires_db_path():
    """--db-only 不带 --db 时给出明确参数错误退出码 2。"""
    from tools import selftest

    code = None
    try:
        selftest.main(["--db-only"])
    except SystemExit as exc:
        code = exc.code
    check("缺少 --db 时 parser.error 退出码应为 2", code == 2)


def test_build_sample_from_db_sanitizes_metadata() -> None:
    """--from-db 复制样本库时清除路径/用户名/哈希(含 source_json.origin),源库只读不改。"""
    import json

    from app.provenance import SourceInfo, SourceKind
    from app.services.cases import CaseService
    from app.services.sources import SnapshotBundle
    from tests._harness import scratch_dir
    from tools import build_sample

    tmp = scratch_dir("sample-sanitize")
    personal_dir = tmp / "personal_folder_marker"
    personal_dir.mkdir(parents=True, exist_ok=True)
    model_file = personal_dir / "demo-model.bkp"
    model_file.write_text("synthetic model for hashing", encoding="ascii")

    snap = {
        "model": {"path": str(model_file), "name": model_file.name, "read_at": "2026-12-26"},
        "convergence": {"severity": "warning", "converged": True, "reasons": [], "codes": {}},
        "streams": [{"name": "S1", "temperature_c": 30.0}],
        "blocks": [],
        "connections": [],
        "component_meta": [],
        "columns": [],
        "stats": {"stream_count": 1, "block_count": 0},
    }
    src_db = tmp / "src.db"
    src_info = SourceInfo(kind=SourceKind.ASPEN_BKP, origin=str(model_file), sha256="ab" * 32)
    saved = CaseService(src_db).save_bundle(SnapshotBundle(snap, src_info))
    src_case_id = saved["case_id"] if isinstance(saved, dict) else saved.case_id

    import sqlite3

    rw = sqlite3.connect(str(src_db))
    try:
        rw.execute("UPDATE cases SET run_user=? WHERE id=?", ("test_person_name", src_case_id))
        rw.commit()
    finally:
        rw.close()

    out_db = tmp / "out.db"
    build_sample.build_from_db(str(src_db), src_case_id, out_db, 23)

    ro = sqlite3.connect(f"file:{out_db.as_posix()}?mode=ro", uri=True)
    try:
        row = ro.execute(
            "SELECT id, model_path, model_name, run_user, model_hash, source_json FROM cases"
        ).fetchone()
    finally:
        ro.close()
    check_eq("样本脱敏: id 固定为指定编号", row[0], 23)
    check_eq("样本脱敏: model_path 只留文件名", row[1], model_file.name)
    check_eq("样本脱敏: model_name 同步文件名", row[2], model_file.name)
    check_eq("样本脱敏: run_user 替换为 user", row[3], "user")
    check_eq("样本脱敏: model_hash 清空", row[4], None)
    meta = json.loads(row[5])
    check_eq("样本脱敏: source_json.origin 只留文件名", meta["origin"], model_file.name)
    check_eq("样本脱敏: source_json.sha256 清空", meta["sha256"], None)
    check("样本脱敏: 库内不含源目录名", "personal_folder_marker" not in row[5])

    src_row = sqlite3.connect(f"file:{src_db.as_posix()}?mode=ro", uri=True)
    try:
        orig_mp, orig_user = src_row.execute(
            "SELECT model_path, run_user FROM cases WHERE id=?", (src_case_id,)
        ).fetchone()
    finally:
        src_row.close()
    check_eq("样本脱敏: 源库 model_path 未被改写", orig_mp, str(model_file))
    check_eq("样本脱敏: 源库 run_user 未被改写", orig_user, "test_person_name")


def test_check_public_safe_internal_domain_rule() -> None:
    """公开自查门禁:Python 常量 ErrorCode.INTERNAL 不算内部域名,真实 .internal 域名仍命中。"""
    from tools import check_public_safe

    hits: list[tuple] = []
    sample = (
        "code = ErrorCode.INTERNAL\n"
        "raise ErrorCode.INTERNAL.value\n"
        + "host = 'nas."  # 拼接以免源码自身触发域名扫描
        + "internal'\n"
    )
    check_public_safe.scan_text("demo.py", sample, [], [], hits)
    domain_hits = [h for h in hits if h[2] == "内部域名"]
    check_eq("ErrorCode.INTERNAL 不误报内部域名", len(domain_hits), 1)
