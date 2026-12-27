# 内置参数表清单（DATA MANIFEST）

> **面向使用者与维护者**：使用者可用它核对内置数值的来源与覆盖规则；维护者改表后需同步本文件的行数与哈希。

本目录只保存**二次提取后的结构化数值**，用于程序计算。不含国家标准条文原文、前言、
附录说明文字、扫描页或矢量图。每个文件对应的标准编号、表号与列名如下。

| 文件 | 参数类别 | 依据标准 | 表号 | 行数 | 主键 |
| --- | --- | --- | --- | ---: | --- |
| `pipe/t1-17395-table1.csv` | 无缝钢管外径 × 壁厚系列（普通/碳钢） | GB/T 17395-2024 | 表 1 | 2,942 | `D_mm, S_mm` |
| `pipe/t4-17395-table4.csv` | 不锈钢管外径 × 壁厚系列 | GB/T 17395-2024 | 表 4 | 2,341 | `D_mm, S_mm` |
| `pipe/t3-20801-tableB1.csv` | 材料许用应力（31 个温度档，40–900 ℃）与常温力学性能 | GB/T 20801.1-2025 | 表 B.1 | 211 | `标准, 牌号` |
| `hx/hx-28712-2.csv` | 换热器标准系列（DN / 管径 / 管心距 / 管程 / 管长 / 管数 / 面积） | GB/T 28712.2-2023 | 表 5（φ19）、表 7（φ25） | 192 | `DN, tube_od_mm, tube_pitch_mm, tube_passes, tube_length_mm` |
| `hx/hx-pass-combinations.csv` | 壳程 / 管程组合与 F 修正位 | GB/T 28712.2-2023 | §8.2 组合表 | 4 | `shell_passes, tube_passes` |
| `names/cas-zh-names.csv` | 组分中文名（CAS 号 → 中文名） | Wikidata（CC0） | P231 + 中文标签 | 17,661 | `cas` |
| `pump/zhonglian-pumps.csv` | 水泵选型性能点表（公开官网数据） | 长沙中联泵业官网水泵选型页（非国标） | 公开产品列表接口导出 | 9,011 | 型号 + 转速（程序清洗分组） |

## `pump/zhonglian-pumps.csv` 说明与哈希

- 文件为 2026-12-27 从长沙中联泵业官网 `https://www.cipump.com/sbxx.html` 公开列表直接下载的原始 12 列 CSV（UTF-8 带 BOM），未手工改值。
- 12 列：`产品类型, 产品型号, 流量 (M³/h), 流量 (L/s), 扬程 (m), 转速 (r/min), 轴功率 (kw), 电机功率 (kw), 效率 (%), 汽蚀余量 (m), 产品系列, 详情链接`。
- 解析清洗规则见 `app/design/pump_catalog.py`：原始 9,011 行中清洗得 7,221 组、8,918 个入库点，跳过/合并 93 行。
- SHA-256：`842cfa31e9cd407a7ebf2ec0d6c97392d9cfd14077866d5e1f75ed746a052dc1`。

## 列口径

- `pipe/t1`：`表号, PDF页, 系列, D_mm, S_mm, kg_per_m`。
  `kg_per_m` 是按 `m = 0.02466·S·(D−S)` 反算的派生值，用于校核录入，不是标准原表列。
- `pipe/t4`：`表号, PDF页, 系列, D_mm, S_mm`。
- `pipe/t3`：`标准, 牌号, 尺寸范围, 母材类别, 最低使用温度(曲线号), 最高使用温度(℃),
  Rm(MPa), ReL/Rp0.2(MPa), PDF印刷页, 备注, 许用应力_40 … 许用应力_900`。
  `备注` 列只有脚注代号与括注温度（如 `脚注 d,i；括注 (593℃)`），是数值的适用条件，
  不是条文原文。
- `hx/hx-28712-2`：`DN, shell_id_mm, shell_od_mm, tube_od_mm, tube_wall_mm,
  tube_length_mm, tube_pitch_mm, tube_passes, tube_count, area_m2, arrangement,
  pn_bar, standard, page, note`。`area_m2` 照标准「计算换热面积 A1」列录入。
- `hx/hx-pass-combinations`：`shell_passes, tube_passes, need_f_correction, allowed, note`，
  共 4 行（1/1、1/2、1/4、2/4；双壳程标为暂不支持）。
- `names/cas-zh-names`：`cas, zh_name, wikidata_qid`。CAS 校验位合法且含汉字的
  Wikidata 中文标签，繁体已用 OpenCC 转简体；同一 CAS 多条目时取跨语言链接最多的主条目。
  生成脚本 `tools/build_component_names.py`；人工核对名（`app/component_names.py` 的
  `CURATED_CN_BY_CAS`）运行时覆盖本表。

## 来源与取舍

- 仅保留计算需要的客观数值与编号；原文的适用范围叙述、材料说明、脚注正文均未收录。
- 表 B.1 只取本项目选型用到的温度档（40–900 ℃，共 31 档）与牌号集合；缺档留空，
  读取端按缺值处理，不补 0。
- 原始 PDF 与转录中间件（`*.txt`、`*.png`、`*.docx`、`*.xlsx`）不入库，仍由
  `.gitignore` 的 `*.pdf`、`standards/*`、`data/preview/` 挡住。

## 覆盖与合并

内置表是**第一级默认值**；`data/preview/std/…` 与 `data/preview/hx-std/…` 是**第二级
用户覆盖**。主键相同的行由用户表覆盖，主键不同的行追加。详见 [`README.md`](README.md)。

## 版本

当前清单对应 Casebook v1.12.x 的内置数据版本 `2026-12-27`。改表后同步更新本文件的
行数与 [`sources.json`](sources.json)。

数据与工程免责声明见仓库根目录 [`DISCLAIMER.md`](../DISCLAIMER.md)。
