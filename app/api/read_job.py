"""网页里点「读取当前工况」时,在后台线程跑一次 Aspen 读取。

为什么是"后台线程 + 轮询",而不是一个同步接口
--------------------------------------------
读数要 9–25 s(1000 流股约 76 s)。同步 HTTP 请求会让页面看起来卡死,
浏览器也可能因为等太久而显示转圈/超时。所以拆成两步:

    POST /api/read        立刻返回 {state: "running"}
    GET  /api/read/status 前端每 0.6 s 问一次,直到 state 变成 done / error

为什么线程里还要 CoInitialize
---------------------------
COM 是**按线程**初始化的:服务主线程初始化过,不代表新线程能用,
否则会报 "CoInitialize has not been called"。
`connect.attach()` 内部已经调过 `pythoncom.CoInitialize()`,所以线程里直接调它即可。

一次只允许一个读取任务
--------------------
跨进程 COM 调用本来就慢,两个读取叠在一起只会互相拖,还可能抢许可证。
第二个请求会拿到 409 和当前进度,前端据此显示"已有一次读取在进行中"。

只读
----
整个过程只调 `FindNode` / `.Value`,不调 `Run2` / `Reinit` —— 不会碰用户的模型。
"""

from __future__ import annotations

import threading
import time
import traceback

_lock = threading.Lock()

_IDLE: dict = {
    "state": "idle",  # idle / running / done / error
    "phase": "",  # 现在在干什么(人话)
    "done": 0,  # 当前阶段已处理条数
    "total": 0,  # 当前阶段总条数(0 = 算不出比例)
    "label": "",  # 当前处理的对象名(流股名 / 设备名)
    "error": "",  # state=error 时的完整人话提示
    "case_id": None,  # state=done 时新工况的 id
    "started_at": None,  # 开始时间(时间戳)
    "started_text": "",  # 开始时间(可读)
    "finished_at": None,
    "elapsed_sec": 0.0,
    "model_path": "",
    "with_composition": False,  # 本次读取是否连流股组成一起读
    "with_details": False,  # 本次读取是否在快照入库后顺带读泵参数与换热四端物性
    "details": None,  # include_details=True 且批读完成时的统计摘要
    "details_error": "",  # 详细数据批读失败提示(不影响已入库的主快照)
    "stream_count": None,
    "block_count": None,
    "severity": "",
    "converged": None,
    "unit_gaps": 0,  # 有原始值但单位不认识、被迫留空的字段数
    "unit_units": [],  # 上面那些字段涉及的原始单位
}

_state: dict = dict(_IDLE)


# ---------------------------------------------------------------- 状态读写


def snapshot() -> dict:
    """当前任务状态的一份拷贝(前端直接吃这个 JSON)。"""
    with _lock:
        snap = dict(_state)
    started = snap.get("started_at")
    if snap["state"] == "running" and started:
        snap["elapsed_sec"] = round(time.time() - started, 1)
    return snap


def _update(**fields) -> None:
    with _lock:
        _state.update(fields)


def _phase(name: str) -> None:
    # 换阶段时把条数归零,否则进度条会从上一阶段的 100% 突然倒退
    _update(phase=name, done=0, total=0, label="")


def _fail(message: str) -> None:
    _update(state="error", phase="", error=message, finished_at=time.time(), label="")


# ---------------------------------------------------------------- 启动


def start(
    db_path: str, include_composition: bool = False, include_details: bool = False
) -> tuple[dict, bool]:
    """开始一次读取。

    include_composition=True 时连流股组成一起读(慢:每条流股 54 次 COM 调用 ——
    液相 x + 气相 y + 各组分质量流量);include_details=True 时在快照入库后顺带
    批量读泵详细参数与换热四端物性(复用本任务进度条)。

    Returns:
        (状态快照, 是否真的启动了新任务)。已有任务在跑时返回 False。
    """
    with _lock:
        if _state["state"] == "running":
            return dict(_state), False
        _state.clear()
        _state.update(dict(_IDLE))
        _state.update(
            {
                "state": "running",
                "phase": "连接 Aspen",
                "started_at": time.time(),
                "started_text": time.strftime("%H:%M:%S"),
                "with_composition": bool(include_composition),
                "with_details": bool(include_details),
            }
        )

    thread = threading.Thread(
        target=_run,
        args=(db_path, bool(include_composition), bool(include_details)),
        name="aspen-read",
        daemon=True,
    )
    thread.start()
    return snapshot(), True


# ---------------------------------------------------------------- 工作线程


def _run(db_path: str, include_composition: bool = False, include_details: bool = False) -> None:
    # 延迟导入:没装 pywin32 的机器上服务本身还能起来,只在点按钮时给提示
    try:
        from app.services.cases import CaseService
        from app.services.errors import ServiceError
        from app.services.live import LiveReadService
        from app.services.sources import SnapshotReadOptions
    except Exception as exc:  # pragma: no cover - 只有环境坏掉才会进来
        _fail(
            f"缺少依赖:{type(exc).__name__}: {exc}\n\n"
            "读取 Aspen 需要 pywin32,请先执行:pip install pywin32"
        )
        return

    try:

        def on_progress(done: int, total: int, label: str) -> None:
            _update(done=done, total=total, label=str(label))

        def on_phase(name: str) -> None:
            # 勾了「顺带读组成」时,流股阶段会慢很多,阶段名里说清楚
            _phase(f"{name}(含组成)" if include_composition and name == "读取流股" else name)

        try:
            result = LiveReadService(CaseService(db_path)).read_and_save(
                options=SnapshotReadOptions(include_composition=include_composition),
                progress=on_progress,
                on_phase=on_phase,
                on_attached=lambda path: _update(model_path=path, phase="读取流股"),
            )
        except ServiceError as exc:
            _fail(exc.message)
            return

        summary = result.summary

        # 勾了「读泵和换热详细数据」时,快照已入库,再在同一后台线程里批读泵参数与换热物性。
        # 详细数据读失败不回滚已入库的主快照:任务仍以 done 收尾,另在 details_error 里给提示。
        details_summary = None
        details_error = ""
        if include_details:
            try:
                from app.api import detail_read

                details_summary = detail_read.read_details(
                    db_path,
                    int(summary["case_id"]),
                    on_progress=lambda done, total, label: _update(
                        done=done, total=total, label=str(label)
                    ),
                    on_phase=_phase,
                )
            except Exception as exc:
                traceback.print_exc()
                details_error = f"泵/换热详细数据未全部读入:{exc}"

        _update(
            state="done",
            phase="完成",
            done=0,
            total=0,
            label="",
            case_id=summary["case_id"],
            stream_count=summary.get("stream_count"),
            block_count=summary.get("block_count"),
            severity=summary.get("severity", ""),
            converged=bool(summary.get("converged")),
            unit_gaps=summary.get("unit_gaps", 0),
            unit_units=summary.get("unit_units", []),
            with_details=bool(include_details),
            details=details_summary,
            details_error=details_error,
            finished_at=time.time(),
            elapsed_sec=round(time.time() - (_state.get("started_at") or time.time()), 1),
        )
    except Exception as exc:  # 兜底:任何异常都要变成页面上的提示,不能静默
        traceback.print_exc()
        _fail(f"读取失败:{type(exc).__name__}: {exc}")
