"""用 AST 静态守卫分层依赖方向与子包无环,防重构后悄悄长回反向依赖。

守卫分两层:

* 白名单:每一层只允许 import 自己与表中列出的 app.* 根(见 `LAYER_ALLOWED_APP_ROOTS`);
* 红线:评审点名的反向/越层边单列(见 `FORBIDDEN_APP_EDGES`),失败信息更直白。

`app/design` 另单独断言不碰 store / sqlite3 / SQL,`app/store` 通过取数端口
(`app/store/pump_line.py`)向它注入实现,依赖方向仍是 store → design。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from tests._harness import check, check_eq

REPO_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = REPO_ROOT / "app"


def _module_name(path: Path) -> str:
    rel = path.relative_to(REPO_ROOT).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _imported_modules(path: Path) -> set[str]:
    current = _module_name(path)
    pkg = current if path.name == "__init__.py" else current.rpartition(".")[0]
    out: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if isinstance(node, ast.Import):
            out.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = pkg.split(".")
                if node.level > 1:
                    base = base[: -(node.level - 1)]
                prefix = ".".join(base)
                target = f"{prefix}.{node.module}" if node.module else prefix
            else:
                target = node.module or ""
            out.add(target)
            for alias in node.names:
                out.add(f"{target}.{alias.name}")
    return out


def _has_internal_edge(imports: set[str], prefix: str) -> bool:
    return any(imp == prefix or imp.startswith(prefix + ".") for imp in imports)


def _find_cycle(nodes: set[str], graph: dict[str, set[str]]) -> list[str]:
    visiting: list[str] = []
    visited: set[str] = set()

    def dfs(node: str) -> list[str] | None:
        visiting.append(node)
        for nxt in sorted(graph.get(node, ())):
            if nxt not in nodes:
                continue
            if nxt in visiting:
                return visiting[visiting.index(nxt) :] + [nxt]
            if nxt not in visited:
                found = dfs(nxt)
                if found:
                    return found
        visiting.pop()
        visited.add(node)
        return None

    for n in sorted(nodes):
        if n not in visited:
            found = dfs(n)
            if found:
                return found
    return []


# app 内顶层包/模块 → 分层名。中性层(provenance/values/component_names)与基础
# 设施(paths/version)不在下列白名单的主体里,由 `_NEUTRAL_ROOTS` 统一放行。
_LAYER_ROOTS = {
    "api": "api",
    "cli": "cli",
    "mcp": "mcp",
    "desktop": "desktop",
    "winframe": "winframe",
    "services": "services",
    "aspen": "aspen",
    "design": "design",
    "store": "store",
    "export": "export",
}

_NEUTRAL_ROOTS = {"provenance", "values", "component_names", "paths", "version"}

# 分层允许边(每个值都是 `app.<root>` 的 root 集合),与 AGENTS.md / app/README.md /
# docs/heat-exchanger-selection-plan.md §4.1 同步:
#   aspen → values;design → values;store → design;export → design/store;
#   services → aspen/store/design/export/provenance;api/cli/mcp → services。
# 中性层与基础设施各层可依赖;入口层(api/cli/mcp)可直达下层数据包。
LAYER_ALLOWED_APP_ROOTS: dict[str, set[str]] = {
    "aspen": {"aspen"} | _NEUTRAL_ROOTS,
    "design": {"design"} | _NEUTRAL_ROOTS,
    "store": {"store", "design"} | _NEUTRAL_ROOTS,
    "export": {"export", "design", "store"} | _NEUTRAL_ROOTS,
    "services": {"services", "aspen", "store", "design", "export"} | _NEUTRAL_ROOTS,
    "api": {"api", "services", "aspen", "store", "design", "export"} | _NEUTRAL_ROOTS,
    "cli": {"cli", "services", "aspen", "store", "design", "export"} | _NEUTRAL_ROOTS,
    "mcp": {"mcp", "services", "aspen", "store", "design", "export"} | _NEUTRAL_ROOTS,
    "desktop": {"desktop", "winframe", "api", "mcp"} | _NEUTRAL_ROOTS,
    "winframe": {"winframe"} | _NEUTRAL_ROOTS,
}

# 下层被上层反向依赖的红线:评审点名 design→store、store→api/aspen/services、
# export→services/aspen、services→api、api/cli→mcp 等一律不许。
FORBIDDEN_APP_EDGES: dict[str, set[str]] = {
    "aspen": {"store", "design", "services", "export", "api", "cli", "mcp", "desktop"},
    "design": {"store", "aspen", "services", "export", "api", "cli", "mcp", "desktop"},
    "store": {"aspen", "services", "export", "api", "cli", "mcp", "desktop"},
    "export": {"aspen", "services", "api", "cli", "mcp", "desktop"},
    "services": {"api", "cli", "mcp", "desktop"},
    "api": {"mcp", "desktop", "cli"},
    "cli": {"mcp", "desktop", "api"},
    "mcp": {"api", "cli", "desktop"},
    "desktop": {"services", "aspen", "store", "design", "export"},
    "winframe": {"api", "cli", "mcp", "services", "aspen", "store", "design", "export", "desktop"},
}


def _layer_of(module: str) -> str | None:
    parts = module.split(".")
    if len(parts) < 2 or parts[0] != "app":
        return None
    layer = _LAYER_ROOTS.get(parts[1])
    return layer if layer in LAYER_ALLOWED_APP_ROOTS else None


def _app_root(imported: str) -> str | None:
    """`app.store.db` → `store`;非 app.* 返回 None。"""
    if not imported.startswith("app."):
        return None
    parts = imported.split(".")
    return parts[1] if len(parts) > 1 and parts[1] else None


_SQL_CALLS = {"execute", "executemany", "executescript"}
_SQL_START = re.compile(
    r"^\s*(SELECT|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|CREATE\s+(TABLE|INDEX)|PRAGMA)\b",
    re.IGNORECASE,
)


def _sql_usage(path: Path) -> list[str]:
    """design 层内执行 SQL 或出现 SQL 字面量的位置。"""
    found: list[str] = []
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = (
                func.attr
                if isinstance(func, ast.Attribute)
                else func.id
                if isinstance(func, ast.Name)
                else ""
            )
            if name in _SQL_CALLS:
                found.append(f"调用 .{name}() (L{node.lineno})")
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and _SQL_START.search(node.value)
        ):
            found.append(f"SQL 字面量 (L{node.lineno})")
    return found


def test_layer_dependency_allowlist() -> None:
    allow_bad: list[str] = []
    banned_bad: list[str] = []
    for path in sorted(APP_DIR.rglob("*.py")):
        mod = _module_name(path)
        layer = _layer_of(mod)
        if layer is None:
            continue
        allowed = LAYER_ALLOWED_APP_ROOTS[layer]
        banned = FORBIDDEN_APP_EDGES.get(layer, set())
        for imp in sorted(_imported_modules(path)):
            root = _app_root(imp)
            if root is None:
                continue
            if root not in allowed:
                allow_bad.append(f"{mod} ({layer}) -> {imp}")
            if root in banned:
                banned_bad.append(f"{mod} ({layer}) -> {imp}")
    check_eq("架构白名单: 每层只依赖允许的下层/中性层", sorted(set(allow_bad)), [])
    check_eq(
        "分层红线: 下层不反向依赖上层(design 不碰 store;store/export/api/cli 不越层)",
        sorted(set(banned_bad)),
        [],
    )


def test_documented_layer_directions() -> None:
    """文档写明的正向允许边:store→design、export→design/store、api/cli→services。"""
    check("store 允许依赖 design(store → design)", "design" in LAYER_ALLOWED_APP_ROOTS["store"])
    check(
        "export 允许依赖 design 与 store(export → design/store)",
        {"design", "store"} <= LAYER_ALLOWED_APP_ROOTS["export"],
    )
    check("api 允许依赖 services(api → services)", "services" in LAYER_ALLOWED_APP_ROOTS["api"])
    check("cli 允许依赖 services(cli → services)", "services" in LAYER_ALLOWED_APP_ROOTS["cli"])
    check(
        "services 不反向依赖入口层",
        {"api", "cli", "mcp"} <= FORBIDDEN_APP_EDGES["services"],
    )


def test_design_layer_does_not_touch_store_or_sql() -> None:
    """design 是纯计算层:不 import store / sqlite3,不执行 SQL,也不写 SQL 字面量。"""
    store_imports: list[str] = []
    sqlite_imports: list[str] = []
    sql_usage: list[str] = []
    for path in sorted((APP_DIR / "design").rglob("*.py")):
        mod = _module_name(path)
        for imp in sorted(_imported_modules(path)):
            if _app_root(imp) == "store":
                store_imports.append(f"{mod} -> {imp}")
            if imp == "sqlite3" or imp.startswith("sqlite3."):
                sqlite_imports.append(f"{mod} -> {imp}")
        sql_usage.extend(f"{mod}: {item}" for item in _sql_usage(path))
    check_eq("design 层不直接依赖 app.store / app.store.db", sorted(set(store_imports)), [])
    check_eq("design 层不 import sqlite3", sorted(set(sqlite_imports)), [])
    check_eq("design 层不调用 SQL 执行方法、不写 SQL 字面量", sql_usage, [])


def test_layer_dependency_rules() -> None:
    services_bad: list[str] = []
    aspen_bad: list[str] = []
    neutral_bad: list[str] = []
    for path in sorted(APP_DIR.rglob("*.py")):
        mod = _module_name(path)
        imports = _imported_modules(path)
        if mod == "app.services" or mod.startswith("app.services."):
            for banned in ("app.api", "app.web", "http.server"):
                if _has_internal_edge(imports, banned):
                    services_bad.append(f"{mod} -> {banned}")
        if mod == "app.aspen" or mod.startswith("app.aspen."):
            for banned in ("app.store", "app.design", "app.api"):
                if _has_internal_edge(imports, banned):
                    aspen_bad.append(f"{mod} -> {banned}")

    for name in ("provenance.py", "values.py", "component_names.py"):
        p = APP_DIR / name
        if p.is_file():
            bad = [imp for imp in _imported_modules(p) if imp.startswith("app.")]
            if bad:
                neutral_bad.append(f"{name} -> {bad}")

    check_eq("依赖方向: services 不反向依赖 api/web/http.server", services_bad, [])
    check_eq("依赖方向: aspen 只读层不依赖 store/design/api", aspen_bad, [])
    check_eq("依赖方向: provenance/values 等中性层不依赖业务包", neutral_bad, [])


def test_store_db_and_services_internal_dag() -> None:
    db_files = sorted((APP_DIR / "store" / "db").glob("*.py"))
    db_nodes = {_module_name(p) for p in db_files}
    db_graph = {}
    for p in db_files:
        imps = _imported_modules(p)
        db_graph[_module_name(p)] = {i for i in imps if i in db_nodes}
    cycle = _find_cycle(db_nodes, db_graph)
    check_eq("存储包: app/store/db 子模块之间无循环 import", cycle, [])

    svc_files = sorted((APP_DIR / "services").glob("*.py"))
    svc_nodes = {_module_name(p) for p in svc_files}
    svc_graph = {}
    for p in svc_files:
        imps = _imported_modules(p)
        svc_graph[_module_name(p)] = {i for i in imps if i in svc_nodes}
    cycle_s = _find_cycle(svc_nodes, svc_graph)
    check("服务层: 内部子模块之间无循环 import", not cycle_s, " -> ".join(cycle_s))


def test_future_mcp_layer_does_not_depend_on_http_api():
    """预留:未来 app/mcp 若落地,只依赖 services 等基础层,不得 import api 或 http.server。"""

    mcp_dir = APP_DIR / "mcp"
    if not mcp_dir.is_dir():
        return
    for file in mcp_dir.rglob("*.py"):
        imports = _imported_modules(file)
        bad = _has_internal_edge(imports, "app.api") or _has_internal_edge(imports, "http.server")
        check(f"mcp 层反向依赖入口/HTTP 层: {file.name}", not bad)
