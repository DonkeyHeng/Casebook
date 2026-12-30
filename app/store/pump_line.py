"""泵管路视图的取数端口。

`app/design/pump_line_context.py` 只做纯计算与口径对齐,不 import 数据库;
它需要的取数由这里实现,并在 `app.store` 被导入时绑定。调用方仍然把
sqlite 连接传进来,行为与返回形状不变。
"""

from __future__ import annotations

from . import db


class PumpLineStore:
    """`pump_line_context` 取数端口的默认实现;SQL 全部留在 `app/store/db`。"""

    def read_pipe_options(self, conn, case_id: int) -> dict | None:
        return db.read_pipe_options(conn, db.model_key(conn, case_id))

    def read_streams(self, conn, case_id: int) -> list[dict]:
        return [dict(row) for row in db.read_streams(conn, case_id)]

    def read_blocks(self, conn, case_id: int) -> list[dict]:
        return [dict(row) for row in db.read_blocks(conn, case_id)]

    def read_connections(self, conn, case_id: int) -> list[dict]:
        return [dict(row) for row in db.read_connections(conn, case_id)]

    def find_pump_selection(self, conn, case_id: int, block: str) -> dict:
        return db.find_pump_selection(conn, case_id, block)

    def read_pump_stream_pick(self, conn, case_id: int, block: str) -> dict:
        return db.read_pump_stream_pick(conn, db.model_key(conn, case_id), block)

    def pipe_runs_for(self, conn, case_id: int, streams) -> tuple[dict, dict]:
        return db.pipe_runs_for(conn, case_id, streams)

    def read_pump_design_legacy(self, conn, case_id: int, block: str) -> dict | None:
        return db.read_pump_design_legacy(conn, db.model_key(conn, case_id), block)

    def read_frozen_pipe_runs(self, conn, case_id: int) -> list[dict]:
        return db.read_frozen_pipe_runs(conn, db.model_key(conn, case_id))
