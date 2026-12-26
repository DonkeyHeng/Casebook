"""服务层地基与来源元数据回归:审批凭证、来源注册、事务回滚、迁移与 JSON CLI。"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from app.provenance import SourceInfo, SourceKind, coerce_source_kind
from app.services.cases import CaseService
from app.services.confirmation import ActionAuthorizer
from app.services.errors import ConfirmationRequiredError, ErrorCode, ServiceError
from app.services.live import LiveReadService
from app.services.sources import SnapshotBundle, SourceRegistry, normalize_snapshot
from app.store import db
from app.store.db import writer
from tests._harness import check, check_eq, scratch_dir

REPO_ROOT = Path(__file__).resolve().parents[1]


def _sample_snapshot(model_file: Path) -> dict:
    return {
        "model": {
            "path": str(model_file),
            "name": "synthetic-model",
            "read_at": "2026-12-25T10:00:00",
        },
        "convergence": {"severity": "ok", "converged": True, "reasons": [], "codes": {}},
        "streams": [{"name": "S1", "temperature_c": None, "mass_flow_kgh": 100.0}],
        "blocks": [],
        "utilities": {"HS": {"name": "HS", "type": "HP", "t_in_c": 180.0}},
        "connections": [],
        "component_meta": [],
        "columns": [],
        "stats": {"stream_count": 1, "block_count": 0},
    }


def _model_file(tmp: Path) -> Path:
    p = tmp / "synthetic.bkp"
    p.write_text("SYNTHETIC BACKUP FOR UNIT TEST ONLY", encoding="ascii")
    return p


def _catch(exc_type: type[BaseException], fn, *args, **kwargs) -> BaseException:
    try:
        fn(*args, **kwargs)
    except exc_type as exc:
        return exc
    except Exception as exc:
        raise AssertionError(f"期望 {exc_type.__name__},实际 {type(exc).__name__}: {exc}") from exc
    raise AssertionError(f"期望抛出 {exc_type.__name__},但未抛出")


class _FakeAdapter:
    def __init__(self, kind: SourceKind, match: bool, raises: bool = False) -> None:
        self.kind = kind
        self._match = match
        self._raises = raises

    def supports(self, path: str | Path) -> bool:
        if self._raises:
            raise OSError("simulated probe failure")
        return self._match

    def read(self, path: str | Path, options=None, progress=None) -> SnapshotBundle:
        return SnapshotBundle(snapshot=normalize_snapshot({}), source=SourceInfo(kind=self.kind))


def test_source_info_and_normalize() -> None:
    info = SourceInfo(
        kind=SourceKind.ASPEN_BKP,
        origin="demo.bkp",
        sha256="ab" * 32,
        parser_version="bkp-1",
        gaps=({"field": "column_profiles", "reason": "not_present_in_source"},),
    )
    back = SourceInfo.from_dict(json.loads(json.dumps(info.as_dict())))
    check_eq("SourceInfo: JSON 往返保持字段", back.as_dict(), info.as_dict())
    _catch(ValueError, coerce_source_kind, "excel-voodoo")
    check("SourceInfo: 未知来源拒绝通过", True)

    snap = normalize_snapshot({"streams": [{"temperature_c": None}]})
    check_eq("normalize: 缺流股温度仍为 None 不补 0", snap["streams"][0]["temperature_c"], None)
    check_eq("normalize: 补结构性计数", snap["stats"]["stream_count"], 1)
    check("normalize: 不编造收敛结论", snap["convergence"] == {})
    bad = _catch(ServiceError, normalize_snapshot, {"streams": {}})
    check_eq("normalize: 错误容器类型抛 ServiceError", bad.code, ErrorCode.SOURCE_INVALID)
    check_eq("normalize: 类型错误 HTTP 状态 422", bad.status, 422)
    check_eq("normalize: 缺省 utilities 补空对象而非数组", normalize_snapshot({})["utilities"], {})
    check_eq(
        "normalize: COM 快照 dict 形式的 utilities 原样保留",
        normalize_snapshot({"utilities": {"HS": {"name": "HS"}}})["utilities"],
        {"HS": {"name": "HS"}},
    )
    bad_util = _catch(ServiceError, normalize_snapshot, {"utilities": []})
    check_eq("normalize: utilities 传数组拒绝并返回 422", bad_util.status, 422)


def test_action_authorizer_capability() -> None:
    import time

    auth = ActionAuthorizer(preauthorized_actions={"report.export"})
    auth.authorize("report.export", "case:1")

    exc = _catch(
        ConfirmationRequiredError, auth.authorize, "case.save", "source:bkp", {"kind": "bkp"}
    )
    payload_text = json.dumps(exc.as_dict(), ensure_ascii=False)
    check(
        "授权: 缺审批错误码与 HTTP 状态一致",
        exc.status == 409 and exc.code == ErrorCode.CONFIRMATION_REQUIRED,
    )
    check(
        "授权: 详情只给动作/资源/预览",
        exc.details["action"] == "case.save" and exc.details["resource"] == "source:bkp",
    )
    check(
        "授权: 异常详情不含凭证或签名",
        "signature" not in payload_text and "nonce" not in payload_text,
    )

    body = {"path": "model.bkp"}
    grant = auth.grant_human_approval("case.save", "source:bkp", body)
    _catch(TypeError, json.dumps, grant)
    _catch(ValueError, auth.grant_human_approval, "case.save", "source:bkp", body, ttl_sec=0)
    check("授权: 凭证不可 JSON 化且拒绝非正 TTL", True)

    _catch(
        ConfirmationRequiredError,
        auth.authorize,
        "case.save",
        "source:bkp",
        {"path": "evil.bkp"},
        grant=grant,
    )
    _catch(ConfirmationRequiredError, auth.authorize, "case.save", "other-res", body, grant=grant)
    # 上面两次失败均未消费 nonce;正确参数可通过,之后重放必失败
    auth.authorize("case.save", "source:bkp", body, grant=grant)
    _catch(ConfirmationRequiredError, auth.authorize, "case.save", "source:bkp", body, grant=grant)
    check("授权: 改参/改目标拒绝且不消耗凭证,正确使用后不可重放", True)

    short = auth.grant_human_approval("case.save", "source:bkp", body, ttl_sec=0.05)
    time.sleep(0.06)
    _catch(ConfirmationRequiredError, auth.authorize, "case.save", "source:bkp", body, grant=short)
    check("授权: 过期凭证被拒绝", True)

    pre_only = ActionAuthorizer(preauthorized_actions={"*"})
    pre_only.authorize("case.delete", "case:all")
    check("授权: 启动预授权支持显式通配符", pre_only.preauthorized("anything"))


def test_source_registry_resolution() -> None:
    reg = SourceRegistry()
    bkp = _FakeAdapter(SourceKind.ASPEN_BKP, match=True)
    reg.register(bkp)
    _catch(ValueError, reg.register, _FakeAdapter(SourceKind.ASPEN_BKP, True))
    check("来源注册: 同 kind 重复注册默认拒绝", True)
    check_eq("来源注册: 唯一匹配返回对应适配器", reg.resolve("demo.bkp").kind, SourceKind.ASPEN_BKP)

    none = SourceRegistry()
    none.register(_FakeAdapter(SourceKind.ASPEN_BKP, match=False))
    e415 = _catch(ServiceError, none.resolve, "x.bin")
    check_eq("来源注册: 无匹配 415", e415.status, 415)

    conflict = SourceRegistry()
    conflict.register(_FakeAdapter(SourceKind.ASPEN_BKP, True))
    conflict.register(_FakeAdapter(SourceKind.CSV_TEMPLATE, True))
    e409 = _catch(ServiceError, conflict.resolve, "ambiguous")
    check_eq("来源注册: 多适配器同时匹配拒绝猜测 409", e409.status, 409)

    broken = SourceRegistry()
    broken.register(_FakeAdapter(SourceKind.CSV_TEMPLATE, True, raises=True))
    e422 = _catch(ServiceError, broken.resolve, "bad.csv")
    check_eq("来源注册: 探测异常包装为 422", e422.status, 422)
    e501 = _catch(ServiceError, reg.adapter, SourceKind.XLSX_TEMPLATE)
    check_eq("来源注册: 未接入来源 adapter() 返回 501", e501.status, 501)


def test_case_service_source_and_legacy_migration() -> None:
    tmp = scratch_dir("svc-case")
    model_file = _model_file(tmp)
    db_path = tmp / "cases.db"
    svc = CaseService(db_path)
    check_eq("CaseService: 初始库为空", svc.list_cases(), [])
    _catch(ServiceError, svc.require_case, 9999)

    src = SourceInfo(
        kind=SourceKind.ASPEN_BKP,
        origin="synthetic.bkp",
        sha256="cd" * 32,
        parser_version="bkp-test",
    )
    saved = svc.save_bundle(SnapshotBundle(_sample_snapshot(model_file), src))
    cid = saved["case_id"]
    check_eq("CaseService: 保存返回 source_kind", saved["source_kind"], "aspen_bkp")
    detail = svc.case_detail(cid)
    check_eq("CaseService: case_detail 带来源指纹", detail["source"]["sha256"], "cd" * 32)
    check_eq(
        "CaseService: 流股温度 None 入库不补 0", svc.get_streams(cid)[0]["temperature_c"], None
    )
    check_eq("CaseService: 列表含 source_kind", svc.list_cases()[0]["source_kind"], "aspen_bkp")

    # 模拟旧库没有 source_kind / source_json:DROP COLUMN 后重开库迁移补回,旧行默认 COM
    raw = sqlite3.connect(db_path)
    raw.execute("ALTER TABLE cases DROP COLUMN source_json")
    raw.execute("ALTER TABLE cases DROP COLUMN source_kind")
    raw.commit()
    raw.close()

    conn = db.open_db(str(db_path))
    conn.close()
    migrated = CaseService(db_path).case_source(cid)
    check_eq("迁移: 旧库补列后历史工况默认 aspen_com", migrated["kind"], "aspen_com")
    check(
        "迁移: 原行 model_name 等数据保留",
        CaseService(db_path).require_case(cid)["model_name"] == "synthetic-model",
    )
    removed = svc.delete_case(cid)
    check_eq("CaseService: 删除返回结构与旧接口一致", removed["deleted"], cid)


def test_save_case_atomic_rollback() -> None:
    tmp = scratch_dir("svc-tx")
    model_file = _model_file(tmp)
    db_path = tmp / "rollback.db"
    conn = db.open_db(str(db_path))
    orig_insert_streams = writer._insert_streams

    def failing_insert_streams(c, case_id, streams):
        orig_insert_streams(c, case_id, streams)
        raise sqlite3.IntegrityError("simulated mid-batch failure")

    writer._insert_streams = failing_insert_streams
    try:
        _catch(Exception, db.save_case, conn, _sample_snapshot(model_file))
    finally:
        writer._insert_streams = orig_insert_streams

    count = conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
    stream_count = conn.execute("SELECT COUNT(*) FROM streams").fetchone()[0]
    check_eq("事务: cases 主表随子表失败整批回滚", count, 0)
    check_eq("事务: 已执行的 streams 插入也被回滚", stream_count, 0)
    conn.close()


def test_live_read_service_with_fake_gateway() -> None:
    tmp = scratch_dir("svc-live")
    model_file = _model_file(tmp)
    phases: list[str] = []
    attached: list[str] = []

    class FakeGateway:
        def attach(self, model_path: str | None = None):
            return SimpleNamespace(model_path=str(model_file))

        def read_case(
            self,
            session,
            include_composition=False,
            include_profiles=True,
            progress=None,
            on_phase=None,
        ):
            if on_phase:
                on_phase("读取流股")
            return _sample_snapshot(Path(session.model_path))

    svc = CaseService(tmp / "live.db")
    result = LiveReadService(svc, gateway=FakeGateway()).read_and_save(
        on_phase=phases.append, on_attached=attached.append
    )
    check("LiveRead: 假网关完成读取并入库", result.summary["case_id"] >= 1)
    check_eq("LiveRead: 来源标注 aspen_com", result.source.kind, SourceKind.ASPEN_COM)
    check_eq("LiveRead: 包含写入工况库阶段回调", phases, ["读取流股", "写入工况库"])
    check_eq("LiveRead: on_attached 收到模型路径", attached, [str(model_file)])


def test_cli_json_machine_output() -> None:
    tmp = scratch_dir("svc-cli")
    model_file = _model_file(tmp)
    db_path = tmp / "cli.db"
    CaseService(db_path).save_snapshot(
        _sample_snapshot(model_file), source=SourceInfo(kind=SourceKind.CSV_TEMPLATE)
    )
    proc = subprocess.run(
        [sys.executable, "-m", "app.cli", "--db", str(db_path), "--cases", "--json"],
        cwd=str(REPO_ROOT),
        env=dict(os.environ),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    check_eq("CLI JSON: 退出码为 0", proc.returncode, 0)
    parsed = json.loads(proc.stdout)
    check_eq("CLI JSON: stdout 是纯净 JSON 且计数为 1", parsed["count"], 1)
    check_eq("CLI JSON: 工况带来源标签", parsed["cases"][0]["source_kind"], "csv_template")


def test_open_db_sample_immutability_helper() -> None:
    # 保护受控样本库:测试直接复制,open_db 原文件永不修改
    src = REPO_ROOT / "samples" / "case-23-error.db"
    if not src.is_file():
        return
    import shutil

    tmp = scratch_dir("sample-guard") / "copy.db"
    shutil.copyfile(src, tmp)
    conn = db.open_db(str(tmp))
    conn.close()
    check("样本保护: open_db 可在临时副本上打开迁移", True)
