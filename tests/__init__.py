"""Casebook 的回归用例集(pytest 与离线自测共用)。

跑法:

    python -m pytest tests/ -q

`tools/selftest.py` 是同一批用例的薄入口:装有 pytest 时经 pytest 运行全量用例,
未装 pytest 时降级执行零 fixture 用例并明确列出跳过项:

    python -m tools.selftest [--db data/cases.db]
"""
