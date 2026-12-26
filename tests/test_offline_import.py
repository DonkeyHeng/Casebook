"""离线工况导入回归:`.bkp` 硬闸与合成解析、分层 CSV/ZIP/Excel 模板、预览-确认与 HTTP 入口。

全部用例只使用 `scratch_dir` 临时目录里的**代码内合成小样本**(零个人数据、零真机 `.bkp`)。
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from app.provenance import SourceKind
from app.services.bkp_source import AspenBkpSourceAdapter
from app.services.cases import CaseService
from app.services.errors import ErrorCode, ServiceError
from app.services.offline_import import OfflineImportService, topology_hash
from app.services.registry import default_source_registry
from app.services.sources import SnapshotReadOptions
from app.services.template_source import TEMPLATE_VERSION, XlsxTemplateSourceAdapter
from app.version import __version__
from tests._harness import REPO_ROOT, check, check_close, check_eq, scratch_dir


def _raises(exc_type: type[BaseException], fn, *args, **kwargs) -> BaseException:
    try:
        fn(*args, **kwargs)
    except exc_type as exc:
        return exc
    except Exception as exc:
        raise AssertionError(f"期望 {exc_type.__name__},实际 {type(exc).__name__}: {exc}") from exc
    raise AssertionError(f"期望抛出 {exc_type.__name__},但未抛出")


def _write(path: Path, data: str | bytes) -> Path:
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_bytes(data)
    return path


def _zip(path: Path, members: dict[str, str | bytes]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in members.items():
            zf.writestr(name, content)
    return path


def _meta_csv(**pairs: object) -> str:
    lines = ["key,value"]
    lines += [f"{k},{v}" for k, v in pairs.items()]
    return "\n".join(lines) + "\n"


def _service(tmp: Path, *, ttl_sec: float = 900.0) -> OfflineImportService:
    return OfflineImportService(CaseService(tmp / "cases.db"), ttl_sec=ttl_sec)


def _bkp_demo() -> str:
    """最小可运行的合成 `.bkp`:一条流股 + 一台设备 + 两条连接 + 正常 RUNSTATUS。"""
    return (
        "\n".join(
            [
                'MM "36.0" FLAVOR "ASPEN"',
                "DSET COMPONENTS",
                '  COMP "WATER" CAS "7732-18-5" DBNAME "WATER"',
                '  COMP "METHANOL" CAS "67-56-1" DBNAME "METHANOL"',
                'DSET STREAM MATERIAL "FEED"',
                "  TEMP 25.D0 <1>",
                "  PRES 1.01325 <2>",
                "  MASS 1000.0 <3>",
                "  MOLE 55.5 <4>",
                "  VFRAC 0.D0 <5>",
                "  ENTH 104.8 <7>",
                '  COMP "WATER" 0.8 <5>',
                '  COMP "METHANOL" 0.2 <5>',
                'DSET STREAM MATERIAL "DIST"',
                "  TEMP 78.3 <1>",
                "  PRES 1.0 <2>",
                "  MASS 600.0 <3>",
                "  VFRAC 1.D0 <5>",
                'DSET BLOCK HEATER "H1"',
                "  STATUS 0",
                '  MESSAGE "Completed"',
                "  DUTY 120.5 <9>",
                "  TOUT 65.0 <1>",
                "DSET FLOWSHEET CONNECTIONS",
                '  CONN "H1" IN "FEED"',
                '  CONN "H1" OUT "DIST"',
                "DSET RUNSTATUS RUNID",
                '  RUNID "R-1"',
                '  ITDATE "2026-12-25"',
                '  USER "tester"',
                '  VERNO "V15"',
                "  RSTAT 0",
                "  CVSTAT 0",
                "  CSSTAT 0",
                "  UOSSTAT 0",
                "  PPSTAT 0",
                "  SENSSTAT 0",
                "  ITSTAT 1",
                "  PER_ERROR 0",
            ]
        )
        + "\n"
    )


# ---------------------------------------------------------------- .bkp 适配器


def test_bkp_gates() -> None:
    tmp = scratch_dir("bkp-gates")
    svc = _service(tmp)

    empty = _write(tmp / "empty.bkp", b"")
    exc = _raises(ServiceError, svc.preview, empty)
    check("bkp 硬闸:0 字节文件 422", exc.status == 422 and "为空" in exc.message, exc.message)
    check("bkp 探测:空文件仍交给 read 报错", AspenBkpSourceAdapter().supports(empty))

    header_only = _write(tmp / "header.bkp", 'MM "36.0" FLAVOR "ASPEN"\nASPEN VER "15"\n')
    exc = _raises(ServiceError, svc.preview, header_only)
    check(
        "bkp 硬闸:只有 MM 头无结果段 422",
        exc.status == 422 and "DSET STREAM" in exc.message,
        exc.message,
    )

    only_stream = _write(
        tmp / "only_stream.bkp",
        'DSET STREAM MATERIAL "S1"\n  TEMP 25 <1>\n  PRES 1 <2>\n  MASS 1 <3>\n',
    )
    exc = _raises(ServiceError, svc.preview, only_stream)
    check("bkp 硬闸:有 STREAM 无 BLOCK 也 422", exc.status == 422, exc.message)

    binary = _write(tmp / "fake.bkp", b"\x00\x01\x02PK\x03\x04binary-junk")
    check("bkp 探测:二进制改后缀被拒", not AspenBkpSourceAdapter().supports(binary))
    exc = _raises(ServiceError, svc.preview, binary)
    check(
        "bkp 硬闸:伪扩展名 415 source_unsupported",
        exc.status == 415 and exc.code == ErrorCode.SOURCE_UNSUPPORTED,
        f"{exc.status} {exc.message}",
    )
    check(
        "bkp 探测:非 .bkp 直接 False",
        not AspenBkpSourceAdapter().supports(_write(tmp / "x.txt", _bkp_demo())),
    )
    _raises(ServiceError, svc.preview, tmp / "missing.bkp")


def test_bkp_parse_synthetic() -> None:
    tmp = scratch_dir("bkp-parse")
    lines = [
        '  MM "36.0" FLAVOR "ASPEN"',
        "  DSET COMPONENTS",
        '    COMP "WATER" CAS "7732-18-5" DBNAME "WATER"',
        '  DSET STREAM MATERIAL "S1"',
        "    TEMP 300.0D0 <14>",  # k → 26.85 ℃
        "    PRES 0.5 <16>",  # mpa → 5.0 bar
        "    MASS 2.0 <15>",  # kg/s → 7200 kg/h
        "    VFRAC 0.D0 <5>",
        "    ENTH * <7>",  # 溢出 → None
        '  DSET STREAM MATERIAL "S2"',
        "    TEMP 40.0 <1>",
        "    PRES 1.2 <99>",  # 未知标签 → None + gap
        "    MASS 500.0 <1>",  # 标签单位 c 不匹配 kg/h → None + gap
        "    MOLE 12.5 <4>",
        "    VFRAC 0.0 <5>",
        '  DSET BLOCK HEATER "H1"',
        "    STATUS 0",
        '    MESSAGE "Completed"',
        "    DUTY 120.5 <9>",
        "    TOUT 65.0 <1>",
        "    PEFF 80 <13>",  # pct → 0.8
    ]
    # 前段用 CRLF 换行,后段用 LF:两种换行都要吃
    text = "\r\n".join(lines[:10]) + "\n" + "\n".join(lines[10:]) + "\n"
    path = _write(tmp / "mixed.bkp", text.encode("utf-8"))

    adapter = AspenBkpSourceAdapter()
    check("bkp 探测:合成文本可识别", adapter.supports(path))
    bundle = adapter.read(path)
    streams = {s["name"]: s for s in bundle.snapshot["streams"]}
    s1, s2 = streams["S1"], streams["S2"]
    check_close("bkp 换算:K→℃ 精确", s1["temperature_c"], 26.85, 1e-9)
    check_close("bkp 换算:MPa→bar 精确", s1["pressure_bar"], 5.0, 1e-9)
    check_close("bkp 换算:kg/s→kg/h 精确", s1["mass_flow_kgh"], 7200.0, 1e-9)
    check_eq("bkp 溢出数值落 None 不转 0", s1["enthalpy_kjkg"], None)
    check_eq("bkp 未知标签不猜单位", s2["pressure_bar"], None)
    check_eq("bkp 单位不匹配不硬套", s2["mass_flow_kgh"], None)
    check_close("bkp 无换算字段原样保留", s2["mole_flow_kmolh"], 12.5, 1e-9)
    block = bundle.snapshot["blocks"][0]
    check_close("bkp 设备功率/效率换算", block["pump_eff"], 0.8, 1e-9)
    check_close("bkp 设备热负荷", block["duty_kw"], 120.5, 1e-9)
    gap_codes = [g.get("code") for g in bundle.source.gaps]
    check(
        "bkp 缺口:溢出/未知标签/单位不匹配都有记录",
        {"overflow_value", "unit_tag_unknown", "unit_mismatch"} <= set(gap_codes),
        str(gap_codes),
    )
    check_eq("bkp parser_version 取版本号", bundle.source.parser_version, __version__)
    check("bkp 来源类别正确", bundle.source.kind == SourceKind.ASPEN_BKP)
    check(
        "bkp 未声明单位字典状态",
        bundle.source.extra.get("unit_dict_status") == "synthetic_unverified",
    )


def test_bkp_convergence() -> None:
    tmp = scratch_dir("bkp-conv")
    svc = _service(tmp)
    good = _write(tmp / "good.bkp", _bkp_demo())
    pv = svc.preview(good)
    check_eq("bkp 收敛:正常状态码判 ok", pv.convergence["severity"], "ok")
    check("bkp 收敛:正常状态码 converged=True", pv.convergence["converged"] is True)
    check_eq("bkp 连接:两条连接解析成功", pv.counts["connections"], 2)
    check_eq("bkp 组分:两条流股组成行", pv.counts["stream_components"], 2)

    # 去掉 RUNSTATUS 段:不能给绿勾,必须降级 warning 并带原因
    no_run = _write(
        tmp / "no_run.bkp",
        "\n".join(
            [
                'MM "36.0" FLAVOR "ASPEN"',
                'DSET STREAM MATERIAL "S1"',
                "  TEMP 25.D0 <1>",
                "  PRES 1.0 <2>",
                "  MASS 100 <3>",
                'DSET BLOCK HEATER "H1"',
                "  STATUS 0",
            ]
        ),
    )
    pv2 = svc.preview(no_run)
    check_eq("bkp 无 RUNSTATUS:severity=warning", pv2.convergence["severity"], "warning")
    check(
        "bkp 无 RUNSTATUS:带未经运行状态确认的 reason",
        any("未读到完整运行状态码" in r for r in pv2.convergence["reasons"]),
        str(pv2.convergence),
    )

    # 有结果段但流股物理量全空 → mark_empty → empty
    all_null = _write(
        tmp / "all_null.bkp",
        "\n".join(
            [
                'MM "36.0" FLAVOR "ASPEN"',
                'DSET STREAM MATERIAL "S1"',
                "  TEMP * <1>",
                "  PRES * <2>",
                "  MASS * <3>",
                'DSET BLOCK HEATER "H1"',
                "  STATUS 0",
            ]
        ),
    )
    pv3 = svc.preview(all_null)
    check_eq("bkp 空壳:全空物理量判 empty", pv3.convergence["severity"], "empty")
    check("bkp 空壳:converged=False", pv3.convergence["converged"] is False)
    check(
        "bkp 空壳:reasons 说明模型没有结果",
        any("模型没有结果" in r for r in pv3.convergence["reasons"]),
        str(pv3.convergence["reasons"]),
    )
    check_eq("bkp 空壳:全溢出字段为 None 不补 0", pv3.counts["streams"], 1)


# ---------------------------------------------------------------- 模板:CSV 基础


def test_template_csv_basic_and_encoding() -> None:
    tmp = scratch_dir("tpl-csv")
    svc = _service(tmp)
    body = (
        "# case_name: 合成吸收塔\n"
        "# model_name: synth-tpl\n"
        "name,temperature_c,pressure_bar,mass_flow_kgh\n"
        "S1,40,1.2,1000\n"
        "S2,88,1.05,800\n"
    )
    bom = _write(tmp / "bom.csv", b"\xef\xbb\xbf" + body.encode("utf-8"))
    plain = _write(tmp / "plain.csv", body.encode("utf-8"))
    crlf = _write(tmp / "crlf.csv", body.replace("\n", "\r\n").encode("utf-8"))
    gb = _write(
        tmp / "gb.csv",
        "# case_name: 合成中文\n"
        "name,temperature_c,pressure_bar,mass_flow_kgh\n"
        "进料1,40,1.2,1000\n".encode("gb18030"),
    )
    for label, p in (("UTF-8 BOM", bom), ("无 BOM", plain), ("CRLF", crlf)):
        pv = svc.preview(p)
        check(
            f"CSV 基础:{label} 可解析",
            pv.counts["streams"] == 2 and pv.source_kind == "csv_template",
            f"{pv.counts} {pv.source_kind}",
        )
        check_eq(f"CSV 基础:{label} 不带编码告警", pv.warnings, [])
    pv_gb = svc.preview(gb)
    check(
        "CSV 编码:GB18030 中文正常且带告警",
        any("GB18030" in w for w in pv_gb.warnings),
        str(pv_gb.warnings),
    )
    out = svc.commit(gb, pv_gb.preview_id)
    rows = CaseService(tmp / "cases.db").get_streams(out["case_id"])
    check_eq("CSV 编码:GB18030 流股名解码正确", rows[0]["name"], "进料1")

    bad_bytes = _write(
        tmp / "bad.csv",
        b"name,temperature_c,pressure_bar,mass_flow_kgh\nS1,\xff\xfe,1,1\n",
    )
    exc = _raises(ServiceError, svc.preview, bad_bytes)
    check(
        "CSV 编码:坏字节 422 source_invalid",
        exc.status == 422 and exc.code == ErrorCode.SOURCE_INVALID,
        f"{exc.status} {exc.code} {exc.message}",
    )
    missing_col = _write(tmp / "missing.csv", "name,temperature_c\nS1,20\n")
    exc = _raises(ServiceError, svc.preview, missing_col)
    check("CSV 基础:缺必填列 422", "缺少必填列" in exc.message, exc.message)


def test_template_column_alias_conflict() -> None:
    tmp = scratch_dir("tpl-cols")
    svc = _service(tmp)
    both = _write(
        tmp / "both.csv",
        "name,temperature_c,pressure_bar,pressure_mpa,mass_flow_kgh\nS1,40,1.2,0.12,1000\n",
    )
    exc = _raises(ServiceError, svc.preview, both)
    check("列冲突:pressure_bar 与 pressure_mpa 并存 422", exc.status == 422, exc.message)

    alias = _write(
        tmp / "alias.csv",
        "name,temperature_k,pressure_mpa,mass_flow_kgs,mole_flow_kmolh,vap_frac\n"
        "S1,300,1.0,2.0,55.5,0\n",
    )
    pv = svc.preview(alias)
    check(
        "列别名:换算提示写入 warnings",
        any("换算" in w for w in pv.warnings),
        str(pv.warnings),
    )
    bundle = default_source_registry().adapter(SourceKind.CSV_TEMPLATE).read(alias)
    s = bundle.snapshot["streams"][0]
    check_close("列别名:K→℃", s["temperature_c"], 26.85, 1e-9)
    check_close("列别名:MPa→bar", s["pressure_bar"], 10.0, 1e-9)
    check_close("列别名:kg/s→kg/h", s["mass_flow_kgh"], 7200.0, 1e-9)

    dup = _write(
        tmp / "dup.csv",
        "name,name,temperature_c,pressure_bar,mass_flow_kgh\nS1,S1,40,1.2,1000\n",
    )
    exc = _raises(ServiceError, svc.preview, dup)
    check("列冲突:重复列名 422", "重复列名" in exc.message, exc.message)

    unknown = _write(
        tmp / "unknown.csv",
        "name,temperature_c,pressure_bar,mass_flow_kgh,mystery_col,another\nS1,40,1.2,1000,x,y\n",
    )
    pv = svc.preview(unknown)
    check(
        "未知列:记 warning 并忽略",
        any("忽略未知列" in w and "mystery_col" in w for w in pv.warnings),
        str(pv.warnings),
    )


def test_template_no_fill_zero() -> None:
    tmp = scratch_dir("tpl-none")
    svc = _service(tmp)
    path = _write(
        tmp / "missing_values.csv",
        "name,temperature_c,pressure_bar,mass_flow_kgh,mole_flow_kmolh\n"
        "S1,,N/A,0,--\n"
        "S2,--,1.0,100,5\n",
    )
    pv = svc.preview(path)
    out = svc.commit(path, pv.preview_id)
    rows = {r["name"]: r for r in CaseService(tmp / "cases.db").get_streams(out["case_id"])}
    check_eq("不补 0:空单元格落库 None", rows["S1"]["temperature_c"], None)
    check_eq("不补 0:N/A 落库 None", rows["S1"]["pressure_bar"], None)
    check_eq("不补 0:-- 落库 None", rows["S1"]["mole_flow_kmolh"], None)
    check_eq("不补 0:真实填 0 仍是 0.0", float(rows["S1"]["mass_flow_kgh"]), 0.0)
    check_eq("不补 0:占位符列同样 None", rows["S2"]["temperature_c"], None)
    source = CaseService(tmp / "cases.db").case_source(out["case_id"])
    check(
        "不补 0:真实 0 不记入缺失 gap",
        not any("mass_flow" in json.dumps(g) for g in source["gaps"]),
        str(source["gaps"]),
    )


def test_template_validation_errors() -> None:
    tmp = scratch_dir("tpl-val")
    svc = _service(tmp)

    vap = _write(
        tmp / "vap.csv",
        "name,temperature_c,pressure_bar,mass_flow_kgh,vap_frac\nS1,40,1.2,1000,85\n",
    )
    exc = _raises(ServiceError, svc.preview, vap)
    check(
        "范围校验:vap_frac=85 提示 0–1 小数",
        exc.status == 422 and "0–1" in exc.message,
        exc.message,
    )

    bad_num = _write(
        tmp / "badnum.csv",
        "name,temperature_c,pressure_bar,mass_flow_kgh\nS1,40,abc,1000\n",
    )
    exc = _raises(ServiceError, svc.preview, bad_num)
    check(
        "数值校验:非数字报行号与列名",
        "streams 第 2 行" in exc.message and "pressure_bar" in exc.message,
        exc.message,
    )
    nan = _write(
        tmp / "nan.csv",
        "name,temperature_c,pressure_bar,mass_flow_kgh\nS1,40,NaN,1000\n",
    )
    exc = _raises(ServiceError, svc.preview, nan)
    check("数值校验:NaN 拒绝入库", "有限数值" in exc.message, exc.message)

    def zip_comp(rows: str) -> Path:
        return _zip(
            tmp / f"comp_{abs(hash(rows)) % 100000}.zip",
            {
                "meta.csv": _meta_csv(template_version=TEMPLATE_VERSION, case_name="合成组成"),
                "streams.csv": (
                    "name,temperature_c,pressure_bar,mass_flow_kgh,vap_frac\nS1,40,1.2,1000,0.5\n"
                ),
                "stream_comp.csv": rows,
            },
        )

    bad_x = zip_comp("stream,component,x_liq\nS1,WATER,1.2\n")
    exc = _raises(ServiceError, svc.preview, bad_x)
    check("组成校验:x_liq 越界 422", "超出 0–1" in exc.message, exc.message)

    big_sum = zip_comp("stream,component,mole_frac\nS1,WATER,0.3\nS1,METHANOL,0.2\n")
    exc = _raises(ServiceError, svc.preview, big_sum)
    check("组成校验:分率之和严重偏离 422", "之和" in exc.message, exc.message)

    off = zip_comp("stream,component,mole_frac\nS1,WATER,0.45\nS1,METHANOL,0.45\n")
    pv = svc.preview(off)
    check(
        "组成校验:轻微偏离记 warning",
        any("与 1 偏差" in w for w in pv.warnings),
        str(pv.warnings),
    )
    check(
        "组成校验:轻微偏离记 gap composition_sum_off",
        any(g.get("code") == "composition_sum_off" for g in pv.source["gaps"]),
        str(pv.source["gaps"]),
    )


def test_template_phase_mapping() -> None:
    tmp = scratch_dir("tpl-phase")
    path = _zip(
        tmp / "phase.zip",
        {
            "meta.csv": _meta_csv(
                template_version=TEMPLATE_VERSION,
                case_name="合成相态",
                convergence_status="converged",
            ),
            "streams.csv": (
                "name,temperature_c,pressure_bar,mass_flow_kgh,vap_frac\n"
                "S1,50,1.0,100,\n"
                "S2,40,1.0,100,0\n"
                "S3,80,1.0,100,1\n"
            ),
            "stream_comp.csv": (
                "stream,component,mole_frac\n"
                "S1,WATER,0.6\n"
                "S1,METHANOL,0.4\n"
                "S2,WATER,1.0\n"
                "S3,WATER,0.7\n"
                "S3,METHANOL,0.3\n"
            ),
        },
    )
    bundle = default_source_registry().adapter(SourceKind.CSV_TEMPLATE).read(path)
    streams = {s["name"]: s for s in bundle.snapshot["streams"]}
    s1, s2, s3 = streams["S1"], streams["S2"], streams["S3"]

    from app.design.stream_table import _mole_fraction

    w1 = s1["composition"][0]
    check(
        "相态映射:无 vap_frac 时 x=y=mole_frac",
        w1["x_liq"] == 0.6 and w1["y_vap"] == 0.6,
        str(w1),
    )
    gaps = list(bundle.source.gaps)
    check(
        "相态映射:记 phase_split_missing 缺口",
        any(g.get("code") == "phase_split_missing" and g.get("stream") == "S1" for g in gaps),
        str(gaps),
    )
    for beta in (0.0, 0.2, 0.5, 0.8, 1.0):
        check_close(
            f"相态映射:任意 β={beta} 的 _mole_fraction 仍等于 mole_frac",
            _mole_fraction(w1, beta),
            0.6,
            1e-9,
        )
    check(
        "相态映射:纯液只填 x_liq 不伪造 y_vap",
        s2["composition"][0]["x_liq"] == 1.0 and s2["composition"][0]["y_vap"] is None,
        str(s2["composition"][0]),
    )
    check(
        "相态映射:纯气只填 y_vap 不伪造 x_liq",
        s3["composition"][0]["y_vap"] == 0.7 and s3["composition"][0]["x_liq"] is None,
        str(s3["composition"][0]),
    )

    # 同时给 x_liq/y_vap 与 mole_frac:以分相组成为准,不覆盖成 mole_frac
    path2 = _zip(
        tmp / "phase2.zip",
        {
            "meta.csv": _meta_csv(template_version=TEMPLATE_VERSION, case_name="合成分相优先"),
            "streams.csv": (
                "name,temperature_c,pressure_bar,mass_flow_kgh,vap_frac\nS1,50,1.0,100,0.5\n"
            ),
            "stream_comp.csv": (
                "stream,component,mole_frac,x_liq,y_vap\n"
                "S1,WATER,0.5,0.8,0.2\n"
                "S1,METHANOL,0.5,0.2,0.8\n"
            ),
        },
    )
    b2 = default_source_registry().adapter(SourceKind.CSV_TEMPLATE).read(path2)
    c1 = next(c for c in b2.snapshot["streams"][0]["composition"] if c["component"] == "WATER")
    check(
        "相态映射:x_liq/y_vap 优先且不伪造",
        c1["x_liq"] == 0.8 and c1["y_vap"] == 0.2,
        str(c1),
    )
    check(
        "相态映射:混用 mole_frac 记 warning",
        any("以分相组成为准" in w for w in b2.source.warnings),
        str(b2.source.warnings),
    )


def test_template_zip_and_security() -> None:
    tmp = scratch_dir("tpl-zip")
    svc = _service(tmp)
    good = _zip(
        tmp / "full.zip",
        {
            "meta.csv": _meta_csv(
                template_version=TEMPLATE_VERSION,
                case_name="合成全表",
                model_name="synth-full",
                convergence_status="converged",
                notes="仅用于测试",
            ),
            "streams.csv": (
                "name,temperature_c,pressure_bar,mass_flow_kgh,vap_frac\n"
                "S1,40,1.2,1000,0\nS2,88,1.05,800,1\n"
            ),
            "blocks.csv": "name,type,status,duty_kw\nH1,heater,0,120.5\n",
            "connections.csv": "block,direction,stream\nH1,in,S1\nH1,出口,S2\n",
            "components.csv": "component,cas,dbname\nWATER,7732-18-5,WATER\n",
            "stream_comp.csv": "stream,component,mole_frac\nS1,WATER,1.0\n",
            "readme.csv": "note\nignored\n",
        },
    )
    pv = svc.preview(good)
    check_eq("zip:流股 2 条", pv.counts["streams"], 2)
    check_eq("zip:设备 1 台", pv.counts["blocks"], 1)
    check_eq("zip:连接 2 条", pv.counts["connections"], 2)
    check_eq("zip:组分 1 个", pv.counts["components"], 1)
    check(
        "zip:声明已收敛映射为 warning 且 converged=True",
        pv.convergence["severity"] == "warning" and pv.convergence["converged"] is True,
        str(pv.convergence),
    )
    check(
        "zip:未知成员记 warning",
        any("忽略未知成员" in w for w in pv.warnings),
        str(pv.warnings),
    )
    out = svc.commit(good, pv.preview_id)
    cs = CaseService(tmp / "cases.db")
    conns = cs.get_connections(out["case_id"])
    check(
        "zip:中文方向归一为 in/out",
        [(c["direction"], c["stream"]) for c in conns] == [("in", "S1"), ("out", "S2")],
        str(conns),
    )
    src = cs.case_source(out["case_id"])
    check_eq("zip:notes 写入 source.extra", src["extra"].get("notes"), "仅用于测试")

    missing = _zip(
        tmp / "missing.zip",
        {"meta.csv": _meta_csv(template_version=1, case_name="x")},
    )
    exc = _raises(ServiceError, svc.preview, missing)
    check("zip:缺 streams.csv 422", "缺少必需成员" in exc.message, exc.message)

    evil = _zip(
        tmp / "evil.zip",
        {
            "meta.csv": _meta_csv(template_version=1, case_name="x"),
            "streams.csv": ("name,temperature_c,pressure_bar,mass_flow_kgh\nS1,40,1.2,1000\n"),
            "../evil.csv": "a,b\n1,2\n",
        },
    )
    exc = _raises(ServiceError, svc.preview, evil)
    check("zip:路径穿越成员 422", "路径穿越" in exc.message, exc.message)

    too_many = {f"m{i}.csv": "a\n1\n" for i in range(21)}
    too_many.update(
        {
            "meta.csv": _meta_csv(template_version=1, case_name="x"),
            "streams.csv": ("name,temperature_c,pressure_bar,mass_flow_kgh\nS1,40,1.2,1000\n"),
        }
    )
    exc = _raises(ServiceError, svc.preview, _zip(tmp / "many.zip", too_many))
    check("zip:成员数超限 422", "成员数超过上限" in exc.message, exc.message)

    bomb = tmp / "bomb.zip"
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("meta.csv", _meta_csv(template_version=1, case_name="x"))
        zf.writestr("streams.csv", b"\0" * (50 * 1024 * 1024 + 1))
    exc = _raises(ServiceError, svc.preview, bomb)
    check("zip:解压后总大小超限 422", "总大小" in exc.message, exc.message)


def test_template_xlsx() -> None:
    tmp = scratch_dir("tpl-xlsx")
    svc = _service(tmp)
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "meta"
    ws.append(["key", "value"])
    ws.append(["template_version", TEMPLATE_VERSION])
    ws.append(["case_name", "合成Excel"])
    ws.append(["convergence_status", "unconverged"])
    st = wb.create_sheet("streams")
    st.append(["name", "temperature_c", "pressure_bar", "mass_flow_kgh"])
    st.append(["S1", 25, "=1+1", 1000])
    st.append([None, None, None, None])
    st.append(["S2", 80, 1.0, 500])
    bd = wb.create_sheet("blocks")
    bd.append(["name", "type", "status"])
    bd.append(["H1", "heater", 2])
    path = tmp / "book.xlsx"
    wb.save(path)

    check("xlsx 探测:OpenXML 工作簿可识别", XlsxTemplateSourceAdapter().supports(path))
    pv = svc.preview(path)
    check_eq("xlsx:来源类别 xlsx_template", pv.source_kind, "xlsx_template")
    check_eq("xlsx:空行跳过剩 2 条流股", pv.counts["streams"], 2)
    check_eq("xlsx:未声明收敛映射 error", pv.convergence["severity"], "error")
    check("xlsx:未声明收敛 converged=False", pv.convergence["converged"] is False)
    check(
        "xlsx:无缓存公式记 warning",
        any("无缓存计算值" in w for w in pv.warnings),
        str(pv.warnings),
    )
    bundle = default_source_registry().adapter(SourceKind.XLSX_TEMPLATE).read(path)
    s1 = bundle.snapshot["streams"][0]
    check_eq("xlsx:公式单元格按空值处理为 None", s1["pressure_bar"], None)
    out = svc.commit(path, pv.preview_id)
    row = CaseService(tmp / "cases.db").require_case(out["case_id"])
    check_eq("xlsx:落库 source_kind 正确", row["source_kind"], "xlsx_template")
    check_eq(
        "xlsx:库内设备状态读回",
        CaseService(tmp / "cases.db").get_blocks(out["case_id"])[0]["status"],
        2,
    )

    fake = _write(tmp / "fake.xlsx", b"not a zip at all")
    check("xlsx 探测:非 zip 改后缀不识别", not XlsxTemplateSourceAdapter().supports(fake))
    exc = _raises(ServiceError, svc.preview, fake)
    check(
        "xlsx:伪扩展名 415",
        exc.status == 415 and exc.code == ErrorCode.SOURCE_UNSUPPORTED,
        f"{exc.status} {exc.code}",
    )


# ---------------------------------------------------------------- 预览-确认 / 入库


def test_import_service_preview_commit() -> None:
    tmp = scratch_dir("import-svc")
    svc = _service(tmp)
    bkp = _write(tmp / "demo.bkp", _bkp_demo())
    pv = svc.preview(bkp)
    check("预览:preview_id 非空", bool(pv.preview_id))
    check_eq("预览:sha256 长度 64", len(pv.file_sha256), 64)
    check_eq("预览:不写库(工况数 0)", CaseService(tmp / "cases.db").list_cases(), [])
    out = svc.commit(bkp, pv.preview_id)
    cs = CaseService(tmp / "cases.db")
    check_eq("确认入库:库内 1 条工况", len(cs.list_cases()), 1)
    check_eq("确认入库:来源类别 aspen_bkp", out["source_kind"], "aspen_bkp")
    check_eq("确认入库:stream_count", out["stream_count"], 2)
    check_eq("确认入库:block_count", out["block_count"], 1)
    detail = cs.case_detail(out["case_id"])
    check_eq("确认入库:model_path 为空串(离线无模型文件)", detail["model_path"], "")
    streams = {s["name"]: s for s in cs.get_streams(out["case_id"])}
    check_close("确认入库:流股温度读回", streams["FEED"]["temperature_c"], 25.0, 1e-9)
    check_close("确认入库:流股压力读回", streams["FEED"]["pressure_bar"], 1.01325, 1e-9)
    blocks = cs.get_blocks(out["case_id"])
    check_eq("确认入库:设备类型", blocks[0]["type"], "HEATER")
    src = cs.case_source(out["case_id"])
    check(
        "确认入库:SourceInfo 完整带 topology_hash 与导入时间",
        src["kind"] == "aspen_bkp"
        and src["parser_version"] == __version__
        and src["extra"].get("topology_hash")
        and src["imported_at"],
        str(src),
    )
    bundle = default_source_registry().adapter(SourceKind.ASPEN_BKP).read(bkp)
    check_eq(
        "确认入库:topology_hash 与快照计算一致",
        src["extra"]["topology_hash"],
        topology_hash(bundle.snapshot),
    )

    # 同拓扑但来源不同(CSV 模板) → 预览给出可继承提示,但不静默继承
    csv_zip = _zip(
        tmp / "same_topo.zip",
        {
            "meta.csv": _meta_csv(template_version=1, case_name="同拓扑模板"),
            "components.csv": (
                "component,cas,dbname\nWATER,7732-18-5,WATER\nMETHANOL,67-56-1,METHANOL\n"
            ),
            "streams.csv": (
                "name,temperature_c,pressure_bar,mass_flow_kgh,vap_frac\n"
                "FEED,25,1.01325,1000,0\nDIST,78.3,1.0,600,1\n"
            ),
            "blocks.csv": "name,type,status\nH1,heater,0\n",
        },
    )
    pv2 = svc.preview(csv_zip)
    check(
        "预览:同拓扑不同来源给出 suggested_inherit_from",
        any(s.get("case_id") == out["case_id"] for s in pv2.suggested_inherit_from),
        str(pv2.suggested_inherit_from),
    )

    # 继承 p_v 开关: options.extra.inherit_pv=False 时 commit 不继承
    pv3 = svc.preview(bkp, SnapshotReadOptions(extra={"inherit_pv": False}))
    out3 = svc.commit(bkp, pv3.preview_id, inherit_pv=False)
    check("预览:inherit_pv=False 仍可入库", out3["ok"] is True)


def test_import_toctou_expiry_tamper() -> None:
    tmp = scratch_dir("import-toctou")
    svc = _service(tmp)
    path = _write(
        tmp / "streams.csv",
        "name,temperature_c,pressure_bar,mass_flow_kgh\nS1,40,1.2,1000\n",
    )
    pv = svc.preview(path)
    _write(path, "name,temperature_c,pressure_bar,mass_flow_kgh\nS1,41,1.2,1000\n")
    exc = _raises(ServiceError, svc.commit, path, pv.preview_id)
    check(
        "TOCTOU:预览后改一字节 → 409 conflict",
        exc.status == 409 and exc.code == ErrorCode.CONFLICT and "已被修改" in exc.message,
        f"{exc.status} {exc.code} {exc.message}",
    )
    check_eq("TOCTOU:冲突时不新增工况", CaseService(tmp / "cases.db").list_cases(), [])

    # 过期收据
    short = _service(tmp, ttl_sec=-1.0)
    pv_exp = short.preview(path)
    exc = _raises(ServiceError, short.commit, path, pv_exp.preview_id)
    check(
        "有效期:过期 preview_id 被拒 409",
        exc.status == 409 and "过期" in exc.message,
        f"{exc.status} {exc.message}",
    )

    # 篡改签名 / 未知 id
    pv2 = svc.preview(path)
    head, _, sig = pv2.preview_id.partition(".")
    tampered = head + "." + ("0" if sig[0] != "0" else "1") + sig[1:]
    exc = _raises(ServiceError, svc.commit, path, tampered)
    check("防篡改:改动签名 → 409 或重新预览", exc.status == 409, exc.message)
    exc = _raises(ServiceError, svc.commit, path, "12345.deadbeef")
    check("防篡改:未知 preview_id 被拒 409", exc.status == 409, exc.message)

    # 正常提交后收据作废(一次性)
    out = svc.commit(path, pv2.preview_id)
    check("确认:正常提交成功", out["ok"] is True and out["case_id"] >= 1)
    exc = _raises(ServiceError, svc.commit, path, pv2.preview_id)
    check("防重放:已用过的 preview_id 再次提交被拒", exc.status == 409, exc.message)

    # 文件被删 → 409 请重新预览
    pv3 = svc.preview(path)
    path.unlink()
    exc = _raises(ServiceError, svc.commit, path, pv3.preview_id)
    check("TOCTOU:预览后文件被删 → 409", exc.status == 409, exc.message)


def test_import_rollback_and_source_persistence() -> None:
    tmp = scratch_dir("import-tx")
    svc = _service(tmp)
    path = _write(
        tmp / "streams.csv",
        "name,temperature_c,pressure_bar,mass_flow_kgh\nS1,40,1.2,1000\nS2,80,1.0,800\n",
    )
    db_path = tmp / "cases.db"
    from app.store import db as db_mod
    from app.store.db import writer

    def boom(*_args, **_kwargs):
        raise sqlite3.IntegrityError("simulated failure at connections stage")

    pv = svc.preview(path)
    with mock.patch.object(writer, "_insert_connections", side_effect=boom):
        _raises(sqlite3.IntegrityError, svc.commit, path, pv.preview_id)
    cs = CaseService(db_path)
    check_eq("事务回滚:cases 表无残留", cs.list_cases(), [])
    conn = db_mod.open_db(str(db_path))
    try:
        for table in ("cases", "streams", "blocks", "connections"):
            count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            check_eq(f"事务回滚:{table} 表无残留", count, 0)
    finally:
        conn.close()
    # 正常入库后,新 CaseService 实例仍能读到完整来源信息
    pv2 = svc.preview(path)
    out = svc.commit(path, pv2.preview_id)
    reopened = CaseService(db_path)
    row = reopened.require_case(out["case_id"])
    check_eq("来源:cases.source_kind 列落 csv_template", row["source_kind"], "csv_template")
    src = reopened.case_source(out["case_id"])
    check(
        "来源:重新打开库后 SourceInfo 完整",
        src["kind"] == "csv_template"
        and src["parser_version"] == __version__
        and src["sha256"] == pv2.file_sha256
        and src["imported_at"],
        str(src),
    )
    # 老库(无 source_json)回退 aspen_com
    sample = REPO_ROOT / "samples" / "case-23-error.db"
    legacy = tmp / "legacy.db"
    legacy.write_bytes(sample.read_bytes())
    cs_old = CaseService(legacy)
    old_id = cs_old.list_cases()[0]["id"]
    old_src = cs_old.case_source(old_id)
    check(
        "旧库兼容:无来源信息回退 aspen_com",
        old_src["kind"] == SourceKind.ASPEN_COM.value,
        str(old_src),
    )


# ---------------------------------------------------------------- HTTP 入口


def test_http_import_routes() -> None:
    from app.api import server as srv

    tmp = scratch_dir("http-import")
    db_path = tmp / "cases.db"
    handler_cls = type("ImportHandler", (srv.Handler,), {"db_path": str(db_path)})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def request(
        method: str,
        path: str,
        *,
        body=None,
        raw: bytes | None = None,
        headers: dict | None = None,
        client: bool = True,
    ):
        hdrs = dict(headers or {})
        if client:
            hdrs.setdefault("X-Casebook-Client", "1")
        data = raw
        if raw is None and body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(base + path, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            payload = exc.read().decode("utf-8", "replace")
            try:
                return exc.code, json.loads(payload)
            except ValueError:
                return exc.code, {"raw": payload}

    tmp_before = set(Path(tempfile.gettempdir()).glob("casebook-import-*"))
    try:
        csv_path = _write(
            tmp / "ok.csv",
            "# case_name: HTTP import\n"
            "name,temperature_c,pressure_bar,mass_flow_kgh\nS1,40,1.2,1000\n",
        )
        # 同源守卫:缺客户端标记 403
        st, _ = request("POST", "/api/import/preview", body={"path": str(csv_path)}, client=False)
        check_eq("HTTP 导入:缺 X-Casebook-Client 403", st, 403)

        # JSON 路径预览:200 不写库
        st, data = request("POST", "/api/import/preview", body={"path": str(csv_path)})
        check(
            "HTTP 导入:JSON 预览返回 ok 与 preview_id",
            st == 200 and data.get("ok") is True and data.get("preview_id"),
            f"{st} {str(data)[:120]}",
        )
        check(
            "HTTP 导入:预览不写库",
            CaseService(db_path).list_cases() == [],
        )

        # 原字节上传预览 + 确认(commit 重传同一份字节)
        up = csv_path.read_bytes()
        up_headers = {
            "Content-Type": "application/octet-stream",
            "X-Casebook-Filename": urllib.parse.quote("离线 导入.csv"),
        }
        st, pv = request("POST", "/api/import/preview", raw=up, headers=up_headers)
        check(
            "HTTP 导入:上传预览 200",
            st == 200 and pv.get("ok") is True and pv.get("source_kind") == "csv_template",
            f"{st} {str(pv)[:120]}",
        )
        check_eq("HTTP 导入:上传预览回显文件名", pv.get("upload_name"), "离线 导入.csv")
        st, out = request(
            "POST",
            "/api/import/commit",
            raw=up,
            headers={**up_headers, "X-Casebook-Preview-Id": pv["preview_id"]},
        )
        check(
            "HTTP 导入:上传确认入库 200",
            st == 200 and out.get("ok") is True and out.get("case_id"),
            f"{st} {str(out)[:120]}",
        )
        check_eq("HTTP 导入:入库后库内 1 条工况", len(CaseService(db_path).list_cases()), 1)

        # 上传后临时文件已清理
        tmp_after = set(Path(tempfile.gettempdir()).glob("casebook-import-*"))
        leftover = tmp_after - tmp_before
        check("HTTP 导入:临时文件请求结束即删除", not leftover, str(leftover))

        # 不支持的后缀 → 415 结构化错误包络
        st, err = request(
            "POST",
            "/api/import/preview",
            raw=b"MZ",
            headers={
                "Content-Type": "application/octet-stream",
                "X-Casebook-Filename": urllib.parse.quote("evil.exe"),
            },
        )
        check(
            "HTTP 导入:不支持后缀 415 + 错误包络",
            st == 415
            and err.get("ok") is False
            and err.get("error", {}).get("code") == "source_unsupported",
            f"{st} {err}",
        )

        # 0 字节上传 → 422 source_invalid
        st, err = request(
            "POST",
            "/api/import/preview",
            raw=b"",
            headers={
                "Content-Type": "application/octet-stream",
                "X-Casebook-Filename": urllib.parse.quote("empty.csv"),
                "Content-Length": "0",
            },
        )
        check(
            "HTTP 导入:0 字节上传 422",
            st == 422 and err.get("error", {}).get("code") == "source_invalid",
            f"{st} {err}",
        )

        # 预览后文件被改 → 409 conflict 包络
        pv_json = request("POST", "/api/import/preview", body={"path": str(csv_path)})[1]
        _write(
            csv_path,
            "name,temperature_c,pressure_bar,mass_flow_kgh\nS1,41,1.2,1000\n",
        )
        st, err = request(
            "POST",
            "/api/import/commit",
            body={"path": str(csv_path), "preview_id": pv_json["preview_id"]},
        )
        check(
            "HTTP 导入:预览后改文件 409 conflict 包络",
            st == 409 and err.get("error", {}).get("code") == "conflict",
            f"{st} {err}",
        )
        check_eq("HTTP 导入:冲突后仍只有 1 条工况", len(CaseService(db_path).list_cases()), 1)

        # 缺少 path → 400 validation_error
        st, err = request("POST", "/api/import/preview", body={})
        check(
            "HTTP 导入:缺少 path 400",
            st == 400 and err.get("error", {}).get("code") == "validation_error",
            f"{st} {err}",
        )

        # 超过 IMPORT_BODY_LIMIT → 413(只声明长度,不发 body)
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=15)
        try:
            conn.putrequest("POST", "/api/import/preview")
            conn.putheader("X-Casebook-Client", "1")
            conn.putheader("Content-Type", "application/octet-stream")
            conn.putheader("X-Casebook-Filename", "big.bkp")
            conn.putheader("Content-Length", str(srv.Handler.IMPORT_BODY_LIMIT + 1))
            conn.endheaders()
            st = conn.getresponse().status
        finally:
            conn.close()
        check_eq("HTTP 导入:超 IMPORT_BODY_LIMIT 回 413", st, 413)

        # commit 缺 preview_id → 400
        st, err = request("POST", "/api/import/commit", body={"path": str(csv_path)})
        check(
            "HTTP 导入:commit 缺 preview_id 400",
            st == 400 and err.get("error", {}).get("code") == "validation_error",
            f"{st} {err}",
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
        for leftover in set(Path(tempfile.gettempdir()).glob("casebook-import-*")) - tmp_before:
            try:
                leftover.unlink()
            except OSError:
                pass
