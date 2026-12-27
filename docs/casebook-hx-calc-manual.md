# 换热器选型计算说明书

**Casebook · 计算说明书**

- 专业：换热专业 · 计算册
- 适用 Casebook v1.12.x · 修订 2026-12-27
- 说明：本说明书解释 L1 与 L2 几何初选口径，不替代 EDR rating、GB/T 151 强度校核与工程设计审核

> 面向需要复算与核对的使用者 · 口径以本工具当前版本的实际计算为准。

## 目录

- 1 适用范围与计算链
- 2 输入与单位
- 3 L1 计算公式
  - 3.1 对数平均温差
  - 3.2 热负荷与反算 U
  - 3.3 需求面积与裕量
  - 3.4 设计压力
  - 3.5 设计温度
  - 3.6 允许压降
  - 3.7 污垢热阻
- 4 五态判定与拦截规则
- 5 溯源标签
  - 5.1 四项来源
  - 5.2 页面与导出的显示口径
- 6 型号编码
- 7 输出
  - 7.1 换热器选型一览表 15 列
  - 7.2 整本 Excel「换热器」页
  - 7.3 AI 包 `heat_exchangers.csv`
  - 7.4 EDR 输入清单（四页签）
- 8 人工决定与默认参数库
- 9 边界与未实现
- 10 复算算例（V15 实测 EX0101）
- 11 L2 几何初选
  - 11.1 物性读取与缓存
  - 11.2 cp 由热负荷反推
  - 11.3 标准系列表与版本
  - 11.4 缺表降级
  - 11.5 几何枚举与管程水力
  - 11.6 壳程 Kern 估算
  - 11.7 接管圆整
  - 11.8 总传热系数与五态判定
  - 11.9 四页签 EDR 与人工覆盖
  - 11.10 物性缺口码与计数口径
- 12 常数与默认表
- 附录 A　核心代码函数映射表
- 附录 B　版本记录

## 1 适用范围与计算链

本说明书描述 Casebook「换热」页对一台 Aspen 换热类设备（HeatX / MHeatX / Heater / HeaterX）做 L1 选型整理的完整算法：读哪些字段、按什么顺序算、哪些情形不计算、每个结果标什么来源。

L1 只做四件事：

1. **整理工况**：从连接流股与公用工程节点取冷热两侧进出口温度、热负荷、汽化率；
2. **自算 LMTD**：逆流对数平均温差，允许 F 修正但 F 默认 1；
3. **反算 U 与需求面积**：用 Aspen 简捷面积反算 U，再按经验 U 与裕量算需求面积；
4. **给设计条件与编码**：设计压力、设计温度、允许压降、污垢热阻、GB/T 151 型号编码。

L1 **不做**：EDR rating、h/Δp 详细计算、振动分析、SW6 强度校核、两相分段、空冷器、板式换热器。因此 L1 自身的判定上限是「参考」，不输出「合格 / 不合格」。

**L2（Phase 2）**在 L1 之上做几何初选：按内置的 GB/T 28712.2 标准系列表（用户导入可覆盖）枚举管数 / 管长 / 管径 / 管程组合，用管程 Dittus-Boelter 与壳程 Kern 估算两侧膜系数，算出总传热系数与两侧压降，再对每个候选给五态判定（见第 11 章）。L2 仍是简捷校核：不含 EDR 详细分区、折流板漏流修正、振动与强度校核，`pass` 只表示「几何量级自洽」，不是可施工结论。

**表 1-1 计算链总览**

| 步骤 | 做什么 | 落到输出 |
| --- | --- | --- |
| S0 | 识别换热类型；MHeatX / 多端口直接拦截 | kind / blockers |
| S1 | 从连接关系取冷热两侧流股，取进出口温度、热负荷、汽化率 | sides / duty_kw |
| S2 | 工艺侧相变、温差退化（<0.5 ℃ 硬拦 / 5 ℃ 内告警）、温度交叉检查 | blockers / warnings |
| S3 | 公用工程：Aspen 节点温度 > 手填 > 预设 > 缺失 | utility / utility_source |
| S4 | 逆流 LMTD；F 缺省为 1 并标未修正 | lmtd.self_c / f |
| S5 | 反算 U = Q/(A·ΔTm·F)；经验 U 与裕量算需求面积 | u.back_calc / area.required_m2 |
| S6 | 设计压力、设计温度、允许压降 | design.tube / design.shell |
| S7 | 查污垢档（含 `complete` 标记）；管/壳程分配规则；`code_for_geometry` 型号编码 | fouling / tube_fluid |
| S8 | GB/T 151 型号编码，缺项用 ? 占位 | model_code |
| S9 | 五态判定 + 溯源标签 | verdict / provenance |

> **注：** 顺序不可交换：先判定相变与温度交叉，再算 LMTD；否则会拿一个没有定义的温差去反算 U。

## 2 输入与单位

| 输入 | 来源 | 单位 | 缺省行为 |
| --- | --- | --- | --- |
| 热负荷 `duty_kw` | Aspen `HX_DUTY` / 设备热负荷 | kW | 缺 → `MISSING_DUTY` 拦截 |
| 热侧 / 冷侧温度 | 连接流股 `temperature_c` | ℃ | 工艺侧缺 → `MISSING_PROCESS_TEMPS` |
| 汽化率 | 流股 `vap_frac` | 0–1 | 缺（None）不按相变拦截；L1 按液相估设计条件，L2 记入「汽化率未取得」假设封顶 reference |
| 面积 `area_m2` | Aspen `HX_AREAC/AREAC2/AREAP` | m² | 缺 → `area.source = none` |
| `UA` | Aspen `HX_UA` | W/K（读入时由 cal/sec-K 换算） | 缺不拦截，仅不显示 |
| `HX_DTLM` | Aspen 简捷 | ℃ | 仅作对照，不替代自算 |
| 操作压力 | 物料流股 `pressure_bar`；Heater 公用工程侧按优先级取 `utility_p_op_bar` 手填值 → 匹配内置源公用工程标称压力 → 用户预设 `p_bar` | bar（绝） | 缺 → 该侧设计压力与允许压降空、型号编码压力段为 `?`；非豁免侧 L2 压降校核判 unknown，不给 pass 或推荐 |
| 公用工程温度 | 公用工程节点 `TEMP` | ℃ | 缺 → 预设 / 手填 / 拦截 |

单位约定：温差 ℃ 与 K 数值相同，不做 +273.15；热负荷取绝对值算 U，符号单独保留；压力输入统一 bar（绝），**设计压力与型号编码的压力段一律 bar / MPa 表压**（3.4 节）。

**表 2-1 内部标准单位（进计算函数前必须已经是这一套）**

| 变量 | 内部单位 | 读入时的处理 |
| --- | --- | --- |
| 质量流量 m | kg/h | 原样；公式里一律 `m/3600` 换 kg/s |
| 体积流量 Q_v | m³/h | 原样；流速与接管用 `Q_v/3600` 换 m³/s |
| 热负荷 Q | kW | 公式里 `×1000` 换 W |
| 比热 c_p | J/(kg·K) | 质量基直接换；摩尔基（cal/mol-K 等）先换 J/(mol·K)，再 `×1000/MW` 折质量基 |
| 粘度 μ | cP（mPa·s） | Pa·s 输入时 `×1000` 折 cP；Re / Pr 里再 `/1000` 换 Pa·s |
| 导热系数 λ | W/(m·K) | 原样 |
| 密度 ρ | kg/m³ | 由 `m / Q_v` 反算，不单独读 |
| 传热系数 h / U | W/(m²·K) | Aspen `cal/sec-cm²-K` 等按 `units` 表换算 |
| 温差 / 温度 | ℃ | 与 K 等值 |
| 压降 Δp | bar | 内部算 Pa，输出前 `/1e5` |
| 长度 / 直径 | mm | 公式里 `/1000` 换 m |

比热这条最容易错：`J/(mol·K) ÷ (MW/1000)` 才得 `J/(kg·K)`，`÷ MW` 得到的是 `kJ/(kg·K)`，二者差 1000 倍。`Pr = μ·c_p/(1000·λ)` 只在 μ 为 cP、c_p 为 J/(kg·K)、λ 为 W/(m·K) 时成立（等价于 SI 的 `μ[Pa·s]·c_p/λ`）。

## 3 L1 计算公式

### 3.1 对数平均温差

逆流端差：

> ΔT1 = T_h,in − T_c,out

> ΔT2 = T_h,out − T_c,in

> ΔTm = (ΔT1 − ΔT2) / ln(ΔT1/ΔT2)

> 逆流端差取进出口温差；两端接近相等时退化为算术平均并标 `flat`

判据（端差阈值全册统一取 `TEMP_CROSS_DT` = 1.0 ℃，表 12-2）：

- `ΔT1 ≤ 0` 或 `ΔT2 ≤ 0` → LMTD 数学上无定义（`lmtd.self_c = None`）；
- `ΔT1` 或 `ΔT2 ≤ 1.0 ℃` → 视为温度交叉 / 夹点，拦截 `TEMP_CROSS`。即 0–1 ℃ 区间数值算得出也不能用；
- 两端端差相对差 ≤ 0.1% → 用算术平均 `(ΔT1+ΔT2)/2`，标记 `flat`；
- 工艺侧单侧温差 < `NEAR_ISOTHERMAL_BLOCK_DT`（0.5 ℃，真正的数值退化区）→ **拦截** `NEAR_ISOTHERMAL_PROCESS`；温差在 0.5–5 ℃ 之间（含 5 ℃，如常规水冷器 40→35 ℃）**只告警不拦截**（warning 同名码 `NEAR_ISOTHERMAL_PROCESS`），按显热 LMTD 计算并提示端差敏感；
- 实际传热温差 `ΔTm,eff = ΔTm · F`；L1 的 F 取 `HX_F` 或人工值，都没有时取 1 并标 `F_UNCOVERED`（L2 不继承这条，见 11.8）。

Aspen `HX_DTLM` 只作对照列，不参与自算；两者差异大时要检查是否一侧为相变或 Aspen 已做 F 修正。

### 3.2 热负荷与反算 U

> U_back = |Q| / (A_aspen · ΔTm,self · F)

> A_aspen 取 Aspen 简捷设计面积；ΔTm,self 用本册自算值，不读 HX_DTLM

量纲：Q 取 **W**（`duty_kw × 1000`），A 为 m²，ΔTm 为 ℃（= K），F 无量纲，结果 W/(m²·K)。

`U_back` 是「Aspen 简捷面积对应的等效 U」，不是 rating 结果。若 Aspen 简捷设计里人工填了 U（本项目实测为 850 W/(m²·K)），反算值会恰好落回该数，这是正常的自洽，不是独立验证。

### 3.3 需求面积与裕量

> A_req = |Q| / (U_ref · ΔTm,self · F) · (1 + margin)

量纲同 3.2：Q 取 W，结果 m²。

- `U_ref` 优先级：Aspen 设计 U（`HX_UAVD`，仅 HeatX 有）> 人工选定的经验档 > 按两侧相态自动挑档 > `U_back` 兜底。`U_back` 由 Aspen 假设面积反推，属循环论证，只作参照，排在经验档之后。**页面看到的 850 W/(m²·K) 这类数大多是 Aspen 设计 U（`u.source = aspen`），不是经验档**，溯源列会区分。
- 自动挑档按设备通道取两侧相态，不猜组分：工艺-工艺取热侧 + 冷侧（冷凝、沸腾、液-液、气-液、气-气），工艺-公用工程取工艺侧相态 + 公用工程相态与介质。自动挑出的 U 来源标「经验查表」并给提示，不进入合格判定。
- `margin` 默认 0.30，可在抽屉里改（接口校验 0–1）；它同时进入 L1 的 `A_req` 与 L2 的 `area_needed_m2`（见 11.8 节），不改 Aspen 原面积 `area.used_m2`；
- 页面「面积」列显示 `area.used_m2`（Aspen 面积优先，缺则人工面积），并标来源；`A_req` 单列对照。有 `A_req` 而无公称面积时，标「需求面积(估算)」，不标「缺面积」。
- 零负荷 `Heater`（`|Q| < 1e-3 kW`，仅调压或物流标签点）不进设备表；热负荷读不到时按缺数据报出，不静默跳过。

### 3.4 设计压力

> P_g = P_op − 1.01325 bar ； P_design = max(1.1 · P_g, P_g + 1 bar)

- 输入是 **bar（绝）**，国标设计压力与 GB/T 151 型号编码 `<Pt>/<Ps>` 是 **MPa 表压**，所以先减一个大气压（`P_ATM_BAR` = 1.01325）；
- 物料侧的操作压力取**进出口较大值**：`max(P_in, P_out)`（沿程压降使出口更低，设计压力按最高点取）；Heater 公用工程侧无物料流股，Aspen 公用工程节点在 `Output` 下未提供已实测的设备侧压力字段，操作压力按以下顺序决定：① 人工手填 `utility_p_op_bar`（抽屉输入框，0.01–1000 bar 绝压，输入框保留空白不带示例，仅回显手填值，`p_source = manual`）→ ② **内置源公用工程匹配**（仅当公用工程温度来自 Aspen 实测且匹配 `data.SOURCE_UTILITIES` 源表时，`p_source = builtin`）→ ③ 用户自定义公用工程预设里的可选字段 `p_bar`（仅走预设分支时，`p_source = preset`）→ ④ 留空 None（`p_source = None`）；内置预设不预填压力，不匹配源表时也绝不猜管网压力。

**内置源公用工程匹配规则（`data.match_source_utility`）**：内置表收录 Aspen Plus V15 默认模板 `\Data\Utilities\U-1..U-22` 共 22 项源公用工程的实测定义（`UTILITY_TYPE`、`Input\TIN`、`Input\TOUT`、`Input\PRES` 及描述标称压力），按 Aspen 原始类型码（`util_medium`，缺时回退 `util_type`，`air` 归一到 `GENERAL`）与进出口温度匹配，**不按设备上的公用工程命名（如 MS/LS/U-1）匹配**。匹配条件：类型一致、温变方向一致（降温只配降温、升温只配升温，避免 U-1 125→124 与 U-14 124→125 在容差圈内串档），且进出口温度各自与源表偏差 ≤ `SOURCE_UTILITY_TOL_C`（1.0 ℃），多项满足时取温差距离最小者。匹配成功后**温度与压力直接按源表填写**：公用工程计算温度取源表 `TIN/TOUT`（`source` 仍为 `aspen`，不触发额外 L1 假设封顶），`builtin_key` / `builtin_name` 记录匹配项。源表标称压力只有三项非空：`U-2` 中压蒸汽 127 psia = **8.7563 bar**、`U-3` 高压蒸汽 572 psia = **39.438 bar**（两者在 Aspen 中按温度指定，`Input\PRES` 为空，压力取自其 `DESCRIPTION` 标称值换算），`U-12` 冷却水 `Input\PRES` = 1.0 atm = **1.01325 bar**；其余源项（含 U-1 低压蒸汽、蒸汽发生 U-14~16 等）在 Aspen 定义里未给定压力数值，源表 `p_op_bar` 记 None，**匹配后压力同样留空**。读取到的公用工程若温度偏离源表（例如自定义 247→246 ℃ 的 MS），则不匹配任何源项，温度仍用 Aspen 实测值、**压力自动留空**，由用户按管网表手填；右侧手填温度在 Aspen 已读到温度时不生效（手填温度框 placeholder 显示当前生效温度并注明不覆盖）。
- 结果保留 2 位小数，单位 bar(表)；编码时再 `/10` 转 MPa。

真空工况（`P_op < 1.01325 bar(绝)`）：

> P_op < 1.01325 bar(绝) → P_design = 1.0 bar (0.1 MPa 设计外压)

- 真空容器按 GB/T 151 取 **0.1 MPa 设计外压**，为**定值**（`DESIGN_VACUUM_BAR` = 1.0 bar），不随真空度变化：不能拿 `P_op + 1 bar` 当正压内压（那会得到 1.2–2.0 bar 的假内压），也不按 `1.01325 − P_op` 浮动——深度真空（P_op < 0.01325 bar）下后者会算出 1.01 bar / 0.101 MPa，与第 6 章编码 -0.1 的口径冲突；
- 该侧同时标 `VACUUM_SIDE` 告警，提示另做外压失稳校核（本工具不做强度计算）；
- `design.shell.p_op_bar_g` 记录表压（负值），页面显示"真空（−0.71 bar 表）"这类口径，不显示 0。

人工可在抽屉里覆盖，覆盖值优先并保留计算值对照。

### 3.5 设计温度

> T_design = T_max + ΔT_offset

`ΔT_offset` 默认 20 ℃，允许 15–30 ℃；超出范围回退 20 ℃。管程、壳程分别取各自侧最高温度。

### 3.6 允许压降

> ΔP_allow,gas = min(max(0.10 · P_g, 0.05 bar), 0.5 bar)

> ΔP_allow,liq = min(max(0.20 · P_g, 0.2 bar), 1.0 bar)

`P_g` 是该侧表压（3.4 节），`P_g < 0`（操作压力低于 1 个大气压）时按 0 处理；0–1 bar 表压的低压正压工况照常按比例计算，不被误归零。高真空气相按本式给出的允许压降只是量级兜底，**建议人工覆盖**（抽屉覆盖值优先）。上下限的理由：

- **上限**：20 bar 的液相按 20% 会放出 4 bar 的"压降预算"，那不是预算而是随便流；液相封顶 1.0 bar、气相封顶 0.5 bar；
- **下限**：液相 0.2 bar 保底；常压 / 真空气相 0.2 bar 偏松（一台常压气-气换热器的全部可用压头往往只有几十 kPa），收到 0.05 bar。

这是 L1 的工程量级判据，不是 EDR 的详细压降预算；L2 才做管/壳程压降计算与判定。公用工程侧有操作压力时按其相态（`gas` / `condensing` 走气相档，其余走液相档）套上述公式；操作压力缺失时该侧 `dp_allow_bar` 保持 None，L2 不会把「没校核压降」当成合格。

### 3.7 污垢热阻

污垢档来自 `data/config/hx-fouling.json`（没有用户文件时用内置表）。内置 7 档键为 `cooling-water`（冷却水）、`steam`（水蒸气）、`brine`（盐水 / 冷冻盐水）、`organic-liquid`（有机液体）、`organic-vapor`（有机蒸气 / 塔顶蒸汽）、`reboiler-fluid`（再沸器物料）、`refrigerant`（制冷剂），数值是工程常用档非标准原文。界面选择档位后同时落 `fouling_tube_key` 与数值 `fouling_tube`；未选档时值为 None，`u_from_h` 展示 U 量级暂不计该项污垢，但判定层记入假设并封顶 `reference`，不静默当 0 判 pass。

## 4 五态判定与拦截规则

判定层级说明：L1 自身只产出 `blocked` / `unknown` / `reference` 三种。L2 `rating.judge` 的顺序为：L1 拦截或缺 Q / ΔTm / 膜系数 / U 先出 `blocked` 或 `unknown`；随后明确超限（压降超允许、`A_need > A_std`、多管程 `F_T` 无解或低于下限）出 `fail`（一侧明确超限、另一侧压降缺失时仍判 `fail`）；没有明确超限但非豁免侧压降或允许压降缺失、需求面积算不出时出 `unknown`；再往后含假设或封顶告警出 `reference`；全部干净且校核完整才出 `pass`。

| 判定 | 含义 | 典型触发 | 界面徽标 |
| --- | --- | --- | --- |
| `blocked` | 边界外，不给 LMTD / 面积结论 | 工艺侧相变、温度交叉（端差 ≤ 1 ℃）、工艺侧温差退化（<0.5 ℃）、多股换热、电加热公用工程、公用工程无温度 | 已拦截 |
| `unknown` | 缺关键输入，暂时算不出 | 热负荷缺、工艺侧温度不全、L2 缺物性、公用工程等温相变但无焓差，以及非豁免侧压降或允许压降缺失（无推荐规格） | 缺数据 |
| `reference` | 有完整输入，但含假设或超关联式/建议区间，只能参考 | 预设/手填公用工程、规则分配管程未确认、ΔTm 直接取 Aspen、cp 反推、标准表非 ok、人工几何、污垢未选档、汽化率缺失、Re 低于关联式下限、管程流速超建议区间、h 超合理区间或非单壳程壳体 | 参考 |
| `pass` | L2 简捷校核通过 | 非豁免两侧压降与允许压降齐全且不超、含裕量 `A_std ≥ A_need`、多管程 `F_T ≥ 0.75`、无假设且无封顶告警 | 简捷通过 |
| `fail` | L2 简捷校核不通过 | 管程或壳程压降超允许、`A_need > A_std`、多管程 `F_T` 无解或 < 0.75 | 不合格 |

**「含假设最高只给 reference、校核缺项不给 pass」是硬约束**：非豁免侧压降或允许压降缺失时 `over` 为 None，不会被误当通过，而是直接判 `unknown`（`recommended` / `recommended_key` 只对 `pass` / `reference` 候选给出，因此也不会推荐它）；蒸汽简捷冷凝侧因本身不硬算压降，属冷凝豁免侧，靠冷凝假设封顶 `reference`。

注意 L1 的三条假设 —— `U_ASSUMED` / `U_AUTO` / `F_UNCOVERED`（以及 `AREA_ASSUMED`） —— **不进入 L2 假设清单**：L2 的 U 由两侧膜系数算出、`F_T` 由候选自己的管程数算出、面积用标准表的 `A_std`。若沿用 L1 的这几条，凡是 Aspen 给过面积的设备在 L2 永远到不了 `pass`。

拦截代码与中文提示（界面、导出共用）：

```text
PHASE_CHANGE            工艺侧进出口汽化率变化 → 转 EDR 分段
NEAR_ISOTHERMAL_PROCESS 温差 < 0.5 ℃ 硬拦截；0.5–5 ℃ 只告警（同名 warning 码）
TEMP_CROSS              逆流端差 ≤ 1 ℃（≤ 0 时 LMTD 无定义）
MISSING_PROCESS_TEMPS   工艺侧进出口温度不全
MISSING_DUTY            设备热负荷缺失
MULTI_STREAM            MHeatX / 多端口
UTILITY_NO_TEMP         公用工程无实测且未选预设/手填
UTILITY_ELECTRIC        电加热/燃料公用工程无流体温度
NO_SIDES                未取到冷热两侧
TUBE_FLUID_ILLEGAL      管程侧分配与设备类型不符
```

**相变只拦工艺侧。** Heater 用饱和蒸汽、制冷剂等**等温相变公用工程**不拦截 L1：按等温端差处理并标 `UTILITY_ISOTHERMAL`；只有工艺侧自身发生相变才转 EDR。

但 L1 放行不等于无限可算：等温相变的公用工程侧没有单相膜系数，`Dittus-Boelter` / `Kern` 都不适用。重读工况后若拿到 `UTL_ENTH` 焓差，L2 按 Nusselt 冷凝式估该侧膜系数并封顶 `reference`；没有焓差（旧快照）仍判 `unknown`。见 11.8。

**管程分配 7 条规则**（`data.py::TUBE_FLUID_RULES`）按顺序命中，规则值只作建议并标 `TUBE_FLUID_RULE`；用户在抽屉里改过后 `tube_fluid_source = user`，不再被规则覆盖。HeatX 只允许 hot/cold，Heater 只允许 process/utility，越界直接 400。

## 5 溯源标签

### 5.1 四项来源

| 项 | 取值 | 含义 |
| --- | --- | --- |
| 面积 | `aspen` | Aspen 简捷面积，由假设 U 推算 |
| 面积 | `manual` | 界面人工输入 |
| 面积 | `edr` | EDR 回填（Phase 2） |
| 面积 | `none` | 未取得 |
| 公用工程 | `aspen` | 公用工程节点实测温度 |
| 公用工程 | `preset` | 默认参数库预设 |
| 公用工程 | `manual` | 界面手填 |
| 公用工程 | `missing` | 都没有，拦截 |
| U | `aspen` / `assumed` / `reference` | Aspen 设计值 / 经验值 / 经验区间 |
| LMTD | `computed` / `aspen` | 自算 / 直接取 Aspen |
| 物性 cp | `aspen` / `derived` / `missing` | 流股节点读到 / 由 `Q/(m·ΔT)` 反推 / 缺失 |
| 物性 λ、μ | `aspen` / `missing` | 流股节点读到 / 缺失（λ 无兜底算法） |

### 5.2 页面与导出的显示口径

- 抽屉左栏每行右侧写来源，不把假设值写成校核值；
- 主表「状态 / 来源」列显示徽标 + `Aspen简捷 · 公用工程实测` 这类简写；
- Word / Excel 的「数据来源」列写 `面积:Aspen简捷 · 公用工程实测`；
- AI 包 CSV 用英文字段 `area_source / utility_source / verdict`，空值留空。

## 6 型号编码

按 GB/T 151 格式：

```text
<前端><壳体><后端><DN>-<Pt>/<Ps>-<A>-<L>/<d>-<N><级别>
```

- 前端默认 B（封头）、壳体 E、后端 M、级别 I；可在 `hx_selection` 覆盖；
- 压力段写 **MPa 表压**：bar(表) → `/10`，保留 3 位并去尾零；真空侧写 **-0.1**（0.1 MPa 设计外压，负号表示外压，避免与 0.1 MPa 正压内压混淆）；
- 缺 DN / 公称面积 / 管长 / 管径 / 管程数时输出 `?` 占位，`missing[]` 列出缺项；
- 枚举非法（如前端写 X）直接报错，不静默纠正。

因此表里看到 `BEU?` 这类带 `?` 的编码，含义是「编码框架已生成、几何未补齐」，不是错编码。

## 7 输出

### 7.1 换热器选型一览表 15 列

Word《换热器选型一览表》严格按方案 §9.2 冻结顺序：

```text
位号 | 设备名称 | 型号 | 公称面积 m² | 管数 | 管长 m | 管径 mm | 管程数 |
壳径 mm | 壳体材质 | 管束材质 | 台数 | 执行标准 | 数据来源 | 备注
```

空值统一 `—`，不补 0；表尾汇总「假设/未确认项数量、已拦截台数、缺数据台数、标准表状态」。结构取值统一走 `heat_export._selected_geometry`：已选几何（`geom_source` 为 `manual` 或 `standard` 且有管外径）优先；未选几何时只取 `l2.recommended`（`pass` / `reference` 中排序最佳的一条），不再回退第一条候选（避免无推荐时把 `fail` 行的几何填进导出表）；连推荐都没有则几何留空。无已选几何但有推荐行时，公称面积、管数、管长、管径、管程、壳径回退 L2 推荐值，备注写「几何取 L2 推荐」；型号列通过 `assemble.code_for_geometry` 用**同一份几何与当前设计温压**重新编码，不再出现几何列已填推荐值而型号仍是 `?` 的旧问题。标准表不可用时表尾写明标准表状态。

### 7.2 整本 Excel「换热器」页

15 列 + 「判定」「缺失项」两列，数值留空而不是 `—`，便于筛选与二次计算。

### 7.3 AI 包 heat_exchangers.csv

英文字段直接给 AI 或脚本读，含 `area_source / utility_source / u_source / verdict / missing / blockers / warnings`；同包附 `hx_prompt.md`，说明「reference 不等于合格、空值不是 0、下一步要 EDR rating」。

### 7.4 EDR 输入清单（四页签）

`GET /api/cases/{id}/heat-edr.xlsx` 输出四张录入页 + 一张说明页，一台设备在每页各占一行（工艺页与物性页按冷热两侧各一行）：

| 页签 | 内容 | 用途 |
| --- | --- | --- |
| `EDR工艺输入` | 19 列：位号、侧别、管程/壳程、流股、相态、质量流量、体积流量、进出口温度、进出口压力、允许压降、设计温度、设计压力、污垢热阻、数据来源，末三列为密度、物性来源、缺口数 | 交给 EDR 建 case |
| `EDR结构输入` | 16 列：标准行键、壳径、管径×壁厚、管长、管心距、管数、管程、排列、折流板型式与间距、圆缺率、壳体/管束材质、标准行、来源 | 对齐选定的标准系列 |
| `结果与提示` | 14 列：A_req、A_std、裕量、U_back、U_calc、两侧 Δp、判定 L1/L2、拦截/告警、缺失项、备注、缺口数 | 复核与交接 |
| `EDR物性` | 12 列：位号、侧别、流股、密度、比热、黏度、导热系数、表面张力、汽化潜热、来源、单位缺口、缺口码 | 直接抄进 EDR 物性输入 |
| `说明` | 单位、空值含义、四项来源、缺口码与边界 | 阅读说明 |

第 2 行是灰字单位提示（不合并单元格），`A3` 冻结、表头带筛选。它是**录入清单**，不是 rating 结果；`pass` 也不代表 EDR 会通过。

`EDR物性` 页放在最后，前三页的页签名与列序都不动（新增列只追加在末尾，按列索引读旧表的外部脚本不会错位）。物性页只导已取得的四项物性，表面张力与汽化潜热留空并标 `PROP_NOT_READ`（本期未读取，不是模型里没有）；来源串形如 `ρ:aspen cp:derived μ:aspen λ:missing`，全部取自 Aspen 时压成 `aspen`。「缺失项」「缺口数」「缺口码」三处都读同一份缺口码表（11.10 节），不在这里另拼中文。

## 8 人工决定与默认参数库

抽屉右栏可改：管程侧、管程/壳程污垢档、面积裕量、F 修正、公用工程预设或手填温度、公用工程操作压力 `utility_p_op_bar`（绝压 bar），以及保存后的设计条件覆盖（管/壳允许压降须 >0，`margin` 为 0–1）。`hx_design` 新增列 `utility_p_op_bar` 已加入 `_HX_DESIGN_ADDED_COLUMNS` 迁移表，老库打开时自动补列。

「参数预设」弹窗（默认参数库）分三个 Tab：

1. **污垢热阻**：键名 + 数值（m²·K/W）；
2. **经验 U 区间**：min / default / max（W/(m²·K)），default 必须落在区间内；
3. **公用工程预设**：名称、进出口温度、相态（condensing / boiling / liquid / gas），以及可选压力字段 `p_bar`（绝压 bar，可留空，非空须在 0–1000 之间）。

保存写入 `data/config/hx-*.json`，只覆盖当前页；「恢复本页内置默认」删除覆盖文件并重载 `app/design/heat/data.py` 的内置值。内置值是只读兜底，程序不会主动生成用户文件。

## 9 边界与未实现

- 不做 EDR rating、折流板漏流 / 旁路修正、振动、SW6 强度；
- 不做两相分段、空冷器、板式、螺旋板；L2 水力只对单相；
- `HX_DTLM` 是否已含 F 修正未验证，样本 F=1 无法区分，页面标「是否含 F 未验证」；
- 物性只读 Aspen 流股已挂物性集的结果：V15 的节点是 `CPMX`（cal/mol-K，摩尔基）、`KMX`（导热）、`MUMX`（粘度）；没挂物性集或读不到就留空，`cp` 可反推、`λ` 不猜（见 11.1）；
- 大温差气相仅取进口密度与体积流量（11.1 节）：沿程温度显著升高时实际体积流量增大，流速与压降相对进口口径有额外偏差，L2 水力结果只作量级判断；
- 无 `UTILITY_ID` 的 Heater（本项目 B3、E0403）按缺公用工程处理，不猜；
- 标准系列精简数值表已内置在 `datasets/`（GB/T 28712.2-2023），开箱即用；也可在首页「标准表」导入外部 CSV 覆盖同名主键。覆盖的 DN / 管径档有限，所需规格不在表内时只能选邻近规格或人工覆盖几何（见 11.3、11.4）；
- 物性缺口码只表达「本工具没取到 / 没读」，不判断物性数值是否合理；`PROP_NOT_READ` 是本期未读取（表面张力、汽化潜热），不代表模型里没有，进 EDR 前须人工补（见 11.10）。

## 10 复算算例（V15 实测 EX0101）

数据来自本机 Aspen Plus V15 全流程模型的换热器 EX0101 简捷结果（本机探针记录）：

| 量 | 实测值 |
| --- | --- |
| 热负荷 Q | 1183.95 kW |
| Aspen 面积 A | 26.6351 m² |
| Aspen UA | 5407.4368 cal/(s·K) |
| ΔTm(Aspen) | 52.2949 ℃ |
| F | 1.0 |
| HX_UAVD | 0.0203019 cal/(s·cm²·K) |
| 热侧 / 冷侧四端温度 | 探针未采集（见本节末注） |

**步骤 1：UA 换算**

```text
UA = 5407.4368 × 4.1868 = 22639.86 W/K
U_design = 0.0203019 × 41868 = 850.0 W/(m²·K)
```

**步骤 2：反算 U**

```text
Q = 1183.95 kW = 1 183 950 W
U_back = 1 183 950 / (26.6351 × 52.2949 × 1.0) = 850.0 W/(m²·K)
```

反算值正好等于 Aspen 输入的设计 U，说明该面积就是按 850 W/(m²·K) 的简捷假设算出的，不能当成独立的 rating 校核。

**步骤 3：需求面积（按 3.3 节的取数优先级）**

该台的 850 W/(m²·K) 来自 `HX_UAVD`（0.0203019 cal/(s·cm²·K) × 41868 = 850），按 3.3 节的优先级属于 **Aspen 设计 U**（`u.source = aspen`），不是经验档；经验档只在 `HX_UAVD` 读不到时才启用。取 U_ref = 850、裕量 0.30：

```text
A_req = 1 183 950 / (850 × 52.2949 × 1.0) × 1.30 = 34.63 m²
```

即该工况按 30% 裕量需要 34.63 m²，而 Aspen 原面积 26.6351 m² 对应 0% 裕量。两者并列展示，不互相替代。因为面积来自 Aspen 假设（`AREA_ASSUMED`），这台设备的 L1 判定只能是 `reference`。

**步骤 4：设计条件（示例操作压力 10 bar 绝）**

```text
P_g = 10 − 1.01325 = 8.98675 bar(表)
P_design = max(1.1 × 8.98675, 8.98675 + 1) = max(9.885, 9.987) = 9.99 bar(表) → 编码写 0.999 MPa
T_design = T_max + 20
ΔP_allow(液相) = min(max(0.2 × 8.98675, 0.2), 1.0) = 1.0 bar（被 1.0 bar 上限截住）
```

若该侧操作压力是 0.3 bar(绝)，则判真空：`P_design = 1.0 bar`（定值 0.1 MPa 设计外压，深度真空 0.005 bar(绝) 也仍取 1.0 bar），同时标 `VACUUM_SIDE`，而不是 `max(1.1×0.3, 0.3+1) = 1.3 bar`；型号编码压力段写 -0.1（第 6 章）。

**步骤 5：判定**

面积为 `aspen`、ΔTm 自算、F 取 1（`F_UNCOVERED`）→ L1 判定 `reference`；备注列同时写「面积来自 Aspen 简捷假设」与「F 未修正」。L2 若能把 26.6351 m² 对到某条标准行，则按 11.8 重判：面积、压降、`F_T` 都过且无假设才可能升到 `pass`。

> **注：** 本节复算的是 `U_back` 与 `A_req` 两条。`ΔTm,self = 52.3 ℃` 的逐步复算需要该台冷热两侧四端温度，本机探针记录只落了 `HX_DTLM` 与面积，没落这四值，所以这里不给虚构温度；要复算时按 3.1 节把四端温度代入即可（4 台 HeatX 的自算值与 `HX_DTLM` 已逐个核对一致）。

## 11 L2 几何初选

L2 在打开单台换热器抽屉时按需计算：先拿 L1 结果（热负荷、两侧温度、ΔTm、A_req、允许压降），再读这台设备四端流股的物性，最后在标准系列表上枚举 / 判定。所有计算都能在离线自测（`tests/test_hx_l2.py`）里复现，不依赖 Aspen。

### 11.1 物性读取与缓存

物性只从 Aspen 流股的 `Output` 节点读：先按 V15 实测的节点结构逐个试候选路径，再扫 `STRM_UPP` 子节点名，兜住用户自定义的物性集名：

```text
\Data\Streams\<流股>\Output\STRM_UPP\CPMX\MIXED\VAPOR   定压比热
\Data\Streams\<流股>\Output\STRM_UPP\KMX\MIXED\VAPOR    导热系数
\Data\Streams\<流股>\Output\STRM_UPP\MUMX\MIXED\VAPOR   动力粘度
```

- 相态分支在 `MIXED` **之后**：气相取 `VAPOR`、液相取 `LIQUID`、混合物取 `TOTAL`；按各属性的候选顺序取第一个读到值的标量叶子（气相流股只有 `VAPOR` 有值）；
- `THK` 是物性方法名，不是 `Output` 下的结果节点；裸 `CP` 在部分物性集里给的是纯组分值，只作后备候选；
- 比热先按质量基换算；换不了再按摩尔基换算，并用流股平均分子量折成质量基（`J/(mol·K) × 1000 / MW`；分子量按 g/mol = kg/kmol）。V15 的 `CPMX` 就是 `cal/mol-K`，走的是后一条；读不到分子量时留空，不猜；
- 导热系数按 `conductivity` 表换算（`kcal-m/hr-sqm-K` 与 `kcal/hr-m-k` 两种写法都收）；粘度沿用管道 / 泵侧的 `read_stream_viscosity`，统一到 cP；
- **读进后一律落在表 2-1 的内部单位**：c_p → J/(kg·K)、μ → cP、λ → W/(m·K)、ρ → kg/m³；进 Re / Pr 公式时 μ 再 `/1000` 换 Pa·s（11.5、11.6 两节的公式就是按这个口径写的）；
- **每侧只用进口流股**：该侧的 μ、c_p、λ、ρ、质量流量与体积流量都取该侧 `stream` 字段（进口流股），不做进出口算术 / 几何平均；沿程温度变化体现在 ΔTm 上，不体现在物性里（允许压降由压力决定，与沿程温度无关）。大温差气相仅取进口密度与体积流量会带来额外的流速与压降偏差，见第 9 章边界提示；
- 质量基、摩尔基都换不了的写进 `unit_gaps`（如 `cp:…`、`k:…`），页面提示「Aspen 单位未识别」，由用户改单位集或手填；单位缺口随缓存一起落 `hx_props.unit_gaps`（JSON 文本），下次打开仍分得清「λ 缺」与「λ 单位认不出」；
- 缺什么不再写成几种自由字符串：由 `prop_gaps.gaps_from_side()` 统一成缺口码（11.10 节），页面、判定与 EDR 导出读同一份码表；`missing` 旧标签只作兼容回退；
- 只对当前这台设备的冷热两侧流股读（4 条），不扩全表；结果缓存到 `hx_props` 表（PK `case_id + stream`），下次打开直接命中；
- **缓存只存 Aspen 真读到的值**，反推出来的 `cp` 不落库，免得下次被当成实测；
- 读不到不报错：`props` 里对应项留空并把 `source` 标 `missing`，L2 判 `unknown` 而不是 500。

### 11.2 cp 由热负荷反推

缺 `cp` 但热负荷、流量、单侧温差都可用时：

> cp = |Q| / ((m/3600) · |ΔT|)

量纲：Q 取 W（`×1000`），m 取 kg/h（`/3600`），所以结果是 **J/(kg·K)**；`1 183 950 W ÷ (1 kg/s × 10 K) = 118 395 J/(kg·K)` 这类数一看就该怀疑单位，不会静默通过。

门槛：`|Q| ≥ 0.5 kW`、`|ΔT| ≥ 2 K`、进出口汽化率**都 ≤ 0.02（纯液）或都 ≥ 0.98（纯气）**。纯气也必须认——过热蒸汽、不凝气的 cp 反推是显热口径，与液体同样成立；只有明显落在两相区（如 0.4 / 0.2）的侧才拒绝。满足才反推，并标 `source.cp = derived`、备注「仅作校核值」，同时进入 L2 假设清单——**有 derived 的设备最高只能判 reference**。λ 没有同量级兜底公式，缺失即缺失。

### 11.3 标准系列表与版本

表来自 GB/T 28712.2-2023 的固定管板式系列，CSV 必需列：

```text
DN, shell_id_mm, tube_od_mm, tube_wall_mm, tube_length_mm, tube_pitch_mm,
tube_passes, tube_count, area_m2, arrangement
```

导入校验（任一条不过整批拒绝，报错带行号）：

- 表头缺列、UTF-8 解不开、文件 > 8 MB → 拒；
- `DN` 150–2000 mm、壁厚 1–5 mm、管长 1000–9000 mm、管程 ∈ {1, 2, 4, 6}、管数 1–5000；
- 管心距 / 外径 ∈ 1.20–1.70（太小无法布管，太大浪费壳径）；
- 面积自洽，按标准 §5.7 口径：

> A1 = n · π · d_o · (L − 2δ_ts − 2L1)

> δ_ts 取 50 mm（导入校验限 DN 150–2000 mm，均落在 DN ≤ 2400 档）；L1 取 3 mm：扣除两端管板与留头后才是有效换热长度

计算值与 `area_m2` 相对偏差 > 3% 判串列（这是 PDF 抄表最常见的错位）；`area_m2` 必须 > 0；同一 `DN|d_o|pitch|管程|管长` 只允许一行。

**短管要特别注意这条**：3% 是**面积口径**的容差，不是长度的。1.5 m 管的扣减量是 106 mm，占 7%；若把 `area_m2` 按 `n·π·d_o·L`（不扣管板）抄进来，1.5 m 行一定被拒、6 m 行才勉强过。国标系列表的公称面积本来就是按 A1 口径给的，照抄原书即可；从图纸自己算的要扣 2δ_ts + 2L1。高压大 DN 行（PN≥25、DN≥1200）以标准表为准，本工具不对管板厚度做强度意义上的复核。

状态门槛：有效行 ≥ 20、DN ≥ 3 档、管径 ≥ 2 档 → `ok`；行数够但档数不够 → `partial`；没有文件 → `missing`；文件在但一行都过不了 → `invalid`。只有 `ok` 才允许在无假设时判 `pass`。

内置与版本化：常用精简系列数值已随仓库内置在 `datasets/`，新用户无需导入即可计算；外部 CSV 导入每次写入 `data/preview/hx-std/versions/<时间戳>/`，成功后原子切换 `active.txt` 指针并在覆盖时只覆盖同名主键、保留内置其余行。仓库同时带 `samples/hx-standards-template/` 模板（表头 + 示例行）。

「复制填写提示词」(首页「标准表」模块)把表头、示例行、单位（MPa→bar）、A1 口径、20 行 / 3 DN / 2 管径门槛一次给全，可直接粘给 AI 或同事填表。

### 11.4 缺表降级

标准表不可用（内置表缺失）、或状态不是 `ok` 时**不阻塞 L1**，L2 输出：

- `std_skipped = true`，附 `reason`（缺文件 / 行数不足 / 档数不足 / 全表串列）；
- 理论需求面积 `A_req`（来自 L1，含裕量）；
- 经验推荐范围：19 / 25 mm 管径 × 4500 / 6000 / 7500 mm 管长，按「管数 × 单管面积」反算管数区间，再用 Kern 管束直径估算壳径，给「最小管数 – 推荐管数」区间；
- 前端画黄条「标准表不可用，以下为经验范围」，不列标准行候选。

因此缺表时页面仍有可读结论，但不会有型号与标准面积。

### 11.5 几何枚举与管程水力

对每条标准行（`n` 根、`Np` 程、内径 d_i = d_o − 2δ_t）：

> A_flow = (n / Np) · π · d_i² / 4

> v = Q_v / (3600 · A_flow)

> Re = 4 · (m/3600) · Np / (n · π · d_i · (μ/1000))

> Pr = μ · c_p / (1000 · λ)

> Nu = 0.023 · Re^0.8 · Pr^n

> h = Nu · λ / d_i

> Dittus–Boelter：被加热取 n = 0.4，被冷却取 n = 0.3

单位：Q_v m³/h（`/3600`→m³/s）、d_i mm（`/1000`→m）、m kg/h、μ cP、c_p J/(kg·K)、λ W/(m·K)；Re 里的 μ/1000 就是 cP→Pa·s，漏了这个 `/1000` 会得到 1000 倍的 Re。

分区与关联式（**这是本版新增的硬口径**）：

| Re | 关联式 | 判据 | 标记 |
| --- | --- | --- | --- |
| ≥ 1e4 | Dittus–Boelter（上式） | `Re ≥ 1e4` | 无 |
| 2300–1e4 | Gnielinski（过渡区） | 2300 ≤ `Re` < 1e4 | `LOW_RE` |
| < 2300 | Sieder–Tate 层流式，取下限 3.66 | `Re` < 2300 | `LOW_RE` |

注：Dittus–Boelter 指数 n 按**管程流体实际被加热还是被冷却**判断——进出口温度均已知时 `t_out > t_in` 取 n=0.4（被加热），否则取 n=0.3；温度缺省才回退按侧键 `cold` 启发判断。旧版只按侧名是否叫 `cold` 判断，会把 Heater 被加热的工艺侧误用 0.3，现已修正。
> Nu = (f/8) · (Re − 1000) · Pr / (1 + 12.7 · √(f/8) · (Pr^(2/3) − 1))

> Nu = 1.86 · (Re · Pr · d_i / L)^(1/3) ，下限 3.66

过渡区用 Gnielinski（`f = (0.79·ln Re − 1.64)^−2`），层流用 Sieder–Tate 的 `L` 取单程管长；两者都打 `LOW_RE`，判定层据此把结论封顶 `reference`。Dittus–Boelter 没有"低 Re 也能用"的版本，硬套会把 `h` 高估 2–5 倍。

- 管程压降复用 `app/design/hydraulics`：Darcy 摩擦因子按 Re 分区（层流 64/Re、过渡区 Colebrook、湍流 Colebrook），粗糙度 0.03 mm；符号写 f_D，与导热系数 λ 区分；
- 沿程段按**总程长 `Np · L`** 算（不是单程管长）：`Σh_f = (f_D·Np·L/d_i + Σζ)·v²/(2g)`；
- 局部损失系数 `ζ = 1.5（进口）+ 1.0（出口）+ 1.5×(Np−1)（每程回弯）`。回弯 1.5 是偏乐观的取值（实际弯管段还有分离损失），管程压降因此可能偏低 10–20%，本册按简捷口径保留并在此注明；
- `Δp = ρ · g · Σh_f / 1e5`（bar），ρ 由质量流量 / 体积流量得到；
- 流速落在 0.5–1.5 m/s 之外打 `TUBE_VELOCITY` 告警，不判 `fail`，但**封顶 `reference`**（冲蚀或偏流风险，不算「简捷通过」）；`h` 落在 20–20000 W/(m²·K) 之外打 `H_OUT_OF_RANGE` 告警，同样封顶 `reference`；
- 缺 μ / cp / λ 时对应项为空并把缺项写进 `missing`（膜系数 h 算不出时由判定层转 `unknown`）。

**Heater 工艺侧体积流量与管壳映射修复**：`build_sides` 对 Heater 的工艺侧现在会从进口物料流股回填 `vol_flow_m3h`（以及块温度缺失时的出口温度与出口汽化率兜底），修复了旧版只填质量流量导致「工艺走管程算不出流速、工艺走壳程连密度 m/V 都算不出」的断点。`params.side_props` 返回的 `rho_kgm3` / `vol_flow_m3h` 等键在页面 `hx_props._payload`、EDR 导出与 MCP `_cached_heat_props` 中完整一致地下发，不再由界面手工挑字段漏项。

### 11.6 壳程 Kern 估算

> A_c = D_s · (P − d_o) · B / P

> G = (m/3600) / A_c

> d_e = 1.10/d_o · (P² − 0.917·d_o²)

> d_e = 4(P² − π·d_o²/4) / (π·d_o)

> Re = (d_e/1000) · G / (μ/1000)

> Nu = 0.36 · Re^0.55 · Pr^(1/3)

> h = Nu · λ / d_e

> f = exp(0.576 − 0.19·ln Re)

> N_b = round(L / B) − 1

> Δp = f · G² · (N_b + 1) · D_s / (2 · ρ · d_e) / 1e5 [bar]

> 上两式 d_e 依次为正三角形与正方形排列；Kern 口径不含缺口漏流与旁路，只作量级判断

单位：D_s、P、d_o、d_e、B 均 mm（公式内 `/1000`→m）、m kg/h、G kg/(m²·s)、μ cP（`/1000`→Pa·s）、ρ kg/m³。Re 式与 11.5 节同一口径，把 d_e 换 m、μ 换 Pa·s 显式写出，按单位说明代值不会有 1000 倍歧义。Δp 算出是 **Pa**，输出前 `/1e5` 才是 bar——页面上看到 0.03 bar 这类数，是已经除过的。

适用区间：传热式拟合下限 `Re ≥ 2000`，摩擦因子拟合下限 `Re ≥ 400`。低于 2000 仍给 `h`（量级参考）但打 `LOW_RE`、结论封顶 `reference`；低于 400 时 Δp 也只在量级上成立。

折流板间距 `B = 0.30·D_s`，夹到 `0.2–1.0·D_s`、取整到 10 mm，并加**绝对值下限 50 mm**（DN 200 以下按 0.3D 会落到 30–40 mm，制造与检修都不现实）。Kern 是平均口径：不含折流板缺口漏流、旁路与进出口段修正，所以壳程 `h` 偏保守、`Δp` 偏差可能到 ±30%，只作量级判断。壳体代码非单壳程 `E`（如 `F` / `G` / `H` 等）时，Kern 与下面的单壳程 `F_T` 都只是单壳程近似，候选会打 `SHELL_PASSES` 告警并封顶 `reference`，不得判 `pass`。

### 11.7 接管圆整

> d_req = 1000 · sqrt(4 · Q_v / (3600 · π · v)) [mm]

量纲：`Q_v` m³/h ÷3600 → m³/s，`v` m/s，开方得 **m**，`×1000` 才是 mm（漏乘会得到 0.09 这种"米"当毫米用）。

`v` 取液相 1.5 m/s、气相 15 m/s。得到需求内径后在 GB/T 17395 钢管规格里找**内径 ≥ d_req 的最小外径**，同一外径取最薄壁；钢管标准表缺失时返回「未圆整」，页面注明接管仅为估算。接管尺寸只进结构输入，不参与压降与判定（`NOZZLE_ESTIMATED` 只作提示）。

### 11.8 总传热系数与五态判定

**基准**：标准公称面积 `A_std` 按**管外径** `d_o` 计，而管程膜系数按**内径** `d_i` 算，两者不能直接相加。管内侧对流热阻与管程污垢热阻都要乘 `d_o/d_i` 折到外表面，管壁导热也必须计入：

> 1/U_dirty = (1/h_tube + R_tube)·d_o/d_i + R_wall + R_shell + 1/h_shell

> 1/U_clean = (1/h_tube)·d_o/d_i + R_wall + 1/h_shell

> R_wall = d_o · ln(d_o/d_i) / (2 · λ_wall)

- 管壁导热系数 λ_wall 默认 45 W/(m·K)（碳钢 / 低合金钢 Q245R 一类，0–200 ℃）；不锈钢（304/316，约 16）差 3 倍，换材质时由调用方传 `wall_lambda`，页面不猜材质；
- 漏掉 `d_o/d_i` 折算会把 U 高估 15–25%（φ25×2.5 的比值是 1.25），漏掉管壁热阻在小管径上再差 3–4%；
- 缺 `d_i`（没有壁厚）时折算比退回 1、管壁热阻取 0，同时打 `U_BASIS` 告警并把结论封顶 `reference` —— 这是"量级可能偏 20%"的显式声明，不是静默近似。

**面积与温差**：

> A_physical = |Q| / (U_dirty · ΔTm · F_T)（`area_physical_m2`，不含用户裕量）
>
> A_need = A_physical · (1 + margin)（`area_needed_m2`，含抽屉设定的面积裕量 margin，默认 0.30）

`ΔTm` 是逆流 LMTD（不含 F），`F_T` 按**本条候选自己的管程数**算，不继承 L1 的 Aspen F：

> S = (t_c,out − t_c,in) / (T_h,in − t_c,in) ； R = (T_h,in − T_h,out) / (t_c,out − t_c,in)

> F_T = √(R²+1)·ln((1−S)/(1−R·S)) / ((R−1)·ln((2−S(R+1−√(R²+1)))/(2−S(R+1+√(R²+1)))))

- 单管程（`Np = 1`）：纯逆流，`F_T = 1`，不进这条判据；
- 多管程（`Np ∈ {2, 4, 6}`）：按上式算 1-2 / 1-2n 的 `F_T`；
- `F_T` 无解（`R·S ≥ 1`、`S ∉ (0,1)` 或 log 自变量非正）→ 该程数不成立，判 `fail`（`F_UNDEFINED`）；
- `F_T < 0.75` → 温差推动力被程数抵消得太多，不宜采用，判 `fail`（`F_BELOW_MIN`）；
- 一侧等温（冷凝 / 蒸发，温差 ≤ 0.05 K）→ `F_T = 1`，不触发上面的失败。

判定顺序（`rating.judge()`）：

1. L1 已 `blocked` → 直接 `blocked`，不重算；
2. 缺 Q / ΔTm → `unknown`；
3. **公用工程侧为等温相变**（`UTILITY_ISOTHERMAL`）且没有焓差可算 → `unknown` + 「转 EDR」提示（见下）；有焓差则按冷凝式算，走第 4 步；
4. 缺任一侧 `h` / `U` → `unknown`，并列出缺项；
5. 多管程 `F_T` 无解或 < 0.75 → `fail`；
6. 非冷凝豁免侧压降超允许（管程或壳程任一），或明确 `A_need / A_std > 1.0`（含裕量后的需求面积超公称面积，不额外留负裕量）→ `fail`；`0.95 < A_need/A_std ≤ 1.0` 提示面积偏紧（`AREA_TIGHT`）；
7. 没有上述明确超限，但非冷凝豁免侧的 `dp_bar` 或 `dp_allow_bar` 缺失（或允许值 ≤0）、或 `area_need_ratio` 算不出 → `unknown`（理由码 `DP_UNKNOWN` / `DP_ALLOW_UNKNOWN` / `L2_CHECK_INCOMPLETE`，不进入 `recommended`）；冷凝简捷估算侧（`condensing` 或 `nusselt_regime == condensing`）属豁免侧，不因其 `dp_bar` 为空转 unknown；
8. 有任意假设（`assumptions` 非空）或命中封顶告警 `CAP_WARNINGS`（`LOW_RE`、`U_BASIS`、`TUBE_VELOCITY`、`H_OUT_OF_RANGE`、`SHELL_PASSES`）→ `reference`；`U_MISMATCH`（与 Aspen 简捷面积反算 U 偏差 >30%）只作告警，不单独封顶；
9. 全部实测、污垢已选、非豁免侧压降齐全且过、几何来自 `ok` 标准表且无上述封顶项 → `pass`（返回原因仅 `PASS` 口径说明）。

上式中的 `margin` 与 3.3 节 L1 `A_req` 的 `margin` 是同一个抽屉输入，所以 L2 判 `A_need / A_std` 时已包含用户要求的面积裕量（不再是 0% 物理裕量就能过）；`area_physical_m2` 单独给出供对照。面积比列 `area_ratio` 仍等于 `A_std / A_req`（L1 对照比）。

`A_req` 的定位变了：它是按 L1 的 `U_ref`（可能是 Aspen 设计 U 或经验档）估的，**只作对照列**。`A_std < A_req` 只写一句对照说明，不再判 `fail` —— 拿经验 U 的估算去否决按物性算出的 L2 结果，是把两套口径混在一起。`A_std / A_req > 1.30` 仍提示「面积偏大、可考虑更短管长」，不算失败；几何算出的 `U` 与 L1 反算 `U` 相差 > 30% 只告警 `U_MISMATCH`。

**公用工程侧相变**（Heater / HeaterX）：Aspen 的公用工程侧不是物料流股，`\Data\Utilities\<U>` 只有温度、`UTL_ENTH_IN/OUT`（cal/gm）与 `UTL_TRATE`（kg/h），没有 cp / λ / μ。处理分两种情况：

- **有焓差**（重读工况后 `util_enth_in/out_kjkg` 有值）：蒸汽按 Nusselt 冷凝式估膜系数 —— 竖管 `h=0.943[ρ²gλ³h_ig/(μLΔT)]^0.25`，水平管束 `h=0.729[ρ²gλ³h_ig/(μNd_oΔT)]^0.25`；潜热优先取实测 Δh，冷凝液物性取膜温下的内置饱和水表；壁温近似取工艺侧平均温度。这仍属假设，结论封顶 `reference`，不给 `pass`；
- **无焓差**（旧快照 / 未读到）：该侧 `h` 置空并标 `l2_limit = UTILITY_ISOTHERMAL`，判定 `unknown`，不套 Dittus–Boelter / Kern。

公用工程侧的设备流量按 `m = |Q| / |Δh|` 折算，**不直接用 `UTL_TRATE`**：后者是管网总循环量（实测 MS 8623 kg/h，而 E0101 只冷凝约 1175 kg/h），直接代进流速会把 h 与压降放大数倍。

显热公用工程（冷却水 / 低温水）的 cp 由实测 `Δh/ΔT` 反推（来源 `utility_dh`），λ / μ / ρ 取内置饱和水物性表（来源 `builtin`，0–360 ℃ 线性插值，超界留空不猜）。两者都不是 Aspen 三项实测，同样封顶 `reference`。

**假设清单**（任一条即封顶 reference）：

- 公用工程温度取预设 / 手填（`UTILITY_PRESET` / `UTILITY_MANUAL`）；
- 管程分配按规则建议（`TUBE_FLUID_RULE`）：管/壳程分配决定哪侧物性与流量进管程/壳程公式，**在抽屉确认管程侧并保存后方可判为「简捷通过」**，抽屉管程侧选择器旁有同样提示；
- ΔTm 直接取 Aspen `HX_DTLM`（`DTLM_FROM_ASPEN`）；
- cp 为 `Q/(m·ΔT)` 反推值；
- 公用工程 cp 取 `Δh/ΔT` 反推、λ / μ 取内置水物性表（`utility_dh` / `builtin`）；
- 蒸汽侧膜系数按 Nusselt 冷凝估算（壁温取工艺侧平均温度）；
- 标准表不是 `ok`（`partial` / `missing` / `invalid`）；
- 几何为人工覆盖（仅指手工改几何或旧档 `geom_source = manual`；点「采用」标准行写 `geom_source = standard`，不算人工编造几何）；
- 管程或壳程污垢热阻未选档（任一为 None：U 暂按不计污垢给出量级，但明示「未计污垢估算」）；
- 工艺侧（`hot` / `cold` / `process`）进口或出口汽化率缺失（按单相估算膜系数）。

另有不进 `assumptions` 列表、但同属「封顶告警」的 `CAP_WARNINGS`（见上第 8 步），同样保证封顶 `reference`。判定函数现在同时读取候选顶层 `cand.warnings` 与两侧 `tube/shell.warnings`，此前在 `_build_candidate` 写入顶层 `warnings` 的 `U_BASIS` 曾被判定层漏读，现已修复。

**不进清单**的三条 L1 假设：`U_ASSUMED`、`U_AUTO`、`F_UNCOVERED`（以及 `AREA_ASSUMED`）。L2 的 U 是算的、`F_T` 是算的、面积用 `A_std`，把它们带进来会让所有 Aspen 给过面积的设备永远停在 `reference`。

### 11.9 四页签 EDR 与人工覆盖

- **候选枚举与先判后截断**：`geometry.candidates` 不再按经验 `A_req×0.85` 预筛标准行（避免用经验 U 挤掉按 L2 自算 U 可行的较小面积行），而是对全部标准行先用 `check_combination(1, tube_passes, combos)` 按管/壳程组合表过滤（外部导入的 `passes` 表优先，未给时用内置组合；只支持允许的单壳程组合，组合表中禁用的管程数不进入候选）。`rating.evaluate` 传 `limit=None` 取全部构建行，`select` 对**全部**候选调 `judge` 后排序再截取前 `limit` 条展示；`counts` 与 `total_judged` 统计全部判定候选，不受截断影响。单台详情接口 `get_heat_detail` 以 `limit=None` 下发**全部判定行**，前端默认收起显示前 8 条，支持按管程、管长、判定等级本地筛选（筛选时显示全部命中行）以及「展开全部 / 收起为前 8 条」切换；展开或筛选时表容器限高 300 px 并吸顶表头，避免把右列拉得过长。
- **排序规则**：先按判定等级（`pass` > `reference` > `fail` > `unknown` > `blocked`），同级再按 `|area_need_ratio − 1|`（面积需求比最接近 1，缺则看 `area_ratio` 距离 1）排；同级不再按比值升序挑最偏大（面积需求比最小）的规格。
- **采用与已选几何结论**：抽屉点「采用」把 `std_row_key` 与 `geom_*` 及 `area_nominal_m2` 写入 `hx_design`，并写 `geom_source = "standard"`（选定的是标准表规格本身，不触发「人工覆盖几何」假设，采用前后该条 `pass` 不会被无故降级成 `reference`）。`evaluate` 返回 `selected` 与 `selected_key`，设备级 `l2.verdict` 在已选几何时跟随已选行（人工覆盖或采用的标准行），同时保留最优自动推荐 `recommended_key` / `recommended` 供对照；未选几何时设备级结论取全量判定最佳候选。
- **人工覆盖与清除**：手改几何时 `geom_source = manual`，假设清单多一条「几何为人工覆盖」故封顶 `reference`。界面入口在换热器选型 › 标准规格初选 ›「自定义尺寸」折叠表单（当前已是 manual 时自动展开），可填壳内径、管外径、管壁厚、管长、管程数、管根数、管心距（选填）、折流板间距（选填）、排列方式（正三角形 / 正方形 / 转角正方形）与公称面积（选填）。后端 `validate_geom_source` 与前端双重校验：六项核心尺寸/数量为必填正数，管程与管根数须为整数，且 `2×管壁厚 < 管外径`、`管心距 > 管外径`（防止管重叠与内径非正）。选填项留空口径：管心距按 `1.25×d_o` 估、折流板间距沿用 `0.30×D_s` 壳径规则（`baffle_spacing_mm`）、公称面积按 `π·d_o·(L − 60 mm 管板)·n` 估算（用户手填面积优先）。manual 候选经 `manual_candidate` 与标准行同一 `_build_candidate` / `judge` 管线计算，判定结果映射 `verdict` / `verdict_text` / `notes` / `reasons` / `checks` / `warnings` 字段（修复早期 `manual.update(judge)` 造成 `verdict_text` 缺失的隐患），生效时设备级 `selected` 与导出 `_selected_geometry` 均取该 manual 几何；保存自定义尺寸（手动几何）强制清空 `std_row_key`。点「采用」标准行、保存自定义几何或「清除几何」后，左侧型号编码列同步拉取最新列表数据刷新。「清除几何」把 `geom_source`、`std_row_key`、`area_nominal_m2` 与全部 `geom_*` 一并置 NULL（修复旧版漏清 `area_nominal_m2` 导致旧面积残留在型号编码与 Word 里的问题）。
- 标准表不可用时面板顶部显示黄色横幅，只给 A_req 与经验推荐范围；
- 导出四页签见 7.4；Word 一览表、整本 Excel 换热器页与 EDR 的几何列与型号列都走 `_selected_geometry` + `code_for_geometry` 同源生成，无推荐时不拿失败候选凑数。

### 11.10 物性缺口码与计数口径

缺口码表在 `app/design/heat/prop_gaps.py`，是页面、判定与导出共用的唯一事实来源。码分三档：`block`（缺了就算不出膜系数或面积）、`warn`（能算，但结果要打折扣）、`info`（本期没读，不等于模型里没有）。

**表 11-1 物性缺口码**

| 码 | 档 | 含义 | 补法 |
| --- | --- | --- | --- |
| `CP_MISSING` | block | cp 未取得 | 物性组加 `CPMX`（摩尔基）或 `CPMASS`（质量基） |
| `CP_MOLAR_NO_MW` | block | cp 只有摩尔基、缺分子量 | 补 `MW`，或改用 `CPMASS` |
| `CP_DERIVED_ONLY` | warn | cp 由 Q/(m·ΔT) 反推，仅作校核值 | 要进 EDR 正式输入，请在物性组补 `CPMX` / `CPMASS` |
| `K_MISSING` | block | λ 未取得 | 物性组加 `KMX`；`THK` 是物性方法名，不是 Output 结果节点 |
| `K_UNIT_GAP` | block | λ 单位认不出 | 核对物性组单位制（应为 W/(m·K) 可换算单位），程序不按常见值顶替 |
| `MU_MISSING` | block | μ 未取得 | 物性组加 `MUMX` / `VISCMX` |
| `RHO_MISSING` | warn | 密度算不出 | 补体积流量或质量流量（ρ = m / V） |
| `VOL_FLOW_MISSING` | warn | 体积流量未取得 | 物性组加 `VOLFLMX`，或在流股上补体积流量 |
| `PROP_NOT_READ` | info | 表面张力 / 汽化潜热本期未读取 | 需要时在 EDR 输入里人工补，本工具不猜 |

口径：

- 一侧的缺口由 `gaps_from_side()` 生成：优先读 `missing_codes`，没有码时回退旧 `missing` 标签（仅 `cp` / `λ` / `μ` / 密度 / 体积流量 能映射）；cp 带单位缺口时 `CP_MISSING` 细化为 `CP_MOLAR_NO_MW`，λ 带单位缺口时 `K_MISSING` 细化为 `K_UNIT_GAP`——两者的补法完全不同，一个补 MW、一个核单位制；反推的 cp 另加 `CP_DERIVED_ONLY`。
- 按（侧别, 码）去重，排序固定为 block → warn → info；整台设备用 `gaps_from_props()` 汇总，没有挂流股的一侧（Heater 的公用工程侧）不产缺口——那不是缺物性，是这一侧本来就没有流股。
- 「缺口数」只计 block + warn，`PROP_NOT_READ` 只标注不计数；「缺失项」用 `gap_line()` 写成 `侧别:缺口码 —— 一句话补法`，页面复制清单与 EDR 导出同文。
- 页面 L2 提示条按 level 分组渲染；判定文案由缺口短名拼，不再各写一套中文。
- 「几何」「管心距」「壳程流量」不是物性缺口，仍留在 `missing` 里由判定照旧处理，不硬套码。

## 12 常数与默认表

**表 12-1 内置默认（app/design/heat/data.py）**

| 表 | 档数 | 内容 |
| --- | --- | --- |
| 污垢热阻 | 7 | 冷却水、水蒸气、盐水/冷冻盐水、有机液体、有机蒸气、再沸器物料、制冷剂 |
| 经验 U | 7 | 水-水、水-有机、气-气、冷凝器、再沸器等区间 |
| 公用工程预设 | 8 | 低压/中压/高压饱和蒸汽、常规与夏季循环冷却水、冷冻水、冷冻盐水、空冷/风机（可选用户加 p_bar） |
| 管程分配规则 | 7 | 按介质、压力、相态、污垢倾向顺序命中 |

**表 12-2 判据常数**

| 常数 | 值 | 用途 |
| --- | --- | --- |
| `P_ATM_BAR` | 1.01325 bar | 绝压→表压的基准 |
| `DESIGN_P_FACTOR` | 1.1 | 设计压力系数（对表压） |
| `DESIGN_P_MARGIN_BAR` | 1.0 bar | 设计压力附加 |
| `DESIGN_VACUUM_BAR` | 1.0 bar | 真空侧设计外压（0.1 MPa，定值；编码写 -0.1） |
| `DESIGN_T_DEFAULT_OFFSET` | 20 ℃ | 设计温度附加值（15–30） |
| `DP_ALLOW_GAS_RATIO` | 0.10 | 气相允许压降比例 |
| `DP_ALLOW_LIQUID_RATIO` | 0.20 | 液相允许压降比例 |
| `DP_ALLOW_GAS_FLOOR_BAR` | 0.05 bar | 气相允许压降下限 |
| `DP_ALLOW_FLOOR_BAR` | 0.2 bar | 液相允许压降下限 |
| `DP_ALLOW_GAS_CAP_BAR` | 0.5 bar | 气相允许压降上限 |
| `DP_ALLOW_LIQUID_CAP_BAR` | 1.0 bar | 液相允许压降上限 |
| `PHASE_EPS` | 1e-4 | 汽化率变化判相变 |
| `TEMP_CROSS_DT` | 1.0 ℃ | 温度交叉判据（3.1 / 4 章同一阈值） |
| `NEAR_ISOTHERMAL_BLOCK_DT` | 0.5 ℃ | 工艺侧温差退化硬拦截阈值 |
| `SOURCE_UTILITY_TOL_C` | 1.0 ℃ | 内置源公用工程进出口温度匹配容差（另要求类型与温变方向一致） |
| `NEAR_ISOTHERMAL_DT` | 5.0 ℃ | 工艺侧温差小告警上限（0.5–5 ℃ 告警不拦截） |
| `UTILITY_ISOTHERMAL_DT` | 1.0 ℃ | 公用工程等温相变判据 |
| `FT_MIN` | 0.75 | 多管程温差修正系数下限 |
| `AREA_NEED_LIMIT` | 1.0 | 含裕量 `A_need / A_std` 上限（`area_need_ratio`） |
| 判定排序目标 | `area_need_ratio` 最接近 1 | 同级判定先满足判定等级，再按 `abs(area_need_ratio − 1)` 最小优先 |
| `AREA_TIGHT_RATIO` | 0.95 | 面积裕量不足提示 |
| `BAFFLE_MIN_MM` | 50 mm | 折流板间距绝对值下限 |
| `WALL_LAMBDA_WMK` | 45 W/(m·K) | 管壁导热系数默认（碳钢） |
| `RE_TURBULENT` | 1e4 | 管程 Dittus–Boelter 下限 |
| `RE_LAMINAR` | 2300 | 管程层流上限 |
| `SHELL_RE_MIN_H` | 2000 | 壳程 Kern 传热式下限 |
| `SHELL_RE_MIN_DP` | 400 | 壳程摩擦因子拟合下限 |
| `CP_DERIVE_MIN_DRY_VAP` | 0.98 | 纯气相 cp 反推门槛 |

## 附录 A　核心代码函数映射表

| 函数 | 位置 | 用途 |
| --- | --- | --- |
| `lmtd` | `app/design/heat/params.py` | 逆流 LMTD 与 flat / cross |
| `gauge_pressure` / `is_vacuum` | 同上 | 绝压→表压、真空判定 |
| `operating_pressure` | 同上 | 单侧操作压力（取进出口大值） |
| `design_pressure` | 同上 | 设计压力（表压 / 真空外压） |
| `design_temperature` | 同上 | 设计温度 |
| `allowable_dp` | 同上 | 允许压降（带上下限） |
| `ft_correction` | 同上 | 多管程 F_T（1-2 / 1-2n） |
| `is_single_phase` | 同上 | 纯液 / 纯气判定（cp 反推门槛） |
| `build_design` | 同上 | L1 主流程与判定 |
| `build_code` | `app/design/heat/model_code.py` | GB/T 151 编码 |
| `build_row` / `assemble` / `code_for_geometry` | `app/design/heat/assemble.py` | 页面与导出共用拼行与按指定几何编码 |
| `match_source_utility` / `SOURCE_UTILITIES` | `app/design/heat/data.py` | Aspen 内置源公用工程 22 项参考表与类型/温度匹配 |
| `read_utilities` | `app/aspen/reader_blocks.py`（由 `reader.py` 门面导出） | 公用工程节点温度 |
| `read_stream_hx_props` / `read_hx_props` | 同上 | 四端流股 cp / λ / μ（只读本台） |
| `get` | `app/api/hx_props.py` | 物性按需读 + 缓存 + 降级 |
| `parse_series` / `import_standards` | `app/design/heat/standards.py` | 标准表校验与版本化导入 |
| `estimate_ranges` | 同上 | 缺表时的经验推荐范围 |
| `standards_prompt` / `edr_prompt` | `app/design/heat/prompt.py` | 填写提示词 |
| `cp_from_duty` / `side_props` | `app/design/heat/params.py` | cp 反推与两侧物性来源 |
| `candidates` / `tube_side_flow` / `shell_side_flow` / `check_combination` | `app/design/heat/geometry.py` | 几何枚举、两侧水力与管壳程组合表核对 |
| `tube_nusselt` | 同上 | 管程三分区关联式（湍流 / 过渡 / 层流） |
| `area_basis_ratio` / `wall_resistance` | 同上 | d_o/d_i 折算与管壁热阻 |
| `u_from_h` | 同上 | 由两侧 h 折到外表面的 U_clean / U_dirty |
| `nozzle_size` / `round_nozzle` | 同上 | 接管估算与 GB/T 17395 圆整 |
| `judge` / `select` / `evaluate` | `app/design/heat/rating.py` | 五态判定、排序与一步求值 |
| `build_edr_checklist` | `app/export/heat.py` | 四页签 EDR xlsx |
| `make_gap` / `merge_gaps` | `app/design/heat/prop_gaps.py` | 缺口码生成、按侧与码去重排序 |
| `gaps_from_side` / `gaps_from_props` / `gaps_from_missing` | 同上 | 单侧、整台、几何旧标签 → 缺口码 |
| `gap_summary` / `gap_line` | 同上 | 缺口数与一行文案（页面、EDR 导出共用） |
| `build_hx_docx` / `_row_values` | `app/export/hx_schedule.py` | 一览表 Word 构建与行值（L2 几何与型号同源回退） |
| `load_config` / `save_config` / `reset_config` | `app/store/heat_config.py` | 默认参数库读写与恢复 |

## 附录 B　版本记录

仅记版本号与变化范围。三册共用这一份总变更日志，条目按分册标注：`[管路册]`、`[泵册]`、`[换热册]` 各影响一册，`[两册]` 表示管路与泵同步修订。

<!-- appendix-b:shared -->
