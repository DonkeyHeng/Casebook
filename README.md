# Casebook

<img src="assets/app-icon_256.png" width="96" align="right" alt="Casebook 图标">

**将 Aspen Plus 仿真结果转化为可检索、可对比、可导出的本地工程数据工具。**

打开已运行的 Aspen 模型，点击左侧栏「读取当前工况」，或在其下方点「离线解析 bkp 文件」载入已运行另存的 `.bkp` 与 CSV / ZIP / Excel 模板，即可在本地窗口中一站式查看全流程流股、设备参数、塔板剖面与交互流程图，支持**多工况对比**、**管路 / 泵 / 换热器选型辅助**、**双册 Word 物能衡算报告**，以及结构化 Excel 与 AI 分析包导出。

**简体中文** | [English](README-en.md)

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![Version: v1.13.1](https://img.shields.io/badge/version-v1.13.1-0F766E)](https://github.com/DonkeyHeng/Casebook/releases/tag/v1.13.1)
[![安装说明](https://img.shields.io/badge/安装说明-docs%2Finstall.md-4D6BFE)](docs/install.md)
[![Built with DeepSeek Harness](https://img.shields.io/badge/built%20with-DeepSeek%20Harness-4D6BFE)](https://www.deepseek.com/en/harness/)

> **免责与隐私声明**
> - **示例数据**：内置示例源自作者个人课程与竞赛设计（已脱敏），仅用于演示，**严禁作为实际工程设计依据**。
> - **软件与标准许可**：本项目与 AspenTech 无关，不包含 Aspen 软件本体；内置参数表只含二次提取的客观数值，不含国标原文或受版权保护的图表，不能替代现行有效的官方正版标准（详见 [`DISCLAIMER.md`](DISCLAIMER.md)）；实际工程设计、施工图绘制及安全校核请以官方标准为准。
> - **本地隐私**：所有工况、标准表与配置均存于本地 `data/` 目录，**绝不上传云端**。程序运行时唯一的联网行为是手动点击「检查更新」时向 `github.com` 发起一次 `HEAD` 请求读取最新版本号。
> - **开发方式**：本项目使用 [DeepSeek Harness（DSH）](https://www.deepseek.com/en/harness/) 协助完成，代码、文档与整理均在 DSH 中生成。

---

## 它解决什么问题

Aspen Plus 的界面适合建模，不适合翻数据：核对流股组成、对比两版设计的热负荷、整理塔板剖面，往往要逐格点击复制；流程有报错时，错误散落在收敛块、模块消息与撕裂流里，很难一眼判断这次结果能不能用。Casebook 把已经存在的仿真结果读成干净、统一、可离线检索的数据：

- 实时读取附着到**已经打开**的 Aspen 实例，仅读取节点值，不启动新会话、不占额外许可，不修改、重算或保存原模型；也可直接导入已运行另存的 `.bkp` 或 CSV / Excel 模板
- 一键把全流程读数存成本地 SQLite 快照，之后不连 Aspen 也能查看与导出
- 单位按 Aspen 原始 `UnitString` 逐字段换算，读不到的字段留空并标记，不猜数值
- 多工况按模型 `sha256` 关联同一模型，手工参数可追溯、可对比；离线导入的数据额外记录来源类型与文件指纹

## 功能

| 模块 | 能做什么 |
| --- | --- |
| 读取当前工况 | 后台分阶段提取流股、设备、连接与塔板数据，存入本地 SQLite；百条流股约 15–40 秒，有进度条与卡住提示 |
| 离线解析 bkp 文件 | 左侧栏「离线解析 bkp 文件」（「读取当前工况」下方）支持已运行的 `.bkp`、单文件 CSV、含 `meta.csv`/`streams.csv` 的 ZIP，以及多 sheet `.xlsx` 模板；先预览流股/设备计数、收敛判定、告警与缺失项，确认后才单事务入库；来源徽标与缺失值全程保留，不补 0 |
| 流股与组成 | 温度 / 压力 / 质量流量 / 摩尔流量 / 汽化率 / 体积流量统一单位；组成按需读取并缓存（读取前可勾选「读全部流股组成」全量读取），支持 CAS 组分字典配对；点流股行弹出紧凑详情浮窗 |
| 数据诊断 | 综合运行状态码、`BLKSTAT` 与撕裂流给出正常 / 告警 / 报错三态结论；沿拓扑反推受波及流股；内置全设备焓平衡自检与无反应设备摩尔守恒自检 |
| 设备页 | 塔 / 换热 / 分离 / 反应 / 泵 / 涡轮机 / 流体输送 / 混合分流 / 其他九个页签，默认按异常优先排序；塔支持逐板温度 / 压力 / 气液流量曲线与数据表联动 |
| 流程图 | 自动分层、缩放平移、上下游两层聚焦，支持导出矢量 SVG / 高清 PNG；浅色 / 深色 / 跟随系统三态主题 |
| 多工况对比 | 任选两个工况，按流股或设备并排对比基础值 / 对比值 / 差值；规则升级后可运行 `python -m tools.repair_cases --apply` 离线回算 |
| 管路选型 | V1–V22 校验：相态 → 流速 → 圆整 DN15–DN1000 → 设计温压与保温 / 保冷 → GB/T 20801.1-2025 壁厚与工艺最小壁厚下限 → HG/T 20519.6 等级号；含真空外压弹性屈曲初筛、液柱静压、两相流限速及 GB 50235-2010 §8.6 试压压力与薄壁屈服校核 |
| 泵选型 | 自算有效汽蚀余量 $\text{NPSH}_a$（默认泵口法兰含速度头，可切上游液面基准）与建议电机功率；两侧管段阻力（Colebrook / 顾毓珍 / 手填 $\lambda$，与管道页 DN 双向联动）与调节阀 / 设备压降输入；选型台账带型号完整性、NPSH 与配套电机综合核对；内置中联泵业官网公开选型参数表，也支持导入自备厂商曲线 CSV 或中联官网选型 CSV/XLSX 替换匹配并回填台账（注明来源中联泵业），可导出 Word（15 列台账或 12 列初算简表）及三出口同源 Excel / AI 包 / 提示词；勾选「读泵和换热详细数据」可随主读取批量补齐泵参数与换热物性缓存 |
| 换热器选型 | 支持工艺-工艺（HeatX）与工艺-公用工程（Heater）双通道；L1 自动核算热负荷、LMTD、需求面积与设计温压（公用工程匹配 Aspen 内置源时自动带出源表温度与标称压力、不匹配则压力留空；支持手填压力，5 ℃ 内液体温差只告警不硬拦）；L2 基于 GB/T 28712.2 标准系列全量判定后再排序，校核面积（计入裕量）、管 / 壳程压降与允许压降（缺失不判通过）、9 项物性缺口码与采用 / 导出一致性，可导出四页签 EDR 输入清单与 Word（15 列详细台账或 12 列初算简表）；四端物性默认按需读取并缓存，也可勾选「读泵和换热详细数据」后随主读取批量预读 |
| 衡算报告 | 自动推演工段界区并经人工确认，执行界区 + 逐设备两层物料衡算（0.5% 容差），一键导出独立排版的《物料衡算报告》与《能量衡算报告》两份 `.docx` |
| 导出 | 整本 7–8 表 Excel 台账（泵表含已选型号、台数、材质、配套电机与综合核对列）、按设备分类 Excel、十列《管道选型一览表》Word、泵选型 Word（15 列台账，或设备家族工具条「导出 Word」出 12 列初算简表）、换热选型 Word（15 列台账，或同位置出 12 列初算简表）、三册《计算说明书》Word，以及 AI 分析数据包（`.zip`） |
| 标准表 | 管路与换热常用参数表已随仓库内置（`datasets/`），启动即加载；首页「标准表」可导入同结构 CSV，按主键覆盖同名条目、追加新条目，不冲掉内置表；提供模板下载与填写提示词 |
| MCP 接口（AI 接入） | 本地 stdio MCP Server 提供 14 个工具（10 个只读/纯计算直接调用，实时读取、导入、导出与改配置需宿主确认）；源码运行可选装 `requirements-mcp.txt`，打包版 `Casebook-Desktop.exe` 支持 `--mcp`（自打包 `Casebook.exe` 亦支持） |

## 环境要求

| 项 | 要求 |
| --- | --- |
| 系统 | Windows 10 / 11 |
| Aspen Plus | **仅实时 COM 读取需要**：正版 **Aspen Plus**（V15 实测，兼容 V11 / V12.1+ 常见节点布局），需自备许可证并先算完模型；离线导入已保存的 `.bkp`、CSV / Excel 模板或载入示例工况不需要运行 Aspen |
| Python | 3.13 及以上（仅源码运行需要；免安装版不需要） |
| 依赖 | `pywin32`、`openpyxl`、`python-docx`（源码运行执行 `pip install -r requirements.txt`）；可选 MCP 接口需另装 `requirements-mcp.txt`；前端零构建，不需要 Node |
| 会话 | **实时 COM 读取**必须在**本地真实桌面会话**中运行，并与 Aspen Plus 保持**相同的权限级别**；纯离线查看、离线导入与纯计算不要求 Aspen 会话 |
| 浏览器 | 现代浏览器（Edge / Chrome）；免安装版内置 WebView2 窗口，不依赖浏览器 |

## 快速开始

### 1. 获取与启动

| 使用方式 | 操作步骤 |
| :--- | :--- |
| **免安装版（推荐）** | 前往 [Releases](https://github.com/DonkeyHeng/Casebook/releases) 下载 `Casebook-windows-x64.zip`（体积与 SHA-256 以 Release 说明为准），解压后双击 `Casebook-Desktop.exe` 即可运行（内置 WebView2 窗口，不依赖浏览器）。 |
| **源码运行（Python 3.13+）** | 克隆源码后双击根目录 **`start.cmd`** 启动（自动检查依赖并打开窗口，关窗自动退出后台服务）。 |
| **安装排错** | 详见 **[docs/install.md](docs/install.md)**（纯文本版见 [`docs/install-text.txt`](docs/install-text.txt)）。 |

```bash
git clone https://github.com/DonkeyHeng/Casebook.git
cd Casebook
python -m pip install -r requirements.txt
python -m app.api   # 启动后自动打开应用窗口（默认 http://127.0.0.1:8000）
```

### 2. 三步上手

1. **准备数据源（二选一）**：实时读取时在 Aspen Plus 中打开模型并完成计算；离线导入时可使用已在 Aspen 中运行并另存的 `.bkp`，或整理好的 CSV / ZIP / Excel 分层模板（无需打开 Aspen）。
2. **读取或导入工况**：实时读取在左侧栏点击 **「读取当前工况」**（100 条流股约 15–40 秒）；如需一次读全流股组成或批量预读泵参数与换热物性，可先勾选下方的 **「读全部流股组成」** / **「读泵和换热详细数据」** 再点读取。离线导入在左侧栏「读取当前工况」下方点击 **「离线解析 bkp 文件」**，选择文件（或填本机绝对路径）→ 核对预览 → **「确认导入」**。注意 `.apw` 工程文件需先在 Aspen 中「另存为」`.bkp`。
3. **查阅与导出**：切换查看流股、设备、流程图、选型计算或衡算报告，右上角一键导出 Excel / Word / AI 包；列表与详情中的来源徽标可区分 Aspen COM 实时读取与离线文件导入。
   > *提示：管路与换热器选型所需的常用参数表已**随项目内置**（`datasets/`），无需任何导入即可直接计算；需要补充特种材料或企业标准时，再到首页「标准表」导入自定义 CSV（详见 FAQ 第 3 条）。模板列名与打包格式见 [安装说明 §5.2](docs/install.md#52-离线导入工况文件)。*

## 样本数据

内置一份已脱敏的全流程工况快照（主收敛块已收敛、部分塔带非致命相稳定性告警，整体判定为 `warning`；121 条流股、77 个模块、214 条连接、401 条塔板记录、6 台泵、18 个组分及 2178 条流股组成，详情见 [`samples/README.md`](samples/README.md)）：

- **免安装版**：在空库首页点击 **「载入示例工况(无需 Aspen)」**（或运行 `Casebook-Desktop.exe --sample`）。若已有工况，按钮会替换当前库并先把原库备份为 `cases.db.bak`。
- **源码运行**：同样可在首页点击示例按钮或运行 `python -m app.api --sample`（先备份 `data/cases.db`）。

仓库不带 `data/cases.db`（本地库不入库），首次打开是空库、首页提示「还没有工况」是正常现象。

## 数据存在哪里

- 工况快照在本地 `data/cases.db`（SQLite），不上传、不外传；备份与目录清单见 [`data/README.md`](data/README.md)
- 本机配置在 `data/config/`（工段边界 `sections.json`、管道等级表 `piping-classes.json`）
- 导入的标准表在 `data/preview/std/` 与 `data/preview/hx-std/`；`data/`、`model/`、`standards/` 均写入 `.gitignore`，不入库
- 离线导入的来源文件路径/名称、SHA-256 指纹、导入告警与缺失项记录也只保存在本机工况库中，用于追溯来源，不上传
- 原始值与原始单位保留在导出物里；读不到的字段留空并在「单位诊断」里计数

## 文档

| 文档 | 内容 |
| --- | --- |
| [`docs/install.md`](docs/install.md) | 安装与试用说明：装 Python 与依赖、启动、接自己的 Aspen（含两个随读勾选项与泵/换热 Word 导出）、没有 Aspen 怎么先看界面、数据备份与升级、常见问题 |
| [`docs/balance-report.md`](docs/balance-report.md) | 衡算报告使用说明：报告结构、工段边界怎么确认、哪些数字不能当真 |
| [`docs/README.md`](docs/README.md) | 文档总索引：使用指南与计算口径 / 架构设计与开发归档两张表 |
| [管路册](docs/casebook-pipe-calc-manual.docx) / [泵册](docs/casebook-pump-calc-manual.docx) / [换热册](docs/casebook-hx-calc-manual.docx) | 三册计算说明书：选型口径、公式与算例，应用内可直接导出 |
| [`app/README.md`](app/README.md) | 代码分层与模块说明 |
| [`docs/conventions.md`](docs/conventions.md) | 文件命名、目录归属、README 与提交信息规范 |
| [`docs/api.md`](docs/api.md) | 本地 HTTP 接口参考（全部 79 条路由与请求体约定） |

## 项目结构

<details>
<summary><strong>展开查看项目目录结构与常用命令行工具</strong></summary>

```text
Casebook/
├── start.cmd            # Windows 一键启动脚本
├── requirements.txt     # Python 依赖清单
├── requirements-mcp.txt # 可选 MCP 接口依赖锁文件(mcp==2.4.1 全传递依赖)
├── pyproject.toml       # ruff lint/format 与 pytest 统一配置
├── package.json         # 仅声明 "type": "module",供 Node 20+ 原生装载前端 ESM(零 npm 依赖)
├── app/                 # 核心源码：aspen(COM)、store(SQLite,db 子包)、design(计算)、export(导出)、services(服务层)、mcp、api、web、cli
├── tests/               # pytest 回归用例集
├── tools/               # 自测入口、历史回算、界面巡检、脱敏扫描、字段探针与打包脚本
├── docs/                # 技术文档与三册计算说明书
├── samples/             # 离线演示用脱敏示例工况库(已收敛、含告警)
├── datasets/            # 内置工程参数表（仅数值）与来源清单
└── data/ / model/ / standards/  # [本地目录，不入库] 工况库、个人模型与自备国标
```

| 命令 | 用途 |
| :--- | :--- |
| `python -m app.cli --list` / `--read` / `--cases` / `--show N` | 命令行列出模型、读取工况与查看明细 |
| `python -m app.mcp.server [--db path]` / `Casebook-Desktop.exe --mcp` | 启动本地 MCP stdio 服务供 AI 宿主接入（配置见 `docs/install.md` §10） |
| `python -m tools.selftest [--db data/cases.db]` | 离线自测统一入口（优先经 pytest 跑全部用例；`--db` 在临时副本上做库一致性只读检查） |
| `python -m pytest tests/ -q` | pytest 回归测试入口（支持按域或 `-k` 筛选） |
| `python -m tools.repair_cases [--apply]` | 规则升级后离线回算历史工况（默认 dry-run） |
| `python -m tools.balance_report --case N` / `make_pipe_schedule --case N` | 命令行导出物能衡算报告 / 管道选型一览表 |
| `python -m tools.check_public_safe` / `node tools/check_render.mjs` | 提交前脱敏扫描 / 前端渲染回归检查 |
| `python -m tools.build_exe` / `python -m tools.make_release` | 打包桌面版与生成发布归档 |

</details>

各目录都有独立 README，第一次看代码建议从 [`app/README.md`](app/README.md) 开始。

## 常见问题 (FAQ)

<details>
<summary><strong>1. 点击「读取当前工况」（实时 COM 读取）提示无法连接到 Aspen？</strong></summary>

依次排查：① Aspen Plus 已打开目标模型（`.apw`/`.bkp`）；② 运行在本地真实桌面会话（非受限远程/沙箱）；③ Casebook 与 Aspen Plus 权限级别一致（同为普通用户或同为管理员）。可运行 `python tools/probe_aspen.py` 排查 COM 状态。
</details>

<details>
<summary><strong>2. 为什么流股组成需要点击后才加载？</strong></summary>

单条流股组成需 54 次 COM 调用，默认采用「按需读取 + 本地缓存」（首次约 264 ms）。如需导出含各组分质量流量的《物料衡算报告》，请在读取前勾选 **「读全部流股组成」**，或趁 Aspen 未关闭时运行 `python tools/fill_composition.py` 补齐。

泵的详细参数与换热器四端物性默认按需读取/复用缓存；若需一次批量预读，可在点「读取当前工况」前勾选下方的 **「读泵和换热详细数据」**（手填的 $p_v$ 不会被覆盖，已缓存齐全的换热物性直接复用）。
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
- **有效 $\text{NPSH}_a$ 与泵进口压力口径**：默认 `flange`（泵口法兰基准）取进口流股压力水头加入口速度头，进口压力已在泵入口，不再重复扣吸入管段；切换 `surface`（上游液面基准）时需另填上游液面压力 `p_surface_bar`（绝压 bar），由液面压力扣吸入位差与管损。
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

<details>
<summary><strong>7. 「检查更新」检查的是 Release 更新还是源码更新？</strong></summary>

检查的是 **GitHub Releases 最新正式版（Release tag）**，不是 `main` 分支的最新源码提交：按钮会向 GitHub 的 `/releases/latest` 发一次 `HEAD` 请求读取重定向后的 tag，并与本地版本号比对，不下载、不自动安装。
因此只向 `main` 推送源码、而未发布新 Release 时，点「检查更新」不会提示更新；源码运行版想立即拿到最新代码可手动 `git pull`（不影响本地 `data/`），正式版安装包则到 Releases 页面下载解压覆盖（保留自己的 `data/` 目录）。
</details>

## 已知限制

- 只读工具：不修改、重算或保存 Aspen 模型，不做闭环优化，也不写回 Aspen
- 前置依赖：管路与换热器 L2 所需的标准参数表已内置（GB/T 17395-2024、GB/T 20801.1-2025、GB/T 28712.2-2023 的精简数值表），无需自备即可计算；泵 $\text{NPSH}_a$ 需模型输出 `PBUB`（或手填 $p_v$）；物料衡算各组分质量流量需读取全部流股组成
- 管路边界：最大支持 **DN1000**；真空外压失稳仅作弹性屈曲初筛（**非正式施工图校核**，超 300 ℃ 须按 GB/T 150.3 图表法重算）；沿程阻力仅算泵两侧管段，**不涉及全厂管网水力平衡**；GB 50235 试压仅覆盖地上钢 / 有色金属管道，**未覆盖埋地 / 铸铁 / 夹套管**
- 泵与实测边界：台账判定仅覆盖型号完整性、$\text{NPSH}$ 与配套电机功率核对；$\text{NPSH}_r$ 需查厂商样本手填，或由内置中联官网公开选型表 / 用户自备厂商曲线表（多点分段线性插值、样本区间外不外推；单点按窗口匹配）匹配填入；设计扬程叠加外部 $\Delta Z$ / $\Sigma hf$ 前须核实 Aspen 泵压升是否已含该部分损失；COM 采集已在 `MET` / `METCBAR` 单位集实测，`ENG` 单位集按定义推导尚未实测
- 换热器边界：L2 简捷校核覆盖管壳式单相显热及公用工程蒸汽冷凝估算（板式、空冷器与工艺侧冷凝/沸腾分段不在本期）；Heater 公用工程侧操作压力需手填或用户预设置 `p_bar`，压降或允许压降缺失时 L2 判「缺数据」不进入推荐；`pass` 仍不等于 EDR rating、流致振动或强度校核通过
- 离线导入边界：不支持直接导入 `.apw`（需先在 Aspen 中运行并另存 `.bkp`），未运行的纯输入 `.bkp` 会被拒绝；`.bkp` 离线解析暂不提取逐板组成、换热器 L1 物性缓存等部分字段，未识别的标准状态体积流量单位留空并记入单位缺口；CSV / Excel 模板的收敛状态由填写者声明，未经 Aspen COM 复核
- 软件运行于 Windows 10 / 11；只有实时 COM 读取要求本地真实桌面会话并连接 Aspen Plus，纯离线查看、离线导入与纯计算不要求 Aspen 会话
- 内置示例与参数表仅用于演示、学习与计算逻辑运行，不能替代官方标准与工程师校核

## 版本演进

**当前最新版本：[v1.13.1](https://github.com/DonkeyHeng/Casebook/releases/tag/v1.13.1)**（完整历史变更与安装包见 [Releases](https://github.com/DonkeyHeng/Casebook/releases)）

- **v1.13.1**：修复异步读取与切换工况时的数据串写：流股组成保存、管道参数、对比与报告均绑定所属工况，切换工况时取消过期请求；退出前等待未完成的保存。统一衡算报告设备勾选与「全选」三态，修正对比摘要与零共同项提示，补充窄窗与桌面壳断点布局、表格滚动提示、管道与流程页键盘焦点及 ARIA 标签；桌面壳修复高 DPI 下窗口尺寸倍增与离屏窗口恢复，强化本地导出与 CSP，修复关闭前写入等待。完成对比、工段与泵管路取数的服务层拆分及架构约束测试，打包脚本增加版本资源与可选签名。实测 `pytest` 268 条通过、`selftest` harness 断言 2893 条且库内一致性通过、`check_render` 383 条断言通过（Python 3.15 / Node 20）。
- **v1.13.0**：完善泵与换热器选型闭环——泵选型接入中联泵业官网公开选型表（内置只读回退）与自备厂商曲线导入，新增 NPSH 余量、设计扬程水力及调节阀 / 设备压降输入，台账增加型号 / NPSH / 配套电机综合核对；换热 L2 修正压降、污垢与面积裕量判定；设备页「导出 Word」新增泵 / 换热 12 列初算简表（详情抽屉仍导出 15 列台账），台账与 Excel / Word / AI 包同源；左侧栏新增「读泵和换热详细数据」勾选项，可随主读取批量预读；组分中文名改用 Wikidata 对照表（17,661 条）并保留人工核对覆盖；桌面壳改用页面自绘顶栏。实测 `pytest` 239 条通过、`selftest` 新增 harness 断言 2677 条且库内一致性通过、`check_render` 354 条断言通过（Python 3.15）。
- **v1.12.0**：新增离线工况导入（已运行 `.bkp` 向量解析与分层 CSV / ZIP / Excel 模板，预览确认、文件哈希校验、来源徽标、缺失不补 0）、本地 stdio MCP Server（14 个工具，含宿主确认审批），并完成服务层抽象与大模块拆分、HTTP/CLI 接入服务层；同步修正快照 `utilities` 入库格式、离线换热器冷热侧回填与能流股/多级压缩机功率解析。内置示例更新为 121 流股、含 2178 条组成的收敛告警快照。实测 `pytest` 218 条通过、`selftest` 新增 harness 断言 2353 条且库内一致性通过、`check_render` 317 条断言通过（Python 3.15）。
- **v1.11.1**：换热 L2 几何初选的「判定」徽标支持悬停 / 聚焦查看判定依据——后端判定结果补充带等级、原因码与实值的 `reasons`（未通过原因 / 结论封顶 / 其它提示 / 缺失项分段），前端以气泡展示压降、面积裕度、F_T 等实值与允许值；旧缓存仅有 `notes` 时退回纯文本。实测 `pytest` 170、`selftest` 1878、`check_render` 315 全过。
- **v1.11.0**：管路与换热器选型参数表改为**仓库内置、开箱即用**——GB/T 17395-2024 表 1/表 4、GB/T 20801.1-2025 表 B.1、GB/T 28712.2-2023 换热器系列的精简数值表放入 `datasets/`（只含数值，不含原文），启动按「内置 → 用户」两级加载，导入只覆盖同名主键、不冲掉内置行；新增 `data-manifest.md`/`sources.json` 溯源与 `DISCLAIMER.md`。实测 `pytest` 170、`selftest` 1868、`check_render` 302 全过。
- **v1.10.1**：换热器公用工程侧不再一律停在缺数据——读取 `UTILITY_TYPE` 与公用工程进出口焓，显热侧 cp 由实测焓差/温差反推、λ/μ/ρ 取内置饱和水表，等温蒸汽按 Nusselt 冷凝式估膜系数（结论封顶为参考）；设备耗量按 $|Q|/|\Delta h|$ 折算，不受管网总循环量影响。旧快照无焓差时保留原缺数据兜底。实测 `pytest` 167、`selftest` 1854、`check_render` 302 全过。
- **v1.10.0**：换热器物性缺口收敛为 9 个统一码（block / warn / info）并打通 `unit_gaps` 落库，EDR 导出扩为四页签（新增 `EDR物性` 页）；管路新增 GB 50235-2010 §8.6 试压压力计算、薄壁屈服校核与 V18–V22 校验码。实测 `pytest` 166、`selftest` 1837、`check_render` 302 全过。
- **v1.9.1**：修正换热器真空侧设计外压为定值 1.0 bar 与 `-0.1` 型号编码一致性，统一说明书版本体例与文档口径。
- **v1.9.0**：补全管路强度口径——焊接管默认 $\varphi=0.85$ 与 GB/T 709 负偏差、外压弹性模量按材质与温度插值（V16）、液柱静压项、手动设计压力与焊接检测提示（V17）。

## 参与贡献

欢迎提交 Issue 或 Pull Request。开发前请阅读 [`.github/CONTRIBUTING.md`](.github/CONTRIBUTING.md) 与 [`docs/conventions.md`](docs/conventions.md)；改动后请确保闸门全绿（`ruff check .`、`ruff format --check .`、`pytest`、`python -m tools.selftest`、`node tools/check_render.mjs`，再跑 `python -m tools.check_public_safe`），**严禁提交任何 `.apw`/`.bkp` 模型、国标原文或 `data/` 目录**。安全漏洞请通过 [`.github/SECURITY.md`](.github/SECURITY.md) 私密反馈。

- **联系作者**：QQ `2655972249` / 微信 `User_DonkeyHeng`（技术问题优先走 GitHub Issue）

## 许可证

本项目采用 [Apache License 2.0](LICENSE) 许可，可自由使用、修改与再分发，条件是保留版权与许可声明（全文见 [`LICENSE`](LICENSE)）。

## 致谢

- 摩尔守恒自检（v1.7.1）的判据思路借鉴自 [kingsAir/cad-pfd-drafting](https://github.com/kingsAir/cad-pfd-drafting)（仅借鉴判据，未使用代码）；同时感谢公开分享 Aspen 自动化与节点路径经验的开发者们。
- Aspen Plus 及其相关名称是 Aspen Technology, Inc. 的商标；本项目与该公司无关联，也不包含其任何软件。

## 成本

- 本工具免费，采用 Apache License 2.0；没有云端服务，也不产生任何使用费用
- **实时连接 Aspen 读取**需要自备 **Aspen Plus 许可证**并在本机跑好模型；离线查看已存工况、导入 CSV / Excel 模板、载入内置示例均不需要运行 Aspen（离线 `.bkp` 文件本身需事先在 Aspen 中运行并另存）
