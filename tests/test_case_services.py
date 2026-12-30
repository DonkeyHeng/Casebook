"""服务层收口回归:设备表聚合、工况对比、工段边界与手填 CAS。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from app import component_names
from app.design import pump_line_context
from app.services.case_sections import CaseSectionsService
from app.services.cases import CaseService
from app.services.compare import BLOCK_FIELDS, STREAM_FIELDS, CompareService
from app.services.errors import ErrorCode, ServiceError
from app.store import db, sections_config
from tests._harness import check, check_eq, scratch_dir

MISSING_ID = 999999


def _model_file(tmp: Path) -> Path:
    p = tmp / "synthetic.bkp"
    p.write_text("SYNTHETIC BACKUP FOR UNIT TEST ONLY", encoding="ascii")
    return p


def _snapshot(
    model_file: Path,
    *,
    read_at: str = "2026-12-30T10:00:00",
    severity: str = "ok",
    streams: list[dict] | None = None,
    blocks: list[dict] | None = None,
    connections: list[dict] | None = None,
) -> dict:
    streams = streams or []
    blocks = blocks or []
    return {
        "model": {"path": str(model_file), "name": "synthetic-model", "read_at": read_at},
        "convergence": {
            "severity": severity,
            "converged": severity == "ok",
            "reasons": [],
            "codes": {},
        },
        "streams": streams,
        "blocks": blocks,
        "connections": connections or [],
        "component_meta": [],
        "columns": [],
        "stats": {"stream_count": len(streams), "block_count": len(blocks)},
    }


def _save(db_path: Path, snap: dict) -> int:
    return int(CaseService(db_path).save_snapshot(snap)["case_id"])


def _catch(exc_type: type[BaseException], fn, *args, **kwargs) -> BaseException:
    try:
        fn(*args, **kwargs)
    except exc_type as exc:
        return exc
    except Exception as exc:
        raise AssertionError(f"期望 {exc_type.__name__},实际 {type(exc).__name__}: {exc}") from exc
    raise AssertionError(f"期望抛出 {exc_type.__name__},但未抛出")


def test_device_table_aggregation_and_pump_fallback() -> None:
    tmp = scratch_dir("svc-device")
    try:
        db_path = tmp / "devices.db"
        model = _model_file(tmp)
        case_id = _save(
            db_path,
            _snapshot(
                model,
                streams=[
                    {"name": "S1", "pressure_bar": 1.2},
                    {"name": "S2", "pressure_bar": 2.4},
                    {"name": "S3", "pressure_bar": 3.0},
                ],
                blocks=[
                    {"name": "B1", "type": "Heater", "status": "ok", "duty_kw": 100.0},
                    {"name": "P-101", "type": "Pump", "status": "ok", "motor_kw": 5.5},
                ],
                connections=[
                    {"block": "B1", "direction": "in", "stream": "S1"},
                    {"block": "B1", "direction": "out", "stream": "S2"},
                    {"block": "P-101", "direction": "in", "stream": "S2"},
                    {"block": "P-101", "direction": "out", "stream": "S3"},
                    {"block": "B1", "direction": "in", "stream": "MISSING"},
                ],
            ),
        )
        svc = CaseService(db_path)
        pipe_calls: list[dict] = []
        line_calls: list[tuple[str, object]] = []
        table = {"rows": []}
        orig_pipe = pump_line_context.pipe_table_for
        orig_lines = pump_line_context.lines_for
        try:

            def fake_pipe(conn, cid, **kwargs):
                pipe_calls.append({"case_id": cid, "blocks": len(kwargs.get("blocks") or [])})
                return table

            def fake_lines(conn, cid, item, **kwargs):
                line_calls.append((item["name"], kwargs.get("pipe_table")))
                return {
                    "totals": {
                        "motor": {
                            "kw": 7.5,
                            "power_source": "泵选型计算",
                            "basis_kw": 6.0,
                            "margin": 1.25,
                            "note": "模拟选型",
                        }
                    }
                }

            pump_line_context.pipe_table_for = fake_pipe
            pump_line_context.lines_for = fake_lines
            rows = svc.get_device_table(case_id)
            by_name = {r["name"]: r for r in rows}
            check_eq("设备表:两块都返回并按位号排序", [r["name"] for r in rows], ["B1", "P-101"])
            check_eq("设备表:Heater 归入换热家族", by_name["B1"]["family"], "heat")
            check_eq("设备表:Pump 归入泵家族", by_name["P-101"]["family"], "pump")
            check_eq(
                "设备表:连接流股名按方向归集且过滤未知流股",
                by_name["B1"]["in_streams"],
                ["S1"],
            )
            check_eq("设备表:出口流股", by_name["B1"]["out_streams"], ["S2"])
            check_eq("设备表:进口压力取入口流股", by_name["B1"]["inlet_pressure_bar"], 1.2)
            check_eq("设备表:出口压力取出口流股", by_name["B1"]["outlet_pressure_bar"], 2.4)
            check_eq(
                "设备表:全表选型只算一次并传给每台泵",
                (pipe_calls, line_calls),
                ([{"case_id": case_id, "blocks": 2}], [("P-101", table)]),
            )
            check(
                "设备表:泵电机字段来自选型计算",
                by_name["P-101"]["motor_suggested_kw"] == 7.5
                and by_name["P-101"]["motor_power_source"] == "泵选型计算"
                and by_name["P-101"]["motor_basis_kw"] == 6.0
                and by_name["P-101"]["motor_margin"] == 1.25
                and by_name["P-101"]["motor_note"] == "模拟选型",
                f"pump={by_name['P-101']}",
            )
            check("设备表:非泵块不补电机字段", "motor_suggested_kw" not in by_name["B1"])

            def fail_lines(conn, cid, item, **kwargs):
                raise RuntimeError("模拟管段计算失败")

            pump_line_context.lines_for = fail_lines
            fallback = {r["name"]: r for r in svc.get_device_table(case_id)}
            pump_row = fallback["P-101"]
            check(
                "设备表:单泵失败回退 Aspen 轴功率",
                pump_row["motor_suggested_kw"] == 5.5
                and pump_row["motor_power_source"] == "Aspen 轴功率(回退)"
                and pump_row["motor_basis_kw"] is None
                and pump_row["motor_margin"] is None
                and pump_row["motor_note"] == "泵两侧管段计算失败:暂取 Aspen 轴功率列值",
                f"pump={pump_row}",
            )
        finally:
            pump_line_context.pipe_table_for = orig_pipe
            pump_line_context.lines_for = orig_lines

        missing = _catch(ServiceError, svc.get_device_table, MISSING_ID)
        check(
            "设备表:不存在的工况 404",
            missing.status == 404 and missing.message == f"没有 id={MISSING_ID} 的工况",
            f"status={missing.status} message={missing}",
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_compare_service_fields_and_summary() -> None:
    tmp = scratch_dir("svc-compare")
    try:
        db_path = tmp / "compare.db"
        model = _model_file(tmp)
        base_id = _save(
            db_path,
            _snapshot(
                model,
                read_at="2026-12-29T10:00:00",
                streams=[
                    {
                        "name": "S1",
                        "temperature_c": 20.0,
                        "pressure_bar": 1.0,
                        "mass_flow_kgh": 100.0,
                        "mole_flow_kmolh": 5.0,
                        "vap_frac": 0.0,
                        "vol_flow_m3h": 10.0,
                    },
                    {"name": "S2", "temperature_c": 30.0},
                ],
                blocks=[
                    {
                        "name": "B1",
                        "type": "Heater",
                        "status": "ok",
                        "duty_kw": 100.0,
                        "balance": {
                            "dh_kw": 10.0,
                            "ref_kw": 8.0,
                            "balance_state": "ok",
                        },
                    },
                    {"name": "B2", "type": "Heater", "status": "ok", "duty_kw": 50.0},
                ],
            ),
        )
        other_id = _save(
            db_path,
            _snapshot(
                model,
                read_at="2026-12-30T10:00:00",
                severity="warning",
                streams=[
                    {
                        "name": "S1",
                        "temperature_c": 25.5,
                        "pressure_bar": 1.0,
                        "mass_flow_kgh": 110.0,
                        "mole_flow_kmolh": 5.0,
                        "vap_frac": 0.5,
                        "vol_flow_m3h": 11.0,
                    },
                    {"name": "S3", "temperature_c": 40.0},
                ],
                blocks=[
                    {
                        "name": "B1",
                        "type": "Heater",
                        "status": "warning",
                        "duty_kw": 100.0,
                        "balance": {
                            "dh_kw": 10.0,
                            "ref_kw": 8.0,
                            "balance_state": "bad",
                        },
                    },
                    {"name": "B3", "type": "Heater", "status": "warning", "duty_kw": 10.0},
                ],
            ),
        )
        svc = CompareService(db_path)
        result = svc.compare(base_id, other_id)
        check_eq("对比:流股字段顺序契约", result["fields"], STREAM_FIELDS)
        check_eq("对比:设备字段顺序契约", result["block_fields"], BLOCK_FIELDS)
        check(
            "对比:两端工况元信息",
            result["base"]
            == {
                "id": base_id,
                "model_name": "synthetic-model",
                "read_at": "2026-12-29T10:00:00",
                "severity": "ok",
            }
            and result["other"]
            == {
                "id": other_id,
                "model_name": "synthetic-model",
                "read_at": "2026-12-30T10:00:00",
                "severity": "warning",
            },
            f"base={result['base']} other={result['other']}",
        )
        check_eq(
            "对比:流股/设备变动汇总",
            result["summary"],
            {
                "total": 3,
                "common": 1,
                "changed": 1,
                "only_base": ["S2"],
                "only_other": ["S3"],
                "block_total": 3,
                "block_common": 1,
                "block_changed": 1,
                "block_only_base": ["B2"],
                "block_only_other": ["B3"],
            },
        )
        stream_rows = {r["name"]: r for r in result["streams"]}
        check_eq("对比:仅基准工况的流股 other 为空", stream_rows["S2"]["other"], None)
        check_eq("对比:仅对比工况的流股 base 为空", stream_rows["S3"]["base"], None)
        check_eq(
            "对比:单侧流股的差值全为 None",
            set(stream_rows["S2"]["delta"].values()),
            {None},
        )
        s1 = stream_rows["S1"]
        check_eq("对比:delta 覆盖全部流股字段", list(s1["delta"]), STREAM_FIELDS)
        check_eq("对比:base 仅输出契约字段", sorted(s1["base"]), sorted(STREAM_FIELDS))
        check(
            "对比:共有流股逐字段给差值",
            s1["delta"]["temperature_c"] == 5.5
            and s1["delta"]["pressure_bar"] == 0.0
            and s1["delta"]["mass_flow_kgh"] == 10.0
            and s1["delta"]["mole_flow_kmolh"] == 0.0
            and s1["delta"]["vap_frac"] == 0.5
            and s1["delta"]["vol_flow_m3h"] == 1.0,
            f"S1={s1}",
        )
        block_rows = {r["name"]: r for r in result["blocks"]}
        b1 = block_rows["B1"]
        check_eq("对比:设备类型取并集侧", b1["type"], "Heater")
        check_eq("对比:设备状态并排", b1["status"], {"base": "ok", "other": "warning"})
        check_eq("对比:设备焓平衡并排", b1["balance"], {"base": "ok", "other": "bad"})
        check_eq("对比:设备 delta 覆盖全部契约字段", list(b1["delta"]), BLOCK_FIELDS)
        check(
            "对比:设备数值未变但状态/平衡变化也计为变动",
            all(v in (None, 0) for v in b1["delta"].values()) and b1["delta"]["duty_kw"] == 0.0,
            f"B1={b1}",
        )
        missing_other = _catch(ServiceError, svc.compare, base_id, MISSING_ID)
        check(
            "对比:缺工况 404 且文案固定",
            missing_other.status == 404
            and missing_other.code == ErrorCode.NOT_FOUND
            and missing_other.message == "工况不存在",
            f"status={missing_other.status} code={missing_other.code} message={missing_other}",
        )
        missing_base = _catch(ServiceError, svc.compare, MISSING_ID, other_id)
        check(
            "对比:基准工况缺失同样 404",
            missing_base.status == 404 and missing_base.message == "工况不存在",
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_sections_service_revision_and_inherit() -> None:
    tmp = scratch_dir("svc-sections")
    old_cfg = sections_config.CONFIG_PATH
    cfg = tmp / "config" / "sections.json"
    sections_config.CONFIG_PATH = str(cfg)
    try:
        db_path = tmp / "sections.db"
        model = _model_file(tmp)
        svc = CaseSectionsService(db_path)
        first = _save(db_path, _snapshot(model, read_at="2026-12-29T10:00:00"))
        second = _save(db_path, _snapshot(model, read_at="2026-12-30T10:00:00"))
        missing = _catch(ServiceError, svc.get_sections, MISSING_ID)
        check(
            "工段服务:读取不存在的工况 404",
            missing.status == 404 and missing.message == f"没有 id={MISSING_ID} 的工况",
            f"status={missing.status} message={missing}",
        )
        initial, status = svc.get_sections(first)
        old_revision = initial["revision"]
        check(
            "工段服务:初始自动草稿并带 revision",
            status == 200
            and initial["case_id"] == first
            and initial["auto"] is True
            and bool(old_revision),
            f"status={status} body={initial}",
        )
        missing_rev, missing_status = svc.save_sections(first, {"parts": {}})
        check(
            "工段服务:缺少 revision 回 400 且不写盘",
            missing_status == 400
            and missing_rev["ok"] is False
            and missing_rev["code"] == "missing_revision"
            and bool(missing_rev["errors"])
            and not cfg.exists(),
            f"status={missing_status} body={missing_rev} exists={cfg.exists()}",
        )
        bad, bad_status = svc.save_sections(first, {"parts": {}, "revision": old_revision})
        check(
            "工段服务:校验失败回 400 且不写盘",
            bad_status == 400
            and bad["ok"] is False
            and "missing_revision" not in str(bad.get("code", ""))
            and bool(bad["errors"])
            and not cfg.exists(),
            f"status={bad_status} body={bad} exists={cfg.exists()}",
        )
        parts = {"01": {"label": "第一工段", "in": ["S-IN"], "out": ["S-OUT"]}}
        saved, status = svc.save_sections(
            first, {"parts": parts, "deleted": [], "revision": old_revision}
        )
        new_revision = saved["revision"]
        check(
            "工段服务:当前 revision 保存成功并写入临时配置",
            status == 200
            and saved["ok"] is True
            and saved["errors"] == []
            and bool(new_revision)
            and new_revision != old_revision
            and saved["config"]["path"] == str(cfg)
            and cfg.is_file(),
            f"status={status} body={saved} exists={cfg.exists()}",
        )
        stale, status = svc.save_sections(
            first,
            {
                "parts": {"01": {"label": "旧修订覆盖", "in": ["S-IN"], "out": ["S-OUT"]}},
                "revision": old_revision,
            },
        )
        check(
            "工段服务:旧 revision 回 409 且提示重新载入",
            status == 409
            and stale["ok"] is False
            and stale["code"] == "stale_revision"
            and stale["revision"] == new_revision
            and stale["errors"] == ["工段边界已在别处更新,请重新载入后再保存"],
            f"status={status} body={stale}",
        )
        after, _ = svc.get_sections(first)
        check(
            "工段服务:409 后已确认边界不变",
            after["confirmed"]["01"]["label"] == "第一工段" and after["revision"] == new_revision,
            f"after={after}",
        )
        no_prev = _catch(ServiceError, svc.inherit_sections, first)
        check(
            "工段服务:首个工况没有更早工况可沿用",
            no_prev.status == 404 and no_prev.message == "同一模型没有更早的工况可以沿用",
            f"status={no_prev.status} message={no_prev}",
        )
        inherited, status = svc.inherit_sections(second)
        check(
            "工段服务:后续工况沿用上一版本已存边界",
            status == 200
            and inherited["ok"] is True
            and inherited["from_case"] == first
            and inherited["match"] == "same-version"
            and inherited["zones"] == ["01"]
            and inherited["errors"] == [],
            f"status={status} body={inherited}",
        )
        second_after, _ = svc.get_sections(second)
        check(
            "工段服务:沿用后第二个工况读到同一已确认边界",
            second_after["confirmed"]["01"]["label"] == "第一工段"
            and second_after["auto"] is False,
            f"second={second_after}",
        )
    finally:
        sections_config.CONFIG_PATH = old_cfg
        shutil.rmtree(tmp, ignore_errors=True)


def test_sections_store_rejects_empty_revision_and_unwraps_status() -> None:
    tmp = scratch_dir("store-sections")
    old_cfg = sections_config.CONFIG_PATH
    cfg = tmp / "config" / "sections.json"
    sections_config.CONFIG_PATH = str(cfg)
    try:
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(
            json.dumps({"cases": {"7": {"01": {"label": "旧版结构"}}}}, ensure_ascii=False),
            encoding="utf-8",
        )
        status, errors = sections_config.save_checked(
            7, {"01": {"label": "新", "in": [], "out": []}}, {}, None, ""
        )
        check(
            "工段存储:空 revision 不能绕过乐观锁",
            status == "conflict" and errors == [] and "旧版结构" in cfg.read_text(encoding="utf-8"),
            f"status={status} errors={errors}",
        )
        listed = sections_config.status()
        check(
            "工段存储:status 解包 cases 包装,只列工况号",
            listed["cases"] == ["7"] and listed["exists"] is True,
            f"status={listed}",
        )
    finally:
        sections_config.CONFIG_PATH = old_cfg
        shutil.rmtree(tmp, ignore_errors=True)


def test_component_cas_validation_order_and_persistence() -> None:
    tmp = scratch_dir("svc-cas")
    try:
        db_path = tmp / "cas.db"
        model = _model_file(tmp)
        case_id = _save(db_path, _snapshot(model))
        svc = CaseService(db_path)
        empty = _catch(ServiceError, svc.set_component_cas, MISSING_ID, "", "7732-18-5")
        check(
            "CAS:空组分先于工况存在校验并回 400",
            empty.status == 400 and empty.message == "component 不能为空",
            f"status={empty.status} message={empty}",
        )
        bad = _catch(ServiceError, svc.set_component_cas, MISSING_ID, "H2O", "7732-18")
        check(
            "CAS:形状不对先于工况存在校验并回 400",
            bad.status == 400
            and bad.message == "CAS 号形状不对:应为 数字-数字-数字 的形式,例如 2134-29-4",
            f"status={bad.status} message={bad}",
        )
        missing = _catch(ServiceError, svc.set_component_cas, MISSING_ID, "H2O", "7732-18-5")
        check(
            "CAS:合法请求但工况不存在回 404",
            missing.status == 404 and missing.message == f"没有 id={MISSING_ID} 的工况",
            f"status={missing.status} message={missing}",
        )
        saved = svc.set_component_cas(case_id, " H2O ", " 7732-18-5 ")
        check(
            "CAS:保存后返回原载荷字段",
            saved["ok"] is True
            and saved["case_id"] == case_id
            and saved["model_name"] == "synthetic-model"
            and saved["component"] == "H2O"
            and saved["cas"] == "7732-18-5"
            and saved["cn"] == component_names.cn_name("7732-18-5"),
            f"saved={saved}",
        )
        conn = db.open_db(str(db_path))
        try:
            found = db.find_component_cas(conn, case_id)
        finally:
            conn.close()
        check(
            "CAS:写入按模型身份落库",
            found["rows"].get("H2O") == "7732-18-5" and found["via"] == "current",
            f"found={found}",
        )
        cleared = svc.set_component_cas(case_id, "H2O", "")
        check(
            "CAS:空 CAS 清除手填",
            cleared["ok"] is True and cleared["cas"] is None and cleared["cn"] is None,
            f"cleared={cleared}",
        )
        conn = db.open_db(str(db_path))
        try:
            after = db.find_component_cas(conn, case_id)
        finally:
            conn.close()
        check(
            "CAS:清除后库中不再有该组分",
            "H2O" not in after["rows"] and after["via"] == "none",
            f"after={after}",
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
