"""HTTP 入口:请求体校验、静态路径、路由表。

用例由 pytest 与 `tests/_suite.py` 自动发现,无需手工登记清单。
"""

from __future__ import annotations

import shutil

from tests._harness import (
    REPO_ROOT,
    check,
    scratch_dir,
)


def test_http_entry() -> None:
    """POST body 坏掉必须回 400;静态路径不能穿越。

    以前 _read_json_body() 一律退回 `{}`,而空对象在等级表保存里表示"清空配置",
    一个坏请求就能把用户配的等级表删掉 —— 这几条是那次的回归网。
    用进程内随机端口起服务,不占固定端口、不留后台进程。
    """
    import json as jsonlib
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    from app.api import server as srv
    from app.design.pipe import data as pipe_data

    # 临时配置与临时库都放系统临时目录,只读工作区也能跑,退出即清理。
    tmp = scratch_dir("api-http")
    cfg = tmp / "piping-classes.json"
    # 改到临时目录:自测绝不碰用户真实的 data/config/piping-classes.json
    old_path, old_dir = pipe_data.PIPING_CLASS_PATH, pipe_data._CONFIG_DIR
    pipe_data.PIPING_CLASS_PATH, pipe_data._CONFIG_DIR = cfg, tmp

    handler_cls = type("SelftestHandler", (srv.Handler,), {"db_path": str(tmp / "none.db")})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def call(method: str, path: str, body=None, raw: bytes | None = None) -> int:
        headers = {"X-Casebook-Client": "1"}
        data = None
        if raw is not None:
            data, headers["Content-Type"] = raw, "application/json"
        elif body is not None:
            data = jsonlib.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status
        except urllib.error.HTTPError as exc:
            return exc.code
        except Exception:
            return 0

    try:
        check("HTTP:坏 JSON 回 400", call("POST", "/api/piping-classes", raw=b"{oops") == 400)
        check(
            "HTTP:空对象不再等于清空配置",
            call("POST", "/api/piping-classes", body={}) == 400 and not cfg.is_file(),
        )
        check("HTTP:数组 body 回 400", call("POST", "/api/piping-classes", raw=b"[1]") == 400)
        # 声明一个超过上限的 Content-Length 但不真发 body:服务在读 body 之前就回 413,
        # 客户端也能干净地读到这个状态码(真发 300 KB 会让服务端 RST,状态码读不到)
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=15)
        try:
            conn.putrequest("POST", "/api/piping-classes")
            conn.putheader("X-Casebook-Client", "1")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", "300000")
            conn.endheaders()
            status = conn.getresponse().status
        finally:
            conn.close()
        check("HTTP:超大 body 回 413", status == 413, f"status={status}")
        good = {"rules": [{"medium": ["PL"], "grade": "20#", "corrosion_mm": 1.0}], "default": None}
        check(
            "HTTP:合法等级表仍能保存",
            call("POST", "/api/piping-classes", body=good) == 200 and cfg.is_file(),
        )
        check(
            "HTTP:显式空表才清空",
            call("POST", "/api/piping-classes", body={"rules": [], "default": None}) == 200
            and not cfg.is_file(),
        )
        for probe in ("/../data/cases.db", "/..%2Fdata%2Fcases.db"):
            check(f"HTTP:静态路径穿越被拒 {probe}", call("GET", probe) == 403)
        check("HTTP:首页仍可读", call("GET", "/") == 200)

        # 三册《计算说明书》:管道页 / 泵页的「导出计算书」与换热页的「导出说明书」
        # 直接下发 docs 里的 Word 原件。
        # 只认"是个能打开的 docx + 中文名解得回来",不卡字节数 —— 说明书一改版就变。
        import urllib.parse

        for kind, title in (
            ("pipe", "Casebook-管路选型计算说明书.docx"),
            ("pump", "Casebook-泵计算说明书.docx"),
            ("hx", "Casebook-换热器选型计算说明书.docx"),
        ):
            req = urllib.request.Request(
                base + f"/api/manuals/{kind}.docx", headers={"X-Casebook-Client": "1"}
            )
            body: bytes = b""
            disposition = ""
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    body = resp.read()
                    disposition = resp.headers.get("Content-Disposition", "")
            except Exception:
                pass
            check(
                f"HTTP:计算书 {kind} 能下载",
                body[:2] == b"PK"
                and len(body) > 50_000
                and title
                == urllib.parse.unquote(disposition.split("filename*=UTF-8''")[-1].split(";")[0]),
                f"bytes={len(body)} cd={disposition[:40]}",
            )
        check("HTTP:没有的计算书回 404", call("GET", "/api/manuals/pump.txt") == 404)
    finally:
        httpd.shutdown()
        httpd.server_close()
        pipe_data.PIPING_CLASS_PATH, pipe_data._CONFIG_DIR = old_path, old_dir
        shutil.rmtree(tmp, ignore_errors=True)
        pipe_data.reload_piping_classes()


def test_routes() -> None:
    """路由表:每个处理函数都存在,且每条只读 GET 实跑不 500。

    这两个断言是给"按域拆 Handler"上的保险:表里写错一个方法名,或某个域的
    方法漏搬、少一个 import,都只会在用户点到那个页面时才炸。这里一次跑全。

    不碰写接口:POST 里有"载入示例库"(会换掉当前库)、DELETE 会删工况,
    这些只核对处理函数存在,不真发请求。
    """
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    from app.api import routes as route_table
    from app.api import server as srv

    handlers = set(route_table.ROUTES) | set(route_table.CASE_ROUTES)
    missing = [item.handler for item in handlers if not hasattr(srv.Handler, item.handler)]
    check("路由表:处理函数都在 Handler 上", not missing, f"缺 {missing}")

    seen = set()
    dup = []
    for item in list(route_table.ROUTES) + list(route_table.CASE_ROUTES):
        key = (item.method, item.pattern.pattern)
        if key in seen:
            dup.append(key)
        seen.add(key)
    check("路由表:没有重复登记", not dup, f"重复 {dup}")

    # 只读 GET 全跑一遍:把 {case_id} 换成样本库里的工况,{块名}/{流股} 用真名字
    root = REPO_ROOT
    src_sample = root / "samples" / "case-23-error.db"
    if not src_sample.is_file():
        print("  找不到样本库,跳过实跑")
        return
    import shutil
    import sqlite3

    # open_db 会做 schema 迁移;先复制到系统临时目录,绝不改写受版本控制的样本库
    sample = scratch_dir("api-routes") / "sample.db"
    shutil.copyfile(src_sample, sample)

    conn = sqlite3.connect(sample)
    try:
        case_id = conn.execute("SELECT id FROM cases ORDER BY id LIMIT 1").fetchone()[0]
        stream = conn.execute(
            "SELECT name FROM streams WHERE case_id = ? LIMIT 1", (case_id,)
        ).fetchone()
        block = conn.execute(
            "SELECT name FROM blocks WHERE case_id = ? LIMIT 1", (case_id,)
        ).fetchone()
    finally:
        conn.close()
    if stream is None or block is None:
        print("  样本库没有流股/设备,跳过实跑")
        return

    handler_cls = type("RouteProbeHandler", (srv.Handler,), {"db_path": str(sample)})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def get(path: str) -> int:
        req = urllib.request.Request(base + path, headers={"X-Casebook-Client": "1"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                resp.read()
                return resp.status
        except urllib.error.HTTPError as exc:
            return exc.code
        except Exception:
            return 0

    # 组成接口要连 Aspen,没有 Aspen 的机器上会回 4xx/5xx;它不在"只读不碰 Aspen"之列
    skip = {"/api/cases/(?P<case_id>\\d+)/streams/(?P<stream>[^/]+)/composition"}
    bad = []
    try:
        for item in route_table.CASE_ROUTES:
            if item.method != "GET" or item.pattern.pattern in skip:
                continue
            path = (
                item.pattern.pattern.replace("(?P<case_id>\\d+)", str(case_id))
                .replace("(?P<stream>[^/]+)", stream[0])
                .replace("(?P<block>[^/]+)", block[0])
                .replace("\\", "")
            )
            status = get(path)
            if status >= 500 or status == 0:
                bad.append(f"{path} → {status}")
        for docx_name in ("pumps.docx", "heat.docx"):
            initial_status = get(f"/api/cases/{case_id}/{docx_name}?mode=initial")
            check(
                f"路由实跑:{docx_name}?mode=initial 返回 200",
                initial_status == 200,
                f"status={initial_status}",
            )
    finally:
        httpd.shutdown()
        httpd.server_close()

    check("路由表:每条只读 GET 都能跑通(不 500)", not bad, ";".join(bad[:4]))


def test_guard() -> None:
    """_guard:Host 白名单 + 写请求客户端标记 + Origin。不启服务,直接喂假请求头。"""
    from app.api import server

    class FakeServer:
        server_address = ("127.0.0.1", 8000)

    class Fake:
        def __init__(self, headers):
            self.headers = headers
            self.server = FakeServer()
            self.err = None

        def _error(self, message, status=400):
            self.err = status

    guard = server.Handler._guard

    good = Fake({"Host": "127.0.0.1:8000", "X-Casebook-Client": "1"})
    check(
        "守卫:同源写请求放行",
        guard(good, change=True) is True and good.err is None,
        f"err={good.err}",
    )

    read = Fake({"Host": "localhost:8000"})
    check("守卫:GET 不需要客户端标记", guard(read, change=False) is True, f"err={read.err}")

    rebind = Fake({"Host": "evil.example", "X-Casebook-Client": "1"})
    check(
        "守卫:假 Host 拒绝(DNS rebinding)",
        guard(rebind, change=False) is False and rebind.err == 403,
        f"err={rebind.err}",
    )

    cross = Fake({"Host": "127.0.0.1:8000", "Content-Type": "text/plain"})
    check(
        "守卫:跨站简单请求拒绝",
        guard(cross, change=True) is False and cross.err == 403,
        f"err={cross.err}",
    )

    origin = Fake(
        {"Host": "127.0.0.1:8000", "X-Casebook-Client": "1", "Origin": "http://evil.example"}
    )
    check(
        "守卫:跨站 Origin 拒绝",
        guard(origin, change=True) is False and origin.err == 403,
        f"err={origin.err}",
    )


def test_detail_read_routes() -> None:
    """「读泵和换热详细数据」作为「读取当前工况」勾选项走 POST /api/read 的 include_details。

    不连真 Aspen:把 `read_job.start` 换成内存桩核对参数透传,再测 `read_job._run` 的串接。
    """
    import json as jsonlib
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    from app.api import detail_read, read_job
    from app.api import routes as route_table
    from app.api import server as srv
    from app.api.routes import meta as meta_routes
    from app.provenance import SourceInfo as ProvSource
    from app.services.live import LiveReadResult, LiveReadService

    sample = scratch_dir("api-detail-read") / "sample.db"
    shutil.copyfile(REPO_ROOT / "samples" / "case-23-error.db", sample)
    handler_cls = type("DetailReadProbeHandler", (srv.Handler,), {"db_path": str(sample)})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def post_read(payload: dict, client_header: bool = True) -> tuple[int, dict]:
        headers = {"Content-Type": "application/json"}
        if client_header:
            headers["X-Casebook-Client"] = "1"
        req = urllib.request.Request(
            base + "/api/read",
            method="POST",
            headers=headers,
            data=jsonlib.dumps(payload).encode("utf-8"),
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, jsonlib.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8") or "{}"
            try:
                return exc.code, jsonlib.loads(raw)
            except ValueError:
                return exc.code, {}

    orig_start = meta_routes.read_job.start
    received: list[dict] = []

    def fake_start(db_path, include_composition=False, include_details=False):
        received.append({"composition": include_composition, "details": include_details})
        return {"state": "running"}, True

    try:
        meta_routes.read_job.start = fake_start
        check("POST /api/read 缺客户端标记仍回 403", post_read({}, client_header=False)[0] == 403)
        status, body = post_read({"include_details": True})
        check(
            "POST /api/read 透传 include_details=True 并返回 200",
            status == 200
            and body.get("ok") is True
            and received[-1]
            == {
                "composition": False,
                "details": True,
            },
            f"status={status} received={received}",
        )
        status2, _ = post_read({})
        check(
            "POST /api/read 默认 include_details=False",
            status2 == 200 and received[-1] == {"composition": False, "details": False},
        )
        check(
            "独立详情批量读取路由已移除(并入 /api/read)",
            not any("/details/read" in r.pattern.pattern for r in route_table.ROUTES),
        )
    finally:
        meta_routes.read_job.start = orig_start
        httpd.shutdown()
        httpd.server_close()

    # _run 串接验证:快照入库后调 read_details;批读报错不影响主快照 state=done
    class _FakeResult:
        def __init__(self, case_id):
            self.summary = {
                "case_id": case_id,
                "stream_count": 3,
                "block_count": 2,
                "severity": "ok",
                "converged": True,
            }

    orig_read_and_save = LiveReadService.read_and_save
    orig_read_details = detail_read.read_details
    calls: list[int] = []

    def fake_read_and_save(self, **kwargs):
        return LiveReadResult(
            snapshot={}, source=ProvSource.com("fake.apw"), summary=_FakeResult(4242).summary
        )

    try:
        LiveReadService.read_and_save = fake_read_and_save
        with read_job._lock:
            read_job._state.clear()
            read_job._state.update(dict(read_job._IDLE, started_at=1.0))

        def ok_details(db_path, cid, force=False, on_progress=None, on_phase=None):
            calls.append(cid)
            if on_phase:
                on_phase("读取换热物性")
            return {"pump_updated": 2, "pump_total": 2, "hx_live": 1, "hx_cached": 3}

        detail_read.read_details = ok_details
        read_job._run("dummy.db", include_composition=False, include_details=True)
        snap_ok = read_job.snapshot()
        check(
            "read_job 勾选详情时串接批读并保留统计",
            calls == [4242]
            and snap_ok["state"] == "done"
            and snap_ok["with_details"] is True
            and snap_ok["details"]["hx_cached"] == 3
            and snap_ok["details_error"] == "",
            f"snap={ {k: snap_ok.get(k) for k in ('state', 'details', 'details_error')} }",
        )

        def fail_details(*args, **kwargs):
            raise RuntimeError("模拟 RUNID 已变化")

        detail_read.read_details = fail_details
        read_job._run("dummy.db", include_composition=False, include_details=True)
        snap_err = read_job.snapshot()
        check(
            "详细数据批读失败不影响已入库主快照(state 仍为 done)",
            snap_err["state"] == "done"
            and snap_err["details"] is None
            and "模拟 RUNID 已变化" in snap_err["details_error"],
            f"details_error={snap_err['details_error']}",
        )
    finally:
        LiveReadService.read_and_save = orig_read_and_save
        detail_read.read_details = orig_read_details
        with read_job._lock:
            read_job._state.clear()
            read_job._state.update(dict(read_job._IDLE))


def test_sections_endpoints() -> None:
    """工段边界接口:不存在的工况 404、旧 revision 409、正常保存 200 且只写临时配置。"""
    import json as jsonlib
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    from app.api import server as srv
    from app.store import db, sections_config

    tmp = scratch_dir("api-sections")
    sample = tmp / "sample.db"
    shutil.copyfile(REPO_ROOT / "samples" / "case-23-error.db", sample)
    conn = db.open_db(str(sample))
    try:
        case_id = conn.execute("SELECT id FROM cases ORDER BY id LIMIT 1").fetchone()[0]
        missing_case_id = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM cases").fetchone()[0]
    finally:
        conn.close()

    # 配置写盘改到临时目录,并记录仓库内真实配置,确认测试不会碰它
    repo_cfg = REPO_ROOT / "data" / "config" / "sections.json"
    repo_cfg_before = repo_cfg.read_bytes() if repo_cfg.is_file() else None
    cfg = tmp / "config" / "sections.json"
    old_cfg = sections_config.CONFIG_PATH
    sections_config.CONFIG_PATH = str(cfg)

    handler_cls = type("SectionsProbeHandler", (srv.Handler,), {"db_path": str(sample)})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def call(method: str, path: str, body=None) -> tuple[int, dict]:
        headers = {"X-Casebook-Client": "1"}
        data = None
        if body is not None:
            data = jsonlib.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, jsonlib.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8") or "{}"
            try:
                return exc.code, jsonlib.loads(raw)
            except ValueError:
                return exc.code, {}
        except Exception:
            return 0, {}

    parts = {"01": {"label": "第一工段", "in": ["S-IN"], "out": ["S-OUT"]}}
    try:
        status, _body = call("GET", f"/api/cases/{missing_case_id}/sections")
        check("工段 GET:不存在的工况回 404", status == 404, f"status={status}")
        status, _body = call("POST", f"/api/cases/{missing_case_id}/sections", {"parts": parts})
        check("工段 POST:不存在的工况回 404", status == 404, f"status={status}")
        check("工段 POST:404 时不写配置文件", not cfg.exists())

        status, initial = call("GET", f"/api/cases/{case_id}/sections")
        old_revision = initial.get("revision", "")
        check(
            "工段 GET:正常工况回 200 并带 revision",
            status == 200
            and initial.get("case_id") == case_id
            and initial.get("auto") is True
            and bool(old_revision),
            f"status={status} body={initial}",
        )

        status, missing = call("POST", f"/api/cases/{case_id}/sections", {"parts": parts})
        check(
            "工段 POST:缺少 revision 回 400 且不写盘",
            status == 400
            and missing.get("ok") is False
            and missing.get("code") == "missing_revision"
            and bool(missing.get("errors"))
            and not cfg.exists(),
            f"status={status} body={missing} file={cfg.exists()}",
        )

        status, saved = call(
            "POST",
            f"/api/cases/{case_id}/sections",
            {"parts": parts, "deleted": [], "revision": old_revision},
        )
        new_revision = saved.get("revision", "")
        check(
            "工段 POST:当前 revision 保存成功并写入临时配置",
            status == 200
            and saved.get("ok") is True
            and saved.get("errors") == []
            and bool(new_revision)
            and new_revision != old_revision
            and saved.get("config", {}).get("path") == str(cfg)
            and cfg.is_file(),
            f"status={status} body={saved} file={cfg.is_file()}",
        )

        status, after = call("GET", f"/api/cases/{case_id}/sections")
        saved_part = after.get("confirmed", {}).get("01", {})
        check(
            "工段 GET:保存后可读回已确认的边界与最新 revision",
            status == 200
            and after.get("auto") is False
            and after.get("revision") == new_revision
            and saved_part.get("label") == "第一工段"
            and saved_part.get("in") == ["S-IN"]
            and saved_part.get("out") == ["S-OUT"],
            f"status={status} body={after}",
        )

        status, stale = call(
            "POST",
            f"/api/cases/{case_id}/sections",
            {
                "parts": {"01": {"label": "旧修订覆盖", "in": ["S-IN"], "out": ["S-OUT"]}},
                "revision": old_revision,
            },
        )
        check(
            "工段 POST:提交旧 revision 回 409 且不覆盖已保存内容",
            status == 409
            and stale.get("ok") is False
            and stale.get("code") == "stale_revision"
            and stale.get("revision") == new_revision,
            f"status={status} body={stale}",
        )

        status, final = call("GET", f"/api/cases/{case_id}/sections")
        check(
            "工段 GET:409 之后已保存内容保持不变",
            status == 200
            and final.get("revision") == new_revision
            and final.get("confirmed", {}).get("01", {}).get("label") == "第一工段",
            f"status={status} body={final}",
        )
        repo_cfg_after = repo_cfg.read_bytes() if repo_cfg.is_file() else None
        check("工段测试:没有改写仓库内的 sections.json", repo_cfg_after == repo_cfg_before)
    finally:
        httpd.shutdown()
        httpd.server_close()
        sections_config.CONFIG_PATH = old_cfg
        shutil.rmtree(tmp, ignore_errors=True)
