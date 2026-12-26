"""用 AST 静态守卫分层依赖方向与子包无环,防重构后悄悄长回反向依赖。"""

from __future__ import annotations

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
    import ast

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
        check(not bad, f"mcp 层反向依赖入口/HTTP 层: {file.name}")
