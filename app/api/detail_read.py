"""「读泵和换热详细数据」勾选项的核心批读逻辑(在 `read_job` 线程内同步执行)。

由「读取当前工况」在快照入库后顺带调用,复用同一线程的 COM 初始化与主读取进度条,
不另起后台任务、不加单独路由。

安全与口径(与 `composition.py` / `hx_props.py` 完全一致)
--------------------------------------------------------
1. **只读 Aspen**:只调 `FindNode` / `.Value`,绝不 Run / Reinit / Save;
2. **模型与 RUNID 先核对**:确认当前打开的模型就是刚读入工况的来源模型、且运行 ID
   未变,不一致抛 `DetailReadError`,不把别的模型或重跑后的数据写进本工况;
3. **手填 p_v 不覆盖**:泵手填的饱和蒸气压(`pv_source='manual'`)保持不动,
   空读数也不擦掉已有值(`COALESCE`);
4. **换热物性先查缓存**:默认复用 `hx_props` 已缓存齐全的设备,只去 Aspen 补缺的。
"""

from __future__ import annotations


class DetailReadError(RuntimeError):
    """泵/换热详细数据无法按口径读取(如模型不匹配、RUNID 已变或物性全不可用)。"""


def _read_pumps_live(
    session, reader, conn, case_id, pumps, streams, conns, on_progress=None
) -> tuple[int, int]:
    """逐台重读泵参数并写回 `blocks`;单台失败只计数,不打断整批。返回 `(更新数, 失败数)`。"""
    from app.store import db

    updated = failed = 0
    for index, block in enumerate(pumps):
        name = block["name"]
        if on_progress is not None:
            on_progress(index, len(pumps), str(name))
        try:
            fresh = dict(block)
            fresh.pop("raw", None)
            reader.read_pump_fields(session, streams, [fresh], conns)
            if db.update_pump_live_fields(conn, case_id, name, fresh):
                conn.commit()
                updated += 1
        except Exception:
            failed += 1
    conn.commit()
    if on_progress is not None:
        on_progress(len(pumps), len(pumps), "")
    return updated, failed


def read_details(
    db_path: str, case_id: int, force: bool = False, on_progress=None, on_phase=None
) -> dict:
    """在调用方线程内批量读取泵参数与换热四端物性,返回统计摘要。

    `on_progress(done, total, label)` / `on_phase(name)` 为可选回调;致命问题抛 `DetailReadError`。
    """
    try:
        from app.api import composition, hx_props
        from app.aspen import connect, reader
        from app.design import block_family
        from app.store import db
    except Exception as exc:  # pragma: no cover - 只有环境缺 pywin32 时才进
        raise DetailReadError(f"缺少依赖:{type(exc).__name__}: {exc}(需要 pywin32)") from exc

    def phase(name: str) -> None:
        if on_phase is not None:
            on_phase(name)

    conn = None
    try:
        conn = db.open_db(db_path)
        case = db.get_case(conn, case_id)
        if case is None:
            raise DetailReadError(f"没有 id={case_id} 的工况")
        blocks = [dict(b) for b in db.read_blocks(conn, case_id)]
        conns = [dict(c) for c in db.read_connections(conn, case_id)]
        streams = [dict(s) for s in db.read_streams(conn, case_id)]
        pumps = [b for b in blocks if block_family.family_of_block(b) == "pump"]
        heats = [b for b in blocks if block_family.family_of_block(b) == "heat"]

        phase("校验泵/换热详细数据来源")
        try:
            session = composition._attach_matching(connect, case)
            composition._check_same_run(connect, session, case)
        except composition.CompositionError as exc:
            raise DetailReadError(str(exc)) from exc

        phase("读取泵详细参数")
        pump_updated, pump_failed = _read_pumps_live(
            session,
            reader,
            conn,
            int(case_id),
            pumps,
            streams,
            conns,
            on_progress=on_progress,
        )

        hx_live = hx_cached = hx_unavailable = 0
        first_note = ""
        phase("读取换热物性")
        for index, block in enumerate(heats):
            name = block["name"]
            if on_progress is not None:
                on_progress(index, len(heats), str(name))
            payload = hx_props.get(conn, case, name, force=force)
            source = payload.get("source")
            if source == "live":
                hx_live += 1
            elif source == "case":
                hx_cached += 1
            else:
                hx_unavailable += 1
                if not first_note:
                    first_note = str(payload.get("note") or "")
        if on_progress is not None:
            on_progress(len(heats), len(heats), "")

        if heats and hx_live == 0 and hx_cached == 0 and first_note:
            raise DetailReadError(first_note)

        return {
            "pump_total": len(pumps),
            "pump_updated": pump_updated,
            "pump_failed": pump_failed,
            "hx_total": len(heats),
            "hx_live": hx_live,
            "hx_cached": hx_cached,
            "hx_unavailable": hx_unavailable,
            "note": first_note,
        }
    finally:
        if conn is not None:
            conn.close()
