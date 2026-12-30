# tests/ — 离线回归用例

> **面向开发者**：本目录为源码/测试/维护脚本，普通软件使用者无需阅读或修改此处内容。

用例用 pytest 组织，但**不依赖 Aspen、网络或本机标准表**：判定、单位、焓平衡、管路选型、泵、换热器、HTTP、MCP Server（内存 Client 与 stdio 子进程，需 `requirements-dev.txt` 里的 `mcp==2.4.1`）与库一致性都能在普通 Python 环境里跑。

```bash
python -m pytest tests/ -q                 # 全部
python -m pytest tests/test_pump_line.py -q  # 只跑泵两侧管段
python -m tools.selftest                    # 统一薄入口:有 pytest 时经 pytest 跑全量 tests/,无 pytest 显式降级
python -m tools.selftest --db samples/case-23-error.db  # 在原库临时副本上追加库一致性检查(不改原库)
python -m tools.selftest --db samples/case-23-error.db --db-only  # 只核对用例发现完整性 + 临时副本库一致性(CI 用,不重复跑 pytest)
```

2026-12-30 实测（Python 3.15、Node 20.20.2）：`pytest tests/ -q` **268 passed**；`tools.selftest --db samples/case-23-error.db` 输出 **268 passed / harness 断言新增 2893 条 / 库内一致性通过**（有 pytest 时经 pytest 跑同一批全量用例，harness 断言数指测试函数内部经 `tests/_harness.py` 累计的断言次数）；`--db-only` 模式只跑覆盖完整性核对与临时副本库一致性检查，供 CI 避免重复跑两遍全量 pytest；`node tools/check_render.mjs` **383 条断言通过**（`app.js` 入口可达 27 个模块、`static` 下共 28 个（`theme-init.js` 为独立入口），含全量静态 import 检查、vm 渲染断言与 27 个模块原生 `import()` 冒烟，0 网络请求；覆盖对比表头与竞态、报告全选三态、窄窗滚动提示）。本仓库 CI 用 Python 3.13 与 Node 20（配置口径见 `pyproject.toml`；本地以 Python 3.15 / Node 20.20.2 实测，未在本地单独验证 Python 3.13）。

## 文件

| 文件 | 内容 |
| --- | --- |
| `_harness.py` | 断言与公共辅助：`check`（强制首参 `label` 为字符串，拦截写反成 `check(cond, label)` 导致的假绿灯）/ `check_eq` / `check_close`、`REPO_ROOT`、前端 JS 拼接、`scratch_dir(label)`（在系统 Temp 建目录并注册 `atexit` 自动清理）；失败直接抛 `AssertionError`，pytest 能定位到行 |
| `_suite.py` | AST 自动发现 `tests/` 下 `test_*.py` 的顶层 `test_*` 函数（生成 `SPECS` / `CASES` 兼容子集，显式跳过自证用例 `test_suite.py` 防循环 import）与 `fallback_plan()`（挑出支持无参或 `tmp_path` 的子集供无 pytest 降级执行） |
| `test_judge.py` | `reader.judge()` 判定与空模型 |
| `test_aspen.py` | 单位表、COM 节点树夹具回放、组成替换、组分字典 CAS / 中文名 |
| `test_balance.py` | 焓平衡、物料衡算、能量衡算与宽表 |
| `test_report.py` | 衡算报告导出、勾选设备、报错波及范围（本机 `data/cases.db` 存在时复制到临时目录再测，绝不动原库） |
| `test_pipe.py` | 管路十步选型、V1–V22 校核(V1 为历史校验、V14 未实现)、标准表导入 / 版本化、管道等级表、Re / λ / Σhf |
| `test_pipe_pressure.py` | GB 50235-2010 §8.6 试压:纯函数 / 校验码 V18–V22 / 参数 HTTP 往返 |
| `test_pump.py` | 泵派生量、p_v 读取 / 存储 / 沿用、设备表泵列、分类导出、选泵提示词（覆盖全部表头），以及台账在分类/整本 Excel、AI 包与泵 Word 间的往返一致性 |
| `test_pump_line.py` | 泵两侧管段：L / Σζ / ΔZ / 管件 → Σhf、双 NPSH 基准（法兰含速度头 / 上游液面）、调节阀与设备压降、多流股压力对齐、两相管段保护、台账电机核对与部分清空存储，以及 `pipe_run` / `pipe_setting` 的读写与版本冲突 |
| `test_pump_line_store_architecture.py` | 泵管路取数端口：`app.store` 导入时绑定 `PumpLineStore`、未绑定报错可读；`pipe_setting` / `pipe_run` / 旧泵设计数据均经端口读取；`design/pump_line_context.py` 不触 SQL 与 store |
| `test_pump_catalog.py` | 厂商曲线 CSV 与中联 12 列点表解析清洗、插值不外推与单点窗口匹配、SQLite 事务回滚、HTTP 导入/模板/匹配/清空闭环，以及内置中联官网表只读回退（不写库）、清空停用标记不复活、自定义导入覆盖内置 |
| `test_heat.py` | 换热器 L1 纯计算层：单位、LMTD、设计条件、边界拦截（<0.5 ℃ 硬拦 / 5 ℃ 内液冷器只告警）、管程分配、型号编码 |
| `test_hx_l2.py` | 换热器 L2：物性读取、标准表管道、几何水力、五态判定、压降/允许压降缺失禁 pass、污垢未选封顶、margin 进 L2 硬判、全量判定后截断与推荐排序、采用/导出一致性、物性缺口码与 EDR 导出 |
| `test_calc_manuals_consistency.py` | 计算说明书与 `app/design` 常量、多册公共阈值的一致性；复用 `tools/check_manual_refs.py` 检查全部交叉引用死链（管路 / 泵 / 换热三册）；`manual_facts` 事实抽取覆盖 `reader.py` 与 `reader_*.py` |
| `test_api.py` | HTTP 路由、请求校验、只读 GET 实跑；HTTP 用例的落盘隔离到系统临时目录；工段读取/保存/沿用回归（缺工况 404、正常保存 200、缺 revision 400、旧 revision 409 `stale_revision`） |
| `test_case_services.py` | 服务层下沉回归：设备表聚合与泵列回退、流股/设备对比字段与摘要、工段修订号冲突（`stale_revision`）/沿用、存储层空 revision 与状态解包、手填 CAS 的校验顺序与持久化 |
| `test_store.py` | SQLite 表结构、模型身份、旧库迁移与库一致性（在传入库 / 样本库的临时副本上跑 `open_db` 迁移，不写原库） |
| `test_tools.py` | 设备家族、塔剖面诊断、探针离线冒烟、示例库安装、`build_sample --from-db` 复制脱敏（`model_path`/`run_user`/`source_json.origin`/哈希清理且源库只读不改）、`check_public_safe` 误报豁免 |
| `test_build_exe.py` | 打包版本资源：版本元组解析、VS_VERSION_INFO 字段及默认取 `app.version.__version__`；可选签名的命令拼接、`CASEBOOK_` 环境变量优先与缺失降级、命令输出脱敏、签名失败分支（不启动真实 PyInstaller / signtool） |
| `test_paths.py` | `app.paths` 的只读资源 / 可写数据目录解析 |
| `test_update_check.py` | 检查更新:重定向解析、版本比对、失败降级(网络全挡在外部) |
| `test_services.py` | 服务层与来源契约：`SourceInfo` JSON 往返、`SourceRegistry` 多适配器冲突/未支持码、`normalize_snapshot` 不补 0 与 `utilities` 对象容器校验（拒绝数组，与 COM `read_utilities` 一致）、写库中途失败整批回滚、`CaseService` 来源读取与历史库回填、实时读取 `LiveReadService` 假网关测试（含 dict `utilities` 入库） |
| `test_offline_import.py` | 离线工况导入（全合成样本，含虚构真实 `IDSET`/`LSET`/`UNITSET` 向量语法）：`.bkp` 硬闸 / 旧合成片段兼容解析；向量模式 `(D,U)` 跨单位变体换算与 `UNITSET` 回退、溢出留 `None`、流股子记录聚合去重、`RPTSTAT` 诱饵不污染 `RSTAT`、带空格引号字符串对齐、`STRM_XY` 组成分片、块功率优先级与 `p_v`/`μ` 回填、`run_user`/`run` 脱敏；嵌套 LSET `&`/`#N` 展开、`STR_MAIN` 三项焓与 `m·h` 回退、`RAD_PRO2` 塔板剖面（抗 `RAD_PR2S` 干扰）与泵 `dp_bar`、含塔板逐级 duty 的 `check_db`；`HTX_STRM` 冷热侧回填与非冷侧 `side` 保留、换热器冷侧焓平衡、`HEAT` 能流股 `QCALC` 能量流、`MCompr` 的 `WNET`/`QNET` 回退与 `power_source`、`.apw` 导出指引报错及错误消息不带个人父目录；分层 CSV / ZIP / Excel 模板；预览-确认 `preview_id` 与 TOCTOU、单事务回滚；HTTP 导入入口 |
| `test_architecture.py` | AST 分层守护：`LAYER_ALLOWED_APP_ROOTS` 全量白名单 + `FORBIDDEN_APP_EDGES` 红线（含入口层反向依赖、下层越层边）；`design` 不碰 store / sqlite3 / SQL 字面量；中性层（`values`/`component_names`/`provenance` 等）零内部依赖、`store.db` 与 `services` 子模块无环；`app/mcp` 不依赖 `app/api` / `http.server` |
| `test_desktop_window.py` | 桌面窗口几何：逻辑像素换算（150% / 125% DPI 与回退为 1.0）、离屏 / 超工作区窗口钳制、自绘标题栏安装结果与 `ui_ready` 透传（不启动真实 WebView2） |
| `test_mcp_server.py` | MCP Server 离线回归（全合成 / 样本库临时副本）：STA worker 线程一致性与 `CoInitializeEx`/`CoUninitialize` 配对、命名互斥并发=1 与超时 503、会话句柄不跨线程；14 工具 schema 与 `readOnlyHint` 注解、10 个自由工具零 elicitation 与分页；`read_aspen_live` accept 单次 / decline / cancel / 无表单能力 / url-only 拒绝、`save=False` 不写库；`config.write` 预授权硬门槛、字符串占位与 nonce 防重放；离线导入 preview/commit、TOCTOU `conflict` 与导出防静默覆盖；三种 `config` payload `extra="forbid"` 与临时数据目录隔离；`python -m app.mcp.server` 与 `app.desktop --mcp` 子进程 stdio 握手 stdout 逐行 `json.loads` |
| `test_suite.py` | `_suite.py` 自动发现集合与 pytest 收集结果一致（排除自证用例 `test_suite.py` 防无限递归），防漏收集、防误 import `app.web` |

## 约定

- 断言统一写 `check(label, cond, detail)`（`label` 是字符串且放在第一个参数）；`_harness.check` 对非字符串 `label` 直接抛 `AssertionError`，防止历史遗留的 `check(cond, label)` 写法把非空中文标签当条件判真。`check_eq` / `check_close` 同样是标签在前。
- 新增用例直接写 `test_*.py` 顶层 `def test_xxx(...)`，**pytest 与 `tools.selftest` 都会自动发现，无需再手工登记清单**；改了文件顶部 docstring 不受影响。无 pytest 的降级模式只执行零 fixture 或仅依赖 `tmp_path` 的测试函数，其余用例会在终端明确列出跳过项（CI 与开发环境请安装 `requirements-dev.txt` 跑全量 pytest）。
- 涉及判定 / 单位 / 焓平衡 / 选型口径的改动，先跑本目录，再回算历史工况。
- 夹具在 `tools/fixtures/`，样本库在 `samples/`：**用例对仓库样本、夹具与本机 `data/` 原库一律只读**，任何 `open_db`（含触发迁移的 `open_db`）与写库测试都先在系统 Temp 的 `scratch_dir` 或 pytest `tmp_path` 里复制临时副本进行，绝不往仓库写数据、不遗留根目录 `tmp*` 目录。
- `tests/` 是包（有 `__init__.py`），从仓库根执行，避免相对导入失效。
