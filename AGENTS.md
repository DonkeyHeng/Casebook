# Casebook — 协作约定

本文件写给在本仓库工作的开发者与 AI 助手。动手改代码前,先读
[`docs/conventions.md`](docs/conventions.md) 第 1 节的命名规则、第 5 节的界面文案 / 代码注释准则与检查清单。

## 1. 改代码的硬约束

- 静态文件(HTML / JS / CSS)改完刷新即生效;**Python 改了必须重启服务**
  (`pythonw -m app.api --port 8000`,或双击 `start.cmd`)。
- **提交前跑完五道闸门,一条不过就别提交**。`.github/workflows/ci.yml` 的强制检查项就是
  下面五条,本地漏跑哪一条,CI 就在那一格红:

  | # | 闸门 | 命令 |
  | --- | --- | --- |
  | 1 | 静态检查 | `ruff check .` |
  | 2 | 格式 | `ruff format --check .` |
  | 3 | 自测与库检查(不需要 Aspen) | `python -m tools.selftest --db samples/case-23-error.db --db-only` |
  | 4 | 用例 | `python -m pytest tests/ -q` |
  | 5 | 前端渲染回归 | `node tools/check_render.mjs` |

  装了开发依赖的话:`py -m pip install -r requirements-dev.txt`。
  公开或发版前另加两项自查(不算闸门,但不跑等于没查):`python -m tools.check_public_safe --all`,
  以及第 4 节那条 `git grep` 扫他人数据。
- 动了**判定 / 单位 / 焓平衡**口径,必须先跑回归自测,再回算历史工况:

  ```bash
  python -m tools.selftest --db data/cases.db
  python -m tools.repair_cases --apply
  ```

  判定规则写在 `app/aspen/reader_convergence.py` 的 `judge()`(由 `app/aspen/reader.py` 导出)与测试开头,改之前先读。
  自测网不需要 Aspen;`tools/selftest.py` 有 pytest 时经 pytest 跑全量 `tests/`,
  `--db` 在原库的临时副本上做一致性检查不改原库,CI 加 `--db-only` 跳过重跑 pytest(用例由紧随其后的 pytest 跑一遍);
  本机单独跑 `python -m tools.selftest` 仍是全量自测,无 pytest 时才降级跑零 fixture 用例并打印跳过清单。
- 加 HTTP 接口:**在 `app/api/routes/__init__.py` 的路由表里加一行 + 对应域加一个
  方法**,不要在 `do_GET` / `do_POST` 里加分支。`selftest` 的 `test_routes()` 会逐条
  核对表里的处理函数存在、并把每条只读 GET 实跑一遍。
- 改了读取层读的**节点路径**(`aspen/reader_fields.py` 路径常量与 `aspen/reader_*.py`
  下钻顺序、叶子层数)→ 用 `python tools/dump_fixture.py --case <名字>` 重采 `tools/fixtures/` 的节点树夹具,
  再跑 `python -m tools.selftest` 必须全绿。夹具能拦住"路径拼错 / 版本少一层"这类
  静默变空;格式与脱敏约定见 `tools/fixtures/README.md`。
- `app/aspen/` 只读 Aspen,不调用 Run / Reinit / Save,不要引入写模型的代码路径。
- **依赖方向是单向的**:`aspen → values`、`design → values`、`store → design`、
  `export → design/store`、`services → aspen / store / design / export / provenance`、
  `api / cli / mcp → services`。入口层可按 `tests/test_architecture.py` 的白名单直达下层数据包
  (历史直连保留现状);新增业务逻辑(尤其写操作)应下沉到 `services`,不反向依赖 `api` / `http.server`。
  `app/values.py`、`app/component_names.py` 与 `app/provenance.py` 是与层无关的中性层;`services` 与
  `mcp` 都不得 import `api` / `http.server`,`aspen` 不得依赖 `store / design / services`
  (`tests/test_architecture.py` 用 AST 守护)。
- `design/` 不直接读库、不写库:`design/pump_line_context.py` 的泵管路取数经 `app/store/pump_line.py`
  的 `PumpLineStore` 端口注入,`app/store/__init__.py` 导入时绑定;不要在该模块里加 SQL 或 store import。
- 新增工况来源:实现 `app/services/sources.py` 的 `CaseSourceAdapter` 并注册到 `SourceRegistry`;
  快照用 `normalize_snapshot` 归一,物理缺项写 `None` 并记 `SourceInfo.gaps` / `warnings`,**绝不补 0**;
  入库统一走 `CaseService.save_bundle` / `save_snapshot`(单事务回滚),来源写 `cases.source_kind` 与 `cases.source_json`。
- 副作用审批(写库、覆盖配置、Aspen 实时读取等):共用服务层 `app/services/confirmation.py` 的
  `ActionAuthorizer`;`ApprovalGrant` 只在进程内传递,绝不作为接口返回值或 JSON 令牌交给模型。
- 版本号唯一来源是 `app/version.py` 的 `__version__`,`tools/make_release.py` 从它取值;
  发版只改这一处,再同步 git tag 与 README「版本演进」。
- `pyproject.toml` 里豁免的规则是有原因的(函数内 import、魔法值、函数长度与参数数、全局变量、
  `contextlib.suppress`),别当"忘了修"又加回来。
- 前端是原生 ES Module:相对路径按模块自身解析(`views/x.js` 里要写 `"../lib/core.js"`);
  根 `package.json` 的 `"type": "module"` 仅供 Node 20+ 按原生 ESM 装载 `.js`(零 npm 依赖)。
  `app.js` 导出 `init()` 且受 `globalThis.__CASEBOOK_NO_AUTO_INIT__` 开关控制。
  `tools/check_render.mjs` 从 `app.js` 自动发现 import 图(无需手工清单),保留 vm 行为断言,
  另做全量静态 import 检查与子进程原生 `import()` 冒烟,新增模块无需改脚本清单。
- 夹具的三条硬约束(真机踩出来的):`\Data\Streams` / `Blocks` 根目录**不能深挖**,
  否则整棵子树会拖到进程被杀;采集白名单在 `dump_fixture.py` 的 `STREAM_OUTPUT_KEEP` /
  `BLOCK_OUTPUT_KEEP` / `BLOCK_INPUT_KEEP`,reader 读新字段要同步扩;匿名化后根目录 kids
  必须收敛到确实采到的节点,否则会读出一堆空记录。`meta.truncated` 为 true 的夹具是残缺的,
  不要接进用例。

## 2. 数字纪律

- 结论里的数字必须来自**实测**,注明样本规模;没验证就写「未验证」。
- 不要把估算当实测写进文档或提交信息。

## 3. 文件命名与文档规范(必须遵守)

新建 / 改名任何文件、目录、文档之前,先过 [`docs/conventions.md`](docs/conventions.md) 第 5 节检查清单。摘要:

- **路径全 ASCII**:目录小写 kebab-case、脚本 snake_case、数据 / 样本小写连字符;中文只进内容,不进路径。
- 放对位置:代码 `app/`、脚本 `tools/`、文档 `docs/`(并进 `docs/README.md` 索引)、样本 `samples/`、标准 `standards/`。
- 根 README 只写给外部使用者看:固定结构(定位、徽章、醒目说明、解决什么问题、功能、环境、快速开始、样本、数据、文档、结构、FAQ、限制、版本演进、贡献、许可、致谢、成本);**不写**内部待办、开发过程与工具环境细节。
- 每个顶层目录都要有 README,写清「放什么、能不能删、怎么用」。
- 提交信息用 `type(scope): 中文摘要`(feat / fix / docs / refactor / chore / style),大改动带正文;不带 `P0` / `P1` 编号。
- **提交信息是给外部使用者看的**:这个库是公开的,摘要一行说清"改了什么",不写内部过程、不写"教训"、不提对话与当天安排;
  正文只写"为什么改、影响范围",一般 1–3 行,能省就省。需要写内部背景的,写进 `docs/_internal/`,不要写进提交信息。
- 改路径要同步:根 README 目录树、文档引用、脚本默认路径、`.gitignore`、文档互链,最后 grep 确认无残留。

### 3.1 文档受众分层(README 与 docs)

读者分两类:**普通软件用户**(下载桌面版或跑程序做设计,不改代码)与**开发者 / AI 维护者**。
所有 README 与 docs 按这条线写,细则见 [`docs/conventions.md`](docs/conventions.md) §2.2、§2.3:

- **用户段在前**:放什么、怎么用、能不能删、怎么备份。操作写**界面路径**
  (如「首页 › 标准表 › 导入 / 更新」),不写 Python 模块路径、SQLite 表名、pytest 命令、
  PyInstaller 中间产物、开发踩坑。
- **开发者段在文末**:用 `---` 分隔,标题固定 `## 开发者与维护说明`;表结构、脚本清单、
  打包产物、调试命令放这里。原技术内容**只搬家不删**。
- **纯开发者目录**(源码 / 测试 / 维护脚本)标题下加固定提示块:
  `> **面向开发者**：本目录为源码/测试/维护脚本，普通软件使用者无需阅读或修改此处内容。`
- **单篇文档**首段加 `> **面向使用者**…` 或 `> **面向开发者**…` 提示块,并指向
  [`docs/README.md`](docs/README.md) 对应那张表;三册计算说明书例外(正文直接导出 Word)。
- `docs/README.md` 固定两张表:使用指南与计算口径 / 架构设计与开发归档。

## 4. 数据与安全

- 模型、标准 PDF 原文、本地工况库、日志、截图**一律不入库**(已写入 `.gitignore`;
  `model/` 下只放行 `README.md` 与 `model/full/README.md`)。
- 样本必须脱敏后入库:`run_user` → `user`、`model_path` → 相对路径,不留本地绝对路径与个人信息。
- **不提交他人数据**:他人的模型、他人读数、他人作品的分析结果都不进仓库。
  同样适用于 `tools/fixtures/` 的节点树夹具 —— 夹具保留真实读数(温度、流量、焓、
  热负荷、组分),改名只去掉位号,数字仍是别人的工艺信息。采集脚本只对本机自己的
  模型用;拿到别人的 `.bkp` 想看结构,只做口头结论,不落盘、不入库。
- 提交前自查:
  ```bash
  python -m tools.check_public_safe --all          # 路径 / 密钥 / 隐私 / 内网
  git grep -nE "参考附录|参考附表|参考作品|比赛|参赛|大学|学院|\.bkp 的名字"  # 他人数据
  ```
  `check_public_safe` **只管路径与密钥,扫不出"别人的数据"** —— 文档里别写他人模型的
  文件名、行数统计、流速/壁厚取值、校名或队名。这类内容只留在 `docs/_internal/`(gitignore)。
- **发布节奏**:一个功能完整做完、并由维护者本地测试通过后,才 commit / push;不要每步都推。
  Release 资产与安装说明同步更新后再发。


## 5. 动手前先看别人怎么做过

遇到新功能、新算法、没做过的集成,先调研现成实现再动手:

1. 用 `web_search` 加 `site:github.com` 定位候选仓库。
2. 读它的 README 与核心源码,再决定是用、改造还是自己写。
3. 在 PR / 提交正文里补一句「参考了什么 / 为什么不用」。
