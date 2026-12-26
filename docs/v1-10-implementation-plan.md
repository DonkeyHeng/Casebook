# Casebook v1.10.0 技术实现方案

> **面向开发者**：本文记录实现细节、口径与维护约定，普通软件使用者无需阅读；使用说明见 [docs/README.md](README.md) 第一张表。

> 状态：**已落地（v1.10.0）**。两个需求均已入库（`7218609` 换热物性缺口与 EDR 四页签、`e7dd7e7` 管路 GB 50235 试压），收口版本见 `app/version.py` 与根 README「版本演进」。下文保留评审时的口径与标准核对记录，不再改动。
> 2026-12-02 已用 `standards/GB-50235-2010.pdf` 原文（第 8.6 节，PDF 第 49–53 页）逐条核对试压口径，§0 列出**六处必须纠正**的原方案内容，§3 已按核对结果重写。
> 起点基线（2026-12-02 本轮前一次全量）：`pytest` 159 passed、`selftest` 1709、`check_render` 253。所有"新增条数"都是**预估**，实施时以实跑为准。

两个需求互不依赖，可以分别评审、分别排期。

---

## 0. 标准核对结果（GB 50235-2010 §8.6）

核对方式：`pypdf` 抽全文、定位"试验压力/压力试验"命中页，逐条读 PDF 第 49–53 页正文。以下六条与我上一版方案不一致，**以标准原文为准**：

| # | 上一版写的 | 标准原文 | 处理 |
| --- | --- | --- | --- |
| 1 | 温度修正比超 1.5 只告警、不钳 | 8.6.4-5-2：`[σ]T/[σ]t` **大于 6.5 时应取 6.5** | 改为硬钳 6.5，`ratio_capped=true` 随值返回 |
| 2 | 真空管道不推荐气压，选气压即拦截 | 8.6.5-1：**真空管道的试验压力应为 0.2 MPa**（气压条款内） | 真空可以气压，取 0.2 MPa；拦截理由删除 |
| 3 | 真空液压 `max(0.2, 1.5×P_d)` | 8.6.4-9：承受外压管道 = **设计内外压差的 1.5 倍，且不低于 0.2 MPa** | 按 1.5×(0.1 MPa 外压差)=0.15 → 取 0.2；口径表述改为"压差" |
| 4 | 气压一律"需设计同意"，无量化门禁 | 8.6.1-1：设计压力 **≤0.6 MPa 可用气体**；8.6.2-2：**>0.6 MPa** 需设计/建设单位认为液压不切实际 | 加 0.6 MPa 硬门禁；>0.6 未确认 → 拦截 |
| 5 | 试压压力超 1.5×PN 告警（自造系数） | 标准无"1.5×PN"，只有 8.6.4-8：**最低点压力不得超过管道组成件承受力** | 删掉 1.5×PN；改为"最高点试压压力 + 静压 ≤ 常温 PN"，附 8.6.4-8 |
| 6 | 缺 σs，本期不做屈服校核 | 8.6.4-5-3：**应校核试压应力，超屈服时降至不超过屈服强度的最大压力** | σs 其实已有（见 §4），本期做钳制，`p_test_clamped_by_yield` 记录钳前值 |

另外两条此前没写、标准里明确、且本工具有数据可直接落地的：

- **静压要计入**（8.6.4-8）：液体管道以最高点压力为准，最低点不得超组成件承受力。现有 `static_head_m` 参数正好是液柱高度，直接复用（选型里它只在 ≥5% 时计入，试压按标准**无条件计入**）。
- **泄漏性试验压力 = 设计压力**（8.6.6-3），极度/高度危害与可燃介质必须做（8.6.6-1）。介质危害等级不在数据里 → 只给"待确认"标记，不自动判定。

**术语提醒**：GB 50235 是施工验收规范。项目设计压力口径走 GB/T 20801，两者试压系数一致（1.5 倍液压），但条款体系不同。方案里引用条款号一律写 GB 50235-2010 的 8.6.x，计算书里也这样标。

---

## 1. 现状（实测，附落点）

### 1.1 换热器物性链路

| 层 | 落点 | 现在怎么处理 |
| --- | --- | --- |
| 读 Aspen | `app/aspen/reader_fields.py`（`CP_STREAM_NODES` / `K_STREAM_NODES` 常量）+ `app/aspen/reader_props.py`（`_scan_prop()` / `read_stream_hx_props()`），均由门面 `reader.py` 导出 | cp 优先 `CPMX\MIXED\{VAPOR\|LIQUID\|TOTAL}`，其次 `CP`、`CPMASS`、裸 `CP`；k 优先 `KMX`，`THK` 排在后面（代码注释已写明"THK 是物性方法名，不是 Output 结果节点"）；摩尔基 cp 用 `MW` 折成质量基，读不到 MW 就留空并记 `unit_gaps` |
| 缓存/降级 | `app/api/hx_props.py`：`get()` / `_payload()` | 先读 `hx_props` 缓存，不全再 COM 现读；`PropsUnavailable` → `source="unavailable"` + `note`；payload = `{block, source, note, sides, streams, missing, complete}` |
| 侧物性归整 | `app/design/heat/params.py`：`side_props()` | 输出 `{mu_cp, cp_jkgk, k_wmk, source:{mu,cp,k}, missing:["cp","λ","μ"], notes}`；cp 可由 `cp_from_duty()` 反推（门槛 0.5 kW / 2 K / 单相 2%–98%），反推值记 `source.cp="derived"` |
| 几何 | `app/design/heat/geometry.py`：`tube_side_flow()` / `shell_side_flow()` / `candidates()` | 缺项写 `"μ"`、`"cp/λ"`、`"密度"`、`"流量/几何"`、`"几何"`；`candidates()` 汇总成 `props_missing: ["hot:cp/λ", ...]` |
| 判定 | `app/design/heat/rating.py`：`judge()` | 膜系数缺 → `verdict="unknown"`，文案 `"缺管程 cp/λ、壳程 μ"`；有 `assumptions` 时上限 `reference` |
| UI | `app/web/static/views/heat.js`：`renderL2()`（约 355–458 行） | 两条 banner：`props.source==="unavailable"` 的 note、`props.missing.length` 的通用补法（`CPMX/CPMASS/KMX` 文案写死在前端） |
| 导出 | `app/export/heat.py`：`build_edr_checklist()` | 4 页签；工艺 16 列、结构 16 列、结果 13 列；`_result_row()` 把 `props_missing` 用 `;` 拼进「缺失项」 |

### 1.2 管路试压相关链路

| 层 | 落点 | 现在有什么 |
| --- | --- | --- |
| 设计压力 | `app/design/pipe/step_design.py: design_pressure()` | `max(0, 表压×1.15, 表压+0.15, 1.0)`；真空判据绝压 <95 kPa；人工 `override_mpa`；返回 `{design_mpa, gauge_mpa, abs_kpa, vacuum, invalid, note, pressure_source}`，**`design_mpa` 是表压**，正合 8.6.4-5 的符号 P |
| 许用应力 | 同文件 `allowable_stress()` | 按牌号 + 温度查表、缺温度线性内插、低于最低温度列取该列；超出最高温度返回 `None` |
| 应力表数据 | `app/design/pipe/data.py: _stress_from_rows()` | 只解析 `许用应力_*` 列 → `{牌号: {温度: MPa}}`；`STRESS_ROWS` 保留了整行原始数据，**其中已有 `Rm(MPa)` / `ReL/Rp0.2(MPa)`，但没被解析**（见 §4） |
| 壁厚 | `app/design/pipe/step_wall.py` | `calc_wall_thickness()`、`round_up_wall()`、`design_wall_for_od()`；φ 与 C1 已有 `joint_factor` / `c1_rule` |
| 结果行 | `app/design/pipe/selection.py: _select_stream()` | 已有 `design_pressure_mpa / gauge_pressure_mpa / design_temp_c / stress_mpa / material / grade_code / t_required_mm / wall_mm / c1_mm / is_vacuum / pressure_source / static_head_mpa` |
| 校验 | `app/design/pipe/validate.py` | V1–V17（V1 历史校验无产出方、V14 未实现），finding = `{stream, code, level, message, field}` |
| 参数持久化 | `app/store/db/lines.py` 的 `read_pipe_options()` / `save_pipe_options()`（经包门面 `app.store.db` 导出） + `pipe_setting.options_json` | 整份 JSON 覆盖，无 schema 迁移成本 |
| 前端 | `app/web/static/views/pipe.js`（`PIPE_DEFAULT_PARAMS` / `PIPE_PARAM_FIELDS` / `PIPE_COLUMNS`）、`app/web/index.html`（`#pipeParams`） | 参数条 4 组 fieldset；表 26 列（6 列默认隐藏） |
| 导出 | `app/export/pipe_schedule.py` | 10 列，`WIDTHS` 合计 16.00 cm；提示集中在 `_check_remark()` |

**试压在代码里目前一处都没有**（`git grep 试压|试验压力|test_pressure` 零命中），属新增能力。

---

## 2. 需求一：换热器物性缺失引导与 EDR 导出深化

### 2.1 现在到底差在哪（四条，都可指认）

1. **同一件事四种说法**：`side_props.missing` 是 `"cp"`，`geometry` 拼成 `"cp/λ"`，`rating` 拼成中文句子，EDR「缺失项」是 `"hot:cp/λ；P-101 体积流量"`。没有稳定码，导出无法计数、前端只能字符串匹配、测试只能断言中文。
2. **`"cp/λ"` 合并项分不清**：cp 有、λ 缺，与两者都缺，是同一句话。用户不知道该补 CPMX 还是 KMX。
3. **溯源标签失真**：`export/heat.py: _process_rows()` 的「数据来源」只看侧别（工艺侧恒写「Aspen 实测」），反推来的 cp（`source.cp="derived"`）与实测 cp 在 EDR 里长得一模一样。这与方案 §7「数据溯源标签（硬约束）」冲突。
4. **`unit_gaps` 断链**：`read_stream_hx_props()` 已产出 `unit_gaps`（如 `cp:cal/mol-K`），但 `hx_props` 不落库、payload 不输出、界面不显示——读到了单位问题，用户看不到。

### 2.2 缺口码（新增 `app/design/heat/prop_gaps.py`，纯函数、无 DB/COM）

| 码 | 级别 | 触发 | 文案 / 补法（后端唯一来源） |
| --- | --- | --- | --- |
| `CP_MISSING` | block | `cp_jkgk is None` 且非摩尔基 | cp 未取得；物性组加 `CPMX`（摩尔基）或 `CPMASS`（质量基） |
| `CP_MOLAR_NO_MW` | block | cp 只有摩尔基、`MW` 读不到 | cp 是摩尔基、缺分子量；补 `MW` 或改用 `CPMASS` |
| `CP_DERIVED_ONLY` | warn | `source.cp == "derived"` | cp 由 Q/(m·ΔT) 反推，仅作校核值，不进 EDR 正式输入 |
| `K_MISSING` | block | `k_wmk is None` | λ 未取得；物性组加 `KMX`；`THK` 是物性方法名，不是 Output 结果节点，模型里没有它 |
| `K_UNIT_GAP` | block | `unit_gaps` 里有 `k:*` | λ 单位认不出（{unit}）；核对物性组单位制，程序不猜 |
| `MU_MISSING` | block | `mu_cp is None` | μ 未取得；物性组加 `MUMX`/`VISCMX` |
| `RHO_MISSING` | warn | 缺质量或体积流量 | 密度算不出；补体积流量或质量流量 |
| `VOL_FLOW_MISSING` | warn | 侧挂流股但 `vol_flow_m3h is None` | 体积流量未取得；接管与流速不可算 |
| `PROP_NOT_READ` | info | 表面张力、汽化潜热 | 本期未读取（不是模型没有），EDR 该列留空 |

接口三个，都是纯函数：

```python
gaps_from_side(side_key, info, unit_gaps=None) -> list[dict]   # {code, side, key, level, text, fix}
gaps_from_props(payload) -> list[dict]                          # 按 payload["sides"] 逐侧展开、按 (side, code) 去重
gap_summary(gaps) -> {"blocking": n, "warnings": n, "codes": [...]}
```

### 2.3 文件清单与核心改动

| 文件 | 改动 | 破坏性 |
| --- | --- | --- |
| `app/design/heat/prop_gaps.py` | **新增**，约 170–200 行：码表、`gaps_from_side()`、`gaps_from_props()`、`gap_summary()` | 无（纯新增） |
| `app/design/heat/params.py` | `side_props()` 增 `missing_codes` / `derived_keys` 两个键；`missing` 改为由码派生（旧字符串不变） | 低（只加字段） |
| `app/design/heat/geometry.py` | `tube_side_flow()` / `shell_side_flow()`：`"cp/λ"` 拆成 `"cp"`、`"λ"`；`"流量/几何"` 拆成 `"体积流量"`、`"几何"` | **中**：`rating` 的 unknown 文案随之变，测试有中文断言 |
| `app/api/hx_props.py` | `_payload()` 增 `unit_gaps`（来自 `_read_live()`，**不写库**）、`gaps`、`gap_summary` | 低（响应体加键） |
| `app/export/heat.py` | 新增 `EDR物性` 页签；`PROCESS_HEADERS` 末尾追加 3 列；`RESULT_HEADERS` 追加「缺口数」并把「缺失项」改成码 + 人话 | 中（列序只追加在末尾） |
| `app/design/heat/prompt.py` | `edr_prompt()`：「三个页签」→「四个页签」，补一句「物性页空值 = 未取得」 | 低 |
| `app/web/static/views/heat.js` | `renderL2()` banner 改为渲染 `gaps`（按 level 分组）+ 总账一句 + 「复制补齐清单」按钮（`navigator.clipboard`，不新增接口） | 低 |
| `docs/heat-exchanger-selection-plan.md` | §9.3 页签表加 `EDR物性`；§11 加缺口码用例行；§7.1 溯源枚举补 `derived` 的导出写法 | 无（文档） |
| `docs/casebook-hx-calc-manual.md`(+`.docx`) | 新增「物性缺口码与降级」小节；docx 重渲染并刷目录域 | 低（要刷 Word 域） |

`EDR物性` 页签 12 列：位号 / 侧别 / 流股 / 密度 kg/m³ / 比热 J/(kg·K) / 黏度 mPa·s / 导热系数 W/(m·K) / 表面张力 mN/m / 汽化潜热 kJ/kg / 来源（`ρ:aspen cp:derived μ:aspen λ:missing`）/ 单位缺口 / 缺口码。

工艺页末尾追加 3 列：`密度 kg/m³`、`物性来源`（如 `热:aspen 冷:derived/cp`）、`缺口数`。**「数据来源」列语义不变**（仍是"这行从哪来"），与"物性来源"分开，避免一个列名两种含义。

### 2.4 边界与兜底

- **Aspen 不可用**（`source="unavailable"`）：`gaps` 按三缺（cp/λ/μ，block）全出，`note` 原样带出；EDR 照常生成，不抛异常。
- **Heater 公用工程侧无流股**：不产 gap（沿用 `_payload()` 里 `if not name: continue`），否则每台 Heater 多一条假缺口。
- **cp 反推成功、λ/μ 缺**：`CP_DERIVED_ONLY` 只 warn，不阻断几何；判定上限仍是 `reference`（`assumptions` 已实现），两处口径一致。
- **两相/相变**：不做 cp 反推（`is_single_phase()` 已挡），`CP_MISSING` 与 `PHASE_CHANGE` 并存但按 `(side, code)` 去重。
- **`unit_gaps` 有 `cp:cal/mol-K` 且无 MW**：出 `CP_MOLAR_NO_MW`（block），文案直接给"补 MW 或改 CPMASS"。
- **同一流股挂两侧**：gap 的 `side` 保留，`code` 去重，避免"热侧 cp 缺"被折叠成"cp 缺"。

### 2.5 测试规划

- `tests/test_hx_l2.py` 新增 `test_hx_prop_gaps`（约 18 断言）：码集合、去重、Heater 无流股侧不产 gap、derived 只 warn、`unit_gaps` 透传、`gap_summary` 计数、`missing` 旧字段与新码一致。
- `tests/test_heat.py` 的 `test_heat_assemble_and_edr` 扩 6 断言：四个页签名、`EDR物性` 表头 12 列、结果页「缺口数」、「物性来源」与「数据来源」不混、空值不补 0。
- `tools/check_render.mjs` 新增 **⑱ 组「换热 L2 物性缺口」**（现在换热页只有 ⑯ 一条入口断言，`renderL2()` 零覆盖）：8–10 条，含 banner 出现「cp 未取得」、`KMX` 与「THK 不是」同句、derived 只出现在灰字、`复制补齐清单` 按钮存在、无 `undefined`/`NaN`。
- 预估：`pytest` +1 用例 / +24 断言；`selftest` +1 条；`check_render` +9。

### 2.6 改动量与风险

预估 **+400 / −40 行**（新增 1 文件，改 6 个源文件 + 3 处文档）。

1. **拆 `"cp/λ"` 会红测试**：`tests/test_hx_l2.py` 与 `test_heat.py` 有按中文断言的 unknown 文案。缓解：先加 `missing_codes`（不动 `missing`），单独一步跑绿；再拆字符串。
2. **EDR 页签 3 → 4**：`docs`、`prompt.edr_prompt()`、已发出的 xlsx 都会对不上。缓解：`EDR物性` 放**最后**一页，前三页列序与页签名不动。
3. **`PROCESS_HEADERS` 加列**：外部按列索引读 xlsx 的脚本会错位（仓库内没有这种读法）。缓解：只追加末尾，文档写清。
4. **`props_missing` 仍是字符串**：`export/heat._result_row()` 与 `heat.js` 都在用。缓解：保留为兼容别名（由 `gaps` 派生），不一次性删。
5. 收益边界：本期只补 ρ/cp/μ/λ 四项；表面张力、潜热标 `PROP_NOT_READ`，**不伪装成"模型没有"**。

---

## 3. 需求二：管路 GB 50235 试压计算

### 3.1 计算口径（条款已核对）

| 项 | 口径 | 依据 |
| --- | --- | --- |
| 液压（地上钢 / 有色金属） | `P_T = 1.5 × P_d` | 8.6.4-4 |
| 液压（埋地钢） | `max(1.5 × P_d, 0.4 MPa)` | 8.6.4-4 |
| 温度修正 | `P_T = 1.5 × P_d × ([σ]T/[σ]t)`；**比值 > 6.5 取 6.5** | 8.6.4-5-1、-2 |
| 试压应力校核 | `σ_T = P_T (D − t)/(2t)`；`σ_T > ReL` 时 `P_T` 降到 `2 t ReL/(D − t)` | 8.6.4-5-3 |
| 静压 | `P_T` 以**最高点**为准；最低点 = `P_T + ρgH`，且不得超管道组成件承受力 | 8.6.4-8 |
| 承受外压（真空） | `1.5 × 设计内外压差`，且 ≥ 0.2 MPa → 0.1 MPa 外压差算得 0.15，取 **0.2** | 8.6.4-9 |
| 气压（内压钢管 / 有色金属） | `P_T = 1.15 × P_d`；**标准未规定温度修正**，默认不乘 | 8.6.5-1 |
| 气压（真空） | **0.2 MPa** | 8.6.5-1 |
| 气压准入 | `P_d ≤ 0.6 MPa` 可用气体（须有效安全措施）；`>0.6 MPa` 需设计/建设单位认为液压不切实际 | 8.6.1-1、8.6.2-2 |
| 气压禁止 | 脆性材料**严禁**气体试压；试验温度严禁接近脆性转变温度 | 8.6.1-2 |
| 泄漏性试验 | 压力 = `P_d`；极度/高度危害与可燃介质必须做 | 8.6.6-1、8.6.6-3 |
| 埋地铸铁 | `P_d ≤ 0.5` → `2 P_d`；`P_d > 0.5` → `P_d + 0.5` | 8.6.4-7 |
| 稳压 | 液压：升至 `P_T` 稳压 10 min → 降至 `P_d` 稳压 30 min；气压：分级至 50%，再按 10% 逐级、每级 3 min | 8.6.4-11、8.6.5-5 |

范围声明：**本期只做地上钢/有色金属管道**（8.6.4-4 前半句）。埋地、铸铁、夹套管（8.6.4-7、8.6.4-10）没有对应字段（无埋地标记、无夹套结构），强行实现只能靠猜，列为下期；界面上对这三类给"标准另有条款，本工具未覆盖"的提示。

### 3.2 数据结构与字段

新增 `app/design/pipe/step_test.py`（约 200–230 行），常量进 `data.py`：

```python
TEST_FACTOR = {"hydraulic": 1.5, "pneumatic": 1.15}
TEST_RATIO_CAP = 6.5  # GB 50235-2010 8.6.4-5-2
TEST_TEMP_C = 20.0
TEST_PNEUMATIC_MAX_PD_MPA = 0.6  # 8.6.1-1
TEST_PNEUMATIC_TEMP_CORRECTION = False  # 8.6.5-1 未规定温度修正，默认不乘
TEST_VACUUM_MPA = 0.2  # 8.6.4-9 / 8.6.5-1
TEST_BURIED_MIN_MPA = 0.4  # 8.6.4-4
TEST_WATER_DENSITY = 1000.0  # kg/m³，静压用（8.6.4-8）
TEST_BRITTLE_MATERIAL_CODES = ("A",)  # 铸铁：材质代号 A，禁止气压
```

```python
test_pressure(row, *, medium="auto", test_temp_c=20.0, options=None) -> dict
# {medium, p_test_mpa, p_test_unclamped_mpa, p_design_mpa, ratio, ratio_capped,
#  sigma_test_mpa, rel_mpa, p_yield_mpa, clamped_by_yield,
#  static_head_m, p_low_point_mpa, leak_test_mpa,
#  source("auto"|"manual"|"vacuum"|"none"), note, codes:[...]}
```

`selection._select_stream()` 行字段追加（不参与选型、不参与壁厚，纯派生，约 35 行）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `test_medium` | `"hydraulic" \| "pneumatic" \| None` | 试验介质 |
| `test_pressure_mpa` | float \| None | 试验压力（最高点，表压，MPa） |
| `test_pressure_raw_mpa` | float \| None | 屈服钳制前的值（计算书对账用） |
| `test_pressure_ratio` | float \| None | 温度修正比（已按 6.5 钳） |
| `test_sigma_mpa` | float \| None | 试压压力下环向应力 |
| `test_rel_mpa` | float \| None | 该牌号常温屈服（`ReL/Rp0.2`） |
| `test_low_point_mpa` | float \| None | 最低点压力（含静压） |
| `test_leak_mpa` | float \| None | 泄漏性试验压力（= `P_d`） |
| `test_pressure_source` | str | `auto` / `manual` / `vacuum` / `none` |
| `test_codes` | list[str] | 见 §3.3 |
| `test_note` | str | 一句话结论，进导出备注与 tooltip |
| `material_code` | str \| None | 新增字段，取 `pipe_data.material_code_for(material)` 的结果；V20 判脆性材料（代号 A）要用，`_select_stream()` 里 `mcode` 已经算过，顺手带出即可 |

参数（走 `pipe_setting.options_json`，**无 DB 迁移**）：`test_medium`（auto/hydraulic/pneumatic）、`test_temp_c`、`pneumatic_ok`（bool，= 已确认可气压）、`test_pressure_override_mpa`。

### 3.3 校验码 V18–V22

| 码 | 级别 | field | 触发与文案 |
| --- | --- | --- | --- |
| V18 | warn | `test_pressure_mpa` | 牌号不在表 B.1 或设计温度超表 → `[σ]t` 查不到，温度修正退 1.0：「无许用应力，试压压力按 1.5×P_d 未修正，须人工复核（8.6.4-5）」 |
| V19 | error | `test_pressure_mpa` | 气压且 `P_d > 0.6 MPa` 未确认：「气压试验仅适用于 P_d ≤ 0.6 MPa；超过需设计/建设单位认为液压不切实际（8.6.1-1、8.6.2-2），未确认前不出施工值」 |
| V20 | error | `test_pressure_mpa` | 脆性材料（材质代号 A）选气压：「脆性材料严禁气体试压（8.6.1-2）」 |
| V21 | warn | `test_pressure_mpa` | 屈服钳制生效：「试压压力 3.12 MPa 在试验温度下产生 268 MPa 应力，超 ReL 235 MPa，已降至 2.74 MPa（8.6.4-5-3）」 |
| V22 | warn | `test_pressure_mpa` | 最低点超组成件承受力：「最高点 2.31 MPa + 静压 0.29 MPa = 2.60 MPa，超等级号 L1E 常温 PN1.0，须复核法兰/管件或分段试压（8.6.4-8）」 |

V15（缺设计压力）已报 error，试压侧只写 `test_note`，不重复报。

### 3.4 边界与兜底

- `design_pressure_mpa is None` → 试压字段全 `None`，`test_note="缺设计压力，无法给试压压力"`；不猜 1.0。
- `grade_code is None`（P_d > 22 MPa 或等级号算不出）→ 无 PN 可比，跳过 V22，`codes+=["TEST_NO_PN"]`。
- `stress_mpa`（设计温度）有、试验温度低于表首列（40 ℃）→ `allowable_stress()` 取最低列，与表 B.1「首列 40 ℃、更低按 40 ℃」的既有口径一致（`docs/pipe-standards-index.md` §226 已核过原表无 20 ℃ 列）。**这不是近似，是标准表的取法**，计算书注明即可。
- `ReL` 缺失（HT200 等 5 行铸铁）→ 不做屈服钳制，`codes+=["TEST_REL_UNKNOWN"]`，文案"未校核试压应力（8.6.4-5-3），须人工确认"；铸铁本身已被 V20 挡住气压，液压仍可给值。
- 人工 `test_pressure_override_mpa`：直接取该值，`source="manual"`，不做倍率/温度修正，但**仍走屈服钳制与 V22**——现场常按现有泵定值，不能因此跳过强度校核。
- 非法值（NaN / inf / ≤0）→ `None` + code，不做 0 兜底。
- 真空：液压与气压都取 0.2 MPa（内外压差 1.5 倍算得 0.15，取下限）；`test_note` 注明"真空段按 8.6.4-9/8.6.5-1"。
- `high_temp` 行：`test_note` 追加"试压后按热态复位支吊架"；`low_temp` 行追加"试验介质温度不得低于材料韧性下限（8.6.1-2）"。
- **气压温度修正默认关**：`TEST_PNEUMATIC_TEMP_CORRECTION=False` 时 `ratio` 恒 1、`ratio_capped=false`；打开后按液压同一算式走，并同样受 6.5 钳制（这是项目选择，不是 8.6.5 的条款要求，计算书要写清来源）。
- 泄漏性试验：`test_leak_mpa = P_d` 恒给；介质危害等级未知 → `codes+=["TEST_LEAK_MEDIUM_UNKNOWN"]`，提示"极度/高度危害或可燃介质必须做（8.6.6-1），请人工确认"。

### 3.5 UI 与导出

- `index.html` 参数条新增一组 fieldset「试压」：`ppTestMedium`（自动/液压/气压）、`ppTestTemp`（默认 20 ℃）、`ppPneumaticOk`（勾选 = 设计已确认可气压）、`ppTestPressure`（人工指定，留空自动）。
- `pipe.js`：`PIPE_DEFAULT_PARAMS` 加 4 键；`PIPE_PARAM_FIELDS` 加 `ppTestTemp`/`ppTestPressure`；`pipeQuery()` 追加 3 个 query；`PIPE_COLUMNS` 加两列——`test_pressure_mpa`（label「试验压力」，随 `ppUnit` 走 `pipePressure()`，与 `design_pressure_mpa` 同一套单位切换）与 `test_pressure_ratio`（group=calc，「温度修正比」）。默认隐藏，勾「显示计算过程」才出。
- 行内 tooltip（`pipe.js` 约 768–776 行）追加：「试压 2.31 MPa 液压（1.5×，修正 1.00，ReL 校核通过）」。
- `PIPE_CODE_TEXT` 加 V18–V22。
- 导出：**不动 10 列**，结论进 `_check_remark()`：「试压 2.31 MPa 液压(1.5×，修正1.00)」；钳制过的写「试压降至 2.74 MPa(屈服 235MPa 控制)」；气压未确认写「气压待设计确认」。理由：`WIDTHS` 已刚好 16.00 cm，加列必然压窄「校核备注」。若要求单独成列，按 §3.7 风险 4 处理。

### 3.6 测试规划

新建 `tests/test_pipe_pressure.py`，在 `tests/_suite.py` 登记 5 行：

| 用例 | 覆盖 | 断言 |
| --- | --- | --- |
| `test_pipe_test_pressure_basic` | 液压 1.5×、气压 1.15×、Pd 缺失、真空 0.2（液压/气压两路）、人工覆盖 | ~14 |
| `test_pipe_test_pressure_ratio` | 液压 20/150 ℃ 修正、同温不修正、牌号不在表、超最高温度、**比值 6.5 钳制**、气压不乘修正 | ~12 |
| `test_pipe_test_pressure_yield` | 屈服钳制触发/不触发、钳前值保留、ReL 缺失（铸铁）、薄壁式复算 | ~10 |
| `test_pipe_test_pressure_gate` | Pd=0.6/0.61 气压门禁、脆性材料禁止、真空气压放行、无 PN | ~9 |
| `test_pipe_test_pressure_static_and_validate` | 静压计入最低点、V18–V22 触发与 field、V15 不重复、summary 计数 | ~10 |
| `test_pipe_test_pressure_http` | `/pipes?test_medium=pneumatic` 回字段、越界 400、`pipe-settings` 往返保留新键 | ~8 |

另：`tests/test_pipe.py: test_pipe_checks` 扩 4 断言（新码不改变 V1–V17 计数）；`tools/check_render.mjs` ⑰ 组扩 10–12 条（试验压力列展开后出现、单位切 kPa 后标签变、气压未确认 chip、V21 chip 落在试压列、参数条 4 个新控件存在且缺一即失败）。

预估：`pytest` +6 用例 / +62 断言；`selftest` +6；`check_render` +12。

### 3.7 改动量与风险

预估 **+470 / −25 行**（新增 1 文件，改 6 个源文件 + 1 个测试文件 + 4 处文档）。

1. **口径已核对，但有一处需要你确认方向**：8.6.4-5-3 要求"降到不超过屈服强度时的最大压力"，本方案用薄壁式 `σ = P(D−t)/(2t)` 反解，与该规范体系一致；但**厚壁/大口径**（如 DN1000、S 与 D 之比大）薄壁式偏保守，方案里按薄壁式给值并在计算书注明"厚壁管应按 GB/T 150.3 复算"。如果你要求一律走厚壁式，这里要改。
2. **行字典变大**：`test_pipe.py` / `test_pump_line.py` 若有 `set(row.keys())` 全等断言会红。缓解：实施第一步跑全量，遇到全等断言改子集（改测试需你点头）。
3. **参数条多 4 个控件**：`check_render` 的 DOM 桩要补 `ppTestMedium/ppTestTemp/ppPneumaticOk/ppTestPressure`，否则 `readPipeParamsFromDom()` 的 `if (!el) return` 会静默跳过，断言假绿。必须加"控件缺失即失败"的反向断言。
4. **若改 11 列导出**：`WIDTHS` 重排（建议从「校核备注」让 0.25 cm、「管道材料」让 0.15 cm），并同步 `docs/casebook-pipe-calc-manual.md` 列说明 + 重渲染 docx（会打回目录域，需 Word COM 刷）。
5. **老 `pipe_setting` JSON 没有新键**：读取端必须 `.get(key, default)`；`pump_line_context._merge_options()` 若会丢未知键，试压参数存进去读不出来，得先看那段代码。

---

## 4. 数据核对结论（原方案 §4 的结论已修正）

| 需要的数据 | 现状 | 结论 |
| --- | --- | --- |
| 材料许用应力 [σ]（按温度） | 表 B.1 → `_stress_from_rows()` → `allowable_stress()` | **已有**，31 档温度列（40–900 ℃），够算温度修正 |
| 试验温度 [σ]T | 同上，20 ℃ 按 40 ℃ 列取（原表无 20 ℃ 列，已核过 PDF 原图） | **够用**，属标准表取法，不是近似 |
| 屈服强度 ReL/Rp0.2 | **表 B.1 CSV 里已有 `ReL/Rp0.2(MPa)` 列**（211 行中仅 5 行铸铁为空），但 `_stress_from_rows()` 只读 `许用应力_*`，这列**从未被解析** | **不需要新表**：加 `_mech_from_rows()` 解析 `Rm` / `ReL` 即可，约 35 行 |
| 抗拉强度 Rm | 同上，`Rm(MPa)` 列已在 CSV | 同上；本期只用到 ReL，Rm 可一并解析备用 |
| 法兰/管件 PN 的温度折减 | 无，只有 `PN_CODES` 的单一 MPa 值 | **缺**。V22 用常温 PN 比对，高温工况偏保守，计算书注明 |
| 埋地 / 夹套管 / 铸铁试压公式 | 无字段（`buried`、夹套结构都没有） | **缺**，本期不做，界面提示"标准另有条款，本工具未覆盖"（8.6.4-7、8.6.4-10） |

这一条把上一版"需要引进 σs 表（+120 行）"的估算推翻了：数据在路上，缺的是解析与校核代码（约 35 + 45 行）。

---

## 5. 分步实施顺序（评审通过后）

1. `prop_gaps.py` + `side_props` 加码（不动任何文案）→ 全绿。
2. 拆 `"cp/λ"` / `"流量/几何"` + 改 `rating` 文案 + 同步测试 → 全绿。
3. `EDR物性` 页 + 结果页缺口数 + `prompt` 文案 → 全绿。
4. `data.py` 的 `_mech_from_rows()` + `step_test.py` 纯函数 + `test_pipe_pressure.py`（先不接线）→ 全绿。
5. 接 `selection` 行字段 + V18–V22 + `pipes.py` 参数 → 全绿。
6. `pipe.js` / `index.html` / 导出备注 + ⑰ 扩组 + ⑱ 新组 → 全绿。
7. 文档（两份方案 §、`api.md`、两本说明书 + docx 刷目录域）→ `check_manual_content` 0 issue。
8. 全量闸门：`ruff check` / `ruff format --check` / `pytest` / `selftest` / `check_render` / `check_public_safe`。

每步一个 commit，按功能粒度；不自动 push。

---

## 6. 需要你拍板的四件事

1. `P_d > 0.6 MPa` 选气压、但未勾"设计已确认"：**拦截出数**（本方案，V19 = error）还是只告警？
2. 屈服校核用薄壁式 `P(D−t)/(2t)`（本方案），还是要求厚壁式（GB/T 150.3）也做一遍？
3. 埋地 / 铸铁 / 夹套管（8.6.4-7、8.6.4-10）是否本期一起做——需要先给 `buried` 与夹套结构字段，否则只能靠猜。
4. 试压结论进「校核备注」（本方案）还是单独加第 11 列（要重排列宽 + 重渲染说明书）。
5. 气压是否要乘温度修正：GB 50235 的 8.6.5-1 只给 1.15 倍、没写修正公式，本方案默认不乘（开关默认关）；若你要求与液压同口径修正，打开开关即可。
