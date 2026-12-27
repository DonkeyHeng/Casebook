# datasets/ — 内置工程参数表

> **面向使用者**：前半部分只讲内置了哪些表、想补表时怎么在界面导入，不需要读代码；加载路径、主键与文件名契约收在文末「开发者与维护说明」。

**程序已内置常用国标数值，开箱即用，无需手工导入。** 管道页与换热器 L2 选型在装好软件后
第一次打开就能直接算，不需要先去凑标准表。

本目录放的是随仓库与安装包分发的**内置对照表**（CSV）：管道与换热器选型计算用的
纯数值参数表，以及流股组成页显示组分中文名用的 CAS → 中文名对照表。
不含国家标准原文、条文说明、扫描页、矢量图或原版 PDF —— 这些仍只放在本机 `standards/`
（`standards/*` 与 `*.pdf` 已被 `.gitignore` 挡住）。每个文件的来源标号、表号与列名见
[`data-manifest.md`](data-manifest.md) 与 [`sources.json`](sources.json)。

## 内置了哪些表

| 用途 | 依据 / 来源 | 覆盖内容 |
| --- | --- | --- |
| 管路外径 × 壁厚 | GB/T 17395-2024 表 1 / 表 4 | 普通钢管与不锈钢管的常用规格组合 |
| 管路材料许用应力 | GB/T 20801.1-2025 表 B.1 | 常用牌号、31 个温度档（40–900 ℃） |
| 换热器标准系列 | GB/T 28712.2-2023 表 5 / 表 7 | DN / 管径 / 管心距 / 管程 / 管长 / 管数 / 面积 |
| 组分中文名 | Wikidata（CC0） | 约 1.76 万条 CAS 号 → 中文名，用于流股组成页显示 |
| 泵选型列表（官网公开数据） | 长沙中联泵业官网「水泵选型」页 `https://www.cipump.com/sbxx.html` | 原始 9,011 行，清洗后 7,221 组型号规格、8,918 个性能点；用于泵选型库开箱自带 |

具体行数与主键见 [`data-manifest.md`](data-manifest.md)。

泵选型列表来自中联泵业官网公开发布的产品参数，产品数据版权归原厂商所有；仅作选型参考，正式采购与终版设计以厂家最新样本与确认曲线为准。本机未导入自定义选型表时程序自动使用这份内置表（只读回退，不写本地库）；在泵面板手动导入自定义表会替换它，点「清空曲线库」则停用内置回退且不会自动恢复。

## 想补充冷门牌号或企业标准

不用改本目录，按下面四步在界面里导入即可：

1. 打开首页，点「标准表」卡片上的 **「导入 / 更新」**。
2. 在弹窗里按需点 **「下载 CSV 模板」**（只有表头与虚构示例值），照列名填好自己的数据；
   也可以点 **「复制填写提示词」**，交给支持读图的 AI 按标准表格抄成 CSV。
3. 回到弹窗，在对应文件行点 **「选文件」** 选中 CSV。
4. 点 **「导入并立即生效」**；导入后管道页与换热器页自动重算，无需重启。

管路标准表 3 张、换热器标准表 2 张，各自独立导入。合并规则：**内置表先加载，本机表后加载；
主键相同的行由本机表覆盖，主键不同的行追加**。所以导入一份只含 3 个牌号的表，
不会把内置的上百个牌号冲掉。

## 能不能删

**不能。** 删掉后管道页与换热 L2 会退回「缺表」状态（不会以 0 强行计算），流股组成页
也只剩 Aspen 原名可看，新用户开箱即用的能力就没有了。只想清掉自己导入的表，删
`data/preview/std/` 与 `data/preview/hx-std/` 两个目录即可，内置数值不受影响；
`datasets/` 本身不要动。其中 `pump/zhonglian-pumps.csv` 若被删除，只会取消泵面板默认自带的中联官网选型列表（仍可手工导入 CSV/XLSX），不影响管道与换热器选型计算。

## 组分中文名表

`names/cas-zh-names.csv` 是 CAS 号 → 中文名的对照表（约 1.76 万条），数据来自
[Wikidata](https://www.wikidata.org/) 的化学物质条目（P231 CAS 属性 + 中文标签，
CC0 公有领域），由 `tools/build_component_names.py` 生成。页面显示组分名时按 CAS
查这张表；常用的、叫法有讲究的组分（如 7647-01-0 写作「氯化氢」而不是「盐酸」）
另在 `app/component_names.py` 的人工核对表里覆盖，同 CAS 以人工表为准。
表里查不到时页面只显示 Aspen 原名，不编造中文名。

## 合规边界

这里的数值仅用于工程计算逻辑运行与学习交流，不含任何标准原文文本、扫描页或版权图表；`pump/` 下为厂家公开发布的产品参数数据，版权归原厂商所有；
不能替代现行有效的官方正版标准。详见仓库根目录 [`DISCLAIMER.md`](../DISCLAIMER.md)。

---

## 开发者与维护说明

### 加载入口

程序启动时自动读这里，**不需要任何手工导入**：

- `app/design/pipe/data.py` 读 `datasets/pipe/`
- `app/design/heat/standards.py` 读 `datasets/hx/`
- `app/store/db/pump_catalog.py` 在未写入用户选型库时，只读回退 `datasets/pump/zhonglian-pumps.csv`（清空时写 `pump_catalog_meta.source_kind = builtin_cleared` 标记阻止回退）
- `app/component_names.py` 读 `datasets/names/`（没有 `app.*` 内部依赖，只用标准库读 CSV）

用户补充的表写到本机目录，不改这里：

| 计算 | 用户覆盖目录 | 说明 |
| --- | --- | --- |
| 管路 | `data/preview/std/docx/` 或 `data/preview/std/versions/<时间戳>/` | 页面「标准表 › 导入」写的就是这里 |
| 换热器 | `data/preview/hx-std/docx/` 或 `data/preview/hx-std/versions/<时间戳>/` | 同上，指针文件为 `active.txt` |

各表主键：

- `t1` / `t4`：`(D_mm, S_mm)`
- `t3`：`(标准, 牌号)`
- `hx-28712-2`：`(DN, tube_od_mm, tube_pitch_mm, tube_passes, tube_length_mm)`
- `hx-pass-combinations`：`(shell_passes, tube_passes)`

### 文件名是导入契约

`pipe/` 与 `hx/` 下的文件名**不要改**，即使不符合 [`docs/conventions.md`](../docs/conventions.md) 的命名规则：

- `t3-20801-tableB1.csv` 的 `tableB1` 是驼峰，`hx-28712-2.csv` 用 `-2` 而不是标准的 `28712.2`，
  都按原样保留。这两个名字同时写在导入提示词（`app/design/pipe/prompt.py`、
  `app/design/heat/prompt.py`）与加载逻辑（`app/design/pipe/data.py`、
  `app/design/heat/standards.py`）里，用户按提示词整理的文件、已导入的版本目录都按名字匹配。
- 改名会让已有导入静默失效，也会让按旧提示词整理的文件对不上。新增文件另起名字，按 kebab-case 即可。

### 维护

- 改数值：直接改 CSV，保持表头与主键列不变。
- 重新从原始标准转录：用 [`../tools/std_transcribe/`](../tools/std_transcribe/) 里的可选脚本，
  或在页面里下载 CSV 模板后照列名整理。
- 改完跑 `python -m tools.selftest` 与 `python -m pytest tests/ -q`，再更新
  `data-manifest.md` 与 `sources.json` 的行数、哈希。
