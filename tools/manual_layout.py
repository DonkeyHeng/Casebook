"""三册《计算说明书》docx 排版层(封面、目录、正文样式与表格;正文来源为 docs/*.md)。"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt

from app.export import docx_kit as kit
from app.version import __version__
from tools import calc_manual_math as cmm

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs"
PIPE_KIND, PUMP_KIND = "pipe", "pump"
_ACTIVE_KIND_NAME = PIPE_KIND


def _fonts(run, size=None, bold=None, name="宋体"):
    return kit._font(run, size, bold, name)


_CODE_COLOR = "1F2937"
# 全册统一符号:带下划线与 11.1 的紧凑写法都收,避免表 11-1 与 11.1 出现两套视觉。
_SYMBOL_RE = re.compile(
    r"(?<![A-Za-z0-9_])(D_i|D_o|P_d|T_d|t_c|t_req|H_pr|H_sel|Di|Do|Pd|Td|tc)(?![A-Za-z0-9_])"
)
_SYMBOL_PARTS = {
    "D_i": ("D", "i"),
    "D_o": ("D", "o"),
    "P_d": ("P", "d"),
    "T_d": ("T", "d"),
    "t_c": ("t", "c"),
    "t_req": ("t", "req"),
    "H_pr": ("H", "pr"),
    "H_sel": ("H", "sel"),
    "Di": ("D", "i"),
    "Do": ("D", "o"),
    "Pd": ("P", "d"),
    "Td": ("T", "d"),
    "tc": ("t", "c"),
}


def _add_run(
    para,
    text,
    size,
    bold=False,
    font_name="宋体",
    color=None,
    subscript=False,
    eastasia=None,
):
    """写一个 run;code/公式/下标都走这里,避免字号与字体散落在各函数里。"""
    run = para.add_run(text)
    _fonts(run, Pt(size), bold, font_name)
    if eastasia:
        run._element.rPr.rFonts.set(qn("w:eastAsia"), eastasia)
    if color:
        run.font.color.rgb = kit._rgb(str(color))
    if subscript:
        run.font.subscript = True
    return run


def _write_text_with_symbols(
    para,
    text,
    size,
    bold=False,
    font_name="宋体",
    color=None,
    eastasia=None,
    math=True,
):
    """把正文里的变量写成 Word 原生公式（行内 OMML）。

    表格传 math=False：9–13 列宽表用行内公式会被撑高，且字段名与变量在表里
    本来就混排，保持原下标文本更稳。代码片段（反引号内）也不进入这里。
    """
    position = 0
    if math and cmm.has_inline_math(text):
        for match in cmm.inline_matches(text):
            if match.start() > position:
                _add_run(
                    para,
                    text[position : match.start()],
                    size,
                    bold,
                    font_name,
                    color,
                    eastasia=eastasia,
                )
            if not cmm.add_math(para, cmm.inline_latex(match.group(1)), size):
                _add_run(
                    para,
                    match.group(1),
                    size,
                    bold,
                    font_name,
                    color,
                    eastasia=eastasia,
                )
            position = match.end()
        if position < len(text):
            _add_run(
                para,
                text[position:],
                size,
                bold,
                font_name,
                color,
                eastasia=eastasia,
            )
        return

    for match in _SYMBOL_RE.finditer(text):
        if match.start() > position:
            _add_run(
                para,
                text[position : match.start()],
                size,
                bold,
                font_name,
                color,
                eastasia=eastasia,
            )
        token = match.group(1)
        base, sub = _SYMBOL_PARTS[token]
        _add_run(para, base, size, bold, font_name, color, eastasia=eastasia)
        _add_run(
            para,
            sub,
            max(size - (1.5 if len(sub) > 1 else 1.0), 6.5),
            bold,
            font_name,
            color,
            subscript=True,
            eastasia=eastasia,
        )
        position = match.end()
    if position < len(text):
        _add_run(
            para,
            text[position:],
            size,
            bold,
            font_name,
            color,
            eastasia=eastasia,
        )


def _write_inline(
    para,
    text,
    size=10.5,
    bold=False,
    font_name="宋体",
    color=None,
    eastasia=None,
    math=True,
):
    """把成对反引号解析成 Word 行内代码;奇数个反引号时整段退化为普通文本。

    代码 run 用 Consolas、比正文小 0.5 pt、无可见反引号。**粗体标记仍在写入前去掉**,
    因为 Word 里保留 ** 比丢失粗体更糟。
    """
    text = str(text).replace("**", "")
    if "`" not in text:
        _write_text_with_symbols(para, text, size, bold, font_name, color, eastasia, math)
        return
    parts = text.split("`")
    if len(parts) % 2 == 0:
        _write_text_with_symbols(
            para,
            text.replace("`", ""),
            size,
            bold,
            font_name,
            color,
            eastasia,
            math,
        )
        return
    for index, part in enumerate(parts):
        if not part:
            continue
        if index % 2:
            _add_run(
                para,
                part,
                max(size - 0.5, 7.5),
                bold,
                "Consolas",
                color or _CODE_COLOR,
            )
        else:
            _write_text_with_symbols(
                para,
                part,
                size,
                bold,
                font_name,
                color,
                eastasia,
                math,
            )


def _format_inline_paragraph(para):
    """表格单元格建好后再跑一遍:把反引号字段改成行内代码,保留原 run 的字号/加粗。"""
    if "`" not in para.text and not _SYMBOL_RE.search(para.text):
        return
    runs = list(para.runs)
    if not runs:
        return
    base = runs[0]
    size = base.font.size.pt if base.font.size is not None else 9.0
    bold = bool(base.font.bold)
    font_name = base.font.name or "宋体"
    color = str(base.font.color.rgb) if base.font.color and base.font.color.rgb else None
    text = para.text
    for run in runs:
        run._element.getparent().remove(run._element)
    # 表格内不做行内公式：10–13 列宽表会被 OMML 撑高，字段名也容易被误认成变量
    _write_inline(para, text, size, bold, font_name, color, math=False)


def _write_mono_symbols(para, text, size):
    """11.1 节专用:符号真下标,其余字符保持 Consolas。"""
    _write_text_with_symbols(para, text, size, False, "Consolas", "262626", "宋体")


def _page_setup(doc):
    """A4 + 页边距 + 正文样式(与衡算报告一致)。"""
    kit._setup(doc, {})


def _cover(
    doc,
    kind: str,
    title: str,
    book: str,
    rows,
    note: str = "",
    tagline: str = "面向需要复算与核对的使用者 · 口径以本工具当前版本的实际计算为准",
    stamp: str | None = None,
):
    meta = kit.kind_meta(kind)
    kit.activate(kind)
    kit._band(doc, [(meta["accent"], 0.30), (meta["light"], 0.07)])

    kicker = doc.add_paragraph()
    kicker.alignment = WD_ALIGN_PARAGRAPH.CENTER
    kicker.paragraph_format.space_before = Pt(150)
    kicker.paragraph_format.space_after = Pt(0)
    head = _fonts(kicker.add_run("CASEBOOK · 计算说明书"), Pt(8.5), False)
    head.font.color.rgb = kit._rgb("8C8C8C")
    kit._tracked(head, 30)

    kit._gap(doc, 10)
    kit._para(doc, title, Pt(26), True, WD_ALIGN_PARAGRAPH.CENTER, space_after=0, name="黑体").runs[
        0
    ].font.color.rgb = kit._rgb(meta["accent"])

    kit._gap(doc, 26)
    line = doc.add_table(rows=1, cols=1)
    line.autofit = False
    from docx.enum.table import WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT

    line.alignment = WD_TABLE_ALIGNMENT.CENTER
    kit._set_table_width(line, 4.2)
    cell = line.rows[0].cells[0]
    cell.width = Cm(4.2)
    kit._shade(cell, meta["accent"])
    line.rows[0].height = Cm(0.10)
    line.rows[0].height_rule = WD_ROW_HEIGHT_RULE.EXACTLY
    para = cell.paragraphs[0]
    para.paragraph_format.space_before = Pt(0)
    para.paragraph_format.space_after = Pt(0)
    para.paragraph_format.line_spacing = Pt(1)
    _fonts(para.add_run(""), Pt(1))

    kit._gap(doc, 14)
    kit._para(doc, book, Pt(12), False, WD_ALIGN_PARAGRAPH.CENTER, space_after=0).runs[
        0
    ].font.color.rgb = kit._rgb("595959")
    kit._gap(doc, 6)
    kit._para(
        doc,
        tagline,
        Pt(9),
        False,
        WD_ALIGN_PARAGRAPH.CENTER,
        space_after=0,
    ).runs[0].font.color.rgb = kit._rgb("8C8C8C")

    kit._gap(doc, 70)
    kit._cover_meta(doc, rows, meta)

    kit._gap(doc, 48)
    stamp = kit._para(
        doc,
        stamp or f"版本 v{__version__}　·　{datetime.now().strftime('%Y-%m-%d')}　·　Casebook",
        Pt(8.5),
        False,
        WD_ALIGN_PARAGRAPH.CENTER,
        space_after=0,
    )
    stamp.runs[0].font.color.rgb = kit._rgb("A6A6A6")
    if note:
        kit._gap(doc, 6)
        kit._para(doc, note, Pt(8), False, WD_ALIGN_PARAGRAPH.CENTER, space_after=0).runs[
            0
        ].font.color.rgb = kit._rgb("A6A6A6")
    doc.add_page_break()


def _toc_title(doc) -> None:
    """目录标题:视觉同一级标题,但不带 outlineLvl,免得目录把自己也列进去。"""
    from docx.oxml import OxmlElement

    meta = kit.kind_meta(_ACTIVE_KIND_NAME)
    para = doc.add_paragraph()
    para.paragraph_format.space_before = Pt(6)
    para.paragraph_format.space_after = Pt(9)
    run = _fonts(para.add_run("目录"), Pt(15), True, "黑体")
    run.font.color.rgb = kit._rgb(meta["accent"])
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:space"), "3")
    bottom.set(qn("w:color"), meta["accent"])
    borders.append(bottom)
    para._p.get_or_add_pPr().insert_element_before(borders, *kit._PPR_AFTER_PBDR)


def _toc(doc, kind: str):
    """目录页:插入 TOC 域,打开后按 F9 更新页码。"""
    global _ACTIVE_KIND_NAME
    _ACTIVE_KIND_NAME = kind
    kit.activate(kind)
    _toc_title(doc)
    para = doc.add_paragraph()
    para.paragraph_format.space_after = Pt(8)
    run = para.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = r'TOC \o "1-3" \h \z \u'
    sep = OxmlElement("w:fldChar")
    sep.set(qn("w:fldCharType"), "separate")
    text = OxmlElement("w:t")
    text.text = "目录将在 Word 中更新：右键 →“更新域”，或按 F9。"
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for node in (begin, instr, sep, text, end):
        run._r.append(node)
    _fonts(run, Pt(10))
    doc.add_page_break()


def _body(doc, kind: str, header_note: str, book_name: str | None = None):
    """正文节:页眉标题 + 版本,页脚页码。"""
    meta = kit.kind_meta(kind)
    kit.activate(kind)
    from docx.enum.section import WD_SECTION

    section = doc.add_section(WD_SECTION.NEW_PAGE)
    pg = OxmlElement("w:pgNumType")
    pg.set(qn("w:start"), "1")
    section._sectPr.insert_element_before(
        pg,
        "w:cols",
        "w:formProt",
        "w:vAlign",
        "w:noEndnote",
        "w:titlePg",
        "w:textDirection",
        "w:bidi",
        "w:rtlGutter",
        "w:docGrid",
        "w:printerSettings",
        "w:sectPrChange",
    )
    header = section.header
    header.is_linked_to_previous = False
    head = header.paragraphs[0]
    head.alignment = WD_ALIGN_PARAGRAPH.LEFT
    head.paragraph_format.tab_stops.add_tab_stop(Cm(16.0), WD_TAB_ALIGNMENT.RIGHT)
    _fonts(head.add_run(f"Casebook · {book_name or meta['book']}"), Pt(8.5), False)
    _fonts(head.add_run(f"\t{header_note}"), Pt(8.5), False).font.color.rgb = kit._rgb("808080")
    p_pr = head._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "4")
    bottom.set(qn("w:color"), meta["accent"])
    bottom.set(qn("w:space"), "2")
    borders.append(bottom)
    p_pr.append(borders)

    footer = section.footer
    footer.is_linked_to_previous = False
    foot = footer.paragraphs[0]
    foot.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _fonts(foot.add_run("— "), Pt(8.5), False).font.color.rgb = kit._rgb("808080")
    run = foot.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = "PAGE"
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for node in (begin, instr, end):
        run._r.append(node)
    _fonts(run, Pt(8.5))
    _fonts(foot.add_run(" —"), Pt(8.5), False).font.color.rgb = kit._rgb("808080")


def h(doc, text: str, level: int = 1):
    """章节标题:不把装饰符号写进文字(否则目录里会出现 ▍)。"""
    from docx.oxml import OxmlElement

    meta = kit.kind_meta(_ACTIVE_KIND_NAME)
    sizes = {1: Pt(15), 2: Pt(12.5), 3: Pt(11)}
    para = doc.add_paragraph()
    level_node = OxmlElement("w:outlineLvl")
    level_node.set(qn("w:val"), str(max(level - 1, 0)))
    para._p.get_or_add_pPr().insert_element_before(
        level_node, "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange"
    )
    para.paragraph_format.space_before = Pt(15 if level == 1 else 10)
    para.paragraph_format.space_after = Pt(9 if level == 1 else 4)
    para.paragraph_format.keep_with_next = True
    run = _fonts(para.add_run(text), sizes.get(level, Pt(11)), True, "黑体")
    if level == 1:
        run.font.color.rgb = kit._rgb(meta["accent"])
        borders = OxmlElement("w:pBdr")
        bottom = OxmlElement("w:bottom")
        bottom.set(qn("w:val"), "single")
        bottom.set(qn("w:sz"), "6")
        bottom.set(qn("w:space"), "3")
        bottom.set(qn("w:color"), meta["accent"])
        borders.append(bottom)
        para._p.get_or_add_pPr().insert_element_before(borders, *kit._PPR_AFTER_PBDR)
    elif level == 2:
        para.paragraph_format.left_indent = Cm(0.15)
        borders = OxmlElement("w:pBdr")
        left = OxmlElement("w:left")
        left.set(qn("w:val"), "single")
        left.set(qn("w:sz"), "18")
        left.set(qn("w:space"), "6")
        left.set(qn("w:color"), meta["accent"])
        borders.append(left)
        para._p.get_or_add_pPr().insert_element_before(borders, *kit._PPR_AFTER_PBDR)
    return para


def p(
    doc,
    text: str,
    size: float = 10.5,
    bold: bool = False,
    indent: bool = True,
    space_after: float = 4,
):
    para = doc.add_paragraph()
    if indent:
        para.paragraph_format.first_line_indent = Cm(0.74)
    para.paragraph_format.space_after = Pt(space_after)
    _write_inline(para, text, size, bold)
    return para


def bullets(doc, items, size: float = 10.5):
    for item in items:
        para = doc.add_paragraph()
        para.paragraph_format.left_indent = Cm(0.74)
        para.paragraph_format.first_line_indent = Cm(-0.37)
        para.paragraph_format.space_after = Pt(3)
        _add_run(para, "· ", size, False)
        _write_inline(para, item, size, False)


def formula(doc, text: str, note: str = ""):
    """正式公式：能匹配到 LaTeX 的走 Word 原生公式（OMML）；匹配不到才回退文本。

    一个块里有多行推导时（如 t_c → t → t_req,nom），逐行居中排，避免一行过宽。
    """
    parts = cmm.formula_parts(text)
    if not parts:
        para = doc.add_paragraph()
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        para.paragraph_format.space_before = Pt(6)
        para.paragraph_format.space_after = Pt(2 if note else 8)
        _write_inline(para, text, 11.0, False, "Cambria Math", eastasia="宋体")
        if note:
            cap = doc.add_paragraph()
            cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
            cap.paragraph_format.space_after = Pt(8)
            _write_inline(cap, note, 8.5, False, "宋体", "7F7F7F")
        return para

    last = None
    for index, (latex, trailing) in enumerate(parts):
        para = doc.add_paragraph()
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        para.paragraph_format.space_before = Pt(6 if index == 0 else 0)
        para.paragraph_format.space_after = Pt(0)
        if not cmm.add_math(para, latex, 11.0, display=True):
            _write_inline(para, latex, 11.0, False, "Cambria Math", eastasia="宋体")
        last = para
        if trailing:
            cap = doc.add_paragraph()
            cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
            cap.paragraph_format.space_before = Pt(2)
            cap.paragraph_format.space_after = Pt(0)
            _write_inline(cap, trailing, 8.5, False, "宋体", "7F7F7F")
            last = cap
    if last is not None:
        last.paragraph_format.space_after = Pt(8)
    return last


def note(doc, text: str):
    para = doc.add_paragraph()
    para.paragraph_format.left_indent = Cm(0.4)
    para.paragraph_format.space_before = Pt(4)
    para.paragraph_format.space_after = Pt(8)
    from docx.oxml import OxmlElement as OE
    from docx.oxml.ns import qn as _qn

    shd = OE("w:shd")
    shd.set(_qn("w:val"), "clear")
    shd.set(_qn("w:color"), "auto")
    shd.set(_qn("w:fill"), "F2F5F7")
    para._p.get_or_add_pPr().append(shd)
    _write_inline(para, text, 9.0, False, "宋体", "404040")
    return para


def mono(doc, lines, size: float = 8.5, subscripts: bool = False):
    """等宽小字号代码/伪代码块:浅底、左缩进、不首行缩进。"""
    for line in lines:
        para = doc.add_paragraph()
        para.paragraph_format.left_indent = Cm(0.8)
        para.paragraph_format.space_after = Pt(1)
        para.paragraph_format.line_spacing = 1.0
        if subscripts:
            _write_mono_symbols(para, line, size)
        else:
            _add_run(para, line, size, False, "Consolas", "262626", eastasia="宋体")


def _plain(text: str) -> str:
    """兼容旧调用:去掉 Markdown 粗体标记;反引号由 `_write_inline` 解析。"""
    return str(text).replace("**", "")


_LEFT_HINTS = (
    "说明",
    "内容",
    "作用",
    "用途",
    "含义",
    "判据",
    "公式",
    "适用",
    "做什么",
    "落到输出",
    "换算",
    "备注",
)


def table(doc, headers, rows, widths, caption="", font_pt=8.5, center_cols=()):
    # _three_line 把 tuple 行当成 (数据, bold, fill) 三元组,这里统一转 list
    data_rows = [list(row) for row in rows]
    tbl = kit._three_line(
        doc,
        headers,
        data_rows,
        widths,
        caption=caption,
        font_pt=font_pt,
        center_cols=center_cols,
    )
    # 说明类列强制左对齐:满屏中文居中/右对齐都比左对齐难读
    left_cols = [i for i, head in enumerate(headers) if any(k in head for k in _LEFT_HINTS)]
    if left_cols:
        from docx.enum.text import WD_ALIGN_PARAGRAPH

        for row in tbl.rows[1:]:
            for idx in left_cols:
                if idx < len(row.cells):
                    for para in row.cells[idx].paragraphs:
                        para.alignment = WD_ALIGN_PARAGRAPH.LEFT
    for row in tbl.rows:
        for cell in row.cells:
            for para in cell.paragraphs:
                _format_inline_paragraph(para)
    return tbl


# 泵册主题色:钢蓝,与管道册墨绿、衡算册冷蓝/砖红都能分开
kit.KINDS["pump"] = {
    "title": "泵计算说明书",
    "book": "泵专业 · 计算册",
    "accent": "235A7A",
    "light": "DEEBF2",
    "zebra": "F6FAFC",
}
