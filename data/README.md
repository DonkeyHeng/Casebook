# data/ — 本地数据（工况库、配置与缓存）

> **面向使用者**：前半部分只讲怎么备份、怎么重置、哪些能删，不需要读代码；表结构与调试命令收在文末「开发者与维护说明」。

这个目录只在当前机器上存在：除本 README 外全部不入库（见根目录 `.gitignore`）。第一次运行后自动生成。
换电脑、重装或升级之前，先看下面的备份清单；磁盘紧张时，按「可以放心删除」一节清理。

## 需要备份的两样东西

| 内容 | 是什么 | 丢失的后果 |
| --- | --- | --- |
| `cases.db` | 全部历史工况：流股、设备、塔板剖面、连接关系、管路与泵的选型记录、换热器设计与选型记录、导入的厂商泵曲线库、工况来源信息 | 历史工况、泵台账与已导入的厂商曲线库丢失，只能重新导入或读取 |
| `config/` | 本机配置：`sections.json`（衡算报告确认过的工段边界，含真实位号）、`piping-classes.json`（管道页「等级表」保存的规则） | 回到默认：工段按设备名自动推草稿，管道等级表为空 |

- **备份**：先停止 Casebook（关闭桌面窗口，或停掉源码模式的服务），把 `cases.db` 与 `config/` 整个复制到别处即可。`cases.db` 是单文件库，没有额外的日志文件。
- **重置**：停止 Casebook 后删掉 `cases.db`，下次点「读取当前工况」会自动建新库；删掉 `config/` 则回到默认配置。
- **换机器**：把 `cases.db` 与 `config/` 复制到新机器的同名位置，历史工况仍可查看与导出；要接着读新工况，需在新机器上打开对应的 `.apw`。

## 导入过的标准表也要备份

在首页「标准表」导入的 CSV 不在 `cases.db` 里，而是写在本目录的 `preview/` 下（管路 3 张、换热 2 张）。
备份时把 `preview/std/`（管路）与 `preview/hx-std/`（换热）一并复制；丢了也不必重建数据 ——
重新在首页「标准表」导入同一批 CSV 即可恢复，内置的常用数值始终可用。
用户导入的厂商曲线写入 `cases.db` 的曲线库表，随上面的 `cases.db` 备份一起带走；未导入过时程序直接只读回退 `datasets/pump/` 里的内置中联官网表（不写入 `cases.db`），点「清空曲线库」后写入停用标记、不再自动回退。

## 可以放心删除的缓存与临时文件

下面这些都能自动重建，或者只是留档，清理磁盘、排查问题时可随时删除，不影响工况库与配置：

| 文件 / 目录 | 是什么 |
| --- | --- |
| `exports/` | 桌面版里导出的 Excel / Word / zip，导出后会自动打开；删了重新导出即可 |
| `webview/` | 桌面窗口的 WebView2 缓存（页面、着色器、站点数据等本机生成物） |
| `desktop.log` | 桌面版启动 / 运行日志；窗口闪退时先看这里 |
| `server.log` / `stop.log` | 源码模式的运行日志 |
| `window.json` | 窗口大小与位置记忆，下次启动自动重建 |
| `preview/` 下的截图与页图 | 界面验证截图、标准 PDF 页图与解析文本等中间产物（**不含** `preview/std/`、`preview/hx-std/`） |
| `preview/build/`、`preview/dist/` 里的中间产物 | 打包中间产物（`build/`）、打包前的解压态目录与旧版本 zip；留最新一版的 `Casebook-<版本>.zip` 与 `Casebook-windows-x64.zip` 即可，历史版本可随时从 GitHub Releases 重新下载（仍**不要删** `preview/std/`、`preview/hx-std/`） |

## 和 `samples/` 的关系

`samples/` 里有一份脱敏后的公开样本（已收敛、部分塔带非致命告警，含全部流股组成，判定为 `warning`），是全仓库唯一入库的 `.db`。
想在不连 Aspen、也不污染本地库的情况下看界面：桌面版首页点 **「载入示例工况（无需 Aspen）」**，
原库会先备份成 `cases.db.bak`。详见 [`samples/README.md`](../samples/README.md)。

---

## 开发者与维护说明

### 目录清单（含打包与开发产物）

| 路径 | 说明 |
| --- | --- |
| `cases.db` | SQLite 工况库（共 17 张业务表，以 `app/store/db/schema.py` 的 `CREATE TABLE` 为准）。主表 `cases` / `streams` / `stream_components` / `components` / `component_cas` / `blocks` / `column_stages` / `connections`；管路与泵 `pipe_run`（两侧管段 L / Σζ / 人工 DN，带版本号）、`pipe_setting`（管道页参数）、`pump_selection`（选型台账与 NPSH 基准/液面压力/调节阀及设备压降输入）、`pump_design`（旧版兼容）、`pump_catalog_meta` 与 `pump_catalog_point`（全局一份的厂商曲线库元信息与离散点，单事务整体替换）；换热器 `hx_design`（设计输入，含 `utility_p_op_bar`）、`hx_selection`（选型台账）、`hx_props`（按需读取并缓存的四端流股物性）。`cases` 另含 `model_hash`（模型内容 sha256，老库补列为 NULL 时退回文件名键）与来源列 `source_kind` / `source_json`（见下） |
| `config/` | `sections.json`（工段边界，含真实位号）与 `piping-classes.json`（管道等级表，导入后才有） |
| `preview/std/docx/*.csv` | 老位置的三张管路标准表 CSV；没有版本指针时从这里读取（**丢了要重新录入**，见 [`docs/pipe-standards-index.md`](../docs/pipe-standards-index.md)） |
| `preview/std/versions/<时间戳>/` + `preview/std/current.txt` | 新导入走版本化目录：每次导入一整套 CSV，`current.txt` 指向当前生效版本，避免新旧表混用 |
| `preview/hx-std/docx/*.csv`、`preview/hx-std/versions/<时间戳>/` + `preview/hx-std/active.txt` | 换热器两张标准表，结构与管路一致，指针文件名为 `active.txt` |
| `preview/` 其它内容 | 界面验证截图（`ui-check/`）、标准 PDF 页图与解析文本、附录解析结果 ✅ 可再生 |
| `preview/build/` | PyInstaller 中间产物（`tools/build_exe.py` 生成） ✅ 可删，下次打包重建 |
| `preview/dist/` | 发布产物：`Casebook-<版本>.zip` 与 `Casebook-windows-x64.zip` 由 `tools/make_release.py` 生成（打包前先由 `tools/build_exe.py --desktop --onedir` 生成 `preview/dist/Casebook-Desktop/`）；`Casebook.exe` 是 `build_exe.py` 默认单文件模式的产物，不属于当前标准 Release 资产 ✅ 旧包与中间产物可删，留最新一版两个 zip 即可，历史版本在 GitHub Releases |
| `probe_topology.txt` | 拓扑 / 焓值探测报告（`tools/probe_topology.bat` 生成） ✅ 可再生 |
| `server.pid` | 服务启动时写的进程号（`tools/stop.py`、`tools/server_state.py` 用它判断与停服务） ✅ 停服务后即删 |

### `cases.source_kind` / `source_json` 与存储层代码位置

- 存储层位于 `app/store/db/` 子包：`schema.py`（建表、`init_schema` 自动 `ALTER TABLE` 补列与 `open_db`）、
  `writer.py`（`save_case` 单事务写入）、`queries.py`（流股 / 设备 / 连接等查询）、`components.py` /
  `pumps.py` / `lines.py` / `heat.py`（各领域读写）；公共接口全部由包门面 `app/store/db/__init__.py`
  统一导出，外部 `from app.store import db; db.xxx(...)` 用法不变。旧库打开时会自动补齐新表与新列，无需手工迁移。
- `source_kind`：`TEXT NOT NULL DEFAULT 'aspen_com'`，取值与 `app/provenance.py` 的 `SourceKind` 一致——
  `aspen_com`（Aspen COM 实时读取）/ `aspen_bkp`（离线 `.bkp` 导入）/ `csv_template` / `xlsx_template`（分层 CSV/ZIP 与 Excel 模板导入）。
  老库补列后默认 `'aspen_com'`。
- `source_json`：`SourceInfo` 序列化后的 JSON（对应字段 `origin`（来源路径或描述）、`sha256`（来源文件内容哈希，可空）、
  `imported_at`（导入时间，UTC ISO 字符串）、`parser_version`、`warnings` 与 `gaps`（告警与物理缺项清单）、
  `extra`（JSON 安全附加信息，如模板 `notes` 与拓扑指纹 `topology_hash`））；老库或旧记录无 `source_json` 时，
  `CaseService` 来源查询按 `source_kind` 回填兼容（见 `app/services/cases.py`）。

### 回算历史工况

改了判定 / 单位 / 焓平衡口径之后，不需要回 Aspen 重读：

```bash
python -m tools.repair_cases --apply
```

跑之前先复制一份 `cases.db`（`--apply` 会直接写库）。
