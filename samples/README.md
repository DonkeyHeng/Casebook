# samples/ — 公开样本数据

> **面向使用者**：前半部分只讲怎么一键载入、能看到什么，不需要读代码；报错码、库表与换库命令收在文末「开发者与维护说明」。

一份真实但**失败**的 Aspen 工况快照，给没有 Aspen、或不想先读自己模型的人体验界面。
它是全仓库**唯一入库存档的 `.db`**（`.gitignore` 中 `*.db` 唯独放行 `samples/*.db`）。

## 一键体验（无需 Aspen）

1. 打开 Casebook（桌面版双击 `Casebook-Desktop.exe`；源码版双击根目录 `start.cmd`）。
2. 首页提示「还没有工况」时，点 **「载入示例工况（无需 Aspen）」**。
3. 弹窗确认后，示例装进本地库：原库自动备份为 `cases.db.bak`，界面自动切到这份工况。
   已有自建工况时请点「取消」—— 载入会覆盖当前工况库（改动仍可从备份取回）。

入口在首页空态，与左侧栏的「读取当前工况」是两回事：一个装内置示例，一个连 Aspen 读模型。

## 能看到什么

- 判定横幅、报错波及范围、流程图、塔剖面、流股组成，全程**不连 Aspen**
- 设备页的「泵」页签在这份数据上是满的（7 台泵，扬程 / 流量 / 效率 / 轴功率 / 压升 / 密度都有值），
  可以离线看泵参数卡与选型入口；饱和蒸气压 p_v 取进口流股泡点压力，7 台都取到了
- 规模与真实工况相当：121 流股 / 77 模块 / 214 条连接 / 401 条塔板级记录

## 目录里还有什么

| 文件 | 内容 |
| --- | --- |
| `case-23-error.db` | 示例工况库（唯一入库的 `.db`），判定为 `error`、未收敛 |
| `piping-classes.example.json` | 管路选型的**管道等级表示例**（流股名前缀 + 介质代号 → 材质 / 腐蚀裕量）。复制到 `data/config/piping-classes.json` 生效 |
| `sections.example.json` | 衡算报告的**工段（界区）边界示例**（按工况 id：进界流股 / 出界流股 / 设备归堆）。复制到 `data/config/sections.json` 生效；不填则按设备名自动推草稿 |
| `pipe-standards-template/` | 管路标准表 CSV 的**格式模板**：三份文件各只有表头与 2 行虚构数值，不含任何真实国标数据。用来对照列名填写，导入时会被校验识别并拒绝。详见该目录的 `README.md` |
| `hx-standards-template/` | 换热器标准表 CSV 的**格式模板**：表头与 2 行虚构示例，示例里的 `area_m2 = 999` 是故意写错的。详见该目录的 `README.md` |

## 注意

- 数据来自项目作者自己的 Aspen 模型，仅用于演示与自测，**不能作为工程设计依据**。
- 对比页需要两个工况，这份只有一个。试用对比需再读一个工况，或换另一份库。

---

## 开发者与维护说明

### 这份库为什么是「有错误的数据」

它本身就是异常工况，用来在**不连 Aspen** 的情况下核对判定逻辑：

- `CVSTAT=1`（收敛块出错）
- T0202 报错：`COLUMN DRIES UP OR COLUMN FLOWS VIOLATE BUILT-IN LIMITS`
- T0205 报错：`COMPONENT BALANCE EQUATIONS FAILED TO CONVERGE.`
- T0201 / T0206 告警

库内也带 `pipe_run` / `pipe_setting` / `pump_selection` 表，可离线试两侧管段与选型台账；
组成共 2178 条（18 组分 × 121 流股，组分字典带 CAS）。

### 源码版换库

```bat
copy data\cases.db data\cases.local.db
copy samples\case-23-error.db data\cases.db
python -m app.api          # 打开 http://127.0.0.1:8000
```

命令行等价入口为 `Casebook-Desktop.exe --sample`。

### 脱敏与边界

- 快照里的运行用户名已替换为 `user`，模型路径只留文件名，不含本机信息；模型内容哈希已清空（示例是可移植快照）。
- 模型本体 `.bkp` **不在**仓库里（见 `.gitignore`），这里只有读数。
- 塔 / 反应器在焓平衡里显示「不校验」，这是规则预期（见 [`app/aspen/balance.py`](../app/aspen/balance.py)）。
- 许可：与本项目一致，采用 [Apache License 2.0](../LICENSE)。
