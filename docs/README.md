# docs/ — 文档

本目录同时服务两类读者：**只想把软件用起来**的看第一张表，**改代码、发版本**的看第二张表。
只读其中一张也能查清自己的问题，不必从头翻到尾。各篇开头标了受众（面向使用者 / 面向开发者）；
三册计算说明书例外——它们的正文直接导出 Word，受众由标题与上表标明。

## 一、使用指南与计算口径（面向软件使用者）

装软件、读工况、看报告、核对某个数为什么这么算时读这里；不需要懂代码。

| 文档 | 内容 | 什么时候读 |
| --- | --- | --- |
| [`install.md`](install.md) | **安装与试用说明**：装 Python 与依赖、启动、接自己的 Aspen（含两个随读勾选项与泵/换热 Word 简表/台账入口）、没有 Aspen 怎么先看界面、数据在哪、常见问题 | 第一次装、发给别人测试时 |
| [`balance-report.md`](balance-report.md) | **衡算报告使用说明**：从哪进、报告结构、工段边界怎么确认、哪些数字不能当真 | 生成报告、核对报告数字时 |
| [`casebook-pipe-calc-manual.md`](casebook-pipe-calc-manual.md)（`.docx`） | **管路选型计算说明书**：口径、公式、校验码与算例，附代码映射附表 A-1。管道页「导出计算书」直接下发同名 `.docx` | 核对管道页数字、或质疑某个口径时 |
| [`casebook-pump-calc-manual.md`](casebook-pump-calc-manual.md)（`.docx`） | **泵计算说明书**：NPSH、扬程、轴功率、电机档位与算例，附代码映射附表 A-1。泵页「导出计算书」直接下发同名 `.docx` | 核对泵面板数字、或质疑某个口径时 |
| [`casebook-hx-calc-manual.md`](casebook-hx-calc-manual.md)（`.docx`） | **换热器选型计算说明书**：L1 公式、五态判定、溯源标签、15 列口径、L2 几何初选与 V15 复算算例。换热页「导出说明书」直接下发同名 `.docx` | 核对换热页数字、或判断某台为何是「参考／已拦截」时 |
| [`vacuum-external-pressure-check.md`](vacuum-external-pressure-check.md) | **真空外压圆筒／管线校核规范依据**：GB/T 150.1／150.3／150.4 条款溯源，含稳定性公式、加强圈、外压锥壳（7-26～7-39）、圆度要求与可填空输入表 | 做真空管线外压校核、查条款号或公式出处时 |
| [`../datasets/data-manifest.md`](../datasets/data-manifest.md) | **内置参数表清单**：每个 CSV 的依据标准、表号、行数、主键与合并规则（另见 `sources.json`） | 核对内置数值来源、或判断某条为什么被覆盖时 |

## 二、架构设计与开发归档（面向维护者）

改代码、加接口、录标准、发版之前读这里。各方案文档记录的是**当时的决策与边界**，
当前实现以源码与 [`tests/README.md`](../tests/README.md) 为准。

| 文档 | 内容 | 什么时候读 |
| --- | --- | --- |
| [`aspen-field-map.md`](aspen-field-map.md) | Aspen Plus COM 的**真实字段路径**（实测版本）与读取层子模块落点（`reader_fields.py` / `reader_streams.py` / `reader_blocks.py` 等）。流股、组成、设备、收敛、塔剖面都在这里 | 排错、二次开发、要加新字段之前 |
| [`api.md`](api.md) | 本地 HTTP 接口参考：覆盖路由表全部 79 条接口、安全闸与请求体/错误码约定、`python -m app.cli` 参数与 `--json` 契约 | 排错、写脚本或 MCP/外部集成时 |
| [`conventions.md`](conventions.md) | 文件命名、目录归属、README 与提交信息规范；§5 另含**界面文案与代码注释**准则（术语口径、状态提示字数、注释只写 Why／标准号／边界） | **新建／改名文件之前**，以及写界面文案或加注释之前 |
| [`ui-style.md`](ui-style.md) | **UI 规范**：颜色 token 三层结构、字号 5 档、圆角 3 档、间距网格、对比度底线、键盘与动效约定 | **改任何样式之前** |
| [`pipe-class-codes.md`](pipe-class-codes.md) | HG/T 20519.6 管道等级号规则 + 本项目约定（压力代号／顺序号／材质代号／绝热后缀） | 写管路选型代码、核对等级号之前 |
| [`pipe-selection-plan.md`](pipe-selection-plan.md) | 管路选型功能方案：口径、校验项与不做的事 | 改选型算法之前 |
| [`pump-selection-plan.md`](pump-selection-plan.md) | 选泵功能方案：泵参数从哪来、NPSHₐ 口径、中联选型入口、「不自动对接」的理由、选型台账的**改判与边界**（2026-11-15），以及两侧管段与管道页联动口径（§3.8，2026-11-19） | 改泵参数、两侧管段或核对选型判据之前 |
| [`heat-exchanger-selection-plan.md`](heat-exchanger-selection-plan.md) | 换热器选型方案（L1 条件与编码、L2 几何初选）：表结构、Aspen 字段映射、计算口径、溯源标签、边界拦截、标准表内置 + 外部覆盖与降级、分两期任务与自测 | 改换热器选型功能、或要判断某台换热器为什么被判「参考／拦截」时 |
| [`balance-report-plan.md`](balance-report-plan.md) | 衡算报告方案：质量守恒口径（0.5% 容差）、工段（界区）划分规则、能量汇总不重复计数、Word 报告结构 | 改衡算判定或报告格式之前 |
| [`v1-10-implementation-plan.md`](v1-10-implementation-plan.md) | **v1.10.0 技术实现方案（已落地）**：换热器物性缺口码与 EDR 四页签导出、管路 GB 50235 试压计算；含标准核对、文件清单、边界兜底与测试规划 | 回溯 v1.10.0 口径、或核对试压条款时 |
| [`mcp-server-plan.md`](mcp-server-plan.md) | MCP Server（stdio 为主）详细设计：**已落地**（2026-12-26）`app/mcp/` 14 工具、蛇形注解、`Resolve`+`Elicit` 多轮审批、STA COM worker 与互斥锁、stdio 与 `--mcp` 入口、PyInstaller 实测；文首列落地状态与原设计差异 | 修改 `app/mcp/`、宿主接入或排查 MCP 审批/打包问题时读（使用侧接入步骤见 `install.md` §10） |
| [`offline-import-plan.md`](offline-import-plan.md) | 离线 `.bkp` 与分层 CSV/Excel 模板详细设计：字段单位映射、不补 0、收敛告警、`preview_id` 防换文件、单事务入库。**已落地**（服务层 + HTTP 两条路由 + 首页导入弹窗 + `tests/test_offline_import.py`）；`.bkp` `<N>` 标签已真机对拍（量纲 `D` 内的变体号 `U`），**真实 `IDSET`/`LSET`/`UNITSET` 向量解析模式已实现并与在线 COM 对拍一致**（`unit_dict_status="unit_table_com41_verified"`），旧合成解析仅作无 schema 文件的兼容回退；流股焓、泵压降与塔板温压/气液流量/负荷剖面均已离线解析并入库对拍一致；未覆盖项（塔板逐板组成、标况体积流量基准单位等）见文档说明 | 修改离线导入解析器、模板列或 `SourceRegistry` / 来源元数据契约时必读（实现在 `app/services/bkp_source.py` / `bkp_unit_table.py` / `template_source.py` / `offline_import.py`） |
| [`calc-manual-changelog.md`](calc-manual-changelog.md) | 说明书**修订对照清单**（内部评审记录），逐条列改前／改后与依据 | 追溯某条口径的变更原因时 |
| [`pipe-standards-index.md`](pipe-standards-index.md) | 管路选型要用的国标表格**页码索引**：表 1／表 4／表 B.1 各在第几页、分页结构与校验方法（常用数值已内置，这里用于补录扩展） | 要录标准数据、或怀疑页码不对时 |
| [`pipe-standards-extract-prompt.md`](pipe-standards-extract-prompt.md) | **交给 AI 的录入提示词**：要哪几张表、三个 CSV 的文件名与列、格式硬要求、自检办法（用于补录，内置表已覆盖常用数据） | 自己要补标准数据时（整段复制给能看图的 AI） |
| [`pipe-material-code-prompt.md`](pipe-material-code-prompt.md) | **交给 AI 的材质代号判定提示词**：表 B.1 牌号如何落进 A–H、判定顺序与自检 | 新导标准表或标准换版、要补 `MATERIAL_CODE_BY_GRADE` 时 |
| [`install-text.txt`](install-text.txt) | `install.md` 的**纯文本版**（发布包根目录里改名为 `安装说明.txt`） | 打包发布、改安装步骤时 |

## 阅读顺序

**只想用软件**：`install.md` → 按页面看 [`balance-report.md`](balance-report.md) 或三册计算说明书里对应的一册；数字对不上时再查 `vacuum-external-pressure-check.md` 与 `datasets/data-manifest.md`。

**要改代码**：`install.md`（先把环境跑起来）→ [`aspen-field-map.md`](aspen-field-map.md)（数据从哪来、字段叫什么）→ 当前任务对应的方案文档（如管路选型：`pipe-selection-plan.md` + `pipe-class-codes.md`；泵参数与选型：`pump-selection-plan.md` + `aspen-field-map.md` §13）；动手前对一遍 `conventions.md` §5。

## 约定

- 结论里的数字必须**实测**，注明样本规模与工况号；没验证就写「未验证」，不估算当实测。
- 标准原文放 `standards/`（不入库，需自备），**只有规则摘要进 docs**；二次提取的数值参数表进 `datasets/`（只含数值，依据见 `datasets/data-manifest.md`）。
- 新增文档放本目录、文件名 kebab-case，并在上面两张表里选对应的一张加一行（内容 +「什么时候读」）。
- 门禁用例总数的唯一事实来源是 [`tests/README.md`](../tests/README.md)，方案文档只写带日期的快照。
