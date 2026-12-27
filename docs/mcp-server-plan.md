# MCP Server 集成详细设计（stdio 主通道 + 服务层复用）

> **面向开发者**：MCP Server **已落地**（2026-12-26，源码在 `app/mcp/`，测试在 `tests/test_mcp_server.py`）。本文保留 2026-12-25 的设计契约作溯源，与最终实现不一致之处一律以下方「落地状态与设计差异（2026-12-26）」及源码为准。面向使用者的宿主配置步骤见 [`install.md`](install.md) §10，总索引见 [`docs/README.md`](README.md)。仓库内 MCP 相关 API 事实分别于 **2026-12-25**（SDK 契约）与 **2026-12-26**（业务落地与 PyInstaller 打包）用官方包 `mcp==2.4.1` 在本地实测验证；工具设计方法参考 Anthropic 官方 `build-mcp-server` skill 的 `tool-design.md` / `elicitation.md`（参考来源说明，非外部代码依赖）。

## 落地状态与设计差异（2026-12-26）

### 已落地范围

- **14 个工具**（与 §4 清单一致：10 个 `readOnlyHint=True` + 4 个副作用工具）：
  - `tools/query.py`：`list_cases`、`get_case_detail`、`query_streams`、`query_blocks`、`query_connections`、`compare_cases`（6 个）。
  - `tools/compute.py`：`run_pump_design`、`run_pipe_design`、`run_heat_selection`（3 个）。
  - `tools/import_tools.py`：`preview_offline_import`（只读）与 `commit_offline_import`（副作用）2 个。
  - `tools/live_export.py`：`read_aspen_live`、`export_case_files`、`update_case_config`（3 个副作用）。
- **依赖隔离**：新增 `requirements-mcp.txt`（首行 `mcp==2.4.1`，共 29 项精确 pin 覆盖全部传递依赖闭包，含 `mcp-types==2.4.1`）；`requirements-dev.txt` 增加 `mcp==2.4.1`；主 `requirements.txt` 不变。
- **COM worker 与互斥**：`app/mcp/com_worker.py` 用单守护线程 `CoInitializeEx(COINIT_APARTMENTTHREADED)` / 退出前 `CoUninitialize()`；进程内任务串行执行，Aspen 实时读取同时持有 Windows 命名互斥锁 `Local\Casebook.AspenLiveRead`（超时抛 `ASPEN_UNAVAILABLE` / 503，映射到 MCP 时只回 `error.code`）。`McpWorkerAspenGateway` 跨线程只传纯 Python 句柄，真实 COM session 留在 worker 字典中。
- **入口与 stdio 纯净度**：`python -m app.mcp.server` 与 `python -m app.desktop --mcp`（`app/desktop.py` 在 `main()` 最前面极早分流，不 import `webview`、不启 HTTP、不弹窗）均支持 `--db`、`--data-dir`、`--allow-action`（可重复）、`--allow-destructive-actions`、`--model-path`。浏览器版打包 `tools/build_exe.py` 的生成入口同样支持 `Casebook.exe --mcp`（在 import `app.api` 前分流）。所有日志与异常 traceback 写 stderr，工具统一返回 `{"ok": bool, ...}` 结构化字典（不泄露内部堆栈）。
- **测试**：`tests/test_mcp_server.py` 共 12 个顶层 `def test_*`（同步函数内 `asyncio.run` 驱动内存 `Client`，另含真实子进程 stdio 握手），覆盖 14 工具 schema/注解、10 个自由工具零 elicitation、分页边界、accept/decline/cancel/无表单能力/url-only 审批矩阵、`config.write` 预授权硬门槛、防重放、TOCTOU `conflict`、导出防静默覆盖、三种配置严格 schema 写入、STA 线程一致性与互斥并发=1、子进程 stdout 逐行 `json.loads` 纯净度、`desktop --mcp` 分流。子进程握手测试按真实宿主顺序交互（先发 `initialize` 并读到 id=1 响应，再发 `notifications/initialized` + `tools/list` 并读到 id=2 响应后才关 stdin）：一次性写入全部请求后立刻关闭 stdin 会让服务端读到 EOF 提前退出、丢弃未发出的 `tools/list` 响应（实测偶发只收到 1 行）。2026-12-26 实测全量 `pytest tests/ -q` **209 passed**（基线 197 + 新增 12），`tools.selftest` harness 断言新增 **2240** 条，`node tools/check_render.mjs` **317** 条通过。

### 与原设计契约的实测差异

1. **`approval` 参数类型必须标成 `ElicitationResult[ConfirmForm]`**：SDK `resolve.py` 对未解包注解（如 `Annotated[Any, Resolve(...)]` 在部分类型推导路径或仅标 `AcceptedElicitation`）会在 `_unwrap` 阶段对 decline/cancel 抛 `ToolError`，工具收不到拒绝分支。最终采用模块别名 `ApprovalOutcome = ElicitationResult[ConfirmForm]`，工具形参写 `approval: Annotated[ApprovalOutcome, Resolve(_resolver)] = None`，工具体显式收到 `AcceptedElicitation` / `DeclinedElicitation` / `CancelledElicitation`。`inputSchema` 均不含 `approval`。
2. **无表单能力时 resolver 返回 `None` 的实际注入值**：SDK 会把 `None` 包成 `AcceptedElicitation(data=None)`（而非 §5.2 原预期的裸 `None`）。业务层不依赖 `None` 判断，统一要求 `isinstance(approval, AcceptedElicitation) and isinstance(approval.data, ConfirmForm) and approval.data.allow is True`，再立即签发并一次性消费 60 秒 HMAC grant；`data` 为字符串等占位（经 `model_construct` 构造测试验证）也一律拒绝。
3. **resolver 必须定义在模块顶层**：`from __future__ import annotations` 下 SDK 在**模块全局命名空间**求值 `Resolve(fn)` 的类型注解；把 resolver 定义在 `register_tools` 闭包内会报 `InvalidSignature: Unable to evaluate type annotations`。当前三个导入/实时导出配置模块的 resolver 均在各自模块顶层定义，工具所需的 `ServiceContext` 通过工具函数上的 `Context` 参数（框架注入，不进 `inputSchema`）或显式上下文查找获取，不在 resolver 内做任何副作用或 COM 访问。`has_form_capability` 兼容 `form` 与 `url` 能力区分（仅声明 `url` 视为无表单能力）。
4. **PyInstaller 不能直接用 `--collect-submodules mcp`**：2026-12-26 实测 PyInstaller 6.22.3 执行 `collect_submodules('mcp')` 时会 import `mcp.cli`（含 `mcp/__main__.py` 路径），而 `mcp.cli` 依赖可选开发依赖 `typer`（不在 `mcp` 运行依赖与 `requirements-mcp.txt` 内），其 `except ImportError` 分支打印提示后执行 `sys.exit(1)`，导致整个打包以 `SystemExit: 1` 失败。`tools/build_exe.py` 改为 `--hidden-import mcp` + `--collect-submodules` 收集 6 个运行期子包（`mcp.server` / `mcp.client` / `mcp.shared` / `mcp.types` / `mcp.extensions` / `mcp.os`）+ `--exclude-module mcp.cli` + `--collect-submodules mcp_types`，并保留 `--collect-submodules app` 与打包前 `importlib.util.find_spec("mcp")` 预检。
5. **PyInstaller 实测结果（2026-12-26，Windows / Python 3.15.2 / PyInstaller 6.22.3）**：
   - 产物口径：`tools/build_exe.py` 默认产物 `data/preview/dist/Casebook.exe`（浏览器版，`--onefile` `--console`），非 `Casebook-Desktop.exe`。
   - 体积：同路径旧基线 `44,814,361` B（42.74 MiB，任务给定口径 42.7 MB）→ 新产物 `54,968,474` B（52.42 MiB），增量 `+10,154,113` B（**+9.68 MiB**，比预期数十 MB 小，因 `mcp` 核心复用已打入的 `pydantic` 且排除了 HTTP 服务用不到的 `mcp.cli`）。SHA-256：`B3ACC20C3A0177356E4BCE106882C6E7529FFFE2AA8F5F281C30014B5F0A4785`（每次重打包会变，仅作本次记录）。
   - stdio 实测：清除环境变量 `PYTHONPATH` 后运行 `Casebook.exe --mcp --db <临时库> --data-dir <临时目录>` 做 `initialize` + `tools/list`：`returncode=0`，stdout 2 行全部 `json.loads` 通过，`serverInfo` 为 `casebook`，返回 14 个工具，启动日志仅出现在 stderr。
   - GUI 实测：同一 `Casebook.exe` 不带 `--mcp`（附 `--app` 打开应用窗口、独立临时 `--db` 与空闲端口）启动：首页 HTML 与 `/api/cases` 均返回 200，应用窗口句柄正常找到；向该窗口发送 `WM_CLOSE` 后 `win.start_watch` 自动停止服务，进程以 `rc=0` 干净退出，无残留后台 `Casebook.exe` 进程。
   - stdio fd 兜底：SDK `mcp/server/stdio.py` 的 `stdio_server()` 自身已 dup fd0/fd1 并把运行期 fd1 重定向到 stderr（协议 writer 用私有 fd），因此未再自写一层 fd1 重定向；`app/mcp/server.py` 的 `_ensure_stdio_wrappers()` 只在 `sys.stdin`/`sys.stdout` 为 `None`（windowed 无控制台）或缺 `.buffer` 时用 `io.FileIO(0/1, closefd=False)` 重建包装。

6. **`run_pump_design` 余量参数定名 `npsh_margin_m`（2026-12-27 修正）**：原设计参数 `margin` 在 v1.12.0 初版实现中仅回显未参与计算；现改名 `npsh_margin_m`（0–100 m）并真实接入本次内存中的 `saved["margin_m"]` 副本（同时传给 `lines_for` 与 `compute_view`），只影响当次 NPSH 余量与阈值、绝不写回 `pump_selection`，与扬程设计系数 `design_margin` 明确区分。同时补齐 `export_case_files` 四种格式（`workbook` / `aipack` / `pipe_docx` / `hx_docx`）回归，以及 `tools/check_public_safe.py` 对常量 `ErrorCode.INTERNAL` 不判作 `.internal` 内部域名的误报豁免（不改动 git 历史）。

### 本期未做 / 未验证项
- **HTTP / CLI 进程间互斥未接线**：`Local\Casebook.AspenLiveRead` 目前只在 MCP worker 的 `call_exclusive` 内持有；HTTP `read_job.py` 与 CLI 实时读取尚未套同一把命名互斥锁，GUI 与 MCP 同时实时读同一 Aspen 仍需避免。
- **`Casebook-Desktop.exe`（`--windowed` + pywebview 桌面壳）已打包补测通过（2026-12-26，v1.12.0）**：此前本机隔离包目录未装 `pywebview`，仅实测了浏览器版 `Casebook.exe` 与源码 `app/desktop.py --mcp`；装好 `pywebview` 后执行 `python -m tools.build_exe --desktop --onedir` 打出桌面 onedir 包并实测：`/api/version` 返回 `1.12.0`（`frozen: true`）、`import.js` 返回 200、离线导入 `/api/import/preview` 正常解析合成流股；`Casebook-Desktop.exe --mcp` 完成 stdio `initialize` + `tools/list` 握手并返回 14 个工具（实测环境已用 `requirements-mcp.txt` 提供 MCP SDK）。补充说明：`--windowed` 桌面壳在部分非交互会话下运行 `--smoke` 时隐藏 WebView 自检窗口不会自行关闭，发布自检宜用独立端口 HTTP 探测加 `--mcp` 管道测试组合。
- **Streamable HTTP、删除工况工具、衡算工具**：均未开放；第一期仍为 stdio + 14 工具。
- **离线 `.bkp` 适配器已完成真机对拍并支持真实向量解析（2026-12-26 晚更新）**：查明 `<U>` 是 `IDSET` 量纲号 `<D>` 对应的 `Unit Table` 量纲内部变体序号后，已按 `LSET`/`IDSET`/`UNITSET` 实现真实向量解析模式（`bkp_source._read_vector_bkp_bundle` + 纯单位常量 `bkp_unit_table.py`），`unit_dict_status="unit_table_com41_verified"`；与在线只读 COM `reader.read_case` 黄金对拍在流股标量、组成、设备主结果、泵参数、连接与判据收敛结论上全部一致。无 `IDSET`/`LSET` 的旧合成格式仍走兼容路径（`synthetic_unverified`）。MCP 的 `preview_offline_import` / `commit_offline_import` 与首页离线导入共用 `OfflineImportService`，自动获得该能力。塔板温压 / 气液流量 / 负荷剖面已离线解析入库；未覆盖项（塔板逐板组成、标况体积流量基准单位等）见 `docs/offline-import-plan.md`。全过程未向仓库写入任何真实文件名、位号或读数。

## 1. 目标、非目标与本次地基阶段已落地地基

### 1.1 目标（用户已拍板）

1. **AI 主入口是本地 MCP Server**，优先 `stdio`（不开网络端口、不需要 OAuth，适合单机个人工具）。仅保留 Streamable HTTP 作为后续扩展位，不在第一期启用。
2. **第一期四类能力全部覆盖**：
   - 查询分析已入库工况；
   - 触发 Aspen 实时读取与补数（复用现有只读 COM 读取，绝不写模型）；
   - 运行选型与工程计算（泵、管路、换热器、衡算，纯计算不碰 Aspen）；
   - 导出文件与写本地库（含离线导入、实时读取入库）。
3. **权限边界**：查询与纯选型计算自由调用（`readOnlyHint=true`，无需弹确认）；**Aspen 实时读取、写库/导入、导出写盘**均需确认（协议层 `elicitation` 表单优先，无表单能力的宿主走启动参数预授权）。
4. **未来免安装 exe 开箱提供 `--mcp`**：`Casebook-Desktop.exe --mcp` 不启动 GUI、不弹 pywebview 窗口，纯 stdio 通信，体积增大可接受。
5. 本次地基阶段允许为干净契约调整接口；CLI / HTTP 与 MCP 共用同一套服务层，不各写一套业务逻辑。

### 1.2 本次地基阶段已落地的地基（已实测通过，非纸面规划）

- 中性来源层 `app/provenance.py`：`SourceKind`（`aspen_com` / `aspen_bkp` / `csv_template` / `xlsx_template`）与 `SourceInfo`（`kind` / `origin` / `sha256` / `imported_at` / `parser_version` / `warnings` / `gaps`，`as_dict()` 可 JSON 序列化）。
- 存储层 `app/store/db/` 包：`cases` 表新增 `source_kind`、`source_json` 两列（旧库经 `_ADDED_COLUMNS` 自动 `ALTER TABLE` 迁移）；`writer.save_case(conn, case, source=None)` 写入 `source_json` 并在单事务内执行；无 `source_json` 的旧工况由 `CaseService` 读侧回填为 `aspen_com`。
- 服务层 `app/services/`（零 HTTP 依赖，`tests/test_architecture.py` 用 AST 守护）：
  - `errors.py`：`ErrorCode`（`validation_error` / `not_found` / `conflict` / `confirmation_required` / `aspen_unavailable` / `source_unsupported` / `source_invalid` / `internal_error`）与 `ServiceError`（`.as_dict()` 返回 `{"ok": false, "error": {"code", "message", "details"}}`）。HTTP 状态码仅作为 `ServiceError.status` 字段存在，MCP 层**不把 HTTP 状态码暴露给模型**，只返回 `error.code`。
  - `confirmation.py`：`ActionAuthorizer(preauthorized_actions)`、`grant_human_approval(action, resource, payload, ttl_sec=300)` 签发进程内一次性 `ApprovalGrant`（HMAC 签名 + nonce 防重放 + TTL 过期校验，`__reduce__` 抛 `TypeError` 禁止 pickle/序列化外泄），`authorize(action, resource, payload, grant)` 校验后**立即消费 nonce**（一次性、防改参、防跨动作复用）；`preauthorized(action)` 支持精确 action 或 `"*"` 通配（设计上 MCP 默认**不**授予 `"*"`）。
  - `sources.py`：`CaseSourceAdapter` 协议、`SourceRegistry`、`SnapshotReadOptions`、`SnapshotBundle`、`normalize_snapshot`（只补齐 12 个顶层容器的结构并更新 `stats` 计数，**绝不给温度/压力/流量等物理量补 0**）。
  - `cases.py`：`CaseService(db_path)`（连接上下文 `connection()`、`list_cases()`、`case_detail(case_id)`、`get_streams` 等需经 `with svc.connection() as conn: db.read_*` 读取、`save_bundle(bundle, inherit_pv=True)`、`save_snapshot(...)`、`case_source(case_id)`，任何子表写入失败整批 `rollback`）。
  - `live.py`：`LiveAspenGateway` 协议、`ComAspenGateway`（延迟导入 `app.aspen.reader`，无 pywin32/Aspen 环境可导入模块不炸）与 `LiveReadService(gateway, case_service).read_and_save(...)`（附着已有 Aspen 或打开指定 `.apw/.bkp` 后**只读**抽取快照 → 单事务入库，返回 `LiveReadResult(case_id, source_kind, source, summary)`）。
- CLI 地基：`app/cli.py` 增加全局 `--json`（放在子命令前后均可），开启时 stdout **只输出紧凑 JSON**、成功 exit 0、业务错误按 `ServiceError.status` 映射非零退出码（`400→2`、`404→3`、`409→4`、其余 `→1`）；懒加载 `app.aspen`，纯查询命令在无 pywin32 环境下可用。

## 2. SDK 选型、依赖锁版本与打包体积

### 2.1 官方 Python SDK v2.4.1 实测事实（2026-12-25）

在隔离目录安装 PyPI `mcp==2.4.1` 并实测（含内存 `Client(srv)` 端到端调用）：

- 导入入口：`from mcp.server import MCPServer`（**不是**旧版社区习惯写的 `FastMCP` 命名导入；`mcp.server.mcpserver.server` 底层类别名为 `FastMCP`，但公共导出是 `MCPServer`）。
- 注册工具：`@srv.tool(name=..., title=..., description=..., annotations=..., structured_output=True)`。`@srv.tool()` 支持直接裸装饰或传参，支持 `async def` 工具函数。
- `ToolAnnotations`（`from mcp.types import ToolAnnotations`）在 Python 侧字段名是 **snake_case**：`title`、`read_only_hint`、`destructive_hint`、`idempotent_hint`、`open_world_hint`（序列化到 MCP wire 时由模型自动转 `readOnlyHint` 等 camelCase）。工具名字长实测上限校验为 ≤64 字符（本项目工具名均 ≤22 字符）。
- 返回结构：工具加 `structured_output=True` 且返回 `dict`（如 `dict[str, Any]`）时，客户端收到的 `CallToolResult` Python 属性为 `res.structured_content`（已还原为 Python `dict`）与 `res.is_error`（注意是 snake_case，wire JSON 上才是 `isError`）；当 `structured_output` 为默认 `None` 时，`structured_content` 实测为 `None`。因此**本项目所有 MCP 工具统一显式声明 `structured_output=True` 与返回类型 `dict`**。
- 上下文类型：`from mcp.server.mcpserver.context import Context`（高层 Context）。**踩坑提醒**：`from mcp.server import Context` 会 `ImportError`；`mcp.server.context.Context` 是低层 context（只有 `session` / `meta` / `request_id`，**没有** `client_capabilities` 属性），不要混用。高层 `Context` 具备 `ctx.session`、`ctx.client_capabilities`、`ctx.elicit(...)`、`ctx.report_progress(...)`；参数名写 `ctx: Context` 会被框架识别为依赖注入而不进入工具 `inputSchema`。
- 运行：`srv.run(transport="stdio")`（同步入口）或 `await srv.run_stdio_async()`；`MCPServer(name="casebook", version=__version__)` 构造实测通过。
- `mcp==2.4.1` 的 `Requires-Python` 为 `>=3.11`（与本仓库 Python ≥3.13 兼容），依赖中包含：`mcp-types==2.4.1`（**严格同版本锁死**，两者必须同步升级）、`pydantic`（Python <3.15 时 `>=2.12.0`）、`httpx2>=2.10.0`、`anyio`、`starlette`、`uvicorn`、`sse-starlette`、`jsonschema>=4.20.0`、`opentelemetry-api`、`pyjwt[crypto]`、`python-multipart`、`pywin32`（仅 Windows 标记）等。

### 2.2 依赖隔离策略

- 本次地基阶段**不把 MCP 塞进核心 `requirements.txt`**：未启用 MCP 的纯桌面用户与纯离线自测不应被迫装 Starlette/Uvicorn/OpenTelemetry 等重型依赖。
- 下一阶段实现 `app/mcp/` 时新增根目录 `requirements-mcp.txt`：首行 `mcp==2.4.1`（精确钉死，`mcp-types==2.4.1` 随之锁定），并用 `pip freeze` 或生成锁文件固定全部传递依赖，避免 `mcp-types` 单独升级造成协议模型不匹配。
- 免安装桌面版若承诺 `Casebook-Desktop.exe --mcp` 开箱可用，则 `tools/build_exe.py` 在构建该发行形态时需包含 `requirements-mcp.txt` 的依赖，并额外加 `--collect-submodules mcp --collect-submodules mcp_types`。
  - 本次地基阶段 `tools/build_exe.py` 已加上 `--collect-submodules app`（保障 `store/db/` 子包与 `services/` 等被动态加载的子模块打入包内），但**本次地基阶段未实际运行 PyInstaller 打包验证**（标注「未验证」，下一阶段发版前必须在干净机器上实测打包后的 `--mcp` stdio 握手与 GUI 启动两条路径）。
  - 体积预期：新增 `mcp` + `pydantic` + `uvicorn`/`starlette` 等，免安装包预计增大数十 MB（精确增量「未验证」，以实测打包目录大小为准）；用户已明确接受体积换开箱 `--mcp`。

## 3. 架构与模块划分

```
入口层        desktop.py --mcp  /  python -m app.mcp.server
                  │  仅做参数解析、依赖装配、stdio 启动，禁止 import app.web / pywebview
                  ▼
MCP 适配层    app/mcp/            （下一阶段新增；tests/test_architecture.py 已预留守护：不得 import app.api 或 http.server）
  server.py         MCPServer 实例工厂、统一异常 → ServiceError 映射、工具注册清单
  context.py        ServiceContext dataclass（cases/live/authorizer/stdio worker 引用）
  approvals.py      ConfirmForm、make_approval_resolver()（Resolve+Elicit）、enforce_approval()
  com_worker.py     AspenComWorker：专用 STA 线程串行执行 COM 任务（见 §6）
  tools/
    query.py        只读查询 6 个工具
    compute.py      纯选型计算 3 个工具
    import_tools.py 离线导入预览/入库 2 个工具（复用 offline-import-plan.md 的适配器）
    live_export.py  实时读取、文件导出、配置写入 3 个工具
                  │
                  ▼
应用服务层    app/services/  (CaseService / LiveReadService / SourceRegistry / ActionAuthorizer / ServiceError)
纯计算层      app/design/    (pump_selection / pipe.selection / heat.rating / mass_balance 等，纯函数不碰 COM)
存储层        app/store/db/  (查询、单事务写入、schema 迁移)
导出层        app/export/    (workbook / aipack / pipe_schedule / hx_schedule / report)
只读 Aspen    app/aspen/     (仅经 COM worker 在专用线程内由 LiveReadService / ComAspenGateway 调用)
```

**铁律**：
1. `mcp → services → (aspen / store / design / export / provenance)`；**任何情况下 `app/mcp/` 不 import `app.api`、`app/api/routes/*` 或 `http.server`**，也不绕过 `CaseService` 直接裸写 SQL 建工况。读取流股/设备/连接时通过 `CaseService.connection()` 上下文配合 `app/store/db/queries.py` 的 `read_streams` / `read_blocks` / `read_connections`（实现 `app/mcp/` 时可顺手在 `CaseService` 上补 `streams(case_id)` / `blocks(case_id)` / `connections(case_id)` 公共薄方法，供 HTTP 与 MCP 共用）。
2. 不在工具描述里写「你必须先调用 X 才能调 Y」之类的模型行为指令（这类话术既像 prompt injection 又会破坏组合自由度）；只写清本工具读什么、返回什么、不做什么（如「只返回当前页；需要全量请翻页 offset」）。确认流程由框架 `input_required` 自动完成，**不靠模型先调一个 `request_confirmation` 工具再自己传 token**。

## 4. 工具清单（14 个：Pattern A 一动作一工具，读写分离）

工具总数 14 个，处于 `build-mcp-server` 建议的 1–15 个低歧义区间；每个工具 `name` ≤64 字符、`title` 简洁明确，注解全部填齐（`ToolAnnotations` 蛇形字段）。`open_world_hint=False` 表示不访问开放互联网（Aspen 本机 COM 与本地 SQLite 属本机封闭环境）。

### 4.1 自由调用：只读与纯计算（10 个，均无需审批）

通用约定：`case_id` 均为正整数（`Field(ge=1)`）；列表类工具统一 `limit: int = Field(50, ge=1, le=200)`、`offset: int = Field(0, ge=0)`，返回 `{"ok": True, "items": [...], "total": N, "limit": L, "offset": O, "has_more": bool, "next_offset": int|None}`，并在 `meta` 里写明单位口径（温度 ℃、压力 bar（与 `streams.pressure_bar` 及 COM `RES_PRES` 节点换算口径一致）、流量 kg/h 与 kmol/h、功率 kW、扬程 m）。

| # | 工具名 (`name`) | `title` | `read_only_hint` | `destructive_hint` | `idempotent_hint` | 参数（关键项） | 内部调用与返回裁剪 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `list_cases` | 列出已入库工况 | True | False | True | `keyword: str\|None`、`limit/offset` | `CaseService.list_cases()`；只回 id、名称、模型名、收敛级别、来源 `source_kind`、创建时间与来源摘要，不回整份快照 |
| 2 | `get_case_detail` | 查询工况摘要与来源 | True | False | True | `case_id`、`include_gaps: bool=False` | `CaseService.case_detail()` + `case_source()`；返回收敛 `judge` 结果、设备/流股/连接计数、`unit_gaps` 计数与 `SourceInfo`（`origin` 默认只给文件名 `basename`，防止把个人目录全路径暴露给外部 AI 服务商，见 §8 隐私节） |
| 3 | `query_streams` | 分页查询流股物性 | True | False | True | `case_id`、`names: list[str]\|None`、`fields: list[str]\|None`、`include_composition=False`、`limit/offset` | `with cases.connection() as c: db.read_streams(c, case_id)`（组分在 `stream_components`）；默认剔除 `raw_json` 大字段，`fields` 白名单裁剪，杜绝一次吐出上千流股 × 全部物性撑爆模型上下文 |
| 4 | `query_blocks` | 分页查询设备结果 | True | False | True | `case_id`、`block_type: str\|None`、`names: list[str]\|None`、`fields: list[str]\|None`、`limit/offset` | `db.read_blocks()`；默认返回位号、类型、`duty_kw`、`power_kw`、`head_m`、`flow_m3h`、`pump_eff`、`status`、`message` 等常用列，`fields` 指定扩列 |
| 5 | `query_connections` | 分页查询流股设备连接 | True | False | True | `case_id`、`block: str\|None`、`stream: str\|None`、`direction: Literal["in","out"]\|None`、`limit/offset` | `db.read_connections()`；用于拓扑追踪与报错波及分析 |
| 6 | `compare_cases` | 对比两个工况差异 | True | False | True | `base_case_id`、`target_case_id`、`scope: Literal["streams","blocks","all"]="all"`、`limit/offset` | 基于 `db.read_streams` / `read_blocks` 做键对齐 diff（只回数值变化超阈或单侧存在的条目）；差异分析纯本地完成 |
| 7 | `run_pump_design` | 计算泵选型与校核 | True | False | True | `case_id`、`block_name: str`（必填，只算单台泵，防整厂批量重算超时）、`margin: float\|None` | 调 `app/design/pump_selection.py` 的 `compute_view` 与 `app/design/pump_line.py` 的 `compute`；只读工况参数做纯计算，**不写入** `pump_design` / 选型持久化表 |
| 8 | `run_pipe_design` | 计算单管段十步选型 | True | False | True | `case_id`、`stream_name: str`、`overrides: dict\|None`（白名单字段：允许流速、材质/等级、腐蚀裕量等） | 调 `app/design/pipe/selection.py` 的 `build(...)` 与十步 `step_*` 纯函数；返回推荐 DN/外径/壁厚、压降、流速与 V1–V22 校核项摘要（明确标注未实现项），不写库 |
| 9 | `run_heat_selection` | 计算换热器选型与评级 | True | False | True | `case_id`、`block_name: str`、`mode: Literal["select","evaluate"]="select"` | 调 `app/design/heat/params.py` 的 `build_design` 与 `app/design/heat/rating.py` 的 `select` / `evaluate`；纯计算返回型号编码、面积裕量与五态判定 |
| 10 | `preview_offline_import` | 预览离线文件导入 | True | False | True | `path: str`（`.bkp` / `.csv` / `.zip` / `.xlsx` 绝对路径或受信任目录内路径） | 调 `SourceRegistry.resolve(path)` → 适配器解析 → 返回校验错误分级、流股/设备/连接计数、将写入的 `SourceInfo`（含 gaps/warnings）、文件 `sha256` 与绑定哈希的 `preview_id`；**绝不写库** |

> 若后续衡算纯计算需求明确，可把 `compare_cases` 或单列 `run_balance_check`（映射 `app/design/mass_balance.py` 的 `build(...)` / `mole_balance.py` 的 `build(...)`）加入第 15 个名额；仍保持 ≤15 个，超过后按领域分组评估而非继续堆叠近义工具。

### 4.2 需要审批的副作用工具（4 个，`read_only_hint=False`）

审批动作（`action`）字符串集中定义在 `app/mcp/approvals.py` 顶部常量表，禁止散落在装饰器里拼字符串：

| # | 工具名 | `title` | `read_only_hint` | `destructive_hint` | `idempotent_hint` | 审批 `action` 常量（值） | 参数与说明 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 11 | `read_aspen_live` | 实时只读读取 Aspen | False | False | False | `aspen.read`（`save=False`）或 `case.import_live`（`save=True`） | `model_path: str\|None=None`、`save: bool=False`、`include_profiles: bool=False`。`save=False` 只附着现有 Aspen 会话读快照返回摘要、不落库；`save=True` 调 `LiveReadService.read_and_save` 入库并记 `SourceInfo.com()`。内部先经 `com_worker` 排队并在系统全局互斥锁内执行（§6） |
| 12 | `export_case_files` | 导出工况文件到本地 | False | False | True | `export.files` | `case_id`、`format: Literal["workbook","aipack","pipe_docx","hx_docx"]`、`out_dir: str\|None=None`、`overwrite: bool=False`。映射 `app/export/workbook.py:build_workbook`、`aipack.py:build_zip`、`pipe_schedule.py:build_pipe_docx`、`hx_schedule.py:build_hx_docx`；默认写到 `data/exports/<case_id>-<format>-<源名>/`，同名文件存在且 `overwrite=False` 返回 `conflict` 错误，绝不静默覆盖。幂等=True 指同参数同库状态生成等价文件，不覆盖已有文件 |
| 13 | `commit_offline_import` | 确认导入离线工况 | False | False | False | `case.import` | `path: str`、`preview_id: str`、`inherit_pv: bool=True`。审批通过后**重新计算文件 `sha256`** 并与 `preview_id` 绑定摘要核对（TOCTOU 防换文件）：不一致返回 `conflict` 要求重新 preview；一致则经适配器重新读取并调 `CaseService.save_bundle` 单事务入库，返回新 `case_id` 与 `SourceInfo` |
| 14 | `update_case_config` | 写入人工选型/边界配置 | False | True | True | `config.write` | `kind: Literal["pipe_settings","pump_design","section_boundary"]`、`case_id`、`payload: dict`（各 kind 独立 Pydantic 严格校验 schema，`extra="forbid"`）。只允许白名单键，禁止模型自由拼 SQL 或改任意配置；破坏性置 True 因为会覆盖人工既有配置，确认弹窗中展示覆盖前后键值差异摘要。第一期**不开放**删除工况工具（destructive 删除留到用户单独提出后另立契约） |

**错误返回统一格式**（`structured_output=True` 下所有工具返回 `dict`）：
- 成功：`{"ok": True, "data": {...}}`（或直接平铺业务字段并固定带 `"ok": True`；本设计统一平铺 + `"ok": True`，与仓库现有 API JSON 风格一致）。
- 失败：捕获 `ServiceError` 后返回 `svc_err.as_dict()`（即 `{"ok": False, "error": {"code": "...", "message": "...", "details": {...}}}`）并返回该 dict（不抛未捕获异常导致 MCP transport 层变成 `isError=true` 的纯文本堆栈；参数校验失败由 Pydantic 框架自动返回结构化参数错误）。未预期异常在 `server.py` 兜底转换为 `internal_error`，日志（含完整 traceback）写 **stderr**，模型只看到可操作的错误摘要。

## 5. 审批与确认：Resolve + Elicit 多轮方案（实测验证）

### 5.1 为什么不用三种常见替代方案

1. **不让模型先调 `request_approval` 拿 `confirm_token` 再传给 `execute`**：
   - token 可由模型自行伪造、重放、改参；跨会话/重启即失效或需要额外落库清理；更重要的是 `build-mcp-server` 指出 `readOnlyHint` 与宿主审批策略对此无感，模型可能把“用户没明确同意”的 token 直接塞进第二次调用。
2. **不把交互式确认寄托在 `await ctx.elicit(...)`（阻塞式 back-channel）**：
   - 在 `mcp==2.4.1` 实测：内存直连或部分 stdio 宿主 transport 下，`ctx.elicit` 底层 `session.elicit_form` 需要 server-initiated back-channel，实测抛出 `mcp.shared.exceptions.NoBackChannelError: Cannot send 'elicitation/create': this transport context has no back-channel for server-initiated requests`。只在部分客户端可用会导致行为随宿主漂移。
3. **核心用 SDK 2.x 原生 `Resolve` + `Elicit`（协议 `input_required` 多轮）**：
   - 跨传输一致（客户端以普通工具调用的多轮结果回传回答，不依赖 server 主动反向发 RPC 的 back-channel）。
   - 第 1 轮工具函数体**完全不执行**（框架在参数解析/resolver 阶段就短路返回 `input_required`），天然保证“未批准零副作用”。

### 5.2 已在 `mcp==2.4.1` 实测通过的行为与代码骨架

2026-12-25 用内存 `Client(srv, elicitation_callback=cb)` 实测（覆盖 accept / decline / 无 elicitation 能力三种场景）：

- 客户端声明了 `elicitation.form` 能力时：
  - `resolver` 函数被调用 **2 次**（第 1 轮返回 `Elicit(...)` 触发中断，第 2 轮携带 `input_responses` 恢复时再次执行 resolver 参数求解）；
  - 客户端 `elicitation_callback` 被调用 **1 次**（`params.mode == "form"`，`params.message` 为表单提示语）；
  - 工具函数体**只执行 1 次**；`approval` 注入类型为 `AcceptedElicitation`（`from mcp.server.elicitation import AcceptedElicitation`），其 `.data` 是已按 Pydantic schema 校验后的 `ConfirmForm` 实例（如 `approval.data.allow == True`）。
- 用户选择 decline：工具函数体同样执行 1 次，`approval` 注入 `DeclinedElicitation`（cancel 则为 `CancelledElicitation`），`.data` 为空；业务层判定非 `AcceptedElicitation` 后**不写库**。
- 客户端未声明 elicitation 能力：`ctx.client_capabilities.elicitation` 为 `None`；resolver 返回 `None` 时框架注入 `approval=None`（若 resolver 返回普通字符串占位，实测框架会包装成 `AcceptedElicitation` 且 `.data` 为该字符串——**因此绝不能用字符串占位表达“拒绝/未确认”**，无能力时必须返回 `None` 并由业务层判定拒绝）。

可直接落地的骨架（下阶段放 `app/mcp/approvals.py`）：

```python
from __future__ import annotations

from typing import Annotated, Any

from mcp.server.elicitation import AcceptedElicitation
from mcp.server.mcpserver.context import Context
from mcp.server.mcpserver.resolve import Elicit, Resolve
from pydantic import BaseModel, Field

from app.services.confirmation import ActionAuthorizer
from app.services.errors import ConfirmationRequiredError


class ConfirmForm(BaseModel):
    """Elicitation 表单只允许扁平基础类型;绝不收集密码/token。"""

    allow: bool = Field(description="是否允许本次操作执行（仅本次有效，不作为长期授权凭证）")


def make_approval_resolver(action: str, build_summary):
    """返回一个纯 resolver:给定参数签名,elicitation 两轮中重跑 N 次,因此严禁在 resolver 内做副作用或读 COM。"""

    async def _resolve(ctx: Context, payload: dict[str, Any]) -> Elicit | None:
        caps = getattr(ctx, "client_capabilities", None)
        elic_caps = getattr(caps, "elicitation", None) if caps is not None else None
        if elic_caps is None or getattr(elic_caps, "form", None) is None:
            return None
        summary = build_summary(payload)  # 纯数据摘要预览(前几条流股/路径/覆盖差异)
        return Elicit(f"[{action}] 请确认是否执行以下操作:\n{summary}", ConfirmForm)

    return Resolve(_resolve)


# 以 commit_offline_import 为例:approval 参数在 inputSchema 中被隐藏,由 Resolve 注入
async def commit_offline_import(
    path: str,
    preview_id: str,
    ctx: Context,
    approval: Annotated[Any, make_approval_resolver("case.import", _preview_summary_for_file)],
) -> dict:
    resource = path
    payload_fingerprint = {"preview_id": preview_id}  # 参与审批与凭证校验,改参即失效
    authorizer = services.authorizer  # services 由外层 register_tools(srv, services) 闭包捕获

    # 1) 启动参数预授权白名单命中:无需人类交互直接放行(仅限用户在配置里明确列出的 action)
    if not authorizer.preauthorized("case.import"):
        # 2) 仅当框架交付了表单且值为 True 才视作人类明确同意
        if not (
            isinstance(approval, AcceptedElicitation)
            and isinstance(getattr(approval, "data", None), ConfirmForm)
            and approval.data.allow is True
        ):
            raise ConfirmationRequiredError("case.import", resource, _safe_preview(path))
        grant = authorizer.grant_human_approval(
            "case.import", resource, payload_fingerprint, ttl_sec=60.0
        )
        # 3) grant 立即一次性消费(内部 HMAC 验签 + nonce 核销);不落库、不进返回值、不传给模型
        authorizer.authorize("case.import", resource, payload_fingerprint, grant)

    # 4) 授权通过后才执行真正的业务(校验 preview_id 文件哈希 → 解析 → CaseService.save_bundle)
    return await _do_import(path, preview_id)
```

（注：代码块中 `authorizer` 实际由 `ServiceContext` 提供——`Resolve` 的依赖注入容器与工具函数共享 `ctx`，把 `authorizer` 作为工具函数另一个带默认值的非公开依赖或在工具闭包工厂内捕获 `authorizer` 更干净；`build-mcp-server` 参考建议工具少闭包状态时用模块级注册工厂 `register_tools(srv, services: ServiceContext)` 捕获即可，`Context` 只负责读 `client_capabilities`。）

无 elicitation 能力宿主的降级路径（`Resolve` 返回 `None` 时直接落到 `ConfirmationRequiredError`）：
- MCP 客户端收到结构化错误 `code = "confirmation_required"`，`details` 含 `{action, resource, preview}`；模型可向人类转述“需要你在宿主侧批准此操作”，但**不能自己重试绕过**。
- 宿主支持表单但未展示/宿主不支持表单时，由人类用户在启动命令里显式加预授权参数：`Casebook-Desktop.exe --mcp --allow-action aspen.read --allow-action case.import`（`argparse` 重复 `--allow-action` 收集列表传给 `ActionAuthorizer(preauthorized_actions=[...])`）。
  - 默认空列表，**绝不默认 `["*"]`**；
  - 宿主配置 JSON 里也可写明 `--allow-action`，方便用户对自己信任的本地只读场景精确放开；
  - `destructive_hint=true` 的工具（`update_case_config`）**即便 `--allow-action` 预授权也不应被批量静默放开**——设计在 `approvals.py` 加一道硬规则：`config.write` 必须每次人类表单同意（或额外显式 `--allow-destructive-actions` 二次开关才允许预授权）。

## 6. Aspen COM 并发与跨进程安全（STA 单线程 worker + 进程间互斥）

### 6.1 问题背景

- pywin32 的 COM 对象有套间（apartment）线程亲和性：`pythoncom.CoInitializeEx` 在哪个线程初始化，COM 代理对象就只能由哪个线程调用。若直接在任意 async 函数里 `await asyncio.to_thread(read_aspen)`，不同次调用可能落到 anyio 默认线程池的不同线程，导致 `RPC_E_WRONG_THREAD` 或间歇性 COM 异常。
- 现有 HTTP 服务用 `ThreadingHTTPServer` 后台读 Aspen 任务锁；MCP server 是**独立进程**（宿主为每个 server 配置起一个 stdio 子进程）。MCP 进程与桌面 GUI/HTTP 进程可能**同时读写同一工况库 SQLite 或附着同一 Aspen 实例**。

### 6.2 双保险设计

1. **进程内：`app/mcp/com_worker.py` 专用单线程 STA 执行器**
   - 工具函数写成 `async def`，内部 `result = await com_worker.call(fn, *args, **kwargs)`。
   - `AspenComWorker` 内部用 `queue.Queue` + 唯一守护线程：线程启动时 `pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)`，循环从队列取 `(fn, args, kwargs, concurrent.futures.Future)`，在同一线程内执行 `fn` 并回填结果或异常，收到哨兵退出时 `pythoncom.CoUninitialize()`。
   - 注意 pywin32 对跨线程传 COM 对象仍不友好，因此**队列里只传纯 Python 参数**（`model_path`、选项 dataclass），在 worker 线程内部完成 `attach → read_case → 返回纯 dict 快照` 的全过程，绝不把 `session` COM 对象跨队列传回调用协程。
   - `LiveReadService` 接收 `ComAspenGateway`，但由 `com_worker` 包装 gateway 方法：`LiveAspenGateway` 协议不变，`McpWorkerAspenGateway` 把 `attach` / `read_case` 的实现委托给 `com_worker.call(...)`。HTTP `read_job.py` 已用 `LiveReadService`，两边可共享同一 worker 思路。
2. **进程间：Windows 命名互斥锁串行化 Aspen 实时读取**
   - 使用 pywin32 `win32event.CreateMutex(None, False, "Local\\Casebook.AspenLiveRead")` + `WaitForSingleObject(mutex, timeout_ms)`（带超时可配置，默认 600 秒；取不到锁返回 `ErrorCode.ASPEN_UNAVAILABLE` / `conflict` 提示“另一个 Casebook 实例正在读取 Aspen”）。
   - 读取完成后 `ReleaseMutex`（用 `try/finally` 保证异常释放）。Windows 同名 `Local\` 命名空间在同用户会话内跨进程共享（`Global\` 需管理员权限，不用）。
   - 下一轮接线 HTTP `read_job.py` 与 CLI `read` 时也套同一把命名互斥锁，保证 GUI 实时补数与 MCP 实时读取互斥。
   - COM 附着纪律保持现有约束：优先附着已打开的 Aspen（`attach(model_path)`），只读，不调用 `Run()` / `Reinit()` / `Save()`，不强制关闭用户模型（除非该实例由本次 `open` 打开且用户显式选择关闭）。`app/aspen/` 目录的 `tests/test_architecture.py` 守护继续禁止引入写模型代码。

## 7. stdio 纪律与桌面壳 `--mcp` 入口

1. **stdout 绝对纯净**：MCP stdio 把每一行 stdout 当 JSON-RPC 消息解析。任何 `print(...)`、`logging` StreamHandler 默认指向 stdout、pywebview 启动横幅、`app.api` 启动打印，一旦混入 stdout 都会让宿主报协议解析错误。
   - 在 `app/mcp/server.py` 入口最前面配置 `logging.basicConfig(stream=sys.stderr, ...)`，并用上下文管理器/重定向防护兜底捕获意外 `print` 到 stderr（同时加测试：对子进程跑 stdio 初始化握手后逐行 `json.loads` 校验 stdout 每一行都是合法 JSON-RPC 帧）。
   - 第三方库（openpyxl、win32com 某些加载提示）若写 stdout，在 `main()` 里 `sys.stdout` 换成 `TextIOWrapper(sys.stdout.buffer, ...)` 之前先 dup 原 stdout fd 给协议 writer，其余 `sys.stdout` 指向 `sys.stderr`——下一阶段实测 PyInstaller `console=False` 窗口子系统下的 stdout fd 行为（**未验证项**：无控制台 exe 的 fd1 管道继承，需在打包验证清单中专门实测，若有坑则改为子进程协议 fd 或显式 `sys.stdout = sys.stderr` 后把协议输出定向到保存的原 fd1）。
2. **`desktop.py` 分流位置**：在文件顶部 `import` pywebview / 创建窗口 / 启动 HTTP server **之前**先检查 `sys.argv`（或极早阶段 `parse_known_args`）：
   - 若含 `--mcp`：调用 `app.mcp.server.main()`，解析 `--db`（默认走 `app/paths.py` 的可写数据目录 `data/cases.db` 解析逻辑，与 GUI 同库）、`--allow-action`（可多次）、`--model-path`（可选默认附着目标），随后直接 `return` / `raise SystemExit(code)`。
   - 保证 `--mcp` 路径**绝不 import `webview`、绝不 `ThreadingHTTPServer`、绝不弹错误 messagebox**（错误只走 stderr + 非零退出码）。
3. **宿主配置示例**（写文档给未来使用者，不写死个人机器路径，用占位符）：
   - 开发环境：
     ```json
     {
       "mcpServers": {
         "casebook": {
           "command": "python",
           "args": ["-m", "app.mcp.server", "--db", "D:\\path\\to\\Casebook\\data\\cases.db"],
           "cwd": "D:\\path\\to\\Casebook"
         }
       }
     }
     ```
   - 免安装桌面版（打包验证通过后）：
     ```json
     {
       "mcpServers": {
         "casebook": {
           "command": "C:\\Tools\\Casebook\\Casebook-Desktop.exe",
           "args": ["--mcp", "--allow-action", "aspen.read"]
         }
       }
     }
     ```

## 8. 隐私与数据最小化（AI 出口脱敏）

MCP 工具结果会直接离开本机进入 AI 模型上下文（可能是云端模型），必须默认最小化暴露：

1. **路径脱敏**：`SourceInfo.origin` 在库内保留完整来源路径以便本机追溯，但 `get_case_detail` / `list_cases` 返回给 MCP 的 `source` 摘要中，`origin` 默认只保留文件名（`Path(origin).name`），参数加 `include_full_path: bool = False`（仅当用户本地明确需要且开启时才回完整路径）。同理 `model` 快照里的 `path` 默认裁剪为文件名。
2. **大对象裁剪**：`raw_json` / 完整塔剖面 `profiles` / 全量 `errors` 日志默认不返回；需要时显式 `fields=[...]` 或单独分页查询。单次工具响应设软上限（目标 ≤ 32 KB 序列化文本或 ≤ 100 行对象，超限截断并附 `has_more=true` + `truncated_fields` 提示，绝不悄悄截掉一半数值却不告知）。
3. **不向模型暴露内部安全材料**：`ApprovalGrant`、HMAC 密钥、nonce、预授权列表完整内部状态均不进入工具返回值或工具描述。`ConfirmationRequiredError` 只暴露 action 名、人类可读预览与所需确认动作。
4. **无凭证收集**：Elicitation 表单只收集本次布尔确认（或未来非敏感的枚举选项），绝不通过表单收集 Aspen 许可证密码、网络账号或 API Key。

## 9. 测试与验收策略（全部离线可跑，CI 无 Aspen）

下一阶段新增 `tests/test_mcp_server.py`，复用本次地基阶段已验证的 `mcp` 内存 `Client` 模式（CI 若 `requirements-mcp.txt` 单独安装则在 CI 加一步或把 `mcp==2.4.1` 纳入 `requirements-dev.txt`；推荐纳入 `requirements-dev.txt` 以便五道闸门第 4 步 `pytest tests/ -q` 自动跑到，主 `requirements.txt` 仍干净）：

| 场景 | 构造方式 | 断言 |
| --- | --- | --- |
| 工具 schema 与注解合规 | `await srv.list_tools()`（或用 SDK 提供的 list_tools） | 工具数 ≤15、名字 ≤64 字符、每个都有非空 `title`；只读工具 `readOnlyHint=True` 且 action 为空；副作用工具 `readOnlyHint=False` |
| 只读工具自由调用 | 内存 `Client(srv)` 直接调 `list_cases` / `query_streams` | 不触发 `elicitation_callback`；返回 `ok=True` 与 `structured_content` 非空；分页 `limit/offset/has_more` 正确 |
| 审批 accept 只执行一次 | `elicitation_callback` 计数器返回 `ElicitResult(action="accept", content={"allow": True})` | callback 恰好调用 1 次；假网关读取/写库副作用恰好发生 1 次；返回 `ok=True` |
| 审批 decline / cancel 零副作用 | callback 返回 `action="decline"`（或 `"cancel"`） | 目标函数体业务写库未执行（SQLite 工况数前后不变；假 Aspen gateway 未被调用） |
| 无 elicitation 能力拒绝 | `Client(srv)` 不声明 elicitation 能力 | 返回 `error.code == "confirmation_required"`，含 action 与 preview，库不变；不给模型任何可重放 token |
| 字符串占位防绕过 | 单测 resolver 直接对无能力上下文返回 None 的契约 | 业务层校验 `isinstance(approval.data, ConfirmForm)`，非表单类型一律拒绝 |
| `--allow-action` 预授权白名单 | `authorizer = ActionAuthorizer(["aspen.read"])`，调 `case.import` | `aspen.read` 直通；`case.import` 仍需审批；`"config.write"` 不能被普通预授权绕过 |
| `preview_id` TOCTOU 防换文件 | preview 后修改临时文件字节，再 commit 并人工 accept | commit 检测 `sha256` 不符返回 `conflict`，原工况库无新增 |
| COM 线程亲和性 | 假 gateway 记录 `threading.get_ident()` | 多次并发 `read_aspen_live` 调用全部在同一个 STA worker 线程执行，且互斥锁使并发数为 1 |
| stdio 纯净度与 PyInstaller | 子进程启动 `python -m app.mcp.server` 做真实 stdio `initialize` + `tools/list` | stdout 每行均可 `json.loads`，stderr 可含日志；打包后 exe `--mcp` 重复同样测试（打包验证阶段执行） |
| 架构反向依赖守护 | `tests/test_architecture.py`（已内置预留检查） | `app/mcp/` 一旦出现任何 `import app.api` / `http.server` 立即红 |

## 10. 分期落地顺序（下一阶段建议）

1. 落 `requirements-mcp.txt`（锁 `mcp==2.4.1` 全依赖），`requirements-dev.txt` 增加 `mcp==2.4.1` 保证测试覆盖。
2. 实现 `app/mcp/com_worker.py` + 进程间命名互斥锁（先写单测验证 STA 线程一致性），把 `LiveReadService` 接上 `com_worker` 网关包装器。
3. 实现 `app/mcp/approvals.py` 与 `server.py` 骨架 + `tools/query.py`、`tools/compute.py`（先跑通 10 个自由工具与内存 Client 测试）。
4. 实现 `tools/import_tools.py` 的 preview/commit（依赖离线导入适配器，详见 [`offline-import-plan.md`](offline-import-plan.md)）与 `tools/live_export.py` 的 3 个审批工具。
5. 修改 `desktop.py` 极早分流 `--mcp` 与 `--allow-action`，CLI `app/cli.py` 同步支持 `--allow-action` 不需要（CLI 直接由人类在终端敲命令本身即人类意图，CLI 默认执行写库；只有 MCP 这一非人类直连入口走 ActionAuthorizer）。
6. 更新 `tools/build_exe.py` 收集 `mcp` / `mcp_types` 子模块，实测免安装包在 Windows 上双击启动 GUI 与 `--mcp` stdio 双路径；跑完五道闸门与 `tools.check_public_safe` 后按功能粒度提交。
