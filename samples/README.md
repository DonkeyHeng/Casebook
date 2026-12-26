# samples/ — 公开样本数据

> **面向使用者**：前半部分只讲怎么一键载入、能看到什么，不需要读代码；报错码、库表与换库命令收在文末「开发者与维护说明」。

一份真实的全流程 Aspen 工况快照（主收敛块已收敛、部分塔带非致命相稳定性告警，判定为 `warning`），给没有 Aspen、或不想先读自己模型的人体验界面。
它是全仓库**唯一入库存档的 `.db`**（`.gitignore` 中 `*.db` 唯独放行 `samples/*.db`）。

## 一键体验（无需 Aspen）

1. 打开 Casebook（桌面版双击 `Casebook-Desktop.exe`；源码版双击根目录 `start.cmd`）。
2. 首页提示「还没有工况」时，点 **「载入示例工况（无需 Aspen）」**。
3. 弹窗确认后，示例装进本地库：原库自动备份为 `cases.db.bak`，界面自动切到这份工况。
   已有自建工况时请点「取消」—— 载入会覆盖当前工况库（改动仍可从备份取回）。

入口在首页空态，与左侧栏的「读取当前工况」是两回事：一个装内置示例，一个连 Aspen 读模型。

## 能看到什么

- 判定横幅（含告警提示）、流程图、塔剖面、流股组成，全程**不连 Aspen**
- 设备页的「泵」页签含 6 台泵（扬程 / 流量 / 效率 / 轴功率 / 压升 / 密度都有值），可离线看泵参数卡与选型入口；
  模型已配置流股物性组，6 台泵的饱和蒸气压 p_v 均取到了
- 规模与真实工况相当：121 流股 / 77 模块 / 214 条连接 / 401 条塔板级记录

## 目录里还有什么

| 文件 | 内容 |
| --- | --- |
| `case-23-error.db` | 示例工况库（唯一入库的 `.db`），判定为 `warning`（已收敛、含告警）；文件名为沿用历史路径 |
| `piping-classes.example.json` | 管路选型的**管道等级表示例**（流股名前缀 + 介质代号 → 材质 / 腐蚀裕量）。复制到 `data/config/piping-classes.json` 生效 |
| `sections.example.json` | 衡算报告的**工段（界区）边界示例**（按工况 id：进界流股 / 出界流股 / 设备归堆）。复制到 `data/config/sections.json` 生效；不填则按设备名自动推草稿 |
| `pipe-standards-template/` | 管路标准表 CSV 的**格式模板**：三份文件各只有表头与 2 行虚构数值，不含任何真实国标数据。用来对照列名填写，导入时会被校验识别并拒绝。详见该目录的 `README.md` |
| `hx-standards-template/` | 换热器标准表 CSV 的**格式模板**：表头与 2 行虚构示例，示例里的 `area_m2 = 999` 是故意写错的。详见该目录的 `README.md` |

## 注意

- 数据来自项目作者自己的 Aspen 模型，仅用于演示与自测，**不能作为工程设计依据**。
- 对比页需要两个工况，这份只有一个。试用对比需再读一个工况，或换另一份库。

---

## 开发者与维护说明

### 这份示例库的状态与历史

- 2026-12-26 起，内置示例更新为当前已收敛但含告警的全流程快照（`CVSTAT=0`、`severity=warning`，部分塔存在非致命相稳定性告警），用 `tools/build_sample.py --from-db ... --case N` 从本地已读工况复制并脱敏，工况 `id` 固定为 `23`，文件名沿用 `case-23-error.db` 以兼容 CI、打包与文档路径。
- 早期版本曾是 `CVSTAT=1` 的未收敛报错快照；若自测需要用例核对报错波及范围，应自行构造夹具或指定自己的异常库，不再依赖本样本一定报错。
- 从已读工况复制时只带核心快照表（`cases` / `components` / `streams` / `blocks` / `connections` / `stream_components` / `column_stages`），不带走本机人工选型台账与管段设置表（相关表保持空表结构）；组成共 2178 条（18 组分 × 121 流股，组分字典带 CAS）。

### 源码版换库

```bat
copy data\cases.db data\cases.local.db
copy samples\case-23-error.db data\cases.db
python -m app.api          # 打开 http://127.0.0.1:8000
```

命令行等价入口为 `Casebook-Desktop.exe --sample`。

### 脱敏与边界

- 快照里的运行用户名已替换为 `user`，`model_path` 与 `source_json.origin` 只留文件名，不含本机目录信息；模型内容哈希与来源 `sha256` 已清空（示例是可移植快照）。
- 模型本体 `.bkp` **不在**仓库里（见 `.gitignore`），这里只有读数。
- 塔 / 反应器在焓平衡里显示「不校验」，这是规则预期（见 [`app/aspen/balance.py`](../app/aspen/balance.py)）。
- 许可：与本项目一致，采用 [Apache License 2.0](../LICENSE)。
