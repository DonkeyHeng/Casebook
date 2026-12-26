"""生成三份《计算说明书》.docx 的统一入口(薄入口,正文只认 docs/*.md)。

运行: python -m tools.make_calc_manuals
排版函数已抽至 tools/manual_layout.py,正文渲染在 tools/make_calc_manuals_from_md.py。
"""

from __future__ import annotations

from tools.manual_layout import (  # noqa: F401  # 兼容旧代码 from tools import make_calc_manuals as mcm
    _add_run,
    _body,
    _cover,
    _fonts,
    _format_inline_paragraph,
    _page_setup,
    _plain,
    _toc,
    _toc_title,
    _write_inline,
    _write_mono_symbols,
    _write_text_with_symbols,
    bullets,
    formula,
    h,
    mono,
    note,
    p,
    table,
)


def main():
    """从 docs/*.md 渲染三册说明书;新增或修改内容只改对应 md 文件。"""
    from tools.make_calc_manuals_from_md import main as render_from_md

    return render_from_md()


if __name__ == "__main__":
    main()
