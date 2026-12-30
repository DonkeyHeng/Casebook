# HTTP 接口参考

> **面向开发者**：本文记录实现细节、口径与维护约定，普通软件使用者无需阅读；使用说明见 [docs/README.md](README.md) 第一张表。

工具是一个本地网页应用:Python 标准库 `http.server` 提供接口,前端是原生 ES Module(零构建)。
默认端口 `8000`,数据存在 `data/cases.db`(可用 `python -m app.api --port` 改端口,`--no-browser` 不自动开浏览器)。

## 接口一览

截至 2026-12-27 按代码清点，`app/api/routes/__init__.py` 中 `ROUTES`（51 条）与 `CASE_ROUTES`（28 条）共 **79 条**接口，
下表四组完整覆盖、无遗漏（含方法、路径与处理函数；运行期 `test_routes()` 也会核对表中 handler 均真实存在）。
新增接口只在对应域模块加方法、在 `ROUTES` 或 `CASE_ROUTES` 加一行，不要在 `do_GET` / `do_POST` / `do_DELETE` 里加分支。

路径占位符与代码正则严格对应：`{case_id}` 为整数工况 id（正则 `\d+`；下文旧称 `{id}` 即此参数），`{block}` 为设备/块位号，
`{stream}` 为流股名（含特殊字符时做 URL 编码），`{kind}` 仅限 `pipe` / `pump` / `hx`。

### 1. 服务、实时读取与全局元信息（9 条，`ROUTES`）

不依赖单个工况存在的服务级入口。

| 方法 | 路径 | 作用 | 处理位置（`app/api/routes/`） |
| --- | --- | --- | --- |
| GET | `/api/health` | 健康检查，返回 `{"ok": true, "db": "<库路径>"}` | `meta.py:get_health` |
| GET | `/api/version` | 当前版本号、Releases 页地址与运行形态(`frozen` = 是否为 exe);只读本地常量,**不联网** | `meta.py:get_version` |
| GET | `/api/read/status` | 读取任务进度 / 结果（前端 `READ_POLL_MS = 600` ms，即每 0.6 s 轮询） | `meta.py:get_read_status` |
| POST | `/api/read` | 起一次后台读取，立即返回 `{"ok": true, "job": ...}`；已有任务在跑时返回 409 与当前进度。body 可选 `{"include_composition": true}`（顺带读流股组成）与 `{"include_details": true}`（快照入库后顺带批量读泵详细参数回写 `blocks`、补换热器四端物性入 `hx_props` 缓存，校验来源模型与 RUNID，手填 `p_v` 不覆盖，复用已缓存物性；批读异常不影响主快照 `state=done`，原因写入状态字段 `details_error`） | `meta.py:post_read` |
| POST | `/api/shutdown` | 停止本地 HTTP 服务（另起 timer 线程执行 shutdown，返回 `{"ok": true}` 后服务退出） | `meta.py:post_shutdown` |
| POST | `/api/update/check` | **手动检查更新**：向 GitHub 查最新 tag 并与本地版本比对；不下载、不安装、不写盘（唯一主动出站请求） | `meta.py:post_update_check` |
| POST | `/api/sample/install` | 把内置示例工况装进当前库（**先备份原库为 `cases.db.bak`**）；首页「载入示例工况」按钮用它 | `meta.py:post_sample_install` |
| GET | `/api/compare` | 两个工况并排对比（**查询参数必填** `base=<id>` 与 `other=<id>`，缺或非法回 400） | `meta.py:get_compare` |
| GET | `/api/block-families` | 设备类型 → 设备家族（9 个页签分类键，`/export-family.xlsx?family=...` 用它） | `meta.py:get_block_families` |

### 2. 标准表、管道等级表、曲线库、配置、提示词与说明书（24 条，`ROUTES`）

全局配置与标准表导入入口；导入类接口对 body 大小与 JSON 结构的特殊约定见「通用约定」。

| 方法 | 路径 | 作用 | 处理位置（`app/api/routes/`） |
| --- | --- | --- | --- |
| GET | `/api/manuals/{kind}.docx` | 三册《计算说明书》Word 原件：`{kind}` 取 `pipe` / `pump` / `hx`，直接下发 `docs/casebook-*-calc-manual.docx`（不按工况现算） | `meta.py:get_manual_docx` |
| GET | `/api/pipe-tables` | 管路三张标准表录入状态与可用性（不需要工况） | `pipes.py:get_pipe_tables` |
| GET | `/api/pipe-standards` | 管路标准表导入弹窗状态：CSV 文件状态、目录与 `/api/pipe-tables` 汇总 | `pipes.py:get_pipe_standards` |
| POST | `/api/pipe-standards` | **导入管路标准表**：整单校验 → 写 `data/preview/std/versions/<时间戳>/` 并原子更新 `current.txt` 指针 → 立即重新加载（详见下文专节） | `pipes.py:post_pipe_standards` |
| GET | `/api/pipe-standards-prompt` | 「复制填写提示词」正文（管路标准表） | `pipes.py:get_pipe_standards_prompt` |
| GET | `/api/pipe-standards-template.zip` | 下载管路标准表空模板 zip（CSV） | `pipes.py:get_pipe_standards_template` |
| GET | `/api/piping-classes` | 当前管道等级表规则内容 | `pipes.py:get_piping_classes` |
| POST | `/api/piping-classes` | 保存管道等级表规则（写本机 `data/config/piping-classes.json`） | `pipes.py:post_piping_classes` |
| DELETE | `/api/piping-classes` | 清空用户管道等级表覆盖配置 | `pipes.py:delete_piping_classes` |
| GET | `/api/pump-spec` | 泵口径常量与阈值（NPSH、裕量等） | `pumps.py:get_pump_spec` |
| GET | `/api/pump-prompt` | 「复制选泵提示词」正文 | `pumps.py:get_pump_prompt` |
| GET | `/api/pump-catalog` | 当前厂商曲线库元信息与曲线摘要（本机未导入时只读回退内置中联官网表，不写库；手动清空写入 `builtin_cleared` 停用标记后返回 `available=false`） | `pumps.py:get_pump_catalog` |
| POST | `/api/pump-catalog` | **导入厂商选型库**：支持通用曲线 CSV（body `{"csv_text", "source_name?"}`）或文件上传（body `{"file_b64", "filename"}`，支持 `.csv` 含 UTF-8/GBK 与中联官网 12 列格式、`.xlsx` 经 `openpyxl` 读首表；单事务替换；JSON body 上限 12 MiB、文件字节上限 6 MiB；解析失败返回 400 且不改原库，中联点表脏行跳过计数） | `pumps.py:post_pump_catalog` |
| DELETE | `/api/pump-catalog` | 清空本地厂商曲线库并停用内置回退（幂等；不影响已保存的泵选型台账） | `pumps.py:delete_pump_catalog` |
| GET | `/api/pump-catalog-template` | 下载厂商曲线 CSV 空模板（UTF-8 BOM，含虚构示例行演示格式） | `pumps.py:get_pump_catalog_template` |
| GET | `/api/heat-config` | 换热器三份配置（污垢、参考 U、公用工程预设）及每项来源（builtin / user） | `heat.py:get_heat_config` |
| POST | `/api/heat-config` | 保存换热器配置覆盖（整体覆盖；写 `data/config/hx-*.json`） | `heat.py:post_heat_config` |
| DELETE | `/api/heat-config` | 删除用户配置覆盖、恢复内置默认 | `heat.py:delete_heat_config` |
| GET | `/api/hx-spec` | 换热器口径常量、L1/L2 阈值与枚举值 | `heat.py:get_hx_spec` |
| GET | `/api/hx-standards` | 换热器标准系列表状态（两份 CSV、当前版本与行数） | `heat.py:get_hx_standards` |
| POST | `/api/hx-standards` | **导入换热器标准表**：校验两份 CSV → 拼完整版本目录并试加载 → 原子切 `active.txt` 指针（body `{"files": {...}}`，上限 16 MiB） | `heat.py:post_hx_standards` |
| GET | `/api/hx-standards-prompt` | 换热器标准表填写提示词正文 | `heat.py:get_hx_standards_prompt` |
| GET | `/api/hx-standards-template.zip` | 下载换热器标准表空模板 zip | `heat.py:get_hx_standards_template` |
| GET | `/api/hx-edr-prompt` | EDR 送审提示词正文 | `heat.py:get_hx_edr_prompt` |

### 3. 工况查询与导出（29 条：`GET /api/cases` + `CASE_ROUTES` 28 条）

`CASE_ROUTES` 为按工况 GET 子路由：服务端先匹配路由（不认识的先回 404，不碰数据库），再校验 `case_id` 为整数并打开库、确认工况存在（不存在回 404），最后把已查出的 `case` 行交给 handler。

| 方法 | 路径 | 作用 | 处理位置（`app/api/routes/`） |
| --- | --- | --- | --- |
| GET | `/api/cases` | 已存工况列表（含 `source_kind` 来源标识） | `cases.py:get_cases` |
| GET | `/api/cases/{case_id}` | 单个工况详情（首页仪表盘所需的工况概览、连接条数、焓平衡四态与来源信息） | `cases.py:get_case` |
| GET | `/api/cases/{case_id}/streams` | 流股表 | `cases.py:get_case_streams` |
| GET | `/api/cases/{case_id}/streams/{stream}/composition` | 单条流股组成（含 CAS / 中文名 / `cas_source`）；没缓存就从当前 Aspen 读并缓存，模型不匹配或读不了时返回 409（见下节） | `cases.py:get_case_composition` |
| GET | `/api/cases/{case_id}/blocks` | 设备表 | `cases.py:get_case_blocks` |
| GET | `/api/cases/{case_id}/connections` | 设备 ↔ 流股连接关系（方向 / 换热器冷热侧 / 塔进料板 / 来源） | `cases.py:get_case_connections` |
| GET | `/api/cases/{case_id}/flowsheet` | 流程图数据（节点 = 设备、边 = 设备间流股、边界进料 / 产品） | `cases.py:get_case_flowsheet` |
| GET | `/api/cases/{case_id}/impact` | 报错设备的波及范围（流股不可用 / 仅告警） | `cases.py:get_case_impact` |
| GET | `/api/cases/{case_id}/pipes` | **管路选型**（实时算、不写库）；支持流速 / 压力 / 试压等查询参数；标准表未录全抛 `TablesNotReady` 时返回 409（详见下文专节） | `pipes.py:get_pipes` |
| GET | `/api/cases/{case_id}/pipe-settings` | 读取该工况已保存的管道页参数（与内置默认值合并） | `lines.py:get_pipe_settings` |
| GET | `/api/cases/{case_id}/lines/{stream}` | 读取单条流股的人工管段输入（未填时给空结构） | `lines.py:get_line` |
| GET | `/api/cases/{case_id}/pump-lines/migration` | 查看旧 Σhf 迁移建议清单（只读） | `lines.py:get_pump_lines_migration` |
| GET | `/api/cases/{case_id}/columns` | 塔设备列表 | `cases.py:get_case_columns` |
| GET | `/api/cases/{case_id}/columns/{block}` | 指定塔的逐板剖面数据 | `cases.py:get_case_column_stages` |
| GET | `/api/cases/{case_id}/sections` | 工段边界：自动草稿 + 已确认 + 合并结果与配置文件现状（工况不存在返回 404） | `meta.py:get_case_sections` |
| GET | `/api/cases/{case_id}/pumps/{block}/hydraulics` | 算 Σhf 的默认输入：进/出口流股、流量、密度、粘度、管路 DN 与内径、默认粗糙度 | `pumps.py:get_pump_hydraulics` |
| GET | `/api/cases/{case_id}/pumps/{block}/design-head` | 泵手填 ΔZ / Σhf / 管长 / Σζ / λ 口径；借自同模型旧版本时带 `source` | `pumps.py:get_pump_design` |
| GET | `/api/cases/{case_id}/pumps/{block}/selection` | 泵选型台账：`saved` 手填值（含 `npsh_basis` / `p_surface_bar` / `cv_dp_bar` / `equip_dp_bar`）+ 实时设计点、有效 NPSH 三态、电机核对（`motor_state` / `motor_check_text`）与综合结论（`selection_state` / `selection_reason`）；数值不落库，带 `sources` 来源 | `pumps.py:get_pump_selection` |
| GET | `/api/cases/{case_id}/pumps/{block}/catalog-match` | 用本地曲线库匹配该泵工作点（分段线性插值、样本流量区间外不外推）；查询参数可选 `flow_m3h` / `design_head_m`（手工覆盖设计点）、`head_margin`（默认 0.10，0~0.5）、`limit`（默认 10，1~50） | `pumps.py:get_pump_catalog_match` |
| GET | `/api/cases/{case_id}/export.xlsx` | 导出整本 Excel（标准表可用时含管路相关页签；管道一览表 Word 走 `/pipes.docx`） | `exports.py:get_export_xlsx` |
| GET | `/api/cases/{case_id}/export-family.xlsx` | 按设备分类导出当前分类 Excel（`family` 查询参数，键见 `/api/block-families`） | `exports.py:get_export_family` |
| GET | `/api/cases/{case_id}/pipes.docx` | 管道选型一览表 Word（九列，三线表骨架） | `exports.py:get_export_pipes_docx` |
| GET | `/api/cases/{case_id}/pumps.docx` | 泵选型一览表 Word（默认 15 列：实时设计点 + 人工台账 + NPSH/电机综合核对；`?mode=initial` 导出 12 列初算简表（含台账型号与配套电机，无台账写 —）） | `pumps.py:get_export_pumps_docx` |
| GET | `/api/cases/{case_id}/export.ai.zip` | 导出 AI 分析包 zip（含 CSV 数据与说明） | `exports.py:get_export_ai` |
| GET | `/api/cases/{case_id}/balance-report.docx` | 物料与能量衡算报告 Word（`blocks` / `families` 查询参数取并集，不给为全部设备） | `exports.py:get_export_report` |
| GET | `/api/cases/{case_id}/heat` | 换热器选型 L1 一览 | `heat.py:get_heat_table` |
| GET | `/api/cases/{case_id}/heat/{block}` | 单台换热器详情（`l2.candidates` 全量返回判定行供筛选展开；部分物性按需从当前 Aspen 会话补读并缓存） | `heat.py:get_heat_detail` |
| GET | `/api/cases/{case_id}/heat-edr.xlsx` | 换热器 EDR 输入参数清单 Excel（四页签，含 `EDR物性`） | `heat.py:get_export_heat_edr_xlsx` |
| GET | `/api/cases/{case_id}/heat.docx` | 换热器选型一览表 Word（默认 15 列详细台账；`?mode=initial` 导出 12 列 L1 初算数值与状态简表，不跑 L2） | `heat.py:get_export_heat_docx` |

### 4. 工况写入、离线导入与删除（17 条，`ROUTES` 中的写操作）

工况级 POST / DELETE 在 `ROUTES` 表中匹配；处理器内部自行校验工况 id 与请求体，副作用授权与错误语义见服务层。

| 方法 | 路径 | 作用 | 处理位置（`app/api/routes/`） |
| --- | --- | --- | --- |
| DELETE | `/api/cases/{case_id}` | 物理删除该工况及其明细（流股 / 设备 / 连接 / 塔剖面 / 组成等）；id 不存在返回 404 | `cases.py:delete_case` |
| POST | `/api/cases/{case_id}/pumps/{block}/pv` | 保存泵进口饱和蒸气压 `p_v` | `pumps.py:post_pump_pv` |
| POST | `/api/cases/{case_id}/pumps/{block}/design-head` | 保存设计扬程手填参数（body `{dz_m, hf_m, l_m, zeta_json}` 等；全空表示清除） | `pumps.py:post_pump_design` |
| POST | `/api/cases/{case_id}/pumps/{block}/selection` | 整份保存人工选型台账与附加设计输入（型号/名称/材质/台数/配套电机/NPSHᵣ/余量/`note`，以及 `npsh_basis`（`flange`/`surface`）、`p_surface_bar`（0.01~500 bar 绝）、`cv_dp_bar` 与 `equip_dp_bar`（0~1000 bar）；不收计算值，除默认 `flange` 基准外全空清除） | `pumps.py:post_pump_selection` |
| POST | `/api/cases/{case_id}/pumps/{block}/head-loss` | 按管路参数算 Σhf（body `{l_m, zeta_sum, d_mm?, eps_mm?, mu_cp?, method?, lam?}`，`method` 为 `colebrook` / `gu` / `manual`；**只算不存**） | `pumps.py:post_pump_head_loss` |
| POST | `/api/cases/{case_id}/pumps/{block}/streams` | 人工指定泵的吸入 / 排出侧流股 | `pumps.py:post_pump_streams` |
| POST | `/api/cases/{case_id}/pumps/inherit-pv` | 从同一模型更早工况沿用泵 `p_v`（带来源说明） | `pumps.py:post_pump_inherit_pv` |
| POST | `/api/cases/{case_id}/sections` | 保存工段（界区）边界（写 `data/config/sections.json`，按工况 id；不碰工况库快照）；工况不存在返回 404，body 须带 GET 返回的当前 `revision`（缺失 400，已过期 409 `stale_revision`） | `meta.py:post_case_sections` |
| POST | `/api/cases/{case_id}/sections/inherit` | **沿用上一工况**的工段边界（按模型身份 `same-version` / `same-path` 找同模型更早记录；工况不存在或没有可借记录返回 404） | `meta.py:post_case_sections_inherit` |
| POST | `/api/cases/{case_id}/lines/{stream}` | 保存单条流股对应的两侧管段人工输入（`pipe_run` 表，带版本号防并发覆盖） | `lines.py:post_line` |
| POST | `/api/cases/{case_id}/pipe-settings` | 保存管道页默认计算参数 | `lines.py:post_pipe_settings` |
| POST | `/api/cases/{case_id}/pump-lines/migrate` | 旧单一 Σhf 归属到吸入侧管段的迁移写入 | `lines.py:post_pump_lines_migrate` |
| POST | `/api/cases/{case_id}/components/cas` | **手填组分 CAS**（body `{component, cas}`，`cas` 为空表示清除）；按模型身份保存，只补空缺、不覆盖 Aspen 读到的 CAS | `meta.py:post_case_component_cas` |
| POST | `/api/cases/{case_id}/heat/{block}/design` | 保存单台换热器 L1/L2 设计输入（含 `utility_p_op_bar` 公用工程操作压力绝压 bar，0.01~1000；`margin` 0~1；`dp_allow_*` 须 >0；采用标准行写 `geom_source="standard"`；自定义几何写 `geom_source="manual"` 并校验尺寸/管程管数/管心距，非法返回 400） | `heat.py:post_heat_design` |
| POST | `/api/cases/{case_id}/heat/{block}/selection` | 保存单台换热器人工选型台账 | `heat.py:post_heat_selection` |
| POST | `/api/import/preview` | **离线工况导入预览**（不写库）：已运行 `.bkp` 或分层 CSV / ZIP / Excel 模板解析 → 返回 `preview_id`、计数、收敛判定、告警与缺失项（见下文专节） | `imports.py:post_import_preview` |
| POST | `/api/import/commit` | **确认离线导入**：核对文件 sha256 与预览收据一致后单事务入库；预览后文件被改返回 409 `conflict` | `imports.py:post_import_commit` |

## 流股组成 `/api/cases/{id}/streams/{流股}/composition`

`components` 每项带 `component`(Aspen 原名)/ `x_liq` / `y_vap` / `cas` / `cn`:

| 字段 | 内容 |
| --- | --- |
| `cas` | CAS 号;Aspen 里读不到(自定义组分)时为 `null` |
| `cn` | 中文名,按 CAS 查 `app/component_names.py` 的两级表(内置 Wikidata 大表 `datasets/names/` + 人工核对覆盖);查不到为 `null` |
| `cas_source` | `aspen`(从 Aspen / 模型文件读到) 或 `manual`(手填);都没有时为 `null` |
| `cas_found` / `cas_total` | 本条流股"认出几个 CAS"(含手填) / 组分总数,页面底部直接显示 |

**模型身份键**:`cases.model_hash`(模型文件内容 sha256)优先,老工况没有该列时
退回 `cases.model_name`(文件名)。**写入**一律用当前键,同名不同内容的两份模型不会被当成同一个。

**读手填数据的兜底(2026-11-19)**:内容哈希只说明"这一版内容",模型每保存一次就变一版。
当前键查不到时,按 `same-version`(同哈希)→ `same-path`(同文件路径)的顺序找同一份模型的旧版本;**借来的值必须带 `source` / `sources`**,页面标出"来自 #N"再由用户决定,
不静默换键,也不跨模型搬数值(只有文件名相同、路径不同的一律不借)。手填 CAS 会按组分合并旧版本,已有值不覆盖。

**手填 CAS 的规则**:存在 `component_cas` 表里,键 = (模型身份键, 组分),只能**补空缺** ——
该组分从 Aspen / 模型文件读得到 CAS 时以读数为准,手填不覆盖。显示上:"读不到 CAS"的组分
才会出现「补录 CAS」按钮;填了之后第一行用原组分名、第二行显示 CAS(查不到中文名时不编造)。

显示约定:**有 `cn` 就显示"中文名 + CAS"两行,悬浮**只**显示 Aspen 原名(用来对回模型里的叫法);
没有就只显示 Aspen 原名、不给悬浮。**
Word / Excel 两个出口刻意保持 Aspen 原名;AI 包的 `composition.csv` 用 CAS,没有 CAS 才退回原名。

---

## 管路选型 `/api/cases/{id}/pipes`

```
GET /api/cases/21/pipes?liquid=1.5&gas=15&two=8&pump_inlet=0.8&factor=1.15&floor=1.0&max_dn=1000&material=S30408
```

参数全部可省:不给查询参数时取该工况 `pipe_setting` 已保存参数,没保存过则用内置默认
(流速液/气/两相/泵入口、压力系数 `factor` 默认 1.15、附加压力 `pressure_add_mpa`、压力下限 `floor` MPa、DN 上限 `max_dn` 默认 1000、
牌号 `material`,以及 `pipe_type` / `weld_joint_factor` / `static_head` / `design_pressure` 与试压参数 `test_medium` / `test_temp` / `pneumatic_ok` /
`pneumatic_corr` / `test_pressure`)。只要带了任一受支持参数即按 `query` 口径覆盖并回 `options_source: "query"`(其余为 `"saved"` / `"default"`)。

响应:

| 字段 | 内容 |
| --- | --- |
| `rows` | 逐流股的选型结果 + 计算书(`dn` / `od_mm` / `wall_mm` / `grade_code` / `t_calc_mm` / `warnings` …) |
| `missing` | 没法选型的流股及原因(缺体积流量、超出 DN 表) |
| `summary` | 流股数 / 已选型 / 缺数据 / 有提示 |
| `validation` | `validate()` 结果:校验码 V1–V22（V1 为历史码无产出方、V14 未实现）的 `findings` 与等级计数 |
| `options` / `options_source` | 服务端**实际采用**的参数与来源（`query` / `saved` / `default`） |
| `tables` | 三张标准表的录入状态（含内置表与版本信息） |
| `pump_lines` | 泵两侧管段联动信息（与泵面板共用 `pipe_run` 与 `pump_line` 计算结果） |

**409** = 标准表没录全(`DN→外径` 或许用应力为空),响应里有 `error` 与 `tables`。
这时改参数不会让结果变好 —— 缺的是标准数据。

## 标准表导入 `/api/pipe-standards`

常用数值已随仓库内置(`datasets/pipe/`,只含数值、不含原文),正常安装无需导入;这个接口
用于用户补充冷门牌号 / 企业标准:导入只写本机 `data/preview/…`,按主键覆盖同名条目。
文件名固定:`t1-17395-table1.csv`、`t4-17395-table4.csv`(`D_mm`、`S_mm`)、
`t3-20801-tableB1.csv`(`标准`、`牌号`、`许用应力_<温度>…`)。

```
POST /api/pipe-standards
{"files": {"t1-17395-table1.csv": "<CSV 文本>", "t4-17395-table4.csv": "<CSV 文本>"}}
```

| 字段 | 内容 |
| --- | --- |
| `ok` | 是否写入;**任一文件不合格就整单不写**(不会留半份坏数据) |
| `errors` | 逐条原因:文件名不在白名单、乱码 / 非 UTF-8、缺列、行数不够、外径/壁厚/许用应力超出物理区间 |
| `warnings` | 非阻塞提示:表 B.1 许用应力随温度上升等疑似串列,导入仍成功;缺值点不参与比较 |
| `files` | 三个 CSV 当前状态(是否已录 / 行数 / 修改时间) |
| `status` | 同 `/api/pipe-tables` |
| `loaded` | 仅成功时给出:加载到的外径数(普通管 / 不锈钢)、许用应力覆盖的牌号 |

写入前会先把新文件与已有的拼进一个临时目录**试加载一遍**,外径或许用应力读不出来就拒绝;
写入时先在 `data/preview/std/versions/` 下拼出一整套 CSV 试加载,通过后原子改 `data/preview/std/current.txt` 指针
(失败整单不写、旧指针不动),随后立即替换内存里的表,下一次 `/api/cases/{case_id}/pipes` 就用新数据(不用重启服务)。
没有 `current.txt` 时读取侧回退旧目录 `data/preview/std/docx/`。

## 离线工况导入 `/api/import/preview`、`/api/import/commit`

解析与入库都在 `app/services/offline_import.py`（`OfflineImportService`）与两个适配器里，路由只做 HTTP I/O 与临时文件清理。

请求体两种形态（不用 Python 3.13 已删除的 `cgi`）：

| 形态 | 请求 | 说明 |
| --- | --- | --- |
| JSON 本机路径 | `{"path": "D:/.../x.bkp", "options": {...}}` | 预览返回 `preview_id`；确认再传 `{"path", "preview_id", "inherit_pv": true}` |
| 原始字节上传 | `Content-Type: application/octet-stream` + `X-Casebook-Filename`（URL 编码，后缀限 `.bkp/.csv/.zip/.xlsx`） | 服务端流式写入系统临时文件、请求结束即删；确认时把同一份文件连同 `X-Casebook-Preview-Id`（可选 `X-Casebook-Inherit-Pv: 0/1`）再传一次 |

- 请求体上限 `IMPORT_BODY_LIMIT = 64 MB`（与标准表 16 MB、普通 JSON 256 KB 分开），超出回 413。
- 成功响应带 `"ok": true`；失败响应为 `ServiceError.as_dict()`（`{"ok": false, "error": {"code", "message", "details"}}`）：415 `source_unsupported`（文件类型/头嗅探不符）、422 `source_invalid` / `validation_error`（解析与校验失败、空文件、超限）、409 `conflict`（`preview_id` 过期/被改、预览后文件被修改/删除、收据已使用）。
- 预览不写库；`preview_id` 是进程内 HMAC 预览收据（服务重启失效），确认入库成功后一次性作废。
- 支持来源：`aspen_bkp`（已运行 `.bkp` 文本备份，`DSET STREAM` / `DSET BLOCK` 缺失直接 422）、`csv_template`（单 `.csv` 或含 `meta.csv` + `streams.csv` 的 `.zip`）、`xlsx_template`（含 `meta` + `streams` 工作表的 `.xlsx`）。

## 使用注意

**写接口要带一个客户端标记头。** 所有 `POST` / `DELETE` 都必须带:

```
X-Casebook-Client: 1
```

**所有请求的 `Host` 必须是 `127.0.0.1:<端口>` / `localhost:<端口>` / `[::1]:<端口>`。**

这两条是防「任意网页向本机 8000 端口发请求」和「DNS rebinding 读数据」:

- 跨站页面要带自定义头会触发预检,而本服务不回应预检,浏览器直接不发请求;
- 假 `Host` 一律 403,所以把攻击者域名解析到 127.0.0.1 也读不到响应。

不满足时返回 **403**(而不是 400),方便和普通参数错误区分。浏览器里的页面本身就是同源的,
不需要额外配置;只有自己写脚本调接口时要注意。

- `{流股}` 要用工况里的流股名,特殊字符请做 URL 编码。
- 组成接口在「没缓存 + 当前 Aspen 不是这份工况的来源模型或已重跑」时返回 **409**,
  原因原样写在响应里,前端直接显示。
- 删除是物理删除,工况的明细(流股 / 设备 / 连接 / 塔板 / 组成)一并清掉。
- 导出 Excel 需要 `openpyxl`(见 `requirements.txt`)。

## 版本与检查更新 `/api/version`、`/api/update/check`

`/api/version` 只回 `app/version.py` 里的常量,不联网、不读 git(exe 内没有 `.git`):
`{"version": "1.13.1", "releases_url": "…", "frozen": false}`。

`/api/update/check` 是工程中**唯一的出站请求**,由用户在侧栏点击触发。实现用 `HEAD` 请求
`github.com/DonkeyHeng/Casebook/releases/latest`,从 302 的 `Location` 解析最新 tag;
不用 REST API 是因为未认证请求限额为 60 次/小时/IP(GitHub 官方文档),而这个端点不占配额。
请求只带 `User-Agent`,不跟随重定向、不携带任何本地数据、超时 5 秒。

| 字段 | 内容 |
| --- | --- |
| `ok` | 是否取到远端版本;离线 / 超时 / 响应异常时为 `false`,并给 `message` |
| `current` / `latest` | 本地版本号 / GitHub 最新 tag(可能为 `null`) |
| `has_update` | `true` 有新版本、`false` 已是最新、`null` 版本号非三段数字无法比对 |
| `release_url` / `releases_url` | 该 tag 的下载页 / Releases 总页;前端链接需过域名白名单 |
| `frozen` | 是否为 PyInstaller 单文件 exe(决定提示下载哪个包) |

**只提示,不执行**:接口不下载、不解压、不替换任何文件,升级由用户手动完成。
检查失败时 HTTP 状态仍为 200、`ok=false` —— 离线属预期情况,不是请求格式错误。
因为是 POST,同样要过 `X-Casebook-Client` 校验:任意网页不能借本地服务替用户发起外网请求。


## 通用约定（请求体、错误码、落盘与重启）

- **静态文件**：`GET` 且路径不以 `/api/` 开头时走 `_static()` 返回 `app/web/static/` 下前端静态资源；只有 `/api/*` 进入查表分发。
- **请求体上限与格式**：`POST` 的 body 若存在必须是 UTF-8 JSON **对象**（长度 0 视为 `{}`；坏 JSON、非对象、截断 body 都抛 `BadBody`）。
  默认上限 `JSON_BODY_LIMIT = 256 KiB`（`256 * 1024` 字节），超限返回 **413**；只有标准表导入 `POST /api/pipe-standards` 与
  `POST /api/hx-standards` 用 `STANDARDS_BODY_LIMIT = 16 MiB`（`16 * 1024 * 1024` 字节），body 形如 `{"files": {"<文件名>.csv": "<CSV 文本>"}}`。
- **错误与状态码**：错误响应统一为 JSON `{"error": "<可读原因>"}`（部分业务冲突另带上下文字段，如 `/api/read` 409 的 `job`、
  `/api/pipes` 409 的 `tables` / `setup`）。未匹配路由返回 **404**；`BadQuery` 参数错误返回 **400**；`ServiceError` 按其携带的
  HTTP 状态码返回；未捕获异常兜底返回 **500**（响应只给异常类型与消息）。
- **工段写入的修订号**：`POST /api/cases/{id}/sections` 的 body 需带 GET 返回的 `revision`。缺失时返回 400（`code: "missing_revision"`）；
  与当前值不一致或存储层锁内比较失败返回 409（`code: "stale_revision"`，附当前 `revision`）。这两类响应为 `{"ok": false, "code": ..., "errors": [...]}`；
  校验失败返回 400，工况不存在返回 404。
- **导出落盘位置**：`GET` 导出的文件字节直接随 HTTP 响应下发；前端在浏览器里触发下载，在桌面壳里由主进程改写到 `data/exports/`。
  计算说明书原件从 `docs/casebook-{pipe,pump,hx}-calc-manual.docx` 读取（打包版在 `_MEIPASS/docs`）。
- **改动生效规则**：前端 HTML / JS / CSS 改完刷新即生效；**Python 改动必须重启服务**（可用 `POST /api/shutdown` 或关闭窗口后重启）。

## 命令行入口 `python -m app.cli`

CLI 是**扁平 flag 组合**而非子命令（如 `python -m app.cli --cases --json`）。默认库路径优先级：`--db` 指定值 >
环境变量 `CASEBOOK_DB` > 默认 `data/cases.db`（由 `default_db_path()` 解析）。
查询本地库（`--cases` / `--show`）经服务层 `CaseService` 读 SQLite，不 import COM 模块；只有 `--list` / `--read` 惰性导入 `app.aspen.connect`。

| flag | 作用 | `--json` 行为与退出码 |
| --- | --- | --- |
| `--list` | 列出当前打开的 Aspen 模型 | 成功输出 `{"models": [...], "count": N}` 退出码 0（无打开模型时也是 0；不带 `--json` 且无打开模型时退出码 1）；COM / Aspen 不可用输出 `{"ok": false, "error": {"code": "aspen_unavailable", "message": ...}}` 退出码 1 |
| `--read` | 读取当前模型并入库（可配 `--model` / `--composition` / `--no-profiles`） | 进度文本走 **stderr**，stdout 保持纯 JSON：成功 `{"ok": true, "summary": ..., "source": ...}` 退出码 0；`ServiceError` 输出 `exc.as_dict()` 退出码 1 |
| `--cases` | 列出本地库已存工况 | 输出 `{"cases": [...], "count": N}`，退出码 0 |
| `--show ID` | 查看指定 id 工况明细（非 JSON 打印摘要，JSON 给完整对象） | 输出 `{"case": ..., "source": ..., "streams": ..., "blocks": ..., "connections": ...}` 退出码 0；id 不存在或出错输出错误 JSON 退出码 1（不带 `--json` 时 id 不存在同样退出码 1） |
| `--model PATH` | 配合 `--read` 指定要读取的模型路径（默认取第一个打开的） | — |
| `--db PATH` | 指定 SQLite 库路径 | — |
| `--composition` | `--read` 时连同流股组成一起读取（较慢） | — |
| `--no-profiles` | `--read` 时不读塔板剖面（CLI 帮助标注约快 10 秒） | — |
| `--json` | 让上述查询/读取命令输出机器可读 JSON 到 stdout | 无动作参数时只打印帮助并退出码 0 |

---

## 相关代码

| 文件 | 职责 |
| --- | --- |
| `app/version.py` | 版本号与 GitHub 仓库常量的唯一来源(运行期 / 发布包共用) |
| `app/api/server.py` | HTTP 外壳:安全闸、响应、静态文件、查表分发、启停 |
| `app/api/routes/__init__.py` | **接口清单的唯一来源**:路由表 `ROUTES` / `CASE_ROUTES` |
| `app/api/routes/cases.py` | 工况:列表、明细、流股 / 设备 / 拓扑、工段、组成、删除 |
| `app/api/routes/pumps.py` | 泵:设计扬程、水力、p_v、选型台账、厂商曲线库与泵选型 Word |
| `app/api/routes/pipes.py` | 管路:一览表、标准表导入、管道等级表、模板下载 |
| `app/api/routes/lines.py` | 两侧管段 `pipe_run` 读写与旧 Σhf 迁移 |
| `app/api/routes/heat.py` | 换热器选型表、详情、设计输入/台账、配置与标准表、EDR 与换热器 Word 导出 |
| `app/api/routes/exports.py` | 整本/分类 Excel、AI 包、管道 Word、衡算报告（换热导出在 `heat.py`） |
| `app/api/routes/meta.py` | 健康检查、版本、读取任务、工况对比、示例库、说明书 Word、关机与检查更新 |
| `app/api/routes/imports.py` | 离线工况导入：`/api/import/preview` 与 `/api/import/commit`（JSON 路径或原始字节上传） |
| `app/api/update_check.py` | 手动检查更新的版本比对与网络降级 |
| `app/api/read_job.py` | 读取后台任务(进度 / 状态机,可选顺带读组成或泵换热详细数据) |
| `app/api/detail_read.py` | 泵参数与换热四端物性批读逻辑（由 `read_job` 同线程调用，写缓存 / 回写泵字段） |
| `app/api/composition.py` | 组成按需读与缓存 |
| `app/api/hx_props.py` | 换热器四端流股物性按需读与 `hx_props` 缓存 |
| `app/services/cases.py` | 服务层工况读写与来源元数据（HTTP 与 CLI 共用） |
| `app/services/case_sections.py` | 工段边界服务：草稿合并、保存、沿用、工况存在校验与 revision 409 |
| `app/services/compare.py` | 工况对比服务：流股 / 设备字段清单、差值舍入与摘要（HTTP 只做参数解析与 DTO） |
| `app/services/offline_import.py` | 离线导入预览-确认流水线、`preview_id` 收据、TOCTOU 哈希核对与拓扑指纹 |
| `app/services/bkp_source.py` | 已运行 `.bkp` 离线解析适配器（流式状态机、硬闸、`judge`/`mark_empty`） |
| `app/services/template_source.py` | 分层 CSV / ZIP / Excel 模板适配器（列白名单与别名换算、组成相态映射） |
| `app/cli.py` | 命令行入口（`python -m app.cli`） |
| `app/export/aipack.py` | AI 分析包门面（实现拆在 `aipack_common.py` / `aipack_csv.py` / `aipack_readme.py`） |
