# 离线工况导入详细设计（已运行 .bkp 与分层 CSV/Excel 模板）

> **面向开发者**：本文是「离线工况导入」的**详细设计契约与实测依据**。文档导航见 [`docs/README.md`](README.md)「二、架构设计与开发归档」。
>
> **落地状态（2026-12-26 更新）**：离线导入已实现并通过离线回归（`tests/test_offline_import.py`，22 个用例）——服务层 `app/services/{template_source,bkp_source,offline_import,registry}.py`、HTTP 路由 `app/api/routes/imports.py`（`POST /api/import/preview`、`POST /api/import/commit`）、首页「导入离线工况」弹窗 `app/web/static/views/import.js`。与本文原契约的差异：
> 1. `default_source_registry()` 落在 `app/services/registry.py`（若放 `sources.py` 会与 `bkp_source` 形成 import 环，被 `tests/test_architecture.py` 拦下）；
> 2. `.bkp` 适配器按文件是否自带 `IDSET`/`LSET` 分两种模式分流：
>    - **真实向量模式（`unit_dict_status="unit_table_com41_verified"`）**：按流式顺序展开 `LSET`/`IDSET`（完整递归语法：`%REF` 嵌套引用、括号分组、空格并列、`&` 模板叉积重复、`#N` 计数序号模板）并做 `len(ex) == len(vals)` 严格对齐校验，结合输入段 `UNITSET` 默认变体与 `(D, U)` 单位表（纯软件常量模块 `app/services/bkp_unit_table.py`，映射自官方 `Unit Table` 与 `rcpropnu.dat`）用 `app/aspen/units.py` 的 `convert` 换算。已解析：`RES_STR` 六项流股标量、`STR_MAIN` 混合流股三项焓（`HMX_MASS`/`HMX`/`HMX_FLOW`，含 `m·h` 回退）与源汇位号、`STRM_XY` 组成（第 0 片 X / 第 3 片 Y / 第 4 片组分质量流量）、`STRM_UPP` 的液相 `PBUB`/`MUMX`（26 槽布局时回填泵 `p_v` 与 `mu_cp`）、`RAD_PRO2`/`RAD_PR2S` 塔板温压/液气流量/逐级负荷剖面（写入 `column_stages`，回填塔顶/底温，并作为 `stages` 参与塔焓平衡参照值计算）、`IN_PRES`（key 183，实测为泵压升 `dp_bar`）、`HTX_STRM`（`HOTIN/HOTOUT/COLDIN/COLDOUT` 键 162/163/167/168）冷热侧回填连接的 `side` 以支持换热器冷侧焓平衡、`MCMP_RES` 的 `WNET`(22) 与 `QNET`(1052) 作为多级压缩机功率/热负荷回退（`power_source` 与 COM 一致）、`HEAT`/`WORK` 能流股从 `STR_MAIN` 的 `QCALC` 提取热负荷到 `enthalpy_flow_kw`（不误报 `stream_summary_missing`）、`BLKIN`/`BLKOUT` 连接、`BLKSTAT`/`BLKMSG` 设备状态与告警原因、`rcpropnu` 编号对应的 7 个判据状态码（`RSTAT/CVSTAT/UOSSTAT/CSSTAT/SENSSTAT/PPSTAT/ITSTAT`）、`CASN` CAS 号、`balance.compute` 焓平衡判定。`run.USER` 强制写 `user`、不写入主机名，真实用户模型上与在线只读 COM `reader.read_case` 黄金对拍逐字段一致（对拍详情仅存本地 gitignore 的 `docs/_internal/`），入库临时副本通过 `tests/test_store.py` 的 `check_db`（含塔板逐级 duty 重算平衡状态）。
>    - **合成夹具兼容模式（`unit_dict_status="synthetic_unverified"`）**：仅对不含 `IDSET`/`LSET` 的旧合成键值行格式生效，保留原 `_BKP_UNIT_BY_TAG` 与 `TEMP value <tag>` 解析行为不变。
> 3. 真实向量模式**未覆盖项（诚实留缺不编造）**：塔板**逐板组成**剖面（`TRAY_X`/`TRAY_Y` 等，温压/气液流量/负荷剖面已解析）、换热器 L1 物性缓存与公用工程明细、非塔类设备的标量 `B_TEMP` 顶温（`RPlug` 等模块 COM `B_TEMP` 返回目录标志位而非温度，不猜值留 `None`）、`PER_ERROR`（`judge()` 本身不使用它）；`MMscmh` 等**依赖标准状态温压基准**的体积流量单位不猜换算系数，留 `None` 并记入 `unit_gaps`（纯算术可确定的 `N/sqm`、`MMkcal/hr`、`mol/min` 等已覆盖）。
> 4. 其他边界：`.apw`（OLE2 复合文档二进制工程文件）不在离线导入范围，选择 `.apw` 时以 415 `source_unsupported` 明确提示在 Aspen 中另存 `.bkp`；来源解析错误消息只带文件名不带完整个人目录。跨 V11/V15 实测：未运行的纯输入备份（文件头 `FLAVOR "NO"`、无 `DSET`）由硬闸 422 正确拒绝。内置级间冷却的多级压缩机（`MCMP_RES` 含排热 `QNET`）其进出口焓差包含内冷吸热，共享 `balance.py` 的纯功率比值模型会判为 `bad`，本模块保持 `balance.py` 原判定规则不特改。

## 1. 用户目标与不可妥协的纪律

1. **第一期只做离线文件导入**（不实时开 Aspen、不调 COM `Run()`）：两类输入源——
   - 已经在 Aspen 中**运行并另存/导出**的 `.bkp` 备份文件；
   - 人工填写的**分层模板**（基础必填层 + 高级可选层），支持 CSV 与 Excel（`.xlsx`）。
2. **与 COM 工况统一入库、统一使用**：离线工况写入现有 `cases` / `streams` / `stream_components` / `blocks` / `column_stages` / `connections` 等同一套表；入库后在首页列表、详情页、流股表、泵/管路/换热器选型计算、报告与导出功能里与 COM 工况走完全相同的代码路径。
3. **必须标注来源、全程可溯源**：`cases.source_kind`（`aspen_com` / `aspen_bkp` / `csv_template` / `xlsx_template`）+ `cases.source_json`（`SourceInfo.as_dict()`），界面展示来源徽标与导入告警。
4. **缺项明确标缺失/告警，绝不补 0 冒充未知值**：这是本仓库早已写进 `values.py` 与前端三态设计的数字纪律。温度、压力、流量、焓、组成等物理量缺失时一律存 `None`（NULL），并在 `SourceInfo.gaps` 与 `SourceInfo.warnings` 记录缺失范围，在页面与导出里以缺失/待补样式显示。
5. **收敛状态不冒充绿勾**：`.bkp` 尽量提取 Aspen 原始 Run-Status 码走统一 `judge()`；CSV/Excel 模板无法直接证明 Aspen 收敛，默认 `unknown` → 收敛告警态（见 §5.3），绝不显示「已收敛 ✓」。
6. **敏感信息不入库**：设计、测试夹具与文档只使用**合成数据**（如虚构 `S1`/`S2`/`B1` 名称与编造数值）与匿名统计；真实个人 `.bkp` 只在本机做抽样验证与 COM 黄金对拍，其文件名、路径、位号和原始读数绝不写入 Git。

## 2. 本次地基阶段已落地的契约与存储地基（实测通过）

### 2.1 `app/provenance.py`

- `SourceKind(str, Enum)`：`ASPEN_COM = "aspen_com"`、`ASPEN_BKP = "aspen_bkp"`、`CSV_TEMPLATE = "csv_template"`、`XLSX_TEMPLATE = "xlsx_template"`。
- `SourceInfo`（frozen dataclass）：`kind: SourceKind`、`origin: str`（来源标识/路径，库内可存全路径）、`sha256: str | None`（文件字节 SHA256）、`imported_at: str`（ISO 时间，空则工厂填当前 UTC 时间）、`parser_version: str`、`warnings: tuple[str, ...]` / `gaps: tuple[dict, ...]`（也兼容 list 入参，序列化输出 list/dict JSON 安全形式）、`extra: dict`；`as_dict()` / `from_dict()` 可无损往返 JSON，`SourceInfo.com(path)` 快捷构造 COM 来源。
- `app/store/db/schema.py`：`cases` 新增 `source_kind TEXT`、`source_json TEXT`（`CREATE TABLE` 新库直接带列 + `_ADDED_COLUMNS` 字典对存量库执行幂等 `ALTER TABLE ... ADD COLUMN`）。`queries.list_cases` 已返回 `source_kind`；`CaseService.case_source(case_id)` 优先解析 `source_json`，缺失或解析失败时按 `source_kind`（默认 `aspen_com`）回退构造，兼容历史老库（测试覆盖老库迁移）。

### 2.2 `app/services/sources.py`

- `normalize_snapshot(snapshot: dict) -> dict`：
  - 校验 12 个顶层键并补齐**容器**结构：字典容器 `model` / `convergence` / `balance` / `unit_gaps` / `stats` 补 `{}`；列表容器 `streams` / `blocks` / `utilities` / `columns` / `connections` / `components` / `component_meta` 补 `[]`；
  - 自动刷新 `stats` 计数（`streams` / `blocks` / `connections` 等长度）；
  - **不改写任何流股、设备内部的物理值**，也绝不把缺列补成 0（由 `tests/test_services.py` 断言：只有 `name` 和 `temperature_c=25` 的流股归一后 `pressure_bar` 仍为 `None`）。
- `SnapshotReadOptions`：`include_composition: bool = True`、`include_profiles: bool = False`、`extra: dict`（模板/备份解析开关可放这里，如 `unit_system` 或指定 sheet 映射）。
- `SnapshotBundle`：`@dataclass(frozen=True)`，字段 `snapshot: dict` 与 `source: SourceInfo`。
- `CaseSourceAdapter`（`typing.Protocol`）：
  - `kind: SourceKind`；
  - `supports(path: str | Path) -> bool`：轻量判据（扩展名 + 文件头嗅探，**禁止在 `supports` 里全量解析文件或抛异常**）；
  - `read(path: str | Path, options: SnapshotReadOptions | None = None) -> SnapshotBundle`：解析失败抛 `ServiceError(ErrorCode.SOURCE_INVALID, ..., status=422)` 或 `SOURCE_UNSUPPORTED`（status 415）。
- `SourceRegistry`：
  - `register(adapter, *, replace=False)`：同 `SourceKind` 重复注册且未 `replace=True` 抛 `ValueError`；
  - `adapter(kind)`：未注册抛 `ServiceError(SOURCE_UNSUPPORTED, status=501)`；
  - `resolve(path)`：遍历所有已注册适配器的 `supports(path)`——0 个匹配返回 415 `SOURCE_UNSUPPORTED`、多个同时匹配返回 409 `conflict`（防路由歧义）、`supports` 内部抛异常包装为 422 `SOURCE_INVALID`。已实测多适配器冲突与未支持文件分支。
- 默认注册表工厂（实际落点为 `app/services/registry.py` 的 `default_source_registry()`；不在 import 时强拉重型依赖）：
  ```python
  def default_source_registry() -> SourceRegistry:
      reg = SourceRegistry()
      reg.register(AspenBkpSourceAdapter())  # kind = ASPEN_BKP, 仅嗅探 ASCII 记录头 DSET/ASPEN
      reg.register(
          CsvTemplateSourceAdapter()
      )  # kind = CSV_TEMPLATE, .csv 单文件或含 meta.csv 的 .zip
      reg.register(XlsxTemplateSourceAdapter())  # kind = XLSX_TEMPLATE, .xlsx 含 meta sheet
      return reg
  ```
  - `.csv` 与 `.xlsx` 扩展名天然互斥不会多适配器冲突；`.zip` 只由 CSV 适配器认领，并在 `read()` 内检查 zip 成员清单必须含 `meta.csv` 与 `streams.csv`（防误把普通压缩包当模板）。

### 2.3 `CaseService` 入库与回滚

`CaseService.save_bundle(bundle, *, inherit_pv=True) -> dict` 调 `save_snapshot(bundle.snapshot, source=bundle.source, inherit_pv=...)`，内部经 `app/store/db/writer.py` 的 `save_case(conn, case, source=source)` 在 `with conn:`（SQLite 事务）内一次性写入全部关联表；任意一张子表（如 `stream_components` 外键/类型异常）失败整批回滚，不留半截工况（已在 `tests/test_services.py` 用注入非法子行实测断言库内无残留新 `cases` 行）。入库成功后返回 `{"case_id": int, ...}`。

## 3. 目标工况快照 Schema（与 `writer.py` 落库列严格对齐）

导入适配器的唯一职责：把 `.bkp` 或模板解析并映射成下面这份 **canonical snapshot dict**，与 `reader.read_case` 产出的字典结构完全一致。落库映射以 `app/store/db/writer.py` 与 `app/design/stream_table.py` 的真实字段名为准（切勿发明列名）：

### 3.1 顶层 12 键

| 键 | 容器 | 说明与落库去向 |
| --- | --- | --- |
| `model` | dict | `{"name": str, "path": str\|None, "file_name": str, ...}`；`writer.save_case` 用 `model_identity.hash_file(model.path)` 计算 `model_hash`（文件不存在/路径空则回退 `model_name`），见 §7 模型身份讨论 |
| `convergence` | dict | `judge()` 产出的 `severity` / `converged` / `reasons` / `codes` / `tears` / `errtxt` / `block_errors` / `block_warnings`，随后做低填充率防空壳处理（`.bkp` 直接复用 `mark_empty`，模板按 §6.1 离线规则处理） |
| `balance` | dict | 可选预计算的物料/焓衡算结果；离线导入默认 `{}`（详情/导出按需调 `design` 纯函数现算） |
| `unit_gaps` | dict | `{"count": int, "units": list[str]}`：未能换算成目标单位而保留原值的单元缺口清单；无缺口写 `{"count": 0, "units": []}`（这里的 `0` 是计数为零，不是物理量补零） |
| `stats` | dict | 计数统计（`normalize_snapshot` 自动按列表长度重算 `streams` / `blocks` / `connections`） |
| `streams` | list[dict] | 流股主表（见 3.2） |
| `blocks` | list[dict] | 设备结果主表（见 3.4） |
| `utilities` | list[dict] | 公用工程（模板可留空；`.bkp` 后续按需支持，缺则留空并 warning） |
| `columns` | list[dict] | 塔板剖面 `column_stages`（离线 `.bkp` 第一期可不抽剖面，模板高级层暂不提供塔板逐板表，留空列表；保留扩展位） |
| `connections` | list[dict] | 流股↔设备连接拓扑（见 3.5） |
| `components` | list[str] | 组分名称有序列表（字符串列表，不是 dict 列表！） |
| `component_meta` | list[dict] | 每项精确键：`{"component": str, "cas": str\|None, "dbname": str\|None}`（Aspen 组份 ID 放 `component`，如 `"WATER"` / `"ETHANOL"`；若用户填了中文名/别名，映射表把别名归一到标准 ID 并记入 warning） |

### 3.2 `streams` 元素字段（落 `streams` 表的精确键名）

以 `app/store/db/writer.py` 的 `_stream_row` 与 `_insert_case` 读取键为准：

| 快照键 | 类型 / 单位 | 基础/高级 | 落库列与说明 |
| --- | --- | --- | --- |
| `name` | str，必填非空 | 基础 | `name`；同一工况内流股名唯一，重名硬报错 `validation_error` |
| `temperature_c` | float \| None，℃ | 基础 | `temperature_c`（模板显式 `temperature_k` 时换算 `K - 273.15`，两者同现报错） |
| `pressure_bar` | float \| None，bar | 基础 | `pressure_bar`（来自 COM `reader_fields.py` 的 `("pressure_bar", "RES_PRES", "pressure")` 节点按 bar 换算，单位是 **bar 不是 MPa**；表压/绝压口径与 Aspen `RES_PRES` 一致，实施第 1 步用本机 COM 对拍锁定后写进模板注释；若模板用 `pressure_mpa` 则 `bar = MPa × 10` 并写 warning 说明已换算，两列同时出现硬报错；若用 `pressure_kpa` 则 `× 0.01`） |
| `mass_flow_kgh` | float \| None，kg/h | 基础 | `mass_flow_kgh`（若为 0 是真零流量允许存 0.0；**只有单元格为空/缺失才存 `None`**，区分「真实 0」与「未知」） |
| `mole_flow_kmolh` | float \| None，kmol/h | 高级 | `mole_flow_kmolh`；未给但给了 `mass_flow_kgh` 且有完整组分分子量时可由物性换算补出，但**未经物性核实前宁可留 `None` 并记 gap**，不强行估算 |
| `vap_frac` | float \| None，0–1 质量/摩尔分率口径以 Aspen `Vapor Fraction` 为准 | 高级 | `vap_frac`；越界（`<0` 或 `>1`，容忍 `1e-6` 浮点误差）报硬错误；若用户填百分数（如 `85`）超出 1 判定疑似百分数误填，在硬错误提示中明确写「vap_frac 应为 0–1 小数，如 0.85，而非 85」 |
| `vol_flow_m3h` | float \| None，m³/h | 高级 | `vol_flow_m3h` |
| `enthalpy_kjkg` | float \| None，kJ/kg | 高级 | `enthalpy_kjkg` |
| `enthalpy_kjkmol` | float \| None，kJ/kmol | 高级 | `enthalpy_kjkmol` |
| `enthalpy_flow_kw` | float \| None，kW | 高级 | `enthalpy_flow_kw` |
| `stream_type` | str，如 `"MATERIAL"` | 高级可选 | `stream_type`；默认 `"MATERIAL"` |
| `raw` | dict | 内部 | 序列化进 `streams.raw_json`；导入适配器把原始未映射字段（如原始温度单位标签）以 `{"offline_extra": {...}}` 放入，避免撑大主表 |

流股组成在快照里**挂在每条流股 dict 的 `"composition"` 键下**（已核对 `writer.py` 的 `_insert_composition`：遍历 `stream.get("composition") or []`，经 `_comp_row(stream, comp, case_id)` 落 `stream_components` 表），而不是一个独立的顶层 `stream_comp` 键！每条组成行精确键：
- `"component"`：组分名（字符串，必须在顶层 `components` 中能找到，找不到时自动并入 `components` 并 warning，或严格模式报错——默认并入并 warning 更宽容）；
- `"mass_flow_kgh"`：组分质量流量 kg/h（可选）；
- `"mole_frac"` 的落库真相：`stream_components` 表只有 `x_liq`、`y_vap`、`mass_flow_kgh` 三列，**没有 `mole_frac` 或 `mole_flow` 列**（见 `writer.py` `_insert_composition` 的 INSERT 列 `(case_id, stream, component, x_liq, y_vap, mass_flow_kgh)`）。若模板给总摩尔分率 `mole_frac`，读取后换算分相供 `_mole_fraction` 使用时需遵循 §3.3 的**严格不伪造原则**。

### 3.3 为什么 `mole_frac` 不能盲目同时填进 `x_liq` 和 `y_vap`

核对 `app/design/stream_table.py:59-77` 的 `_mole_fraction(comp_row, vap_frac)` 源码逻辑：

- 当 `x_liq` 与 `y_vap` **都非 None** 时：若 `0 < vap_frac < 1`（气液两相流股），函数返回 `(1 - vap_frac) * x_liq + vap_frac * y_vap`（分相加权平均）！
- 因此如果把模板只给了单一总摩尔分率 `z_i` 同时写进 `x_liq = z_i, y_vap = z_i`，在两相流（`0 < vap_frac < 1`）下算出的仍是 `z_i`（数学上恒等，属于精确相和守恒 `z = (1-β)x + βy` 的一种自洽解），看起来没问题；**但如果只有 `x_liq` 没有 `y_vap`，在 `0 < vap_frac < 1` 下函数直接返回 `None`**（因为两相区只有液相组成不知道气相组成 `y`）！
- 同理 `x` 或 `y` 单独非空只在 `vap_frac ≤ 1e-9`（纯液相，取 `x`）或 `vap_frac ≥ 1-1e-9`（纯气相，取 `y`）时被采用。

**导入映射规则（精确且透明）**：
1. 模板若提供**总摩尔分率列 `mole_frac`**（`stream_comp.csv` / sheet `stream_comp`）：
   - 当流股 `vap_frac` 为 `None`：填 `x_liq = mole_frac, y_vap = mole_frac`（数学恒等式保证任何 `β` 加权都是 `mole_frac`），同时在 `SourceInfo.gaps` 记录 `{"code": "phase_split_missing", "stream": s, "component": c}`、`warnings` 提示「模板给总组成但缺气相分率/分相组成，气液分相组成未做平衡估算，相平衡分布按总组成等价展示」。不偷偷编相平衡常数 K 值去算假 `x`/`y`。
   - 当流股 `vap_frac` 为纯液（≤1e-9）/纯气（≥1-1e-9）：直接填对应相列，另一相列 `None`（避免伪造另一相分率）。
2. 若高级模板显式提供了 `x_liq` 与 `y_vap` 两列：原样写入（空则 `None`），优先级高于 `mole_frac`；若三列同时出现，以 `x_liq`/`y_vap` 为准并记 warning。
3. 校验每个流股（或全局组分表）同相分率之和：若任一分率非空，总和非 0 且与 1 偏差超过 `0.02`（模板四舍五入容忍 2%）记 warning 并在 `gaps` 标注 `composition_sum_off`；若偏差 >0.2（例如把百分数 95 当 0.95 填成 95 之类）直接 422 硬错误提示「组成分率之和为 X，应归一化为 0–1 小数」。分率单项必须在 `[0, 1]` 区间（容忍 1e-6）。

### 3.4 `blocks` 元素字段（高级可选层，缺省不造数）

`writer.py` 的 `_block_row` 键与落库列（键名括号内为列名）：

| 类别 | 快照键（类型/单位） | 说明 |
| --- | --- | --- |
| 基础标识 | `name: str`（必填）、`type: str`（如 `"PUMP"` / `"HEATER"` / `"RADFRAC"`，转大写）、`status: int\|None`（Aspen 块状态码：`0` 正常 / `1` 错误 / `2` 警告；`judge()` 内按 `status==1` 判 error、`status==2` 判 warning 统计块告警，`blocks_status` 列存此整数，**不是**字符串状态）、`message: str\|None`（`message` 列存计算消息文本） | 若模板没填 `status`：无告警则 `status=0`（仅表示「该记录无块级错误声明」，整体工况收敛级别仍由 `convergence.severity` 决定并展示来源徽标）；若明确写了块报错 `status=1` |
| 通用热负荷/功率 | `duty_kw: float\|None`（kW，热负荷，注意正负号沿用 Aspen 约定）、`power_kw: float\|None`（kW，轴功率）、`area_m2: float\|None`（m²）、`nstage: int\|None`（`nstages` 列存塔板数） | 高级 |
| 泵专用 | `head_m`（m）、`flow_m3h`（m³/h，若同时有流股体积流量可交叉核对）、`pump_eff`（0–1 小数；若模板写 `pump_eff_pct` 自动 `/100` 并 warning）、`p_in_bar` / `p_out_bar` / `dp_bar`（bar）、`rho_kgm3`（kg/m³）、`motor_kw`（kW）、`inlet_temp_c` / `outlet_temp_c`（℃） | 高级；泵选型 `pump_selection` 只用存在的列计算，缺扬程时明确标缺失而不补默认扬程 |
| 换热器/塔 | `cold_in_temp_c` / `cold_out_temp_c` / `top_temp_c` / `bottom_temp_c`（℃） | 高级；换热器设计优先用 `connections` + `streams` 温度重建，块表温度仅兜底 |

### 3.5 `connections` 元素字段（高级可选层，用于拓扑与泵/管选型）

`writer.py` 的 `_conn_row` 键：`block`（位号）、`direction`（值为字符串 `"in"` 或 `"out"`）、`stream`（流股名）、`side`（如 `"top"`/`"bottom"`/`"feed"`，可 `None`）、`port`（端口名，可 `None`）、`stage`（塔板号 int 或 `None`）、`source`（默认 `"stream"`，若由进料板号推导可为 `"feed_stage"`）、`seq`（整数序号）。

- 若用户在模板里填 `direction` 为中文「进料/入/出口/出」或 `"IN"`/`"OUT"`，解析器归一为小写 `"in"` / `"out"`，无法识别报硬错误。
- 硬校验：每条连接的 `block` 必须存在于本批次 `blocks` 中，`stream` 必须存在于 `streams` 中，否则 422（悬空引用会导致拓扑分析静默漏边，不允许只 warning 带过）。
- `.bkp` 侧拓扑来源：Aspen `.bkp` 文本的 `DSET FLOWSHEET` 段（或块记录下的进/出料端口列表，具体记录名在下阶段对拍确认）——**未验证**项列入 §8 对拍清单；若某 `.bkp` 未解析到 `connections`，拓扑为空列表并在 `gaps` 标 `topology_missing`，泵/管选型从流股直接取物流参数时仍可用。

## 4. 分层 CSV / Excel 模板详细规格

### 4.1 三种容器形态（统一解析成 `{sheet_name: list[dict[str, str]]}`）

1. **单文件 `.csv`（基础层极简版）**：
   - 文件本身即 `streams` 表（UTF-8 / UTF-8 with BOM / GB18030 编码回退，见 4.5）；允许用户在文件首行写注释行（以 `#` 开头忽略），表头为列名。
   - 基础必填元信息从文件名与可选同目录 sidecar `<同名>.meta.json`（若存在）读取；用户也可以在单 CSV 顶部写 2–3 行键值注释（如 `# case_name: 我的合成工况`、`# template_version: 1`），解析器识别 `# key: value` 形式的 `case_name` 与 `convergence_status`。没有 `case_name` 时用文件名 stem 作为工况名（`model.name`），并在 `warnings` 注明「工况名取自文件名」。
2. **多表 `.zip`（完整分层 CSV 包）**：
   - 必须含：`meta.csv`（两列长表 `key,value` 或单行宽表均可——**统一规定长表 `key,value`** 更易扩展与 diff）、`streams.csv`（基础必填）。
   - 可选高级成员：`stream_comp.csv`、`blocks.csv`、`connections.csv`、`components.csv`（组分字典）。其它 `.csv` 成员忽略并记 warning；zip 内出现目录路径穿越（`../`）直接 422 拒绝（zip-slip 防护），成员未压缩总大小上限 50 MB（防 zip bomb）。
3. **多 sheet `.xlsx`（最推荐给人手填）**：
   - 必填 sheet：`meta`（两列 `key,value`）与 `streams`（表头在第 1 行）。
   - 可选 sheet：`stream_comp`、`blocks`、`connections`、`components`。
   - 用 `openpyxl.load_workbook(path, read_only=True, data_only=True)`：**`read_only=True`** 防大表内存暴涨；**`data_only=True`** 只读公式缓存结果——若某单元格是公式且缓存值为 `None`（例如别人用脚本写入公式但从未用 Excel 打开保存过），视为空并 warning 提示「公式单元格无缓存计算值，请先用 Excel/WPS 打开保存后再导入」，**绝不在导入器里执行或猜测公式**。忽略隐藏空 sheet 之外不认识的 sheet 时记 warning。
   - 依赖 `openpyxl>=3.1` 已在 `requirements.txt` 中，零新增第三方依赖。

### 4.2 模板版本与 `meta` 字段

| `key` | 必填 | 取值 | 默认与说明 |
| --- | --- | --- | --- |
| `template_version` | 是（zip/xlsx）；单 CSV 可省 | 整数 `1`（字符串 `"1"` / `"1.0"` 兼容解析） | 不支持的未来版本号（如 2）报 422 `SOURCE_UNSUPPORTED` / `validation_error`，提示模板版本过新需升级软件 |
| `case_name` | 否 | 非空字符串，≤120 字符 | 省略时取文件名 stem 并 warning |
| `model_name` | 否 | 字符串 | 显示用 Aspen 模型名；默认同 `case_name` |
| `convergence_status` | 否 | `converged` / `unconverged` / `unknown` | 默认 `unknown`（见 §5.3 收敛映射表） |
| `unit_system` | 否 | 目前仅支持 `"metric_si"`（当前表固定单位），预留扩展 | 非 `"metric_si"` 时若所有列均为显式 SI 列名（带 `_c`/`_bar`/`_kgh` 后缀）允许导入并 warning，否则报「请使用带单位后缀的标准列名」 |
| `notes` | 否 | 自由短文本（≤1000 字） | 存入 `SourceInfo.extra["notes"]`，不污染 `model` 字段 |

### 4.3 列名、别名与冲突规则

- 所有表头去除首尾空白、转小写后查映射表；列名只用 ASCII snake_case。
- 固定允许的单位别名换算表（集中放在 `app/services/sources_template.py` 常量 `COLUMN_ALIASES`）：
  - `temperature_k` → `temperature_c`（`v - 273.15`）；
  - `pressure_mpa` → `pressure_bar`（`v * 10.0`）、`pressure_kpa` → `pressure_bar`（`v * 0.01`）；
  - `mass_flow_kgs` → `mass_flow_kgh`（`v * 3600.0`）；
  - `pump_eff_pct` → `pump_eff`（`v / 100.0`）。
- **同一目标列出现两个来源列（无论是重复列名还是别名并存，如同时有 `pressure_bar` 和 `pressure_mpa`）→ 一律硬错误 422**：绝不替用户猜哪一列才是新的，防止旧列没删导致静默用错数据。
- 未知的额外列：不阻断导入，忽略并汇总成 1 条 warning（最多列出前 10 个列名，避免 warning 列表爆炸）；必填列缺失或整列为空：`streams` 的 `name` 必填（空行忽略——即整行所有单元格皆空的行跳过；半空行只要 `name` 非空则保留，其它物理列按缺失处理），`streams` 其它三列（`temperature_c` / `pressure_bar` / `mass_flow_kgh`）在**基础模板**里要求整列存在表头（表头缺了说明用户删了必填列 → 硬错误），但**单元格值允许留空**（留空即 `None` 缺项，记 gap，绝不用 0 填充！）——这一条同时满足「基础四列是契约骨架」与「缺数据绝不补 0」。

### 4.4 数字、空值与特殊字符清洗规则

- 单元格读取后转 `str` 再 strip；空串、`"N/A"`、`"NA"`、`"--"`、`"-999"`？注意：`-999` 可能是真实温度（深冷工艺可达 -196℃ 甚至更低），**绝不把负数或 `-999` 擅自当缺失标记**！只把空串、显式字符串 `"None"`/`"null"`/`"N/A"`（不区分大小写）视为 `None`；其它无法转成 float 的文本（如 `"abc"`）硬报错并给出 sheet、行号、列名与原值摘要（敏感值预览截断到 30 字符）。
- 浮点解析支持科学计数法与 Fortran `D` 指数（如 `"1.234D-03"` → `1.234e-3`，用于 `.bkp` 也用于容错用户从 Aspen 粘贴的科学计数法字符串）。拒绝 `NaN` / `inf` / `-inf`（非有限值落 SQLite 会出问题，硬报错 `validation_error`）。
- 物理合理性校验（只拦物理不可能值，不替工艺下结论）：
  - `pressure_bar` 必须是有限浮点数；其数值口径与 COM `reader_fields.py` 的 `("pressure_bar", "RES_PRES", "pressure")` 完全一致（Aspen `RES_PRES` 节点按 `bar` 单位换算）。**表压还是绝压必须在实施第 1 步用一条本机 COM 对拍锁定后写进模板说明**；锁定前若出现负压力只给 warning 并提示核对压力口径，锁定后若确认为表压口径再补 `< -1.5 bar`（低于物理真空极限过多）的硬错误规则。
  - `vap_frac` 与 `mole_frac`/`x_liq`/`y_vap` 必须在 `[0, 1]`（±1e-6）内；
  - `pump_eff` 在 `(0, 1]`（>0 且 ≤1）；`mass_flow_kgh` / `mole_flow_kmolh` 负值报警告（Aspen 正常流股为正，特殊反向流可负，warning 不阻断）；`nstage` 为正整数。

### 4.5 编码与 CSV 解析

- 先读原始字节（限制读取最大字节数，超限 422），按顺序尝试解码：
  1. `utf-8-sig`（兼容带 BOM 与不带 BOM 的 UTF-8；Excel 中文版另存 CSV 有时是 GBK）；
  2. 回退 `gb18030`（兼容国内 Excel 默认 ANSI 另存的 GBK/GB2312 CSV）并追加 `warnings`：「CSV 非 UTF-8 编码，已按 GB18030 解码，请核对中文组分/备注是否乱码」；
  3. 两者都失败（非法字节序列）报 422 `SOURCE_INVALID`。
- 分隔符嗅探：用 `csv.Sniffer` 在候选 `,` / `\t` / `;` 中探测（限定前 4KB 样本，失败默认 `,`），全表用 `csv.reader` 按同一定界符解析，重复表头检测在解析后立即执行（`csv.DictReader` 会把重名列静默覆盖掉，**因此必须用 `csv.reader` 拿原始表头列表自行检查重复与别名冲突后再 zip 成行**）。

## 5. 已运行 Aspen `.bkp` 解析方案（基于本机匿名抽样实测）

### 5.1 抽样事实基线（2026-12-25，本机个人目录匿名聚合 N=25，不含任何文件名/位号/读数）

对本机课程/个人资料目录下递归收集到的 **25 个 `.bkp` 文件**做了纯只读聚合统计（只统计字节特征与固定关键字计数，不落盘任何文件内容到仓库）：

| 统计项 | 实测结果（样本 N=25） | 设计推论 |
| --- | --- | --- |
| 空文件 | **2 个为 0 字节空文件**（占 8%） | 导入硬闸：`size == 0` 立即 422「文件为空（0 字节），请重新用 Aspen File→Export/Backup 导出已运行备份」 |
| 非空首行模式 | **21 个**以 `MM "数字" FLA...` 开头（掩码前导空格）；**2 个**以 `ASPEN "数字" ...`（前导空格）开头；其余为空文件 | 文件头嗅探 `supports()` 白名单（去前导空格后）：以 `MM "`、`ASPEN`、或含合法 `DSET` 记录起始。非 ASCII 二进制头（如新版 Aspen `.bkp` 二进制格式或 `.apw` 改名）直接 415 `SOURCE_UNSUPPORTED` |
| 换行符 | CRLF（`\r\n`）**23 个**；纯 LF（`\n`）**2 个**；无 CR-only 经典 Mac 换行 | 逐行读取时 `line.strip()` 去 `\r`、前导空格与行尾空白；不要假定固定 `\r\n` |
| 结果段存在性 | 同时含 `DSET STREAM` 和 `DSET BLOCK` 的文件 **15 个（60%）**；至少缺一或皆无 **10 个（40%，含 2 个 0 字节文件）** | **硬闸：缺 `DSET STREAM` 或缺 `DSET BLOCK` 段一律 422 拒绝入库**，提示「未检测到已运行的结果段（DSET STREAM / DSET BLOCK）。请先在 Aspen 中运行模型收敛后，另存为 `.bkp` 备份文件再导入。」绝不导入全空壳工况 |
| 收敛历史段 | 含 `DSET CONVERGENCE` 段的只有 **6 个（24%）**；即 **15 个含完整 STREAM+BLOCK 结果的文件中有 9 个没有 `DSET CONVERGENCE` 记录段** | **`DSET CONVERGENCE` 在多数正常收敛保存的文件中根本不存在**（它常对应某类收敛历史子记录/块历史段，而非运行收敛总开关）。**严禁用「有无 `DSET CONVERGENCE`」判定是否收敛** |
| 文件大小 | 最小 0 字节（0.00 MB），中位数约 **0.12 MB**，最大约 **1.74 MB**（本批样本偏小） | 必须流式逐行扫描（边读边归类记录，不全文件 `read()` 后做巨型正则）；设可配置大小上限（默认最大 512 MB 可配，超过给明确提示）；单文件解析超时保护（如 60s） |
| 记录格式细节 | 记录头行前导空格 + `DSET ...`，后接多行**无 `DSET` 前缀的缩进续行**；数值之间大量出现 `<N>` 尖括号整数标签紧邻数值（前 200 KB 非空抽样累计约 1.47 万个 `<数字>` 标签）；数值常见 Fortran `D` 指数（如 `0.D0`） | 必须实现「记录头 + 多行续行缓冲」状态机；数值 token 解析器兼容 `D`/`d` 指数、`0.D0`、`*`（溢出占位）与 `N/A`；`<N>` 标签剥离为独立 token 供结构分组参考 |

常见 DSET 记录前缀（本批全文件扫描出现频次前几位，仅 Aspen 固定语法关键字，无位号信息）：`DSET BLOCK RADFRAC`（约 791 行）、`DSET STREAM MATERIAL`（约 690 行）、`DSET BLOCK HEATER`（210）、`DSET BLOCK FLASH`（120）、`DSET BLOCK PUMP`（81）、`DSET BLOCK RSTOIC`（70）、`DSET RUNSTATUS RUNID`（30）等。

**`<N>` 尖括号数字标签的重要诚实声明**：抽样确认 `<N>` 在 DSET 数值区高频出现且常与数值交替，但它究竟是「单位编号（unit set index）」「字段位置标记」还是「格式/表格式代码」——**本次地基阶段仅做文本分布观察，语义尚未验证（未验证）**。因此设计规定：第一阶段解析**绝不**凭猜测把 `<3>` 当成「bar」之类的单位字典硬编码。按下节 5.2 受控对拍实验确认后再写单位映射表。

> **2026-12-26 真机对拍结论（已用真实已运行 `.bkp` + 在线只读 COM 验证，取代上述推测）**：
> - 本机 COM `Unit Table` 节点下有 155 个量纲子节点，子节点的 `Value` 即量纲编号 `D`（如 `22`=`TEMPERATURE`、`20`=`PRESSURE`、`10`=`MASS-FLOW`、`11`=`MOLE-FLOW`、`12`=`VOLUME-FLOW`），其 `Elements` 按 1-based 顺序的第 `U` 项的 `Name` 就是单位字符串。
> - `IDSET` 中 `*2` 后面的 `<D>` 正是这个量纲编号 `D`；数据数值后的 `<U>` 正是**该量纲下的变体序号 `U`**，也是输入段 `? SETUP "UNITS-SET" ... UNITSET BASESET = ... ( ... )` 向量第 `D` 位的值。例：温度 `(D=22,U=4)` → `C`，压力 `(D=20,U=5)` → `bar`，质量流量 `(D=10,U=3)` → `kg/hr`，摩尔流量 `(D=11,U=3)` → `kmol/hr`，体积流量 `(D=12,U=3)` → `l/min`。
> - 数据数值按模型当前单位集以 `(D,U)` 对应的单位存储；用上述查表法取出单位字符串再调 `app/aspen/units.py` 的 `convert(quantity, raw, unit)` 换算，与在线 COM `fetch_converted` 逐流股对拍，温度、压力、质量流量、体积流量、摩尔流量五项全部精确一致（最大相对误差 0；样本规模与内部记录见 gitignore 的 `docs/_internal/`）。
> - 真实流股摘要向量 `RES_STR`（6 元组：温度、压力、质量流量、体积流量、摩尔流量、汽化率，标签名如 `@L_998` 每次导出可能变号，解析必须经 `LSET`/`IDSET` 实时展开而非写死标签号）字段属性 ID 为 `TEMP(7001), PRES(7002), MASSFLOW(8103), VOLFLOW(204), MOLEFLOW(8101), VFRAC(7003)`（取自 Aspen 安装自带官方属性资源 `rcpropnu.dat`）。
> - **2026-12-26 晚已落地真实向量解析器**（`bkp_source._read_vector_bkp_bundle` + `bkp_unit_table.py`）：本机真实已运行 `.bkp` 与在线只读 COM `reader.read_case` 黄金对拍中，6 个流股标量、组成 `x_liq/y_vap/质量流量`、设备 `status`、热负荷/功率/再沸与冷凝负荷/面积/泵扬程/流量/效率/`p_v`/粘度、连接集合、7 个判据状态码、`severity` 与告警原因列表**全部 100% 一致**；另用 Aspen 安装内跨 7 个模块（吸附、色谱、自定义模型、在线控制等）的真实运行示例 `.bkp` 做只读冒烟（样本规模 7 个文件），其中 6 个文件单位缺口为 0，1 个文件仅余基准相关 `MMscmh` 单位记入 `unit_gaps`（不猜标准体积换算）。

### 5.2 单位字典确认与受控扰动对拍方案（写 `.bkp` 单位映射前必做）

1. 在本机用自有可控 Aspen 模型（或新建极简合成模型：1 股水-乙醇进料 → 1 个 Heater → 1 个 Pump → 1 股出料，位号故意命名 `U1`/`S_FEED` 等中性名，无他人工艺信息）：
   - 只改变单一已知物理量（例如只把流股温度从 25 ℃ 改为 75 ℃，其它全部不动），用 Aspen `File → Export / Save As` 另存 `.bkp`，与上一版本做**逐行 diff**。变化的那几行即该字段的记录位置，确认 `<N>` 是否随字段固定、数值与 `<N>` 的相对位置（前/后缀）。
   - 只切换 Aspen 单位集（`Setup → Units Sets`，METCBAR ↔ METCKGCM ↔ SI ↔ ENG），不改模型数值，另存 `.bkp` 再 diff：观察哪些 `<N>` 标签变化、哪些数值随单位换算成什么量级，从而标定 `<N>` → 物理量纲/单位的精确字典，并把单位换算表写成**带 Aspen 版本说明的显式字典常量**（如 `_BKP_UNIT_BY_TAG = {...}`），每条字典项旁边注释对拍日期与依据。
   - 若同一 `.bkp` 内不同流股/不同块可使用各自局部单位（Aspen 支持 stream-specific units），字典还需支持按流股块局部单位覆盖全局单位；以「每个数值 token 紧邻的单位标签 + 局部单位覆盖表」逐值换算，换算目标统一为 §3 的 canonical 单位（℃ / bar / kg/h / kmol/h / kW / m）。
2. **黄金对拍验证**：对上述合成模型先运行 Aspen 得到收敛结果，同时：
   - 用现有 COM `reader.read_case` 读取快照 A（golden）；
   - 关闭模型或用新进程对刚另存的 `.bkp` 用 `AspenBkpSourceAdapter` 离线解析快照 B；
   - 写对拍断言脚本（放 `tools/compare_bkp_offline.py` 作为本机工具，输出匿名统计：匹配流股数、字段一致率、最大相对误差，**不打印/不写盘原始工艺数值到仓库**）：
     - 流股温度/压力/质量流量/摩尔流量/气相分率与主要组分流量：相对误差在 `< 1e-6`（对拍容差，若 COM 节点做了额外四舍五入则按实测差异定容差并记录原因）内一致；
     - 组分映射按**组分名称键**映射（Aspen 组分 ID，如 `H2O`/`ETHANOL`），**绝不按列表列位置猜组分顺序**（不同模型组分顺序不同，按位置映射极易张冠李戴）；若 `.bkp` 组分段只有内部编号，先从文件头部的组分定义段（Components ID 映射记录）解析 `编号 → 组分 ID` 字典，再把流股组成记录中的编号翻译成名称；缺翻译表时拒绝按位置硬猜并记 `composition_unmapped` gap。
   - 实测过程中任何偏差都先回到 1 做 diff 定位，未对拍通过的字段**不进入默认导入白名单**（宁可暂不支持并记 gap/warning，也不导出错误数值）。

### 5.3 `.bkp` 收敛判定与 `judge()` 对接（纯函数离线复用，不需要 COM）

已核对 `app/aspen/reader_convergence.py` 的真实函数签名（纯数据入参，完全不依赖 Aspen session）：

```python
from app.aspen.reader_convergence import judge, mark_empty, value_coverage

# 签名: judge(codes: dict, errtxt, tears: list[dict], blocks: list[dict] | None = None) -> dict
conv = judge(codes, errtxt=None, tears=[], blocks=blocks)
coverage = value_coverage(streams)  # streams 为流股列表;返回非空数值比例 float
conv = mark_empty(conv, coverage, run_id)
```

- `codes` 来自 `.bkp` 的 `DSET RUNSTATUS ...` 记录组（文件头后/结果段前的运行状态段，记录键与 COM `RUN_STATUS_FIELDS` 对齐，如 `RSTAT` / `CVSTAT` / `UOSSTAT` / `CSSTAT` / `PPSTAT` 等——精确键名映射在实施时对照 `reader_fields.py` 的 `RUN_STATUS_FIELDS` 常量与 `.bkp` 的 `DSET RUNSTATUS` 记录标签建立显式映射表并单测）。同时核对 `judge()` 内部是否按字符串状态码（如 `"OK"` / `"NORMAL"`）或整数解析 `codes`——实施前先 Read `reader_convergence.py` 确认 `codes` 值的期望类型（COM 读出后是字符串还是整数），在转换层统一成 `reader` 产出的同种类型，保证 `judge` 行为 100% 一致。
- 若 `.bkp` 内找不到 `RUNSTATUS` 记录但成功解析出非空 `streams` 与 `blocks`：`codes = {}` 交 `judge()`，再检查其输出——若因 codes 缺失导致无法判断，**把 `convergence` 的 `severity` 修正为 `"warning"` 并在 `reasons` 追加「离线 .bkp 未读到完整运行状态码，无法确认本次运行已收敛」**，绝不让空 codes 默认产出绿勾（写专项测试覆盖）。如果解析出明确的块错误（`blocks` 中 `status == 1`），`judge()` 会按 `block_errors` 给出 error，尊重该 error 结果。
- `value_coverage(streams)` 与 `mark_empty(conv, coverage, run_id)` 防空壳（源码分支已核对，详见 §6.1）：`value_coverage` 接收流股列表；`mark_empty` 只在 `severity != "error"` 且 `coverage < EMPTY_COVERAGE` 时把工况置为 `"empty"` 与 `converged=False` 并前插提示（`severity=="error"` 保持不变）。

### 5.4 流式解析状态机结构

`app/services/bkp_source.py`（建议命名，ASCII snake_case）：
- `AspenBkpSourceAdapter`：实现 `CaseSourceAdapter`。
  - `supports(path)`：扩展名 `.bkp` 且文件非空、前 4KB 为可解码 ASCII/UTF-8 文本（无 NUL 字节），且首 50 行非空行去前导空格后匹配 `MM "` / `ASPEN` / `DSET ` 之一。
  - `read(path, options)`：
    1. 硬闸预检：文件存在 → 非目录 → `size > 0` 且 ≤ 上限 → 扩展名/头嗅探（`SOURCE_UNSUPPORTED` 415）→ 流式扫描全文（单遍）收集段标志 `has_stream_dset` / `has_block_dset` 与解析记录。扫描结束后若 `not (has_stream_dset and has_block_dset)` 抛 422 `SOURCE_INVALID`（提示未运行或无结果段）。
    2. 逐行读取时按 `stripped.startswith("DSET ")` 切分新记录，其余非空行累积为当前记录的续行缓冲；对每个 DSET 记录调用对应小型 handler（注册表 `dict[str, RecordHandler]` 按记录头类型分发，如 `DSET STREAM MATERIAL` → `_parse_material_stream_lines`），把 `streams` / `blocks` / `connections` / `components` / `component_meta` / `runstatus` 分桶累积。
    3. 续行内词法：正则一次匹配 `<\d+>` 标签、Fortran 浮点（`[+-]?(\d+\.?\d*|\.\d+)([Dd][+-]?\d+)?`）、引号字符串（组分 ID / 位号 / 单位串）与普通关键字，按各 handler 的状态槽位提取。`*` 或 `***` 溢出数值视为未知 `None` 并记 gap，**绝不转 0**。
    4. 组装 canonical snapshot → `normalize_snapshot` → `judge` + `mark_empty` → `SourceInfo(kind=SourceKind.ASPEN_BKP, origin=str(path), sha256=file_sha256, parser_version=__version__, warnings=..., gaps=...)` → 返回 `SnapshotBundle`。

## 6. 收敛映射规则（模板导入）与入库流程

### 6.1 CSV/Excel 模板 `convergence_status` → `convergence`

| `meta.convergence_status` | `severity` | `converged`（库列 1/0） | `reasons` 与来源提示 |
| --- | --- | --- | --- |
| `unconverged` | `"error"` | `False`（库列 `0`） | `reasons = ["用户在离线模板中声明未收敛"]`；前端按既有 error 红标展示，仍保留数据可查（符合仓库现有“未收敛结果仍可查看并导出”的口径，导出文件名加 `-unconverged` 标记沿用现有导出逻辑） |
| `converged`（用户声明已运行收敛，但未由本软件 COM 核实） | `"warning"` | `True`（库列 `1`，沿用 `writer.py` 的 `1 if conv.get("converged") else 0`） | `reasons = ["模板声明已收敛（离线导入未经 Aspen COM 复核）"]`；**前端与导出必须同时显示来源徽标「CSV/Excel 导入」与黄色「声明已收敛/未经实时核实」警示**，不给 Aspen 实时运行才有的纯绿无说明勾 |
| `unknown`（默认，未声明） | `"warning"` | `False`（库列 `0`） | `reasons = ["离线模板导入，未提供 Aspen 运行收敛证明"]`；黄色未知/告警态展示 |

防空壳处理（已核对 `reader_convergence.py` 源码分支）：
- `value_coverage(streams: list[dict]) -> float` 的入参是**流股列表本身**（按 `len(streams) * len(STREAM_VALUE_KEYS)` 计算非空比例），阈值常量 `EMPTY_COVERAGE` 也在同模块，可直接 import 复用。
- `mark_empty(conv, coverage, run_id)` 的已核实行为：`severity == "error"` 时**原样返回不动**；`coverage >= EMPTY_COVERAGE` 时原样返回；否则覆盖 `severity="empty"`、`converged=False`，并在 `reasons` 前插入带「请先在 Aspen 里 Run 一次」字样的提示。
- 因此 `.bkp` 导入直接复用 `mark_empty(conv, value_coverage(streams), run_id)`；**CSV/Excel 模板导入**遇到 `coverage < EMPTY_COVERAGE` 时自行把非 error 的 `conv` 设为 `severity="empty", converged=False` 并写离线文案（如「离线导入流股数值填充率仅 X%，关键物性缺失，已标为空数据态」），避免给表格用户弹「请先在 Aspen 里 Run」的困惑文案；`unconverged` 的 `severity="error"` 不被覆盖。3 组分支全部写进 `test_offline_import.py` 参数化测试锁死。

### 6.2 导入预览 → 确认 → 单事务入库流水线

无论入口是 HTTP、MCP 还是未来 CLI，统一走同一个应用服务函数（建议放 `app/services/offline_import.py`，实现 `OfflineImportService`，当前未建此类，下一阶段实现）：

```
file path ──► SourceRegistry.resolve(path)  (选适配器)
          ──► adapter.read(path, options)  (纯解析 + 硬闸 + canonical snapshot + SourceInfo)
          ──► validate_bundle(bundle)      (跨表引用完整性、数值范围、组分名对齐 → 硬错误列表 vs warnings/gaps)
          ──► 若有硬错误: 汇总前 20 条抛 ServiceError(SOURCE_INVALID, status=422, details={"errors": [...前20条...], "error_count": N})
          ──► 预览返回: PreviewResult(preview_id, file_sha256, case_name, counts, convergence_summary, warnings, gaps_summary, source_info)
                                  │ (preview_id = HMAC(file_sha256 + parser_version + options_digest + 过期时间戳)，仅作防篡改预览收据，不是审批凭证！)
                                  ▼
确认后 commit(preview_id, path, approved: bool):
  1. 校验 preview_id 签名与有效期(如 15 分钟)，并重新算 path 当前 sha256 == preview 时 sha256；否则 409 CONFLICT「文件在预览后已被修改，请重新预览」
  2. MCP 入口经 §mcp-server-plan 的 ActionAuthorizer + Resolve/Elicit 人类确认；HTTP 入口由用户点击确认按钮(浏览器同源 CSRF 头 + 登录本机用户操作)提交
  3. 重新 adapter.read() 得到最新且已验证哈希一致的 SnapshotBundle
  4. CaseService.save_bundle(bundle, inherit_pv=...)  → 单事务写入全部表(任一失败整批回滚)
  5. 返回 {"case_id": ..., "source_kind": ..., "warnings": ..., "gaps_count": ...}
```

`preview_id` 存储：HMAC 密钥复用 `ActionAuthorizer` 同进程随机密钥或独立进程内密钥（不持久化到磁盘），因此服务重启后旧 `preview_id` 失效（提示重新预览即可，体验无损且安全）。

## 7. 模型身份、`model_hash`、来源哈希与泵参数继承

核对 `app/store/db/writer.py` 中 `save_case` 的真实逻辑：

- `db.save_case` 里 `model_hash = model_identity.hash_file((case.get("model") or {}).get("path"))`，再 `key = model_identity.key_of(model_hash, model_name)`。`hash_file` 读取**指定路径文件的 SHA256 字节哈希**；文件不存在或路径为空返回 `None`，`key_of` 回退使用 `model_name`。
- 问题：
  1. 对 `.bkp` 导入，若把 `model.path` 指向 `.bkp` 本身，`model_hash` 变成这个 `.bkp` 文件的字节哈希——Aspen 每次重新 Save As `.bkp`（哪怕只改了注释、时间戳头或浮点末位重排），文件哈希都变；对 CSV/XLSX 更明显，同一工况改个备注另存文件哈希也变，`inherit_pump_pv` 按旧 `model_hash` 匹配将找不到同源历史，导致手动填过的 `p_v` 等人工参数每次导入都丢失。
  2. 反之若把 `model.path` 指向本机一个 Aspen 工程文件路径，离线导入时又可能意外匹配到另一个完全不同 Aspen 版本改出来的模型。

**设计决策（兼顾「不丢人工参数」与「不误串模型」）**：
1. 保持 `writer.save_case` 与 `model_identity.key_of` 现有代码不改（不动已验证的 COM 工况主键逻辑，防回归）。
2. 离线导入适配器构造 `snapshot["model"]` 时：
   - `model["path"] = None`（**故意不把离线模板/备份路径塞进 `model.path`**，避免文件字节哈希不稳定导致每次导入 model_hash 都不同；真实来源路径放 `SourceInfo.origin` 与 `source_json`，溯源信息一点不少）；
   - `model["name"] = canonical_model_name`（优先级：显式 `meta.model_name` → `.bkp` 内文件头模型名（若有且为纯名称非个人路径）→ 清洗后的文件名 stem；清洗规则：剥离路径目录、剥离用户常见的日期/版本后缀如 `_v3`/`20261225` 仅作可选规范化？——**不做激进剥离**，只做去扩展名与 strip，简单可预测）。
   - 这样 `model_hash` 为 `None`，`key_of` 回退 `model_name`（与现有「文件不存在时按 model_name 继承」的既有逻辑完全一致）。
3. 跨来源“可能是同一流程”的辅助匹配（可选提示，不静默合并）：
   - 派生只读拓扑指纹 `topology_hash`：对 `sorted(组分名称集合)`、`sorted((块类型, 块名称) 集合)` 做规范化 JSON 的 SHA256，存进 `SourceInfo.extra["topology_hash"]`（不入 `cases` 新列，减少迁移面；需要按拓扑检索时后续再加列或 SQLite JSON 查询）。
   - 导入预览时，若 `SourceRegistry` 发现库内已有工况 `topology_hash` 相同但 `source_kind` 不同（如先有 COM 工况、现导入同流程的 CSV 补充工艺参数），在 preview 结果返回 `suggested_inherit_from: [{"case_id", "name", "source_kind"}]`，由**用户在界面上显式勾选**是否沿用源工况的人工参数（不默认勾选、不静默继承）。
4. `CaseService.save_bundle(bundle, inherit_pv=True)` 默认调 `writer` 后执行 `db.inherit_pump_pv(conn, case_id)`（按模型身份键继承泵 `pv_bar`（页面称 p_v）手填值）。离线导入默认 `inherit_pv=True` 可继承同名 `model_name` 的历史泵 `p_v`（符合用户习惯），但如果用户导入的是实验性改名工况，可在导入选项 `options.extra["inherit_pv"] = False` 显式关闭——MCP 的 `commit_offline_import` 参数与 HTTP 导入选项都暴露这个布尔开关（默认 True）。

## 8. 本地 HTTP 接口与前端接入契约（预留设计，本次地基阶段不改路由）

为遵循项目路由硬约束与 CSRF 纪律，未来落地 HTTP 导入接口时按下面设计（**本阶段不写进路由表**）：

1. **路由注册**：在 `app/api/routes/__init__.py` 的路由表加一行（禁止往 `do_POST` 里塞 if 分支）：
   - `POST /api/import/preview` → `ImportRoutes.preview_import`（预览解析）
   - `POST /api/import/commit` → `ImportRoutes.commit_import`（确认入库）
   `tests/test_api.py` 的 `test_routes()` 会自动核对处理函数存在。
2. **传输方式选择（不用 Python 3.13 已删除的 `cgi` 模块）**：
   - **首选本机路径导入**：Casebook 是本机桌面/本地工具，前端弹原生文件选择（pywebview 桌面壳文件对话框返回本机路径，或用户在页面输入/粘贴本机绝对路径），POST JSON 体仅 `{"path": "...", "options": {...}}`，体积只有几百字节，完全避开上传大文件与 multipart 解析。
   - **次选原始字节上传**（浏览器文件 `<input type="file">` 直接 `fetch(url, {method: "POST", headers: {"Content-Type": "application/octet-stream", "X-Casebook-Filename": encodeURIComponent(file.name), "X-Casebook-Client": "1"}, body: file})`）：服务端先把 body 流式写入 `scratch` 系统临时目录下的随机文件（后缀按 `X-Casebook-Filename` 白名单限定 `.bkp`/`.csv`/`.zip`/`.xlsx`），再交给 `OfflineImportService` 读取；`finally` 删除临时文件。**不引入 `cgi.FieldStorage`**（`cgi` 在 Python 3.13 已移除，本仓库最低 Python 版本为 3.13）。
   - 导入专用 body 上限：复用 `app/api/server.py` 的常量思路，新增 `IMPORT_BODY_LIMIT = 64 * 1024 * 1024`（64 MB，与现有 `STANDARDS_BODY_LIMIT = 16 MB` 分开，普通 `JSON_BODY_LIMIT = 256 KB` 保持不变），超上限在 `read_body` 阶段直接返回 413/422。
   - 安全头：所有 `POST /api/import/*` 走与现有 POST 一致的同源与自定义头校验（`Origin` 校验 + 前端统一携带 `X-Casebook-Client: 1`，禁止跨站表单盲写本机库）。
3. **响应 JSON**：统一带 `"ok": bool`；错误直接 `ServiceError.as_dict()`（`error.code` 用 `source_invalid` / `source_unsupported` / `conflict` 等），HTTP status 用 `ServiceError.status`（422 解析/校验失败、415 不支持文件类型、409 预览后文件变更或审批冲突）。`tests/test_api.py` 对新增 GET/POST 补充本地临时合成文件用例（含越界字节上限、路径穿越 zip 拒绝、编码回退 GB18030 中文 warning）。
4. **前端入口**（未来做）：首页工具栏「导入离线工况」按钮 → 选择文件/路径 → 弹预览面板（列出解析到的流股/设备/连接数、来源类型、收敛判定说明、缺失项计数与 warnings 折叠列表、是否继承手填参数勾选框）→ 点击「确认导入」→ 成功后跳转该 `case_id` 详情页并常驻来源徽标（`Aspen 实时读取` / `Aspen .bkp 导入` / `CSV 模板导入` / `Excel 模板导入`）。徽标文案简洁、无感叹号（符合 `conventions.md` 5.1）。

## 9. 安全、规模上限与资源保护清单

| 风险点 | 防护设计 |
| --- | --- |
| 0 字节空文件 / 未运行 `.bkp`（无 DSET STREAM/BLOCK） | 硬闸直接 422 拒绝（本机抽样 25 个中即有 10 个属于此类，避免 40% 场景产生空壳库记录） |
| 伪装扩展名（二进制 `.apw` 改名 `.bkp`、非 zip 改 `.xlsx`） | `supports()` 嗅探魔数：zip/xlsx 检查 `PK\x03\x04` + `zipfile.is_zipfile`，`.bkp` 检查 ASCII 文本与 DSET 头；不符返回 415 `SOURCE_UNSUPPORTED` |
| Zip 炸弹 / 路径穿越（`../` 成员） | 拒绝任何含 `/` 上级路径或盘符的成员名；限制成员数量（≤20 个文件）与解压后总字节数（≤50 MB）；逐成员读入内存上限控制 |
| 超大 CSV / XLSX / 超多流股导致内存或 SQLite 爆炸 | 行数上限：单表流股 ≤ 20,000 行、组分组成行 ≤ 500,000 行、块 ≤ 10,000 行、连接 ≤ 50,000 行；超出在读取阶段提前抛 422（不读完全部才检查）；xlsx `read_only=True` 逐行迭代不一次 `list(sheet.values)` 装内存 |
| 公式注入（导出回流） | 导入只把数值与标识符按 schema 落库；未来把名称导出到 Excel 时沿用 `app/export` 现有防公式注入处理（名称以 `=`/`+`/`-`/`@` 开头时导出侧转义），导入侧对 `name` 做长度与换行符清洗（拒绝含 `\r`/`\n`/`\0` 的位号名） |
| 个人路径泄露到外部 AI / 导出包 | `SourceInfo` 在库内存原始路径供本机管理；MCP 返回默认只给 `basename`（见 `mcp-server-plan.md` §8），`export` 导出 markdown/CSV 说明文件里写来源类型与文件名，不写完整个人目录路径 |
| 他人数据入 Git | 单元测试全部使用**代码内合成字符串/合成 CSV/xlsx**；`.bkp` 解析测试使用**手工构造的微型合成 `.bkp` 文本片段**（自造 `DSET STREAM MATERIAL` / `DSET BLOCK HEATER` 小段，数值自造），不提交真实个人 `.bkp` 或其脱敏大段拷贝（参照 `AGENTS.md` §4：连节点树夹具都不把他人工艺读数入库） |

## 10. 分阶段落地清单与测试矩阵（下一阶段执行）

### 10.1 落地步骤

1. **先跑受控对拍实验（§5.2）**：在 `tools/` 写一个不入库原始读数的本机对拍脚本（只输出匿名统计与差异计数到控制台），标定 `<N>` 标签语义与 `.bkp` 单位映射字典、组分编号字典与 `DSET RUNSTATUS` 字段映射；把结论以**规则与合成片段**形式固化进本文 §5 附录（附实测对拍日期与误差统计，不写位号与原值）。同时用一条本机 COM 对拍确认 `pressure_bar` 列口径与 `reader_convergence.mark_empty` 覆盖分支。
2. 实现 `app/services/template_source.py`（`CsvTemplateSourceAdapter` + `XlsxTemplateSourceAdapter` 共用 `validate_and_build_bundle(tables, meta, source_kind)`），先写测试再接线。导入 `SourceInfo.kind` 精确区分 `csv_template`（含 CSV 的 zip）与 `xlsx_template`。
3. 实现 `app/services/bkp_source.py`（流式状态机 + 硬闸 + 组分字典映射 + 单位字典换算 + `judge`/`mark_empty`），`SourceInfo.kind = SourceKind.ASPEN_BKP`，`parser_version` 取 `app/version.py` 的 `__version__`（不改版本号本身）。
4. 增 `default_source_registry()`（最终放在 `app/services/registry.py`，原因见文首落地状态）；实现 `app/services/offline_import.py` 的 `OfflineImportService`（preview/commit/TOCTOU 哈希核对/`SourceRegistry` 注入）。
5. 下一阶段再接 HTTP 两条路由（路由表 + 原字节 body 临时文件落盘清理 + 前端导入预览弹窗与来源徽标）与 MCP 的 `preview_offline_import` / `commit_offline_import` 工具。
6. 全部离线测试通过后跑五道闸门 + `tools.check_public_safe --all` + 本机真实 `.bkp` 批量导入对拍（25 个文件只汇报聚合：多少个硬闸拒绝、多少个成功解析、字段对拍一致率；聚合统计可写进 PR/文档，但不写文件名与工艺数字）。

### 10.2 测试矩阵（新增 `tests/test_offline_import.py`，全离线、零个人数据）

| 分类 | 具体用例（全部在 `scratch_dir` / `tmp_path` 临时目录生成文件） |
| --- | --- |
| `.bkp` 硬闸 | 0 字节文件 → 422；只有 `MM` 头无 `DSET STREAM` → 422；有 STREAM 无 `DSET BLOCK` → 422；二进制随机字节改 `.bkp` 扩展名 → 415 `source_unsupported` |
| `.bkp` 合成片段解析 | 含前导空格 DSET 头 + 多行缩进续行 + CRLF 与 LF 两种换行 + `0.D0` Fortran 指数 + `<N>` 标签 + 故意混入 `*` 溢出数值（断言落库为 `None` 而非 0，且记 gap）；按合成单位字典换算 ℃ / bar / kg/h 结果精确 |
| `.bkp` 收敛与防空壳 | 有 RUNSTATUS 正常码 → `judge` 判定；无 RUNSTATUS 但有数据 → 强制 warning 带“未经运行状态确认” reason（绝不绿勾）；只含名字全空物理量 → `mark_empty` 生效为 `empty` |
| CSV 基础与编码 | 单 `.csv` UTF-8-SIG（带 BOM）与无 BOM 均通过；GB18030 编码中文正常解码并带编码 warning；坏字节序列 422；CRLF 兼容 |
| 列冲突与别名换算 | 同时出现 `pressure_bar` 和 `pressure_mpa` → 422；只给 `pressure_mpa=1.0` → 正确落 `10.0` bar 且 warning 记录换算；重复列名 → 422；未知列 warning 忽略 |
| 不补 0 纪律 | 温度列某行留空、`"N/A"`、`"--"` → 快照与 SQLite 读出均为 `None`；真实填 `0` 的 `mass_flow_kgh=0` → 落 `0.0` 且**不**记为缺失 gap |
| 范围与数值校验 | `vap_frac=85` → 422 提示 0–1 小数；`pressure_bar` 非数字或 `NaN` → 422（报错含行号与列名）；`x_liq` 越界或分率之和严重偏离 1 → 分级报错/告警 |
| `mole_frac` 相组成恒等映射 | 无 `vap_frac` 时 `mole_frac` 映射后调用真实 `stream_table._mole_fraction` 验证任意 `β` 结果等于 `mole_frac` 且 gap 记录相组成未拆；纯液/纯气只填对应相；同时给 `x_liq`/`y_vap` 优先且不伪造另一相 |
| 多表 zip 与 zip 安全 | 合法 `meta.csv` + `streams.csv` + 可选表导入成功；缺 `streams.csv` → 422；含 `../evil.csv` 成员或超大解压声明 → 422 拒绝；未知 `.csv` 成员 warning |
| Excel `.xlsx` | `openpyxl` 生成多 sheet 临时文件（含可选 sheet 缺失也正常导入、空行跳过、公式无缓存 `data_only=True` 得 None 时记 warning）；读入后 `.xlsx` 的 `SourceKind` 为 `xlsx_template` 并落 `source_kind` 列 |
| 连接外键与单事务回滚 | 连接引用不存在的 `stream` 或 `block` → 422；构造在 `connections` 写入阶段触发约束失败的脏数据 → 断言库内 `cases`/`streams`/`blocks` 均无本次导入残留（回滚） |
| 来源溯源与旧库兼容 | 导入后 `cases.source_kind` 正确，`CaseService.case_source()` 返回完整 `SourceInfo`（warnings/gaps/parser_version 完整）；重启 `CaseService`（新实例读同一 SQLite 文件）后来源信息仍在；无来源老库仍回退 `aspen_com` |
| 预览-确认与 TOCTOU | `preview_id` 正确但预览后改动源文件一字节 → commit 返回 `conflict` 且库不新增；过期 `preview_id` → 拒绝；篡改 `preview_id` 签名 → 拒绝 |
| HTTP 与 MCP 入口 | HTTP 路由走 `X-Casebook-Client` 校验、超 `IMPORT_BODY_LIMIT` 拒绝、原始字节临时文件请求后已删除；MCP preview 零副作用（不需确认），commit 需确认且 decline 不入库（可复用 MCP 内存 Client 测） |
