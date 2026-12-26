"""回归自测统一入口 —— 不需要 Aspen、不需要网络。

    python -m tools.selftest                  # 跑全部测试(有 pytest 时经 pytest 运行)
    python -m tools.selftest --db samples/case-23-error.db --db-only  # CI 用:只核对覆盖与库副本
    python -m tools.selftest --db data/cases.db   # 再加库内结论一致性只读检查
    python -m tools.selftest -v               # 详细输出

为什么统一走 pytest
-------------------
旧版自测手工维护 `CASES` 与 14 个测试模块名,曾漏掉后来新增的 `test_paths.py`
以及整份 `test_update_check.py`(17 个 pytest 参数化/fixture 用例),自测仍报绿灯。
现在开发环境/CI 装有 pytest 时直接以编程方式调 pytest;裸 Python 无 pytest 时才
降级跑零 fixture 用例,并明确列出跳过项。`--db` 检查在临时副本上执行,不改原库。
"""

from __future__ import annotations

import argparse
import importlib.util
import shutil
import tempfile
from pathlib import Path


def run_db_check(db_path: str) -> bool:
    """在原库的临时副本上跑库内一致性检查;找不到库返回 False 而非静默跳过。"""
    from tests._harness import FAILED, check
    from tests.test_store import check_db

    before_failed = len(FAILED)
    source = Path(db_path)
    if not source.is_file():
        check(f"库文件存在:{db_path}", False, "文件不存在")
        return False
    tmp_dir = Path(tempfile.mkdtemp(prefix="casebook-dbcheck-"))
    try:
        copy_path = tmp_dir / "check.db"
        shutil.copyfile(source, copy_path)
        check_db(str(copy_path))
    except AssertionError as exc:
        print(f"  ✗ {exc}")
    except Exception as exc:  # noqa: BLE001 —— 自测入口须汇总后返回非零
        check(f"库内一致性检查完成:{db_path}", False, f"{type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return len(FAILED) == before_failed


def _run_fallback(verbose: bool = False) -> bool:
    """无 pytest 环境的显式降级运行;返回是否通过,并打印所有跳过用例。"""
    import shutil
    import tempfile

    from tests._harness import FAILED, PASSED, SKIPPED
    from tests._suite import discover_specs, fallback_plan

    specs = discover_specs()
    runnable, unsupported = fallback_plan(specs)
    print("Casebook 自测(无 pytest 降级模式;完整回归请安装 requirements-dev.txt)")
    for spec in runnable:
        tmp_dir = Path(tempfile.mkdtemp(prefix="casebook-fallback-"))
        try:
            kwargs = {p: tmp_dir for p in spec.required_params if p == "tmp_path"}
            spec.fn(**kwargs)
        except AssertionError as exc:
            print(f"  ✗ {spec.qualname}: {exc}")
        except Exception as exc:  # noqa: BLE001 —— 降级运行也要继续跑完其余用例
            from tests._harness import FAILED as _failed

            _failed.append((f"{spec.qualname} 异常中断", f"{type(exc).__name__}: {exc}"))
            print(f"  ✗ {spec.qualname} 异常中断:{type(exc).__name__}: {exc}")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    print()
    if unsupported:
        print(f"⚠ 降级模式跳过 {len(unsupported)} 个依赖 pytest fixture/参数化的测试函数:")
        for s in unsupported:
            print(f"  - {s.qualname}({', '.join(s.required_params)})")
    if FAILED:
        print(f"✗ {len(FAILED)} 条断言不通过:")
        for label, detail in FAILED:
            print(f"  - {label} {detail}")
        return False
    suffix = f",跳过 {len(SKIPPED)} 条" if SKIPPED else ""
    print(f"✓ 降级模式已执行函数全部通过:{len(PASSED)} 条断言{suffix}(另有上述跳过函数)")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Casebook 回归自测统一入口")
    parser.add_argument("--db", default="", help="额外检查这个工况库(原库只读,检查在临时副本进行)")
    parser.add_argument(
        "--db-only",
        action="store_true",
        help="配合 --db:跳过 pytest/降级用例执行,只做用例发现完整性核对与库临时副本一致性检查",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="详细测试输出")
    args = parser.parse_args(argv)
    if args.db_only and not args.db:
        parser.error("--db-only 需配合 --db <库文件> 使用")

    from tests._suite import verify_coverage

    problems = verify_coverage()
    if problems:
        print("测试发现与 tests/ 对不上:")
        for item in problems:
            print(f"  - {item}")
        return 1

    if args.db_only:
        db_ok = run_db_check(args.db)
        print(
            "自测覆盖完整性核对通过;"
            + ("库内一致性检查通过(临时副本)" if db_ok else "库内一致性检查未通过")
        )
        return 0 if db_ok else 1

    ok: bool
    if importlib.util.find_spec("pytest") is not None:
        import pytest

        from tests._harness import PASSED

        before = len(PASSED)
        print("Casebook 自测(pytest 全量)")
        pytest_argv = ["tests/", "-q"] + (["-v"] if args.verbose else [])
        rc = pytest.main(pytest_argv)
        harness_delta = len(PASSED) - before
        db_ok = run_db_check(args.db) if args.db else True
        ok = rc == 0 and db_ok
        print(
            f"pytest 退出码 {rc};harness 断言新增 {harness_delta} 条"
            + (";库内一致性通过" if args.db and db_ok else "")
        )
    else:
        ok = _run_fallback(verbose=args.verbose)
        if args.db:
            ok = run_db_check(args.db) and ok

    return 0 if ok else 1


if __name__ == "__main__":
    import sys

    sys.exit(main())
