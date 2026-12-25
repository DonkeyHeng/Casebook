"""Aspen 收敛状态读取与唯一判定入口 judge()。"""

from __future__ import annotations

from .reader_fields import (
    EMPTY_COVERAGE,
    RUN_STATUS_FIELDS,
    STREAM_VALUE_KEYS,
)
from .reader_nodes import (
    child_names,
    fetch,
)


def read_convergence(session, blocks: list[dict] | None = None) -> dict:
    """读取运行状态(Aspen 的 Run-Status 页)、撕裂流误差、模块级状态。

    注意:Run-Status 里**没有** ERRTXT 节点(Aspen 把提示文本写在 .sum 文件里),
    真正有用的错误信息在模块的 `Output\\BLKMSG`。所以这里必须结合 blocks 才能给结论。
    """
    base = r"\Data\Results Summary\Run-Status\Output"

    codes = {}
    for key in RUN_STATUS_FIELDS:
        value, _ = fetch(session, f"{base}\\{key}")
        codes[key] = value

    errtxt, _ = fetch(session, f"{base}\\ERRTXT")  # 实测 V15 没有这个节点,读不到就是 None
    run = {}
    for key in ("RUNID", "ITDATE", "USER", "VERNO", "MACHINE", "NODENAME"):
        value, _ = fetch(session, f"{base}\\{key}")
        run[key] = value

    tears = _read_tears(session)
    verdict = judge(codes, errtxt, tears, blocks)

    return {
        "codes": codes,
        "errtxt": str(errtxt) if errtxt else "",
        "run": run,
        "tears": tears,
        **verdict,
    }


def _read_tears(session) -> list[dict]:
    """撕裂流误差表(按编号展开的数组)。"""
    base = r"\Data\Results Summary\Conv-Sum\TEAR-SUMMARY\Output"
    ids = child_names(session.find(f"{base}\\STREAMID"))
    out = []
    for i in ids:
        stream, _ = fetch(session, f"{base}\\STREAMID\\{i}")
        var, _ = fetch(session, f"{base}\\VARID\\{i}")
        err, _ = fetch(session, f"{base}\\ERR\\{i}")
        tol, _ = fetch(session, f"{base}\\ERR_TOL\\{i}")
        out.append({"stream": stream, "variable": var, "error": err, "tolerance": tol})
    return out


def judge(codes: dict, errtxt, tears: list[dict], blocks: list[dict] | None = None) -> dict:
    """根据状态码 + 模块级 BLKSTAT/BLKMSG + 撕裂流误差,判定这次运行能不能用。

    实测经验(2026-10-31 起,2026-11-01 修正):
      * 正常收敛: RSTAT=0 CVSTAT=0 UOSSTAT=0 PER_ERROR=0,但 CSSTAT/PPSTAT 可能是 2 —— 2 不代表失败
      * 模块状态 BLKSTAT:0=正常、1=错误、2=告警;错误原文在 `Output\\BLKMSG`
      * 有模块报错时 CVSTAT/UOSSTAT 会变成 1,但**撕裂流误差可能依然很小**,
        所以"撕裂流收敛"不等于"整条流程可用",必须看模块级状态

    **UOSSTAT / PER_ERROR 不能单独当作"错误"**(2026-11-01 实测修正):
    读入一个样本模型,7 个模块只有 status=2 的告警(相稳定性检查)、**没有一个 status=1**,
    但 UOSSTAT=1、PER_ERROR=1 —— 旧规则据此判成"有错误",横幅直接说"不建议用它算收率",
    这是误报。对照之前那个真出错的模型(T0202/T0205 是 status=1),这两组状态码**都是 1**,
    说明 UOSSTAT/PER_ERROR 只表示"有东西非零",区分不了告警和错误。

    所以现在分两档:
      * **硬错误**(判 error):模块 status=1、CVSTAT 非 0(收敛块自己出错)、撕裂流超容差
      * **软信号**(最多判 warning):UOSSTAT / PER_ERROR / RSTAT 非 0、模块 status=2
    """
    hard: list[str] = []  # 真·错误
    soft: list[str] = []  # 值得提示,但数据仍可用

    text = str(errtxt or "")
    if "completed with errors" in text:
        hard.append("Aspen 报告有模块/收敛块报错")

    # CVSTAT = 收敛块状态:它非 0 才是真出错(CVSTAT=1 时 .sum 里会出现 $OLVER 报错)
    if codes.get("CVSTAT") not in (0, None):
        hard.append(f"CVSTAT={codes.get('CVSTAT')}(收敛块出错)")

    block_errors, block_warnings = [], []
    for b in blocks or []:
        status = b.get("status")
        if status == 1:
            block_errors.append(b)
        elif status == 2:
            block_warnings.append(b)

    for b in block_errors:
        hard.append(f"{b['name']} 报错:{b.get('message') or '未知原因'}")
    for b in block_warnings:
        soft.append(f"{b['name']} 告警:{b.get('message') or '未知原因'}")

    # 有模块状态非零,却一个都没定位到 —— 这种"有情况但没细节"才值得提示
    if codes.get("UOSSTAT") not in (0, None) and not block_warnings:
        soft.append(f"UOSSTAT={codes.get('UOSSTAT')} —— 有模块状态非零,但没读到具体是哪个模块")

    # 注意:RSTAT / PER_ERROR **只记录、不参与判定**。
    # 实测(2026-11-01):一个 CVSTAT=0、UOSSTAT=0、78 个模块全 status=0 的样本模型,
    # PER_ERROR 仍然是 1;而真有模块报错的模型 PER_ERROR 也是 1 —— 完全没有区分度。

    # 撕裂流:只作提示,**不判 error**。
    # 实测(2026-11-01,某 128 流股样本):
    # T3 的 INFO-VAR 误差 1.656 > 容差 0.0393,而 Aspen 控制面板只报
    # "The following Unit Operation blocks were completed with warnings: M0302 E0204 R0301",
    # CVSTAT=0 —— **Aspen 自己不认为这条回路没收敛**。
    # 原因大概率是 ERR/ERR_TOL 的可比性随变量类型变化(INFO-VAR 这种"信息变量"尤其),
    # 所以只能列出原始数值让人自己判断,不能替 Aspen 下结论。
    for tear in tears:
        err, tol = tear.get("error"), tear.get("tolerance")
        if isinstance(err, (int, float)) and tol and err > tol:
            soft.append(
                f"撕裂流 {tear.get('stream')}({tear.get('variable')})误差 {err} > 容差 {tol}"
                " —— Aspen 控制面板没有报错,请自行核对这条回路的收敛设置"
            )

    reasons = hard + soft
    if hard:
        severity = "error"
    elif reasons:
        severity = "warning"
    else:
        severity = "ok"

    return {
        "severity": severity,  # ok / warning / error
        # 有告警的数据仍然可用(只是引用时要注明),所以 converged 只排除 error。
        # 名字沿用 converged(库里已有列),语义是"能不能拿去分析"。
        "converged": severity != "error",
        "reasons": reasons,
        "block_errors": [b["name"] for b in block_errors],
        "block_warnings": [b["name"] for b in block_warnings],
    }


def value_coverage(streams: list[dict]) -> float:
    """流股数值的填空率:0 = 一条值都没有(模型没跑过)。"""
    total = len(streams) * len(STREAM_VALUE_KEYS)
    if not total:
        return 1.0
    filled = sum(1 for s in streams for k in STREAM_VALUE_KEYS if s.get(k) is not None)
    return filled / total


def mark_empty(convergence: dict, coverage: float, run_id=None) -> dict:
    """没 Run 过的模型:单独判成 "empty",不能给绿勾。

    2026-11-01 实测:打开一个从没 Run 过的 .bkp 直接读 ——
    Run-Status 的 8 个状态码全 None、run_id 拿不到、630 个流股字段 **0% 有值**,
    但旧逻辑是"没有信号 = 没有问题",于是判成 ok / 可用于定量分析:
    一张全空的表配一个"收敛"的绿勾,比报错更误导人。
    """
    if convergence.get("severity") == "error":
        return convergence  # 已经有硬错误,不用再叠一层
    if coverage >= EMPTY_COVERAGE:
        return convergence

    hint = "Run-Status 为空" if not str(run_id or "").strip() else "Run-Status 有值但数值读不到"
    convergence["severity"] = "empty"
    convergence["converged"] = False
    convergence["reasons"] = [
        f"模型没有结果(流股数值只有 {coverage:.0%} 可读,{hint})"
        " —— 请先在 Aspen 里 Run 一次,再重新读取"
    ] + list(convergence.get("reasons") or [])
    return convergence
