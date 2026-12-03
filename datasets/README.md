# datasets/ — 内置工程参数表

**放什么**：管道与换热器选型计算要用的**纯数值**参数表（CSV），随仓库与安装包分发。

**不放什么**：国家标准原文、条文说明、扫描页、矢量图、原版 PDF。这些仍只放在本机
`standards/`（`standards/*` 与 `*.pdf` 已被 `.gitignore` 挡住）。每个文件的来源标号、
表号与列名见 [`DATA_MANIFEST.md`](DATA_MANIFEST.md) 与 [`sources.json`](sources.json)。

## 怎么用

程序启动时自动读这里，**不需要任何手工导入**：

- `app/design/pipe/data.py` 读 `datasets/pipe/`
- `app/design/heat/standards.py` 读 `datasets/hx/`

用户想补充特种材料或企业标准时，不用改这里，把同结构的 CSV 放进本机目录即可：

| 计算 | 用户覆盖目录 | 说明 |
| --- | --- | --- |
| 管路 | `data/preview/std/docx/` 或 `data/preview/std/versions/<时间戳>/` | 页面「标准表 › 导入」写的就是这里 |
| 换热器 | `data/preview/hx-std/docx/` 或 `data/preview/hx-std/versions/<时间戳>/` | 同上 |

合并规则：**内置表先加载，本机表后加载；主键相同的行由本机表覆盖，主键不同的行追加**。
所以导入一份只含 3 个牌号的表，不会把内置的 106 个牌号冲掉。

各表主键：

- `t1/t4`：`(D_mm, S_mm)`
- `t3`：`(标准, 牌号)`
- `hx-28712-2`：`(DN, tube_od_mm, tube_pitch_mm, tube_passes, tube_length_mm)`
- `hx-pass-combinations`：`(shell_passes, tube_passes)`

## 能不能删

**不能。** 删掉后管道页与换热 L2 会退回“缺表”状态（不会拿 0 硬算），新用户开箱即用
的能力也就没有了。只想清空自己的导入记录，删 `data/preview/` 下对应目录即可，不要动这里。

## 维护

- 改数值：直接改 CSV，保持表头与主键列不变。
- 重新从原始标准转录：用 [`../tools/standards/`](../tools/standards/) 里的可选脚本，
  或在页面里下载 CSV 模板后照列名整理。
- 改完跑 `python -m tools.selftest` 与 `python -m pytest tests/ -q`，再更新
  `DATA_MANIFEST.md` 的行数。

## 合规边界

这里的数值仅用于工程计算逻辑运行与学习交流，不含任何标准原文文本或受版权保护的图表；
不能替代现行有效的官方正版标准。详见仓库根目录 [`DISCLAIMER.md`](../DISCLAIMER.md)。
