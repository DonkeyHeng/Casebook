"""应用服务层(HTTP、CLI 与未来 MCP 工具共享业务入口)。

依赖方向:`api / cli / mcp → services → aspen / store / design / export / provenance`。
服务层不 import `app.api`、不接触 HTTP 请求/响应对象,默认惰性加载 pywin32 相关模块。
"""
