"""MCP Server 回归:COM worker STA、审批边界、14 个工具、stdio 纯净度(全部离线)。"""

from __future__ import annotations

import asyncio
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from mcp import Client
from mcp.server.elicitation import AcceptedElicitation
from mcp.types import ElicitationCapability, ElicitResult, UrlElicitationCapability
from pydantic import ValidationError

from app import desktop, paths
from app.mcp import approvals as mcp_approvals
from app.mcp.com_worker import AspenComWorker, McpWorkerAspenGateway
from app.mcp.context import ServiceContext, build_service_context
from app.mcp.server import create_server
from app.mcp.tools.live_export import PipeSettingsPayload
from app.services import errors as svc_errors
from app.services.cases import CaseService
from app.services.confirmation import ActionAuthorizer
from app.services.live import LiveReadService
from app.services.offline_import import OfflineImportService
from app.services.registry import default_source_registry
from app.store import db

REPO_ROOT = Path(__file__).resolve().parents[1]

READ_ONLY_TOOLS = {
    "list_cases",
    "get_case_detail",
    "query_streams",
    "query_blocks",
    "query_connections",
    "compare_cases",
    "run_pump_design",
    "run_pipe_design",
    "run_heat_selection",
    "preview_offline_import",
}
SIDE_EFFECT_TOOLS = {
    "read_aspen_live",
    "export_case_files",
    "commit_offline_import",
    "update_case_config",
}


def _sample_db_copy(tmp_path: Path) -> Path:
    target = tmp_path / "cases.db"
    shutil.copy(REPO_ROOT / "samples" / "case-23-error.db", target)
    return target


def _csv_file(tmp_path: Path, name: str = "feed.csv") -> Path:
    path = tmp_path / name
    path.write_text(
        "# case_name: 离线导入合成样本\n"
        "name,temperature_c,pressure_bar,mass_flow_kgh\n"
        "S1,40,1.2,1000\n"
        "S2,80,1.3,900\n",
        encoding="utf-8",
    )
    return path


def _live_snapshot(model_file: Path) -> dict:
    return {
        "model": {
            "path": str(model_file),
            "name": model_file.name,
            "read_at": "2026-12-26T10:00:00",
        },
        "convergence": {"severity": "ok", "converged": True, "reasons": [], "codes": {}},
        "streams": [
            {
                "name": "S1",
                "temperature_c": 40.0,
                "pressure_bar": 1.2,
                "mass_flow_kgh": 1000.0,
            }
        ],
        "blocks": [],
        "connections": [],
        "component_meta": [],
        "columns": [],
        "stats": {"stream_count": 1, "block_count": 0},
        "unit_gaps": {"count": 0, "units": [], "samples": []},
    }


class _FakeGateway:
    def __init__(self, model_file: Path) -> None:
        self.model_file = model_file
        self.attach_calls = 0
        self.read_calls = 0
        self.thread_ids: list[int] = []

        class _Session:
            def __init__(self, path):
                self.model_path = path

        self._session_cls = _Session

    def attach(self, model_path=None):
        self.attach_calls += 1
        self.thread_ids.append(threading.get_ident())
        return self._session_cls(str(model_path or self.model_file))

    def read_case(self, session, **kwargs):
        self.read_calls += 1
        self.thread_ids.append(threading.get_ident())
        return _live_snapshot(Path(session.model_path))


def _make_services(
    tmp_path: Path, *, gateway=None, allow_actions=(), allow_destructive=False, db_path=None
) -> ServiceContext:
    cases = CaseService(db_path or (tmp_path / "cases.db"))
    worker = AspenComWorker()
    return ServiceContext(
        cases=cases,
        live=LiveReadService(cases, gateway) if gateway is not None else LiveReadService(cases),
        authorizer=ActionAuthorizer(preauthorized_actions=set(allow_actions)),
        worker=worker,
        offline_import=OfflineImportService(cases, default_source_registry()),
        exports_dir=tmp_path / "exports",
        allow_destructive=allow_destructive,
    )


def _run(coro):
    return asyncio.run(coro)


def _callbacks(action: str, content: dict | None = None):
    state = {"count": 0, "messages": []}

    async def cb(ctx, params):
        state["count"] += 1
        state["messages"].append(params.message)
        return ElicitResult(action=action, content=content)

    return state, cb


def test_mcp_worker_sta_thread_and_mutex_serialization() -> None:
    """并发任务全部落在同一 STA 线程,COM 初始化/反初始化成对,并发数为 1。"""
    fake_pc = SimpleNamespace(
        COINIT_APARTMENTTHREADED=2,
        init_threads=[],
        uninit_threads=[],
        CoInitializeEx=lambda mode: fake_pc.init_threads.append(threading.get_ident()),
        CoUninitialize=lambda: fake_pc.uninit_threads.append(threading.get_ident()),
    )
    old_pc = sys.modules.get("pythoncom")
    sys.modules["pythoncom"] = fake_pc
    worker = AspenComWorker()
    try:
        active = 0
        max_active = 0
        thread_ids: set[int] = set()
        lock = threading.Lock()

        def job(value: int) -> int:
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
                thread_ids.add(threading.get_ident())
            time.sleep(0.02)
            with lock:
                active -= 1
            return value * 2

        async def run_many():
            return await asyncio.gather(*(worker.call_exclusive(job, i) for i in range(12)))

        results = asyncio.run(run_many())
        worker.close()
        assert results == [i * 2 for i in range(12)]
        assert len(thread_ids) == 1
        assert max_active == 1
        assert fake_pc.init_threads == [next(iter(thread_ids))]
        assert fake_pc.uninit_threads == [next(iter(thread_ids))]
    finally:
        worker.close()
        if old_pc is None:
            sys.modules.pop("pythoncom", None)
        else:
            sys.modules["pythoncom"] = old_pc


def test_mcp_worker_gateway_keeps_session_in_worker() -> None:
    """包装网关跨线程只传纯 Python 句柄;假 COM 会话只在 worker 线程被使用。"""
    worker = AspenComWorker()

    class FakeSession:
        model_path = r"C:\models\synthetic.apw"

        def __init__(self):
            self.owner_thread = threading.get_ident()

    class FakeGateway:
        def __init__(self):
            self.thread_ids = []

        def attach(self, model_path=None):
            return FakeSession()

        def read_case(self, session, **kwargs):
            assert threading.get_ident() == session.owner_thread
            self.thread_ids.append(threading.get_ident())
            return {"ok_kwargs": kwargs["include_profiles"]}

    base = FakeGateway()
    gateway = McpWorkerAspenGateway(base, worker)
    try:

        async def scenario():
            handles = await asyncio.gather(*(worker.call(gateway.attach, None) for _ in range(4)))
            snapshots = await asyncio.gather(*(worker.call(gateway.read_case, h) for h in handles))
            return handles, snapshots

        handles, snapshots = asyncio.run(scenario())
        assert all(not isinstance(h, FakeSession) for h in handles)
        assert len(set(base.thread_ids)) == 1
        assert all(s["ok_kwargs"] is True for s in snapshots)
    finally:
        worker.close()


def test_mcp_worker_mutex_timeout_maps_aspen_unavailable() -> None:
    """互斥锁等待超时抛 `ASPEN_UNAVAILABLE` / 503,且业务函数未执行。"""

    class TimeoutMutex:
        def __enter__(self):
            raise svc_errors.ServiceError(
                "另一个 Casebook 实例正在读取 Aspen",
                svc_errors.ErrorCode.ASPEN_UNAVAILABLE,
                503,
            )

        def __exit__(self, *args):
            return None

    worker = AspenComWorker()
    worker._default_mutex = lambda timeout_ms: TimeoutMutex()  # type: ignore[method-assign]
    called = []
    try:

        async def scenario():
            try:
                await worker.call_exclusive(lambda: called.append(1))
            except svc_errors.ServiceError as exc:
                return exc
            raise AssertionError("超时未抛 ServiceError")

        exc = asyncio.run(scenario())
        assert exc.code == svc_errors.ErrorCode.ASPEN_UNAVAILABLE and exc.status == 503
        assert called == []
    finally:
        worker.close()


def test_mcp_list_tools_annotations_and_free_tools(tmp_path: Path) -> None:
    """14 个工具注解/schema 合规;T3 的 9 个自由工具与 preview 均零 elicitation。"""
    db_path = _sample_db_copy(tmp_path)
    services = _make_services(tmp_path, db_path=db_path)
    srv = create_server(services)
    elic = {"count": 0}

    async def forbidden_cb(ctx, params):
        elic["count"] += 1
        raise AssertionError("自由工具不应触发 elicitation")

    async def scenario():
        async with Client(srv, elicitation_callback=forbidden_cb) as client:
            listed = await client.list_tools()
            tools = {t.name: t for t in listed.tools}
            assert len(tools) == 14
            assert set(tools) == READ_ONLY_TOOLS | SIDE_EFFECT_TOOLS
            for name, tool in tools.items():
                assert tool.title and len(tool.name) <= 64
                assert tool.annotations.open_world_hint is False
                assert "approval" not in tool.input_schema.get("properties", {})
                if name in READ_ONLY_TOOLS:
                    assert tool.annotations.read_only_hint is True
                    assert tool.annotations.destructive_hint is False
                else:
                    assert tool.annotations.read_only_hint is False
            assert tools["update_case_config"].annotations.destructive_hint is True

            async def call_ok(name: str, args: dict):
                res = await client.call_tool(name, args)
                assert res.structured_content is not None, f"{name} 无 structured_content"
                assert res.structured_content.get("ok") is True, f"{name}: {res.structured_content}"
                return res.structured_content

            lc = await call_ok("list_cases", {"limit": 1})
            assert lc["total"] >= 1 and len(lc["items"]) == 1
            detail = await call_ok("get_case_detail", {"case_id": 23})
            assert detail["counts"]["streams"] == 121
            origin = detail["source"].get("origin", "")
            assert "/" not in origin and "\\" not in origin

            p1 = await call_ok("query_streams", {"case_id": 23, "limit": 5, "offset": 0})
            p2 = await call_ok("query_streams", {"case_id": 23, "limit": 5, "offset": 5})
            last = await call_ok("query_streams", {"case_id": 23, "limit": 5, "offset": 120})
            assert p1["total"] == 121 and len(p1["items"]) == 5 and p1["has_more"] is True
            assert p1["next_offset"] == 5
            assert {r["name"] for r in p1["items"]}.isdisjoint({r["name"] for r in p2["items"]})
            assert len(last["items"]) == 1 and last["has_more"] is False
            assert last["next_offset"] is None
            assert "raw_json" not in p1["items"][0]

            b1 = await call_ok("query_blocks", {"case_id": 23, "limit": 10, "offset": 70})
            assert b1["has_more"] is False
            await call_ok("query_connections", {"case_id": 23, "block": "B3", "limit": 10})
            await call_ok("compare_cases", {"base_case_id": 23, "target_case_id": 23, "limit": 10})

            blocks = services.cases.get_blocks(23)
            pump = next(b["name"] for b in blocks if b.get("type") == "Pump")
            heat = next(b["name"] for b in blocks if b.get("type") in ("HeatX", "MHeatX", "Heater"))
            streams = [s["name"] for s in services.cases.get_streams(23)]
            conn = db.open_db(services.cases.db_path)
            try:
                saved_before = db.find_pump_selection(conn, 23, pump)["row"]
            finally:
                conn.close()
            pump_res = await call_ok(
                "run_pump_design",
                {"case_id": 23, "block_name": pump, "npsh_margin_m": 0.77},
            )
            assert pump_res["margin_used_m"] == 0.77
            assert pump_res["margin_is_default"] is False
            await call_ok("run_pump_design", {"case_id": 23, "block_name": pump})
            conn = db.open_db(services.cases.db_path)
            try:
                saved_after = db.find_pump_selection(conn, 23, pump)["row"]
            finally:
                conn.close()
            assert (saved_after or {}).get("margin_m") == ((saved_before or {}).get("margin_m"))
            pipe_row = await call_ok(
                "run_pipe_design",
                {"case_id": 23, "stream_name": streams[0], "overrides": {"liquid": 2.0}},
            )
            assert pipe_row["row"]["stream"] == streams[0]
            await call_ok("run_heat_selection", {"case_id": 23, "block_name": heat})
            ev = await call_ok(
                "run_heat_selection", {"case_id": 23, "block_name": heat, "mode": "evaluate"}
            )
            assert "l2" in ev and ev["props"]["source"] == "cache_only"
            not_found = await client.call_tool(
                "run_pipe_design", {"case_id": 23, "stream_name": "NO_SUCH_STREAM"}
            )
            assert not_found.structured_content["error"]["code"] == "not_found"

            csv_path = _csv_file(tmp_path)
            pv = await call_ok("preview_offline_import", {"path": str(csv_path)})
            assert pv["preview_id"] and pv["counts"]["streams"] == 2
            assert elic["count"] == 0

    try:
        _run(scenario())
    finally:
        services.worker.close()


def test_mcp_read_aspen_live_approval_matrix(tmp_path: Path) -> None:
    """accept 恰好执行一次且落同一线程;decline/cancel/无能力/url-only 零副作用。"""
    model_file = tmp_path / "synthetic.apw"
    model_file.write_text("fake apw for hash", encoding="ascii")
    db_path = tmp_path / "cases.db"
    gateway = _FakeGateway(model_file)
    services = _make_services(tmp_path, gateway=gateway, db_path=db_path)
    srv = create_server(services)
    initial_cases = len(services.cases.list_cases())
    main_thread = threading.get_ident()

    accept_state, accept_cb = _callbacks("accept", {"allow": True})

    async def scenario():
        async with Client(srv, elicitation_callback=accept_cb) as client:
            r1 = await client.call_tool("read_aspen_live", {"save": False})
            sc = r1.structured_content
            assert sc["ok"] is True and sc["saved"] is False and sc["counts"]["streams"] == 1
            assert gateway.attach_calls == 1 and gateway.read_calls == 1
            assert accept_state["count"] == 1
            assert len(services.cases.list_cases()) == initial_cases

            r2 = await client.call_tool(
                "read_aspen_live", {"save": True, "model_path": str(model_file)}
            )
            sc2 = r2.structured_content
            assert sc2["ok"] is True and len(services.cases.list_cases()) == initial_cases + 1
            assert gateway.attach_calls == 2 and gateway.read_calls == 2
            assert accept_state["count"] == 2
            assert len(set(gateway.thread_ids)) == 1
            assert main_thread not in gateway.thread_ids

        for action in ("decline", "cancel"):
            st, cb = _callbacks(action)
            async with Client(srv, elicitation_callback=cb) as client:
                before = (
                    gateway.attach_calls,
                    gateway.read_calls,
                    len(services.cases.list_cases()),
                )
                res = await client.call_tool("read_aspen_live", {"save": True})
                sc = res.structured_content
                assert sc["ok"] is False and sc["error"]["code"] == "confirmation_required"
                assert sc["error"]["details"]["action"] == "case.import_live"
                assert st["count"] == 1
                after = (
                    gateway.attach_calls,
                    gateway.read_calls,
                    len(services.cases.list_cases()),
                )
                assert before == after

        async with Client(srv) as client:
            res = await client.call_tool("read_aspen_live", {"save": False})
            sc = res.structured_content
            assert sc["error"]["code"] == "confirmation_required"
            dumped = json.dumps(sc)
            assert "grant" not in dumped.lower() and "signature" not in dumped.lower()
            assert gateway.attach_calls == 2

        url_st, url_cb = _callbacks("accept", {"allow": True})
        async with Client(
            srv,
            elicitation_callback=url_cb,
            elicitation_capabilities=ElicitationCapability(url=UrlElicitationCapability()),
        ) as client:
            res = await client.call_tool("read_aspen_live", {"save": False})
            assert res.structured_content["error"]["code"] == "confirmation_required"
            assert url_st["count"] == 0

    try:
        _run(scenario())
    finally:
        services.worker.close()


def test_mcp_preauthorization_and_string_placeholder_guards(tmp_path: Path) -> None:
    """`--allow-action` 精确放行;字符串占位 / None 数据不能伪装人工同意。"""
    model_file = tmp_path / "m.apw"
    model_file.write_text("x", encoding="ascii")
    gateway = _FakeGateway(model_file)
    services = _make_services(
        tmp_path, gateway=gateway, allow_actions=("aspen.read", "config.write")
    )
    srv = create_server(services)

    async def scenario():
        async with Client(srv) as client:
            ok = await client.call_tool("read_aspen_live", {"save": False})
            assert ok.structured_content["ok"] is True and gateway.attach_calls == 1
            need_more = await client.call_tool("read_aspen_live", {"save": True})
            assert need_more.structured_content["error"]["code"] == "confirmation_required"
            cfg = await client.call_tool(
                "update_case_config",
                {"kind": "pipe_settings", "case_id": 1, "payload": {"max_dn": 200}},
            )
            assert cfg.structured_content["error"]["code"] == "confirmation_required"

    try:
        _run(scenario())
        auth = services.authorizer
        for fake_approval in (
            "confirmed",
            AcceptedElicitation.model_construct(data="yes"),
            AcceptedElicitation.model_construct(data=None),
            None,
        ):
            with pytest.raises(svc_errors.ConfirmationRequiredError):
                mcp_approvals.enforce_approval(
                    auth, "case.import", "p.csv", {"preview_id": "1"}, fake_approval, {}
                )
        grant = auth.grant_human_approval("case.import", "p.csv", {"preview_id": "1"}, ttl_sec=60)
        auth.authorize("case.import", "p.csv", {"preview_id": "1"}, grant)
        with pytest.raises(svc_errors.ConfirmationRequiredError):
            auth.authorize("case.import", "p.csv", {"preview_id": "1"}, grant)
    finally:
        services.worker.close()


def test_mcp_offline_import_commit_toctou_and_decline(tmp_path: Path) -> None:
    """preview 不写库;commit accept 单次入库;改文件返回 conflict;decline 零副作用。"""
    services = _make_services(tmp_path)
    srv = create_server(services)
    csv_path = _csv_file(tmp_path)
    initial_cases = len(services.cases.list_cases())
    accept_st, accept_cb = _callbacks("accept", {"allow": True})

    async def scenario():
        async with Client(srv, elicitation_callback=accept_cb) as client:
            pv = (
                await client.call_tool("preview_offline_import", {"path": str(csv_path)})
            ).structured_content
            assert pv["ok"] is True and len(services.cases.list_cases()) == initial_cases
            out = (
                await client.call_tool(
                    "commit_offline_import",
                    {
                        "path": str(csv_path),
                        "preview_id": pv["preview_id"],
                        "inherit_pv": False,
                    },
                )
            ).structured_content
            assert out["ok"] is True and accept_st["count"] == 1
            assert len(services.cases.list_cases()) == initial_cases + 1

            pv2 = (
                await client.call_tool("preview_offline_import", {"path": str(csv_path)})
            ).structured_content
            with csv_path.open("a", encoding="utf-8") as fp:
                fp.write("S3,20,1.0,500\n")
            conflict = (
                await client.call_tool(
                    "commit_offline_import",
                    {"path": str(csv_path), "preview_id": pv2["preview_id"]},
                )
            ).structured_content
            assert conflict["ok"] is False and conflict["error"]["code"] == "conflict"
            assert accept_st["count"] == 2
            assert len(services.cases.list_cases()) == initial_cases + 1

        decline_st, decline_cb = _callbacks("decline")
        async with Client(srv, elicitation_callback=decline_cb) as client:
            pv3 = (
                await client.call_tool("preview_offline_import", {"path": str(csv_path)})
            ).structured_content
            res = (
                await client.call_tool(
                    "commit_offline_import",
                    {"path": str(csv_path), "preview_id": pv3["preview_id"]},
                )
            ).structured_content
            assert res["error"]["code"] == "confirmation_required"
            assert decline_st["count"] == 1
            assert len(services.cases.list_cases()) == initial_cases + 1

    try:
        _run(scenario())
    finally:
        services.worker.close()


def test_mcp_export_no_silent_overwrite_and_decline(tmp_path: Path) -> None:
    """导出默认落独立目录;同名文件 overwrite=False 返回 conflict;decline 不落盘。"""
    db_path = _sample_db_copy(tmp_path)
    services = _make_services(tmp_path, allow_actions=("export.files",), db_path=db_path)
    srv = create_server(services)

    async def scenario():
        async with Client(srv) as client:
            out_dir = tmp_path / "out"
            r1 = await client.call_tool(
                "export_case_files",
                {"case_id": 23, "format": "workbook", "out_dir": str(out_dir)},
            )
            sc1 = r1.structured_content
            assert sc1["ok"] is True and Path(sc1["path"]).is_file()
            first_bytes = Path(sc1["path"]).read_bytes()

            r2 = await client.call_tool(
                "export_case_files",
                {"case_id": 23, "format": "workbook", "out_dir": str(out_dir)},
            )
            assert r2.structured_content["error"]["code"] == "conflict"
            assert Path(sc1["path"]).read_bytes() == first_bytes

            zip_res = await client.call_tool(
                "export_case_files",
                {"case_id": 23, "format": "aipack", "out_dir": str(out_dir)},
            )
            assert zip_res.structured_content["ok"] is True

            docx_dir = tmp_path / "out_docx"
            for fmt in ("pipe_docx", "hx_docx"):
                dres = await client.call_tool(
                    "export_case_files",
                    {"case_id": 23, "format": fmt, "out_dir": str(docx_dir)},
                )
                dsc = dres.structured_content
                assert dsc["ok"] is True, f"{fmt}: {dsc}"
                assert Path(dsc["path"]).is_file() and dsc["bytes"] > 0

        services_no_pre = _make_services(tmp_path, db_path=db_path)
        try:
            srv_no_pre = create_server(services_no_pre)
            decline_st, decline_cb = _callbacks("decline")
            async with Client(srv_no_pre, elicitation_callback=decline_cb) as client:
                d = await client.call_tool(
                    "export_case_files",
                    {
                        "case_id": 23,
                        "format": "workbook",
                        "out_dir": str(tmp_path / "never"),
                    },
                )
                assert d.structured_content["error"]["code"] == "confirmation_required"
                assert not (tmp_path / "never").exists() and decline_st["count"] == 1
        finally:
            services_no_pre.worker.close()

    try:
        _run(scenario())
    finally:
        services.worker.close()


def test_mcp_update_case_config_strict_and_destructive_gate(tmp_path: Path) -> None:
    """config.write 不被普通预授权绕过;三种 kind 严格校验并写对入口;路径不碰仓库 data。"""
    db_path = _sample_db_copy(tmp_path)
    services = _make_services(tmp_path, allow_actions=("config.write",), db_path=db_path)
    srv = create_server(services)
    old_data_dir = paths._data_override
    paths.set_data_dir(tmp_path / "data_dir")

    async def scenario():
        async with Client(srv) as client:
            denied = await client.call_tool(
                "update_case_config",
                {"kind": "pipe_settings", "case_id": 23, "payload": {"max_dn": 300}},
            )
            assert denied.structured_content["error"]["code"] == "confirmation_required"

        st, cb = _callbacks("accept", {"allow": True})
        async with Client(srv, elicitation_callback=cb) as client:
            pipe = await client.call_tool(
                "update_case_config",
                {
                    "kind": "pipe_settings",
                    "case_id": 23,
                    "payload": {"velocity": {"liquid": 2.25}, "max_dn": 300},
                },
            )
            assert pipe.structured_content["ok"] is True and st["count"] == 1
            conn = db.open_db(str(db_path))
            try:
                stored = db.read_pipe_options(conn, db.model_key(conn, 23))
            finally:
                conn.close()
            assert stored["max_dn"] == 300 and stored["velocity"]["liquid"] == 2.25

            extra = await client.call_tool(
                "update_case_config",
                {
                    "kind": "pipe_settings",
                    "case_id": 23,
                    "payload": {"velocity": {"liquid": 2.5}, "sql": "DROP TABLE cases"},
                },
            )
            assert extra.structured_content["error"]["code"] == "validation_error"

            pump = await client.call_tool(
                "update_case_config",
                {
                    "kind": "pump_design",
                    "case_id": 23,
                    "block_name": "P0101",
                    "payload": {"dz_m": 4.5, "l_m": 12.0},
                },
            )
            assert pump.structured_content["ok"] is True
            assert pump.structured_content["after"]["dz_m"] == 4.5

            streams = [s["name"] for s in services.cases.get_streams(23)]
            sec = await client.call_tool(
                "update_case_config",
                {
                    "kind": "section_boundary",
                    "case_id": 23,
                    "payload": {
                        "parts": {
                            "01": {
                                "label": "段一",
                                "in": [streams[0]],
                                "out": [streams[1]],
                            }
                        }
                    },
                },
            )
            assert sec.structured_content["ok"] is True, sec.structured_content
            assert (tmp_path / "data_dir" / "config" / "sections.json").is_file()

        services2 = _make_services(tmp_path, allow_destructive=True, db_path=tmp_path / "cases2.db")
        try:
            srv2 = create_server(services2)
            async with Client(srv2) as client:
                r = await client.call_tool(
                    "update_case_config",
                    {
                        "kind": "pipe_settings",
                        "case_id": 23,
                        "payload": {"max_dn": 250},
                    },
                )
                assert r.structured_content["error"]["code"] == "not_found"
        finally:
            services2.worker.close()

    try:
        _run(scenario())
        with pytest.raises(ValidationError):
            PipeSettingsPayload.model_validate({"max_dn": 200, "unknown_key": 1})
    finally:
        services.worker.close()
        paths.set_data_dir(old_data_dir)


def _stdio_env() -> dict[str, str]:
    env = os.environ.copy()
    parts = [str(REPO_ROOT)]
    pkgs = REPO_ROOT / ".venv" / "pkgs"
    if pkgs.is_dir():
        parts.append(str(pkgs))
    if env.get("PYTHONPATH"):
        parts.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(parts)
    env["PYTHONUTF8"] = "1"
    return env


def _stdio_handshake(argv: list[str]) -> list[dict]:
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=_stdio_env(),
        cwd=str(REPO_ROOT),
    )
    lines_q: queue.Queue[str | None] = queue.Queue()

    def _reader() -> None:
        assert proc.stdout is not None
        for raw in proc.stdout:
            lines_q.put(raw)
        lines_q.put(None)

    reader = threading.Thread(target=_reader, daemon=True)
    reader.start()

    def _send(obj: dict) -> None:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(obj) + "\n")
        proc.stdin.flush()

    def _read_response(expected_id: int) -> dict:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            item = lines_q.get(timeout=max(0.1, deadline - time.monotonic()))
            if item is None:
                break
            msg = json.loads(item)  # stdout 每一行都必须是合法 JSON
            assert isinstance(msg, dict) and msg.get("jsonrpc") == "2.0"
            if msg.get("id") == expected_id:
                return msg
        raise AssertionError(f"未等到 id={expected_id} 响应(子进程提前 EOF)")

    frames: list[dict] = []
    try:
        _send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest-stdio", "version": "1"},
                },
            }
        )
        frames.append(_read_response(1))
        _send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        _send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        frames.append(_read_response(2))
    finally:
        if proc.stdin is not None:
            proc.stdin.close()
        try:
            rc = proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = proc.wait(timeout=10)
        reader.join(timeout=5.0)
        stderr_tail = proc.stderr.read()[-2000:] if proc.stderr is not None else ""
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.stderr is not None:
            proc.stderr.close()
    assert rc == 0, f"exit={rc}\nstderr={stderr_tail}"
    by_id = {f["id"]: f for f in frames}
    assert by_id[1]["result"]["serverInfo"]["name"] == "casebook"
    assert len(by_id[2]["result"]["tools"]) == 14
    return frames


def test_mcp_stdio_server_subprocess_pure_json(tmp_path: Path) -> None:
    """`python -m app.mcp.server` stdio 握手 stdout 每行均可 json.loads。"""
    frames = _stdio_handshake(
        [
            sys.executable,
            "-m",
            "app.mcp.server",
            "--db",
            str(tmp_path / "cases.db"),
            "--data-dir",
            str(tmp_path / "data"),
        ]
    )
    assert frames


def test_mcp_desktop_early_dispatch_no_webview_or_http(tmp_path: Path) -> None:
    """`python -m app.desktop --mcp` 子进程握手成功;进程内调用不加载 webview/app.api。"""
    with patch("app.mcp.server.main", return_value=17) as m:
        rc = desktop.main(["--mcp", "--db", str(tmp_path / "x.db"), "--allow-action", "aspen.read"])
    assert rc == 17
    m.assert_called_once_with(["--db", str(tmp_path / "x.db"), "--allow-action", "aspen.read"])
    assert "webview" not in sys.modules

    _stdio_handshake(
        [
            sys.executable,
            "-m",
            "app.desktop",
            "--mcp",
            "--db",
            str(tmp_path / "cases.db"),
            "--data-dir",
            str(tmp_path / "data"),
        ]
    )


def test_mcp_build_service_context_filters_config_write(tmp_path: Path) -> None:
    """组合根预授权过滤 config.write,worker 网关已接入 LiveReadService。"""
    svc = build_service_context(
        str(tmp_path / "c.db"),
        allow_actions=["config.write", "aspen.read"],
        allow_destructive=False,
    )
    try:
        assert svc.authorizer.preauthorized("aspen.read") is True
        assert svc.authorizer.preauthorized("config.write") is False
        assert isinstance(svc.live.gateway, McpWorkerAspenGateway)
    finally:
        svc.worker.close()
