"""测试函数的自动发现与无 pytest 降级计划。

正常开发/CI 环境装了 pytest,`tools.selftest` 直接调用 pytest 跑全量用例;
无 pytest 的降级模式只跑参数为空或仅需 `tmp_path` 的顶层零 fixture 函数,
其余参数化/fixture 用例在 `UNSUPPORTED_SPECS` 中显式列出并向用户报告,绝不静默漏跑。
"""

from __future__ import annotations

import ast
import importlib
import inspect
from pathlib import Path
from types import FunctionType
from typing import NamedTuple

SUPPORTED_FALLBACK_PARAMS = frozenset({"tmp_path"})


class CaseSpec(NamedTuple):
    label: str
    fn: FunctionType
    qualname: str
    required_params: tuple[str, ...]


def _label_of(fn: FunctionType, fallback: str) -> str:
    doc = inspect.getdoc(fn) or ""
    first = next((line.strip() for line in doc.splitlines() if line.strip()), "")
    return first or fallback


def discover_specs() -> list[CaseSpec]:
    """按文件名与源码行序发现所有顶层 `test_*` 函数并记录其必填参数。"""
    here = Path(__file__).resolve().parent
    specs: list[CaseSpec] = []
    seen: set[str] = set()
    for path in sorted(here.glob("test_*.py")):
        if path.name == "test_suite.py":
            continue  # 元测试反向 import _suite,由 verify_coverage 与 pytest 各自检查
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        module = importlib.import_module(f"tests.{path.stem}")
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef) or not node.name.startswith("test_"):
                continue
            qualname = f"{module.__name__}.{node.name}"
            if qualname in seen:
                raise RuntimeError(f"重复测试函数:{qualname}")
            seen.add(qualname)
            fn = getattr(module, node.name, None)
            if not inspect.isfunction(fn):
                raise RuntimeError(f"顶层 test_* 名字不是函数:{qualname}")
            params = inspect.signature(fn).parameters.values()
            required = tuple(
                p.name
                for p in params
                if p.default is inspect.Parameter.empty
                and p.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
            )
            specs.append(CaseSpec(_label_of(fn, node.name), fn, qualname, required))
    return specs


def fallback_plan(specs: list[CaseSpec]) -> tuple[list[CaseSpec], list[CaseSpec]]:
    """把测试分成「无 pytest 可执行」与「需 pytest fixture/参数化支持」两组。"""
    runnable: list[CaseSpec] = []
    unsupported: list[CaseSpec] = []
    for spec in specs:
        if all(p in SUPPORTED_FALLBACK_PARAMS for p in spec.required_params):
            runnable.append(spec)
        else:
            unsupported.append(spec)
    return runnable, unsupported


SPECS: list[CaseSpec] = discover_specs()
CASES: list[tuple[str, FunctionType]] = [(s.label, s.fn) for s in fallback_plan(SPECS)[0]]
UNSUPPORTED_SPECS: list[CaseSpec] = fallback_plan(SPECS)[1]


def verify_coverage() -> list[str]:
    """核对自动发现与 AST 顶层 `test_*` 定义一一对应、无重复函数。"""
    problems: list[str] = []
    specs = discover_specs()
    expected: list[str] = []
    here = Path(__file__).resolve().parent
    for path in sorted(here.glob("test_*.py")):
        if path.name == "test_suite.py":
            continue  # 元测试反向 import _suite,由 verify_coverage 与 pytest 各自检查
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
                expected.append(f"tests.{path.stem}.{node.name}")
    actual = [s.qualname for s in specs]
    for q in sorted(set(expected) - set(actual)):
        problems.append(f"AST 中的用例未被发现:{q}")
    for q in sorted(set(actual) - set(expected)):
        problems.append(f"发现了非本目录 AST 顶层的用例:{q}")
    if len(actual) != len(set(actual)):
        problems.append("自动发现中存在重复 qualname")
    fns = [s.fn for s in specs]
    if len(fns) != len({id(f) for f in fns}):
        problems.append("不同名字指向了同一个函数对象")
    return problems
