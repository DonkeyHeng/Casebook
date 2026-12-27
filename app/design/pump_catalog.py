"""厂商泵选型数据的解析、插值/规格匹配与工作点校核(纯函数,不碰库 / COM)。

支持两类用户自备数据(不随仓库分发商业型谱,避免授权与过期数据):
1. 通用单曲线 CSV(模板):按 `(型号, 转速)` 分组,至少 2 个不同流量点,分段线性插值且不外推;
   任一行非法整份拒绝(保持严格校验契约)。
2. 性能点表(如中联泵业官网选型表 CSV / XLSX,12 列含产品类型/系列/轴功率/电机功率):
   多数型号是「单点规格」(一个标称流量+扬程点,多级泵靠级数变扬程),少数型号有 2~3 个流量点。
   因此允许单点成组;缺型号/流量/扬程的脏行跳过并记 `skipped_count`,同组重复流量保留首条,
   NPSHᵣ ≤ 0 视为未提供(None,不拿 0 判汽蚀合格)。整批解析完成后由存储层单事务替换入库。

选型口径:
* 目标扬程 = 设计扬程 × (1 + head_margin),默认 0.10,连续值不取整;
* 多点规格在样本流量区间内插值(不外推);单点规格在标称流量的 `SINGLE_POINT_FLOW_WINDOW`
  窗口内做同档匹配(非插值),当需求流量高于标称点时因扬程可能下降而封顶 `reference`;
* 轴功率优先用厂商样本值,缺失再按 ρ·Q·H/(3.6e6·η) 估算;电机功率优先取厂商样本配套电机;
* `Q/Q_BEP ∈ [0.7, 1.2]` 与「扬程富余 >30% 偏节流」是工程筛选经验值,非标准原文。
  插值思路参考 pump_interpolator 与 AquaPump(本地可更新库+工作点匹配),不引 scipy/numpy。
"""

from __future__ import annotations

import base64
import csv
import io
import math

from app.design import pump as pump_rules

TEMPLATE_HEADERS = ("model_no", "rpm", "flow_m3h", "head_m", "eff", "npshr_m")
# 模板数据为虚构示例数值,仅演示格式,不可用于真实选型
TEMPLATE_CSV = (
    "model_no,rpm,flow_m3h,head_m,eff,npshr_m\n"
    "DEMO-A-50-200,2900,0,46,0,2.0\n"
    "DEMO-A-50-200,2900,25,42,0.68,2.8\n"
    "DEMO-A-50-200,2900,50,33,0.75,4.5\n"
    "DEMO-A-50-200,2900,70,20,0.66,7.2\n"
    "DEMO-B-80-160,1450,0,18,0,1.2\n"
    "DEMO-B-80-160,1450,30,16.5,0.66,1.6\n"
    "DEMO-B-80-160,1450,60,13,0.72,2.5\n"
    "DEMO-B-80-160,1450,85,8,0.65,4.2\n"
)

MAX_FILE_BYTES = 6 * 1024 * 1024
MAX_CSV_BYTES = 5 * 1024 * 1024
MAX_ROWS = 20000
MAX_CURVES = 20000
DEFAULT_HEAD_MARGIN = 0.10
PREFERRED_Q_RATIO = (0.7, 1.2)
PREFERRED_HEAD_RATIO_MAX = 1.30
# 单点规格允许的流量匹配窗口:工作流量 Q_d 落在标称点流量的 0.85~1.15 倍内才视为同档候选
SINGLE_POINT_FLOW_WINDOW = (0.85, 1.15)
SINGLE_POINT_TIGHT_RATIO = 0.05
STATE_RANK = {"ok": 0, "reference": 1, "fail": 2}
ZHONGLIAN_SOURCE_LABEL = "中联泵业官网"

_ALIASES = {
    "model_no": ("model_no", "model", "型号", "泵型号", "规格型号", "产品型号"),
    "rpm": ("rpm", "speed", "转速", "转速rpm", "转速 (r/min)", "转速(r/min)", "转速 (rpm)"),
    "flow_m3h": (
        "flow_m3h",
        "q_m3h",
        "flow",
        "q",
        "流量",
        "流量m3/h",
        "流量(m3/h)",
        "流量(m³/h)",
        "流量 (M³/h)",
        "流量 (m3/h)",
    ),
    "head_m": ("head_m", "h_m", "head", "h", "扬程", "扬程m", "扬程(m)", "扬程 (m)", "扬程(m)"),
    "eff": ("eff", "efficiency", "效率", "效率%", "效率(%)", "效率 (%)", "效率_pct"),
    "npshr_m": (
        "npshr_m",
        "npshr",
        "npshᵣm",
        "npshᵣ m",
        "必需汽蚀余量",
        "汽蚀余量",
        "汽蚀余量 (m)",
        "汽蚀余量(m)",
    ),
    "product_type": ("product_type", "产品类型", "泵类型"),
    "series": ("series", "产品系列", "系列", "所属系列"),
    "shaft_kw": ("shaft_kw", "轴功率", "轴功率 (kw)", "轴功率(kw)", "轴功率 (kW)"),
    "motor_kw": (
        "motor_kw",
        "电机功率",
        "配套电机",
        "电机功率 (kw)",
        "电机功率(kw)",
        "电机功率 (kW)",
    ),
    "source_url": ("source_url", "详情链接", "链接", "产品链接"),
}
_REQUIRED = ("model_no", "flow_m3h", "head_m")
_POINT_TABLE_MARKERS = {"product_type", "series", "motor_kw"}


def _norm_header(text) -> str:
    s = str(text or "").strip().lower().lstrip("\ufeff")
    return s.replace(" ", "").replace("³", "3").replace("（", "(").replace("）", ")")


def _header_lookup() -> dict[str, str]:
    out = {}
    for canon, names in _ALIASES.items():
        for n in names:
            key = _norm_header(n).replace("_", "")
            out[key] = canon
    return out


def _num(raw):
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) else None


def _is_zhonglian(name: str) -> bool:
    text = str(name or "")
    return "中联" in text or "zhonglian" in text.lower()


def _parse_rows(rows: list[list], strict_curve: bool, source_name: str = "") -> dict:
    """共享的表行解析核心;strict_curve=True 走严格单曲线规则,False 走性能点表容错规则。"""
    header_row = None
    data_start = 0
    for idx, row in enumerate(rows):
        if any(str(c).strip() for c in row):
            header_row = row
            data_start = idx + 1
            break
    if header_row is None:
        raise ValueError("选型表没有表头行")

    lookup = _header_lookup()
    col_map: dict[int, str] = {}
    seen_canon: set[str] = set()
    for idx, name in enumerate(header_row):
        canon = lookup.get(_norm_header(name).replace("_", ""))
        if canon:
            if canon in seen_canon:
                raise ValueError(f"表头重复映射到字段 {canon}")
            seen_canon.add(canon)
            col_map[idx] = canon
    missing_cols = [c for c in _REQUIRED if c not in seen_canon]
    if missing_cols:
        raise ValueError("选型表缺少必需列:" + "、".join(missing_cols))

    point_table = not strict_curve and bool(seen_canon & _POINT_TABLE_MARKERS)
    groups: dict[tuple[str, float | None], list[dict]] = {}
    meta_map: dict[tuple[str, float | None], dict] = {}
    row_flows: dict[tuple[str, float | None], set[float]] = {}
    errors: list[str] = []
    skip_reasons: dict[str, int] = {}
    skipped = 0
    data_rows = 0

    def skip(why: str):
        nonlocal skipped
        skipped += 1
        skip_reasons[why] = skip_reasons.get(why, 0) + 1

    for offset, raw_row in enumerate(rows[data_start:], start=data_start + 1):
        row = list(raw_row)
        if not any(str(c).strip() for c in row):
            continue
        data_rows += 1
        if data_rows > MAX_ROWS:
            raise ValueError(f"选型表超过 {MAX_ROWS} 行上限")
        vals = {
            canon: (str(row[idx]).strip() if idx < len(row) and row[idx] is not None else "")
            for idx, canon in col_map.items()
        }

        model = vals.get("model_no", "")
        q = _num(vals.get("flow_m3h", ""))
        h = _num(vals.get("head_m", ""))
        bad_row_reason = None
        msg = ""
        if not model or len(model) > 100:
            bad_row_reason = "型号为空或超 100 字"
            msg = f"第 {offset} 行:model_no(型号)为空或超 100 字"
        elif q is None or not (0 <= q <= 1e7):
            bad_row_reason = "流量缺失或非法"
            msg = f"第 {offset} 行({model}):流量 flow_m3h 须为 0~1e7 的有限数值"
        elif h is None or not (0 <= h <= 1e5):
            bad_row_reason = "扬程缺失或非法"
            msg = f"第 {offset} 行({model}):扬程 head_m 须为 0~1e5 的有限数值"
        if bad_row_reason:
            if point_table:
                skip(bad_row_reason)
                continue
            errors.append(msg)
            continue

        eff_raw = _num(vals.get("eff", "")) if vals.get("eff", "") != "" else None
        eff = None
        if eff_raw is not None:
            cand = eff_raw / 100.0 if eff_raw > 1.0 else eff_raw
            if (cand == 0.0 and q == 0.0) or (0.0 < cand < 1.0):
                eff = cand
            elif not point_table:
                errors.append(
                    f"第 {offset} 行({model}):效率须为 0.72 或 72 这类小数/百分数"
                    "(关死点 Q=0 可填 0)"
                )
                continue
        elif vals.get("eff", "") != "" and not point_table:
            errors.append(f"第 {offset} 行({model}):效率 eff 不是数值")
            continue

        npshr = _num(vals.get("npshr_m", "")) if vals.get("npshr_m", "") != "" else None
        if npshr is not None and npshr <= 0:
            if point_table:
                # 官网个别行汽蚀余量为 0,物理上不能作必需汽蚀余量,按未提供处理
                npshr = None
            else:
                errors.append(f"第 {offset} 行({model}):NPSHᵣ 必须大于 0")
                continue

        rpm = _num(vals.get("rpm", "")) if vals.get("rpm", "") != "" else None
        if rpm is not None and rpm <= 0:
            if point_table:
                rpm = None
            else:
                errors.append(f"第 {offset} 行({model}):转速 rpm 必须大于 0")
                continue

        gkey = (model, rpm)
        if q in row_flows.setdefault(gkey, set()):
            if point_table:
                # 同型号同转速重复流量行保留首条,避免插值同 x 多 y 歧义
                skip("同型号重复流量行(已保留首条)")
                continue
            errors.append(f"第 {offset} 行({model}):流量 {q:g} m³/h 在同一曲线中重复")
            continue
        row_flows[gkey].add(q)
        pt = {"flow_m3h": q, "head_m": h, "eff": eff, "npshr_m": npshr}
        if point_table:
            pt["shaft_kw"] = _num(vals.get("shaft_kw", ""))
            pt["motor_kw"] = _num(vals.get("motor_kw", ""))
        groups.setdefault(gkey, []).append(pt)
        meta = meta_map.setdefault(
            gkey,
            {
                "product_type": vals.get("product_type") or None,
                "series": vals.get("series") or None,
                "source_url": vals.get("source_url") or None,
            },
        )
        for mk in ("product_type", "series", "source_url"):
            if not meta[mk] and vals.get(mk):
                meta[mk] = vals[mk]

    if len(groups) > MAX_CURVES:
        raise ValueError(f"型号规格组数 {len(groups)} 超过上限 {MAX_CURVES}")

    curves = []
    for (model, rpm), pts in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1] or 0)):
        pts.sort(key=lambda p: p["flow_m3h"])
        if point_table and len(pts) >= 2 and pts[-1]["head_m"] > pts[0]["head_m"] + 1e-6:
            # 实测官网有少量多点组 H 与 Q 数值串列(Q=49,H=49;Q=52,H=52),扬程随流量上升
            # 违反离心泵特性,插值会得出荒谬工作点,整组剔除并如实计数。
            skip_reasons["多点曲线扬程随流量上升(疑似源表串列)"] = (
                skip_reasons.get("多点曲线扬程随流量上升(疑似源表串列)", 0) + 1
            )
            skipped += len(pts)
            continue
        distinct_q = len({p["flow_m3h"] for p in pts})
        if not point_table and (len(pts) < 2 or distinct_q < 2):
            errors.append(f"{model}(转速 {rpm or '未标'}):有效流量点不足 2 个,无法构成曲线")
            continue
        meta = meta_map.get((model, rpm)) or {}
        label = model if rpm is None else f"{model} ({rpm:g} rpm)"
        curves.append(
            {
                "key": f"{model}|{rpm if rpm is not None else ''}",
                "model_no": model,
                "rpm": rpm,
                "label": label,
                "points": pts,
                "point_mode": "interp" if distinct_q >= 2 else "single",
                "product_type": meta.get("product_type"),
                "series": meta.get("series"),
                "source_url": meta.get("source_url"),
            }
        )

    if errors:
        tail = f" 等共 {len(errors)} 处" if len(errors) > 10 else ""
        raise ValueError("曲线 CSV 校验未通过,整份未导入:" + "；".join(errors[:10]) + tail)
    if not curves:
        raise ValueError("选型表没有可用数据行(型号、流量、扬程齐全的条目为 0)")

    is_zl = _is_zhonglian(source_name) or "series" in seen_canon or "product_type" in seen_canon
    source_kind = "zhonglian" if is_zl else "generic"
    return {
        "curves": curves,
        "row_count": data_rows,
        "skipped_count": skipped,
        "skip_reasons": skip_reasons,
        "source_kind": source_kind,
        "source_label": ZHONGLIAN_SOURCE_LABEL if source_kind == "zhonglian" else "厂商样本库",
    }


def parse_catalog_csv(text: str) -> tuple[list[dict], int]:
    """严格解析通用单曲线 CSV(保持原有契约:任一非法整份抛 ValueError)。

    返回 `(curves, row_count)`;`points` 按流量升序,`eff` 统一为 0~1 小数。
    中联官网 12 列格式请走 `parse_catalog_upload`(支持单点规格与脏行跳过)。
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("曲线 CSV 内容为空")
    if len(text.encode("utf-8")) > MAX_CSV_BYTES:
        raise ValueError("曲线 CSV 超过 5 MB 上限,请精简后导入")

    first_line = next((ln for ln in text[:4000].splitlines() if ln.strip()), "")
    delim = "\t" if first_line.count("\t") >= max(1, first_line.count(",")) else ","
    rows = [list(r) for r in csv.reader(io.StringIO(text.lstrip("\ufeff")), delimiter=delim)]
    res = _parse_rows(rows, strict_curve=True)
    return res["curves"], res["row_count"]


def decode_csv_bytes(raw: bytes) -> str:
    """按 UTF-8 BOM / UTF-8 / GB18030 顺序识别 CSV 字节(兼容 Windows Excel 另存 CSV)。"""
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("CSV 文件编码无法识别(请另存为 UTF-8 CSV 或直接上传 XLSX)")


def read_xlsx_rows(raw: bytes) -> list[list]:
    """只读读取 xlsx 第一个工作表为二维列表(懒导入 openpyxl)。"""
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception as exc:
        raise ValueError(f"无法读取 XLSX 文件(可能不是标准 xlsx):{exc}") from exc
    try:
        if not wb.sheetnames:
            raise ValueError("XLSX 文件内没有工作表")
        ws = wb[wb.sheetnames[0]]
        out = []
        for idx, row in enumerate(ws.iter_rows(values_only=True)):
            if idx > MAX_ROWS + 20:
                raise ValueError(f"XLSX 行数超过 {MAX_ROWS} 行上限")
            out.append(list(row))
        return out
    finally:
        wb.close()


def parse_catalog_upload(filename: str, raw: bytes) -> dict:
    """解析用户上传的 CSV 或 XLSX 选型数据字节;先完整解析校验,失败抛 ValueError 不写库。

    自动识别中联官网 12 列性能点表(单点规格允许)与通用曲线 CSV(≥2 点严格校验)。
    """
    if not raw:
        raise ValueError("上传文件为空")
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("上传文件超过 6 MB 上限")
    fname = str(filename or "").strip()
    ext = fname.rsplit(".", 1)[-1].lower() if "." in fname else ""

    if ext == "xlsx" or raw[:2] == b"PK":
        rows = read_xlsx_rows(raw)
        return _parse_rows(rows, strict_curve=False, source_name=fname)

    text = decode_csv_bytes(raw)
    first_line = next((ln for ln in text[:4000].splitlines() if ln.strip()), "")
    delim = "\t" if first_line.count("\t") >= max(1, first_line.count(",")) else ","
    rows = [list(r) for r in csv.reader(io.StringIO(text.lstrip("\ufeff")), delimiter=delim)]
    # 含产品类型/系列/电机功率列即按性能点表模式;否则走严格曲线规则
    has_marker = any(
        _header_lookup().get(_norm_header(c).replace("_", "")) in _POINT_TABLE_MARKERS
        for c in next((r for r in rows if any(str(x).strip() for x in r)), [])
    )
    return _parse_rows(rows, strict_curve=not has_marker, source_name=fname)


def parse_catalog_b64(filename: str, b64_text: str) -> dict:
    """JSON 接口入口:base64 字符串 → 文件字节 → `parse_catalog_upload`。"""
    if not isinstance(b64_text, str) or not b64_text:
        raise ValueError("缺少文件内容 file_b64")
    try:
        raw = base64.b64decode(b64_text, validate=True)
    except Exception as exc:
        raise ValueError("文件 base64 编码无效") from exc
    return parse_catalog_upload(filename, raw)


def interp_field(points: list[dict], q: float, field: str) -> float | None:
    """在 `field` 非空的样本点间做分段线性插值;超出该字段样本流量区间返回 None(不外推)。"""
    vq = _num(q)
    if vq is None:
        return None
    pts = [p for p in points if _num(p.get(field)) is not None]
    if len(pts) < 2:
        return None
    pts.sort(key=lambda p: p["flow_m3h"])
    q0, q1 = pts[0]["flow_m3h"], pts[-1]["flow_m3h"]
    if vq < q0 - 1e-9 or vq > q1 + 1e-9:
        return None
    for p in pts:
        if abs(p["flow_m3h"] - vq) <= 1e-9:
            return float(p[field])
    for left, right in zip(pts, pts[1:], strict=False):
        x0, x1 = left["flow_m3h"], right["flow_m3h"]
        if x0 < vq < x1 and x1 > x0:
            t = (vq - x0) / (x1 - x0)
            return float(left[field]) + t * (float(right[field]) - float(left[field]))
    return None


def bep_flow(curve: dict) -> float | None:
    """最佳效率点流量:取曲线上效率最高点的流量;无效率数据返回 None。"""
    best = None
    for p in curve.get("points") or []:
        eff = _num(p.get("eff"))
        if eff is None:
            continue
        if best is None or eff > best["eff"]:
            best = p
    return float(best["flow_m3h"]) if best else None


def _motor_from_samples(pts: list[dict], need_kw: float | None) -> float | None:
    """多点曲线电机档位:优先取样本中不小于计算轴功率的最小电机功率,无则回退 None 由调用方估算。"""
    pool = sorted(
        {float(p["motor_kw"]) for p in pts if _num(p.get("motor_kw")) and p["motor_kw"] > 0}
    )
    if not pool or need_kw is None:
        return None
    return next((m for m in pool if m >= need_kw - 1e-6), pool[-1])


def evaluate_catalog(curves: list[dict], duty: dict, limit: int = 10) -> dict:
    """按目标流量/扬程与有效 NPSHₐ 对全部曲线/规格组逐一评价,排序后截取前 limit 条。

    状态:
      * `fail` —— 扬程低于目标扬程,或汽蚀校核明确不满足;
      * `reference` —— 扬程与已知汽蚀项通过,但含未校核项、单点流量偏移风险、
        偏离最佳效率窗口或富余 >30%;
      * `ok` —— 扬程、NPSH 明确通过,效率已知,流量与扬程匹配良好且富余适度。
    """
    curves = list(curves or [])
    q_duty = _num((duty or {}).get("flow_m3h"))
    design_head = _num((duty or {}).get("design_head_m"))
    head_margin = _num((duty or {}).get("head_margin"))
    if head_margin is None:
        head_margin = DEFAULT_HEAD_MARGIN
    npsh_a = _num((duty or {}).get("npsh_a_m"))
    npsh_margin = _num((duty or {}).get("npsh_margin_m"))
    rho = _num((duty or {}).get("rho_kgm3"))
    limit = max(1, min(int(limit or 10), 50))

    target_head = (
        design_head * (1.0 + head_margin)
        if design_head is not None and design_head > 0 and 0 <= head_margin <= 1
        else None
    )
    base = {
        "available": True,
        "ok": False,
        "total_curves": len(curves),
        "domain_matched": 0,
        "out_of_domain_count": 0,
        "counts": {"ok": 0, "reference": 0, "fail": 0},
        "candidates": [],
        "best_key": None,
        "duty": {
            "flow_m3h": q_duty,
            "design_head_m": design_head,
            "head_margin": head_margin,
            "target_head_m": round(target_head, 3) if target_head is not None else None,
            "npsh_a_m": npsh_a,
            "npsh_margin_m": npsh_margin,
            "rho_kgm3": rho,
        },
        "note": "",
    }
    if q_duty is None or q_duty <= 0 or target_head is None:
        base["note"] = "缺有效流量(>0)或设计扬程(>0),无法做选型匹配;可在面板上手工输入后重算"
        return base

    evaluated = []
    out_domain = 0
    single_total = sum(1 for c in curves if len(c.get("points") or []) == 1)
    for curve in curves:
        pts = curve.get("points") or []
        if not pts:
            out_domain += 1
            continue
        is_single = len(pts) == 1
        if is_single:
            q_pt = float(pts[0]["flow_m3h"])
            q_lo = q_pt * SINGLE_POINT_FLOW_WINDOW[0]
            q_hi = q_pt * SINGLE_POINT_FLOW_WINDOW[1]
            if q_duty < q_lo - 1e-9 or q_duty > q_hi + 1e-9:
                out_domain += 1
                continue
            pt = pts[0]
            h_curve = float(pt["head_m"])
            eff_c = _num(pt.get("eff"))
            npshr_c = _num(pt.get("npshr_m"))
            shaft_mfr = _num(pt.get("shaft_kw"))
            motor_mfr = _num(pt.get("motor_kw"))
            q_bep = q_pt
        else:
            q_min, q_max = pts[0]["flow_m3h"], pts[-1]["flow_m3h"]
            if q_duty < q_min - 1e-9 or q_duty > q_max + 1e-9:
                out_domain += 1
                continue
            h_curve = interp_field(pts, q_duty, "head_m")
            if h_curve is None:
                out_domain += 1
                continue
            eff_c = interp_field(pts, q_duty, "eff")
            npshr_c = interp_field(pts, q_duty, "npshr_m")
            q_bep = bep_flow(curve)
            shaft_mfr = interp_field(pts, q_duty, "shaft_kw")
            motor_mfr = None
        q_ratio_bep = (q_duty / q_bep) if (q_bep and q_bep > 0) else None
        head_ratio = h_curve / target_head

        fails: list[str] = []
        caps: list[str] = []
        if head_ratio < 1.0 - 1e-6:
            fails.append(f"扬程 {h_curve:.1f} m < 目标 {target_head:.1f} m")

        if (
            npshr_c is not None
            and npsh_a is not None
            and npsh_margin is not None
            and npsh_a < npshr_c + npsh_margin - 1e-6
        ):
            fails.append(
                f"汽蚀余量不足:有效 NPSHₐ−NPSHᵣ = {npsh_a - npshr_c:.2f} m "
                f"< 要求余量 {npsh_margin:.2f} m"
            )
        if npshr_c is None:
            caps.append("缺 NPSHᵣ 数据,未做汽蚀校核")
        elif npsh_a is None or npsh_margin is None:
            caps.append("当前泵缺有效 NPSHₐ 或余量,未完成汽蚀核对")
        if eff_c is None:
            caps.append("未提供效率,未按效率核算估算功率")

        if is_single:
            q_dev = q_duty / q_pt - 1.0
            if q_duty > q_pt * 1.001:
                caps.append(
                    f"单点规格:需求流量 {q_duty:g} 高于标称点 {q_pt:g} m³/h,扬程随流量增大可能下降"
                )
            if abs(q_dev) > SINGLE_POINT_TIGHT_RATIO and q_duty <= q_pt * 1.001:
                caps.append(f"单点规格:流量较标称点偏低 {abs(q_dev):.0%},按样本点流量同档匹配")
        elif q_ratio_bep is not None and not (
            PREFERRED_Q_RATIO[0] <= q_ratio_bep <= PREFERRED_Q_RATIO[1]
        ):
            caps.append(
                f"Q/Q_BEP = {q_ratio_bep:.2f},偏离推荐区间"
                f" {PREFERRED_Q_RATIO[0]:g}~{PREFERRED_Q_RATIO[1]:g}"
            )
        if head_ratio > PREFERRED_HEAD_RATIO_MAX:
            caps.append(f"扬程富余 {head_ratio - 1:.0%},超过 30%,节流损失偏大")

        shaft_est = (
            rho * q_duty * h_curve * pump_rules.G / (3.6e6 * eff_c)
            if (rho and rho > 0 and eff_c and eff_c > 0)
            else None
        )
        mfr_motor_ok = motor_mfr is not None and motor_mfr > 0
        if shaft_mfr is not None and shaft_mfr > 0:
            shaft_kw = shaft_mfr
            motor_kw = (
                motor_mfr
                if mfr_motor_ok
                else (_motor_from_samples(pts, shaft_mfr) or pump_rules.pick_motor(shaft_mfr)[0])
            )
            motor_source = "厂商样本电机功率" if mfr_motor_ok else "样本电机档位覆盖"
        else:
            shaft_kw = shaft_est
            motor_kw = (
                motor_mfr
                if mfr_motor_ok
                else (pump_rules.pick_motor(shaft_kw)[0] if shaft_kw is not None else None)
            )
            motor_source = "厂商样本电机功率" if mfr_motor_ok else "按轴功率估算选档"

        verdict = "fail" if fails else ("reference" if caps else "ok")
        reasons = (
            fails + caps
            if (fails or caps)
            else (
                ["单点规格匹配:扬程与 NPSH 满足,流量在标称点 ±5% 内"]
                if is_single
                else ["扬程与 NPSH 校核满足,工作点位于推荐区间"]
            )
        )
        evaluated.append(
            {
                "key": curve.get("key"),
                "model_no": curve.get("model_no"),
                "rpm": curve.get("rpm"),
                "label": curve.get("label"),
                "product_type": curve.get("product_type"),
                "series": curve.get("series"),
                "source_url": curve.get("source_url"),
                "point_mode": "single" if is_single else "interp",
                "sample_flow_m3h": round(q_pt if is_single else q_duty, 2),
                "flow_m3h": round(q_duty, 3),
                "head_curve_m": round(h_curve, 2),
                "target_head_m": round(target_head, 2),
                "head_ratio": round(head_ratio, 4),
                "head_surplus_pct": round((head_ratio - 1.0) * 100, 1),
                "eff_pct": round(eff_c * 100, 1) if eff_c is not None else None,
                "npshr_m": round(npshr_c, 2) if npshr_c is not None else None,
                "npsh_margin_actual_m": (
                    round(npsh_a - npshr_c, 2)
                    if (npsh_a is not None and npshr_c is not None)
                    else None
                ),
                "q_bep_m3h": round(q_bep, 2) if q_bep is not None else None,
                "q_ratio": round(q_duty / q_pt, 3)
                if is_single
                else (round(q_ratio_bep, 3) if q_ratio_bep is not None else None),
                "shaft_kw": round(shaft_kw, 2) if shaft_kw is not None else None,
                "motor_kw_suggested": motor_kw,
                "motor_source": motor_source,
                "verdict": verdict,
                "reasons": reasons,
                "reason_text": "；".join(reasons),
                "_q_dev": abs(q_duty / (q_pt if is_single else (q_bep or q_duty)) - 1.0),
                "_eff_sort": eff_c if eff_c is not None else -1.0,
            }
        )

    evaluated.sort(
        key=lambda c: (
            STATE_RANK.get(c["verdict"], 9),
            abs(c["head_ratio"] - 1.0),
            c["_q_dev"],
            -c["_eff_sort"],
        )
    )
    for item in evaluated:
        item.pop("_q_dev", None)
        item.pop("_eff_sort", None)
    counts = {"ok": 0, "reference": 0, "fail": 0}
    for item in evaluated:
        counts[item["verdict"]] += 1
    best = next((c for c in evaluated if c["verdict"] in ("ok", "reference")), None)
    base.update(
        {
            "ok": True,
            "domain_matched": len(evaluated),
            "out_of_domain_count": out_domain,
            "counts": counts,
            "candidates": evaluated[:limit],
            "best_key": best["key"] if best else None,
            "note": (
                f"匹配规格组 {len(evaluated)} 条({counts['ok']} 优选 /"
                f" {counts['reference']} 参考 / "
                f"{counts['fail']} 不适用;库内共 {single_total} 组单点规格);"
                f"另有 {out_domain} 组因流量超出样本区间或单点窗口未纳入。"
            ),
        }
    )
    return base
