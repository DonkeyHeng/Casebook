# 贡献指南

> **面向开发者**：本文写给准备改代码或提 PR 的人，普通软件使用者无需阅读。

欢迎 issue 与 pull request。本项目是个人维护的本地工具,合并节奏不一定快,但每条都会看。

动手前请先读:

1. [`AGENTS.md`](../AGENTS.md) —— 改代码的硬约束与命名规范(摘要版)
2. [`docs/conventions.md`](../docs/conventions.md) —— 文件命名、文档与提交信息的完整规范
3. [`app/README.md`](../app/README.md) —— 代码分层

## 环境

```bash
git clone https://github.com/DonkeyHeng/Casebook.git
cd Casebook
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt   # 开发与自测依赖:ruff / pytest / pyinstaller
```

- Windows 10 / 11,**Aspen Plus V15**(需自备正版许可证;只在实际连 Aspen 读数时需要)
- Python **3.13+**(运行与 CI 最低 3.13;维护者本机实测 3.15)
- 只有实际连 Aspen 读数时才需要 Aspen;跑测试、看界面用样本库即可

## 没有 Aspen 也能跑

仓库自带一份失败工况样本,直接灌进本地库就能看到完整界面:

```bash
cp samples/case-23-error.db data/cases.db
python -m app.api          # 打开 http://127.0.0.1:8000
```

## 提交前必须跑的自测

五道闸门与 CI(`.github/workflows/ci.yml`)一一对应,全部不需要 Aspen:

```bash
ruff check .                                                      # 1 静态检查(配置在 pyproject.toml)
ruff format --check .                                             # 2 格式检查
python -m tools.selftest --db samples/case-23-error.db --db-only  # 3 用例发现完整性 + 样本库临时副本一致性
python -m pytest tests/ -q                                        # 4 全量离线用例
node tools/check_render.mjs                                       # 5 前端渲染回归(自动发现 import 图)
```

**改了判定规则 / 单位换算 / 焓平衡口径,必须让这五条全绿**;判定唯一入口是
`app/aspen/reader_convergence.py` 的 `judge()`(由门面 `app/aspen/reader.py` 导出),改之前先读。
口径改动后另按 `AGENTS.md` 在库副本上回算历史工况。

`tests/` 下 `test_*.py` 的顶层 `test_*` 函数由 `tests/_suite.py` 按 AST 自动发现,新增用例无需手工登记清单。
`tools/selftest.py` 有 pytest 时经 pytest 跑**同一批全量用例**,另加发现完整性核对与可选 `--db` 库一致性检查;
`--db` 永远在**原库的临时副本**上运行,不改原库;`--db-only` 跳过重复 pytest(供 CI 与第 4 道配合)。
只有无 pytest 时才降级执行零 fixture / 仅 `tmp_path` 子集并打印跳过清单,不要把降级运行当作全量通过。
公开提交前另跑 `python -m tools.check_public_safe --all` 脱敏自查。

## 代码约定

- 静态前端(HTML / JS / CSS)零构建,直接改文件;**Python 改了要重启服务**
- 注释与文档用中文,路径全 ASCII(目录 kebab-case、脚本 snake_case)
- 不引入需要构建的前端工具链(Node / 打包器) —— 这是本项目的刻意取舍

## 提交信息

```
type(scope): 中文摘要
```

`type` 取 `feat` / `fix` / `docs` / `refactor` / `chore` / `style`。
摘要 ≤ 50 字,不带 `P0` / `P1` 编号;大改动在正文写清动机与影响范围。

## 请勿提交

以下内容已在 `.gitignore` 中,但提交前仍建议自查一遍:

- Aspen 模型与运行文件(`.apw` / `.bkp` / `.ads` / `.his` …)
- 标准规范 PDF 原文
- 本地工况库(`*.db`)、日志、截图
- 本机绝对路径(Windows 用户目录、Linux 家目录)与任何个人信息
- **他人的模型、他人读数、他人作品的分析结果**

样本数据必须脱敏后才能入库:`run_user` 写成 `user`,`model_path` 用相对路径。

## PR 检查清单

- [ ] 五道闸门全绿:`ruff check .`、`ruff format --check .`、`selftest --db samples/case-23-error.db --db-only`、`pytest tests/ -q`、`node tools/check_render.mjs`
- [ ] 改过口径或库结构时,另跑 `python -m tools.selftest --db samples/case-23-error.db`(或指定本地库,只在临时副本检查)确认库一致性
- [ ] `python -m tools.check_public_safe --all` 无高危项(密钥 / 隐私 / 本机路径 / 内网)
- [ ] 没有新增未忽略的模型 / PDF / 数据库 / 日志
- [ ] 没有本机绝对路径与个人信息
- [ ] 改了路径的话,README 目录树、文档互链、脚本默认路径都已同步
- [ ] 提交信息符合 `type(scope): 摘要` 格式;PR 正文写明「参考了什么现成实现 / 为什么不用」
