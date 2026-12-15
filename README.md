# Casebook

<img src="assets/app-icon_256.png" width="96" align="right" alt="Casebook 图标">

**将 Aspen Plus 仿真结果转化为可检索、可对比、可导出的本地工程数据工具。**

打开已运行的 Aspen 模型，点击「读取当前工况」，即可在本地窗口中一站式查看全流程流股、设备参数、塔板剖面与交互流程图，支持**多工况对比**、**管路 / 泵 / 换热器选型辅助**、**双册 Word 物能衡算报告**，以及结构化 Excel 与 AI 分析包导出。

**简体中文** | [English](README-en.md)

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![Version: v1.11.1](https://img.shields.io/badge/version-v1.11.1-0F766E)](https://github.com/DonkeyHeng/Casebook/releases/tag/v1.11.1)
[![安装说明](https://img.shields.io/badge/安装说明-docs%2Finstall.md-4D6BFE)](docs/install.md)

> **免责与隐私声明**
> - **示例数据**：内置示例源自作者个人课程与竞赛设计（已脱敏），仅用于演示，**严禁作为实际工程设计依据**。
> - **软件与标准许可**：本项目与 AspenTech 无关，不包含 Aspen 软件本体；内置参数表只含二次提取的客观数值，不含国标原文或受版权保护的图表，不能替代官方标准（详见 [`DISCLAIMER.md`](DISCLAIMER.md)）。
> - **本地隐私**：所有工况、标准表与配置均存于本地 `data/` 目录，**绝不上传云端**。全项目唯一联网行为是手动点击「检查更新」时向 `github.com` 发起一次 `HEAD` 请求读取最新版本号。

---

## 设计原则

- **无侵入只读附着**：经 Windows COM 直接附着已打开的 Aspen 实例，仅调用 `FindNode` / `.Value`，不占额外许可，不修改、重算或保存原模型。
- **本地快照与哈希识别**：每次读取独立存入本地 SQLite（从不覆盖），通过模型文件 `sha256` 哈希关联同一模型，多工况对比可追溯、手工参数不串库。
- **宁缺勿错，不猜数值**：按 Aspen 原始 `UnitString` 逐字段换算，未识别单位或缺失物性一律留空并汇总提示，绝不以 `0` 或估算值顶替。
- **事实驱动，边界透明**：自动完成三态收敛判定、报错波及分析、全设备守恒自检与规范校验（V1–V22），只输出客观校核结论并完整披露适用边界。

---

## 快速开始

### 1. 获取与启动

| 使用方式 | 操作步骤 |
| :--- | :--- |
| **免安装版（推荐）** | 前往 [Releases](https://github.com/DonkeyHeng/Casebook/releases) 下载 `Casebook-windows-x64.zip`（约 40 MB），解压后双击 `Casebook-Desktop.exe` 即可运行（内置 WebView2 窗口，不依赖浏览器）。 |
| **源码运行（Python 3.10+）** | 克隆源码后双击根目录 **`start.cmd`** 启动（自动检查依赖并打开窗口，关窗自动退出后台服务）。 |
| **安装排错** | 详见 **[docs/install.md](docs/install.md)**（纯文本版见 [`docs/install-text.txt`](docs/install-text.txt)）。 |

```bash
git clone https://github.com/DonkeyHeng/Casebook.git
cd Casebook
python -m pip install -r requirements.txt
python -m app.api   # 启动后自动打开应用窗口（默认 http://127.0.0.1:8000）
```

### 2. 三步上手

1. **运行模拟**：在 Aspen Plus 中打开 `.apw` 模型并完成计算。
2. **读取工况**：在 Casebook 左侧栏点击 **「读取当前工况」**（100 条流股约 15–40 秒）。
3. **查阅与导出**：切换查看流股、设备、流程图、选型计算或衡算报告，右上角一键导出 Excel / Word / AI 包。
   > *提示：管路与换热器选型所需的常用参数表已**随项目内置**（`datasets/`），无需任何导入即可直接计算；需要补充特种材料或企业标准时，再到首页「标准表」导入自定义 CSV（详见 FAQ 第 3 条）。*

### 3. 离线体验（无需 Aspen）

内置一组真实异常工况快照（121 条流股、77 个模块、214 条连接、401 条塔板记录、7 台泵，含 `T0202` 干板与 `T0205` 组分不收敛，详情见 [`samples/README.md`](samples/README.md)）：

- **免安装版**：在空库首页点击 **「载入示例工况」**（或运行 `Casebook-Desktop.exe --sample`），原库自动备份为 `cases.db.bak`。
- **源码运行**：将 `samples/case-23-error.db` 复制为 `data/cases.db` 后启动即可。

---

## 核心功能

### 1. 数据采集、诊断与存储
- **全流程采集与单位归一**：后台分阶段提取流股、设备、连接与塔板数据，统一换算为 `℃ / bar / kg·h⁻¹ / kmol·h⁻¹ / m³·h⁻¹ / kW / m²` 并保留原始值；支持按需读取流股组成（或勾选全量读取）及 CAS 组分字典配对。
- **三态判定、波及与守恒自检**：综合运行状态码、`BLKSTAT` 与撕裂流输出 `正常 / 告警 / 报错` 结论，自动沿拓扑反推受波及流股；内置全设备**焓平衡自检**与无反应设备**摩尔守恒自检**。
- **历史回算与多工况对比**：按模型 `sha256` 跨工况沿用手工参数，任选两工况并排对比（`基础值 / 对比值 / 差值`）；规则升级后可运行 `tools.repair_cases --apply` 离线重算，无需重开 Aspen。

### 2. 界面浏览与可视化
- **设备分族九页签**：收敛为塔 / 换热 / 分离 / 反应 / 泵 / 涡轮机 / 流体输送 / 混合分流 / 其他，默认按异常优先排序。
- **塔剖面与交互流程图**：塔设备支持逐板温度/压力/气液流量曲线与数据表联动；流程图支持缩放、上下游两层聚焦及导出矢量 **SVG** / 高清 **PNG**；支持浅色/深色/跟随系统三态主题。

### 3. 工程选型计算（管路 · 泵 · 换热器）
- **管路选型（V1–V22）**：自动计算（判相态 → 选流速 → 圆整 DN15–DN1000 → 定设计温压与保温/保冷 → GB/T 20801.1-2025 壁厚与工艺最小壁厚下限 → HG/T 20519.6 等级号），内置真空外压弹性屈曲初筛、液柱静压、两相流限速及 **GB 50235-2010 §8.6 试压压力与薄壁屈服校核**。
- **泵选型与管段联动**：独立计算 $\text{NPSH}_a$ 与建议电机功率；悬浮窗并排展示详细参数、两侧管段阻力（Colebrook / 顾毓珍 / 手填 $\lambda$，与管道页 DN 双向联动）及选型台账，内置三出口同源的 **AI 选泵提示词**。
- **换热器选型（L1 / L2）**：支持工艺-工艺（HeatX）与工艺-公用工程（Heater）双通道；L1 自动核算热负荷、LMTD、需求面积与设计温压；L2 基于 GB/T 28712.2 标准系列进行几何初选、管/壳程水力校核与 9 项物性缺口码诊断，支持导出**四页签 EDR 输入清单**。

### 4. 衡算报告与多格式交付
- **双册 Word 物能衡算报告**：自动推演工段界区并经人工确认，执行界区 + 逐设备两层物料衡算（0.5% 容差），一键导出独立排版的《物料衡算报告》与《能量衡算报告》。
- **多形态导出**：整本 7–8 表 Excel 台账、按设备分类 Excel、十列《管道选型一览表》Word、15 列《换热器选型一览表》、内置三册《计算说明书》Word，以及可直接投喂大模型的 **AI 分析数据包（`.zip`）**。

### 5. 本地安全与质量保障
- 本地 HTTP 服务仅监听回环地址，具备 `Host` 白名单、`Origin` 校验与请求体上限护栏；所有用户数据隔离在 `data/`（升级时请保留）。
- 内置 **1,800+ 项**自动化自测（`pytest` + `selftest` + 无头渲染回归 `check_render.mjs` + 脱敏扫描 `check_public_safe`），无需 Aspen 即可离线验证。

---

## 环境要求与工程边界

### 运行环境
- **系统与软件**：Windows 10 / 11 + 正版 **Aspen Plus**（V15 实测，兼容 V11 / V12.1+ 常见节点布局）。
- **权限要求**：必须在**本地真实桌面会话**中运行，且与 Aspen Plus 保持**相同的管理员权限级别**。

### 适用边界（引用前请核对）
- **前置依赖**：管路与换热器 L2 所需的标准参数表已内置（GB/T 17395-2024、GB/T 20801.1-2025、GB/T 28712.2-2023 的精简数值表），无需自备即可计算；泵 $\text{NPSH}_a$ 需模型输出 `PBUB`（或手填 $p_v$）；物料衡算各组分质量流量需读取全部流股组成。
- **管路边界**：最大支持 **DN1000**；真空外压失稳仅作弹性屈曲初筛（**非正式施工图校核**，超 300 ℃ 须按 GB/T 150.3 图表法重算）；沿程阻力仅算泵两侧管段，**不涉及全厂管网水力平衡**；GB 50235 试压仅覆盖地上钢/有色金属管道，**未覆盖埋地/铸铁/夹套管**。
- **泵与实测边界**：仅算装置侧 $\text{NPSH}_a$，$\text{NPSH}_r$ 需查厂商样本填入台账；COM 采集已在 `MET` / `METCBAR` 单位集实测，`ENG` 单位集按定义推导尚未实测。

---

## 常见问题 (FAQ)

<details>
<summary><strong>1. 点击「读取当前工况」提示无法连接到 Aspen？</strong></summary>

依次排查：① Aspen Plus 已打开目标模型（`.apw`/`.bkp`）；② 运行在本地真实桌面会话（非受限远程/沙箱）；③ Casebook 与 Aspen Plus 权限级别一致（同为普通用户或同为管理员）。可运行 `python tools/probe_aspen.py` 排查 COM 状态。
</details>

<details>
<summary><strong>2. 为什么流股组成需要点击后才加载？</strong></summary>

单条流股组成需 54 次 COM 调用，默认采用「按需读取 + 本地缓存」（首次约 264 ms）。如需导出含各组分质量流量的《物料衡算报告》，请在读取前勾选 **「读全部流股组成」**，或趁 Aspen 未关闭时运行 `python tools/fill_composition.py` 补齐。
</details>

<details>
<summary><strong>3. 内置参数表覆盖哪些数据？怎么补充自定义标准？</strong></summary>

仓库内置 GB/T 17395-2024 表 1 / 表 4（钢管尺寸系列）、GB/T 20801.1-2025 表 B.1（材料许用应力）与 GB/T 28712.2-2023 换热器标准系列的精简数值表，位置在 `datasets/`，启动即加载，**新用户无需任何导入**。清单与行数见 [`datasets/data-manifest.md`](datasets/data-manifest.md)。

需要补充冷门牌号、特种材料或企业标准时，在首页「标准表」导入同结构 CSV（支持下载模板与复制填写提示词），文件只写入本机 `data/preview/…`，并按主键覆盖同名条目、追加新条目，不会冲掉内置表。页码索引与提取提示词见 [`docs/pipe-standards-index.md`](docs/pipe-standards-index.md) 与 [`docs/pipe-standards-extract-prompt.md`](docs/pipe-standards-extract-prompt.md)。
</details>

<details>
<summary><strong>4. 为什么泵页面的参数或 NPSHₐ 显示为 `—`？</strong></summary>

- **整页为空**：旧版本快照，重新读取或运行 `python -m tools.repair_cases --apply` 回算即可。
- **仅 $\text{NPSH}_a$ 为空**：缺少泡点压力 $p_v$，可在表格手填（支持跨工况沿用），或在 Aspen 中配置 `pv` 物性组输出 `PBUB`（详见 [`docs/pump-selection-plan.md`](docs/pump-selection-plan.md) §3.6）；进口为两相流时系统会自动跳过并提示原因。
</details>

<details>
<summary><strong>5. 为什么管路壁厚比承压公式算出来的值更厚？</strong></summary>

除承压壁厚、腐蚀裕量与负偏差外，程序还会套用按施工刚度分档的**工艺最小壁厚下限**（`DN10–25` 2.0 mm 至 `DN700–1000` 10 mm）。勾选「显示计算过程」可逐列查看。
</details>

<details>
<summary><strong>6. 会自动选材质吗？默认流速能改吗？不收敛模型能读吗？</strong></summary>

- **材质**：不自动选材，按 `data/config/piping-classes.json` 规则匹配（未配置默认 `S30408`，下拉牌号随导入的表 B.1 动态放开）。
- **流速**：可在管道页顶部参数条实时修改（默认：液 `1.5`、气 `15`、两相 `8`、泵入口 `0.8 m/s`）。
- **不收敛模型**：照常入库并标黄/标红，统计与对比中默认隔离，完整保留报错原文与受波及流股。
</details>

---

## 文档导航

**使用文档**：[`docs/install.md`](docs/install.md)（安装排错） · [`docs/balance-report.md`](docs/balance-report.md)（衡算报告） · 三册计算说明书（`docs/casebook-*-calc-manual.docx`，应用内可直接导出） · [`docs/README.md`](docs/README.md)（总索引第一张表）

**开发文档**：[`docs/README.md`](docs/README.md)（总索引第二张表：架构、口径方案、接口与开发归档） · [`app/README.md`](app/README.md) · [`docs/conventions.md`](docs/conventions.md) · [`docs/api.md`](docs/api.md)

<details>
<summary><strong>展开查看项目目录结构与常用命令行工具</strong></summary>

```text
Casebook/
├── start.cmd            # Windows 一键启动脚本
├── requirements.txt     # Python 依赖清单
├── app/                 # 核心源码：aspen(COM)、store(SQLite)、design(计算)、export(导出)、api、web、cli
├── tests/               # pytest 回归用例集
├── tools/               # 自测入口、历史回算、界面巡检、脱敏扫描、字段探针与打包脚本
├── docs/                # 技术文档与三册计算说明书
├── samples/             # 离线演示用脱敏异常工况样本库
├── datasets/            # 内置工程参数表（仅数值）与来源清单
└── data/ / model/ / standards/  # [本地目录，不入库] 工况库、个人模型与自备国标
```

| 命令 | 用途 |
| :--- | :--- |
| `python -m app.cli --list` / `--read` / `--cases` / `--show N` | 命令行列出模型、读取工况与查看明细 |
| `python -m tools.selftest [--db data/cases.db]` | 运行 1,800+ 项离线自动化自测与库一致性校验 |
| `python -m pytest tests/ -q` | pytest 回归测试入口（支持按域或 `-k` 筛选） |
| `python -m tools.repair_cases [--apply]` | 规则升级后离线回算历史工况（默认 dry-run） |
| `python -m tools.balance_report --case N` / `make_pipe_schedule --case N` | 命令行导出物能衡算报告 / 管道选型一览表 |
| `python -m tools.check_public_safe` / `node tools/check_render.mjs` | 提交前脱敏扫描 / 前端渲染回归检查 |
| `python -m tools.build_exe` / `python -m tools.make_release` | 打包桌面版与生成发布归档 |

</details>

---

## 近期版本演进

**当前最新版本：[v1.11.1](https://github.com/DonkeyHeng/Casebook/releases/tag/v1.11.1)**（完整历史变更与安装包见 [Releases](https://github.com/DonkeyHeng/Casebook/releases)）

- **v1.11.1**：换热 L2 几何初选的「判定」徽标支持悬停 / 聚焦查看判定依据——后端判定结果补充带等级、原因码与实值的 `reasons`（未通过原因 / 结论封顶 / 其它提示 / 缺失项分段），前端以气泡展示压降、面积裕度、F_T 等实值与允许值；旧缓存仅有 `notes` 时退回纯文本。实测 `pytest` 170、`selftest` 1878、`check_render` 315 全过。

- **v1.11.0**：管路与换热器选型参数表改为**仓库内置、开箱即用**——GB/T 17395-2024 表 1/表 4、GB/T 20801.1-2025 表 B.1、GB/T 28712.2-2023 换热器系列的精简数值表放入 `datasets/`（只含数值，不含原文），启动按「内置 → 用户」两级加载，导入只覆盖同名主键、不冲掉内置行；新增 `data-manifest.md`/`sources.json` 溯源与 `DISCLAIMER.md`。实测 `pytest` 170、`selftest` 1868、`check_render` 302 全过。

- **v1.10.1**：换热器公用工程侧不再一律停在缺数据——读取 `UTILITY_TYPE` 与公用工程进出口焓，显热侧 cp 由实测焓差/温差反推、λ/μ/ρ 取内置饱和水表，等温蒸汽按 Nusselt 冷凝式估膜系数（结论封顶为参考）；设备耗量按 $|Q|/|\Delta h|$ 折算，不受管网总循环量影响。旧快照无焓差时保留原缺数据兜底。实测 `pytest` 167、`selftest` 1854、`check_render` 302 全过。
- **v1.10.0**：换热器物性缺口收敛为 9 个统一码（block / warn / info）并打通 `unit_gaps` 落库，EDR 导出扩为四页签（新增 `EDR物性` 页）；管路新增 GB 50235-2010 §8.6 试压压力计算、薄壁屈服校核与 V18–V22 校验码。实测 `pytest` 166、`selftest` 1837、`check_render` 302 全过。
- **v1.9.1**：修正换热器真空侧设计外压为定值 1.0 bar 与 `-0.1` 型号编码一致性，统一说明书版本体例与文档口径。
- **v1.9.0**：补全管路强度口径——焊接管默认 $\varphi=0.85$ 与 GB/T 709 负偏差、外压弹性模量按材质与温度插值（V16）、液柱静压项、手动设计压力与焊接检测提示（V17）。

---

## 参与贡献、联系与致谢

欢迎提交 Issue 或 Pull Request。开发前请阅读 [`.github/CONTRIBUTING.md`](.github/CONTRIBUTING.md) 与 [`docs/conventions.md`](docs/conventions.md)；改动后请确保闸门全绿（`ruff check .`、`ruff format --check .`、`pytest`、`python -m tools.selftest`、`node tools/check_render.mjs`，再跑 `python -m tools.check_public_safe`），**严禁提交任何 `.apw`/`.bkp` 模型、国标原文或 `data/` 目录**。安全漏洞请通过 [`.github/SECURITY.md`](.github/SECURITY.md) 私密反馈。

- **联系作者**：QQ `2655972249` / 微信 `User_DonkeyHeng`（技术问题优先走 GitHub Issue）
- **开源协议**：[Apache License 2.0](LICENSE)
- **致谢**：摩尔守恒自检（v1.7.1）的判据思路借鉴自 [kingsAir/cad-pfd-drafting](https://github.com/kingsAir/cad-pfd-drafting)（仅借鉴判据，未使用代码）；同时感谢公开分享 Aspen 自动化与节点路径经验的开发者们。

---

## 数据与工程免责声明

> **数据与工程免责声明**：本项目内置的参数表仅为方便工程计算逻辑运行与学习交流而整理的公开客观技术数值，不包含任何国家标准原文文本或受版权保护的图表。内置数据不能替代现行有效的官方正版标准，任何实际工程设计、施工图绘制及安全校核，请务必以官方发布的现行有效正版标准为准。

完整条款、数据范围与合并规则见 [`DISCLAIMER.md`](DISCLAIMER.md) 与 [`datasets/data-manifest.md`](datasets/data-manifest.md)。