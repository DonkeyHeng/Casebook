"""泵管路取数端口(`app/store/pump_line.py`)的运行时回归。

静态架构测试只能保证 design 不 import store;这里补上运行时:导入 app.store 后端口自动绑定,
`options_for` / `freeze_state` / `legacy_of` / `legacy_candidates` 经端口取数后
返回值形状与口径不变。
"""

from __future__ import annotations

import json

from app.design import pump_line_context
from app.store import db
from app.store.pump_line import PumpLineStore
from tests._harness import check, check_close, check_eq


def _seed_case(conn) -> str:
    conn.execute(
        "INSERT INTO cases (id, model_path, model_name, model_hash, read_at) "
        "VALUES (1, 'm.apw', 'M', 'hash-1', '2026-01-01 00:00:00')"
    )
    return db.model_key(conn, 1)


def test_store_port_is_bound_on_import_and_unbound_error_is_clear():
    check(
        "导入 app.store 后自动绑定 PumpLineStore 取数端口",
        isinstance(pump_line_context._store, PumpLineStore),
        f"实际 {type(pump_line_context._store).__name__}",
    )
    saved = pump_line_context._store
    pump_line_context._store = None
    try:
        try:
            pump_line_context.options_for(None, 1)
        except RuntimeError as exc:
            check(
                "未绑定取数端口时抛 RuntimeError 且提示先导入 app.store",
                "未绑定" in str(exc),
                str(exc),
            )
        else:
            check(
                "未绑定取数端口时抛 RuntimeError 且提示先导入 app.store",
                False,
                "没有抛异常",
            )
    finally:
        pump_line_context._store = saved


def test_options_for_reads_pipe_setting_through_store_port():
    conn = db.open_db(":memory:")
    try:
        key = _seed_case(conn)
        base = pump_line_context.default_pipe_options()
        check_eq(
            "无存储参数时 options_for 返回内置默认值",
            pump_line_context.options_for(conn, 1),
            base,
        )
        stored = {
            "pressure_factor": 0.5,
            "velocity": {"liquid": 2.0},
            "material": "S31603",
            "max_dn": None,
        }
        conn.execute(
            "INSERT INTO pipe_setting (model_key, options_json, updated_at) VALUES (?, ?, ?)",
            (key, json.dumps(stored), "2026-01-01 00:00:00"),
        )
        conn.commit()
        got = pump_line_context.options_for(conn, 1)
        check_eq("读侧把 K_p < 1 的旧值抬到 1.0", got["pressure_factor"], 1.0)
        check_eq(
            "velocity 只在默认值上覆盖存储的键",
            got["velocity"],
            {**base["velocity"], "liquid": 2.0},
        )
        check_eq("存储参数覆盖默认材质", got["material"], "S31603")
        check_eq("存储里的 None 不覆盖默认 max_dn", got["max_dn"], base["max_dn"])
    finally:
        conn.close()


def test_freeze_state_reads_pipe_run_overrides_through_store_port():
    conn = db.open_db(":memory:")
    try:
        key = _seed_case(conn)
        rows = [
            (key, "S1", 80, None, None),
            (key, "S2", None, 57.0, 3.5),
            (key, "S3", None, None, None),
            (key, "S4", 100, 50.0, None),
            (key, "S5", None, 60.0, 4.0),
            (key + "-other", "S6", 65, None, None),
        ]
        for model_key, stream, dn, od, wall in rows:
            conn.execute(
                "INSERT INTO pipe_run (model_key, stream, dn_override, "
                "od_override_mm, wall_override_mm, version) "
                "VALUES (?, ?, ?, ?, ?, 0)",
                (model_key, stream, dn, od, wall),
            )
        conn.commit()
        state = pump_line_context.freeze_state(conn, 1)
        by_stream = {item["stream"]: item for item in state["streams"]}
        check_eq("只有存在人工管径覆盖的管段才计入冻结", state["count"], 4)
        check_eq("冻结列表不混入其他模型/无覆盖管段", sorted(by_stream), ["S1", "S2", "S4", "S5"])
        check_eq(
            "仅 DN 覆盖: dn 回显、custom=False",
            by_stream["S1"],
            {"stream": "S1", "dn": 80, "custom": False},
        )
        check_eq(
            "外径+壁厚都齐全才算 custom",
            by_stream["S2"],
            {"stream": "S2", "dn": None, "custom": True},
        )
        check_eq(
            "只填外径不填壁厚不算自定义管",
            by_stream["S4"],
            {"stream": "S4", "dn": 100, "custom": False},
        )
    finally:
        conn.close()


def test_legacy_migration_reads_pump_design_through_store_port():
    conn = db.open_db(":memory:")
    try:
        key = _seed_case(conn)
        for name in ("P1", "P2", "P3"):
            conn.execute("INSERT INTO blocks (case_id, name, type) VALUES (1, ?, 'Pump')", (name,))
        insert_design = (
            "INSERT INTO pump_design (model_name, block, dz_m, hf_m, l_m, zeta_json, "
            "legacy_split, legacy_total_hf, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
        )
        conn.execute(
            insert_design,
            (
                key,
                "P1",
                1.5,
                3.0,
                20.0,
                json.dumps({"fittings": {"el90": 2, "check": 1}, "overrides": {"id_mm": 50}}),
                None,
                None,
                "2026-01-01 00:00:00",
            ),
        )
        conn.execute(
            insert_design,
            (
                key,
                "P2",
                0.0,
                1.0,
                10.0,
                json.dumps({"fittings": {"el90": 2}, "zeta": 4.5}),
                "suction",
                6.0,
                "2026-01-01 00:00:00",
            ),
        )
        conn.execute(
            insert_design,
            (key, "P3", None, None, None, None, None, None, "2026-01-01 00:00:00"),
        )
        conn.commit()

        p1 = pump_line_context.legacy_of(conn, 1, "P1")
        check("旧泵有旧 Σhf 时返回迁移项", p1 is not None)
        check_eq("迁移项带回位号", p1["block"], "P1")
        check_eq("旧 hf_m/l_m/dz_m 原样保留", (p1["hf_m"], p1["l_m"], p1["dz_m"]), (3.0, 20.0, 1.5))
        check_close(
            "没有显式 zeta 时按管件数量与 FITTING_ZETA 回算",
            p1["zeta_sum"],
            2 * 0.75 + 1 * 2.0,
        )
        check_eq("旧管件表原样返回", p1["fittings"], {"el90": 2, "check": 1})
        check_close("旧自定义内径解析为 legacy_id_mm", p1["legacy_id_mm"], 50.0)
        check_eq("未做归属选择时 needs_choice=True", p1["needs_choice"], True)

        p2 = pump_line_context.legacy_of(conn, 1, "P2")
        check_close("显式 zeta 优先于管件回算", p2["zeta_sum"], 4.5)
        check_eq("已做归属选择时 needs_choice=False", p2["needs_choice"], False)
        check_eq("legacy_split 原样返回", p2["legacy_split"], "suction")
        check_eq("legacy_total_hf 原样返回", p2["legacy_total_hf"], 6.0)

        check(
            "没有旧字段也没有归属选择时返回 None",
            pump_line_context.legacy_of(conn, 1, "P3") is None,
        )
        check("没有旧记录的泵返回 None", pump_line_context.legacy_of(conn, 1, "NOPE") is None)

        candidates = pump_line_context.legacy_candidates(conn, 1)
        check_eq("候选只含 needs_choice 的旧泵", sorted(c["block"] for c in candidates), ["P1"])
        explicit = pump_line_context.legacy_candidates(conn, 1, [{"name": "P2"}, {"name": "P1"}])
        check_eq(
            "显式传入 blocks 时同样只回 needs_choice 的旧泵",
            [c["block"] for c in explicit],
            ["P1"],
        )
    finally:
        conn.close()
