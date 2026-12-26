"""MCP Server 实例工厂与 stdio 入口(python -m app.mcp.server)。"""

from __future__ import annotations

import argparse
import io
import logging
import sys
import traceback

from mcp.server import MCPServer

from app import paths
from app.mcp.context import ServiceContext, build_service_context
from app.mcp.tools import compute, import_tools, live_export, query
from app.version import __version__


def create_server(services: ServiceContext) -> MCPServer:
    """创建 `MCPServer` 并注册全部 14 个工具(10 个自由调用 + 4 个审批副作用工具)。"""
    srv = MCPServer(name="casebook", version=__version__)
    query.register_tools(srv, services)
    compute.register_tools(srv, services)
    import_tools.register_tools(srv, services)
    live_export.register_tools(srv, services)
    return srv


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Casebook MCP Server(stdio 传输)")
    parser.add_argument("--db", default=None, help="工况库路径(默认 data/cases.db 或 CASEBOOK_DB)")
    parser.add_argument(
        "--allow-action",
        action="append",
        default=[],
        help="预授权 action(可重复:aspen.read / export.files / case.import;不含 config.write)",
    )
    parser.add_argument(
        "--allow-destructive-actions",
        action="store_true",
        help="显式允许预授权覆盖人工配置(config.write)",
    )
    parser.add_argument(
        "--model-path", default=None, help="read_aspen_live 默认附着的已打开模型路径"
    )
    parser.add_argument(
        "--data-dir", default=None, help="覆盖 data/ 目录(影响默认库与默认导出目录)"
    )
    parser.add_argument("--log-level", default="INFO", help="stderr 日志级别(默认 INFO)")
    return parser


def _ensure_stdio_wrappers() -> None:
    """PyInstaller windowed 模式下 `sys.stdin/stdout` 可能为 None;从 fd 0/1 重建文本包装。"""
    if sys.stdin is None or not hasattr(sys.stdin, "buffer"):
        sys.stdin = io.TextIOWrapper(io.BufferedReader(io.FileIO(0, "r", closefd=False)))
    if sys.stdout is None or not hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(io.BufferedWriter(io.FileIO(1, "w", closefd=False)))


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        force=True,
    )
    args = build_arg_parser().parse_args(argv)
    level = getattr(logging, str(args.log_level).upper(), logging.INFO)
    logging.getLogger().setLevel(level)
    if args.data_dir:
        paths.set_data_dir(args.data_dir)

    services: ServiceContext | None = None
    try:
        _ensure_stdio_wrappers()
        services = build_service_context(
            db_path=args.db,
            allow_actions=args.allow_action,
            allow_destructive=args.allow_destructive_actions,
            model_path=args.model_path,
        )
        srv = create_server(services)
        logging.getLogger(__name__).info("Casebook MCP stdio 启动(db=%s)", services.cases.db_path)
        srv.run(transport="stdio")
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        sys.stderr.write(f"Casebook MCP 启动失败: {type(exc).__name__}: {exc}\n")
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()
        return 1
    finally:
        if services is not None:
            services.worker.close()


if __name__ == "__main__":
    raise SystemExit(main())
