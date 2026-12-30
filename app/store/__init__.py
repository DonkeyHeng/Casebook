"""工况库(SQLite)。"""

from app.design import pump_line_context

from .db import (
    delete_case,
    get_case,
    get_hx_design,
    latest_case,
    list_cases,
    list_columns,
    open_db,
    read_blocks,
    read_column_stages,
    read_hx_design,
    read_hx_props,
    read_hx_selection,
    read_streams,
    save_case,
    save_hx_design,
    save_hx_props,
    save_hx_selection,
)
from .heat_config import CONFIG_FILES, load_config, reset_config, save_config
from .pump_line import PumpLineStore

# 依赖方向 store → design:把取数端口注入给泵管路视图模块,让它保持纯计算。
pump_line_context.bind_store(PumpLineStore())

__all__ = [
    "CONFIG_FILES",
    "delete_case",
    "get_case",
    "get_hx_design",
    "latest_case",
    "list_cases",
    "list_columns",
    "load_config",
    "open_db",
    "read_blocks",
    "read_column_stages",
    "read_hx_design",
    "read_hx_props",
    "read_hx_selection",
    "read_streams",
    "save_case",
    "reset_config",
    "save_config",
    "save_hx_design",
    "save_hx_props",
    "save_hx_selection",
]
