"""测试自动发现与无 pytest 降级计划的自检。

正常环境下 `tools.selftest` 直接调用 pytest 跑全量测试;这里的用例保证降级计划
不会把参数化/fixture 用例冒充成已执行,也不会漏掉后来新增的测试文件。
"""

from __future__ import annotations

from tests._harness import check, check_eq
from tests._suite import (
    SUPPORTED_FALLBACK_PARAMS,
    discover_specs,
    fallback_plan,
    verify_coverage,
)


def test_suite_coverage() -> None:
    """所有顶层 test_* 函数都进入自动发现;降级跳过项明确标注参数原因。"""
    problems = verify_coverage()
    check("用例发现:与 AST 顶层定义一致", not problems, ";".join(problems[:3]))
    specs = discover_specs()
    runnable, skipped = fallback_plan(specs)
    check_eq("用例发现:运行与跳过两组无交集", len(runnable) + len(skipped), len(specs))
    for s in runnable:
        check(
            f"用例发现:降级可执行函数参数受支持({s.qualname})",
            all(p in SUPPORTED_FALLBACK_PARAMS for p in s.required_params),
        )
    skipped_names = {s.qualname for s in skipped}
    check(
        "用例发现:参数化更新检查用例在无 pytest 时明确列入跳过",
        any(q.startswith("tests.test_update_check.") for q in skipped_names),
        f"实际跳过 {len(skipped)} 个",
    )
    runnable_names = {s.qualname for s in runnable}
    check(
        "用例发现:test_paths.py 不再被手工白名单漏掉",
        "tests.test_paths.test_data_dir_override" in runnable_names,
    )
