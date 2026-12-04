"""把「标准表转录 xlsx」转成导入用 CSV(可选维护工具,不参与程序运行)。

典型用法:先用任何方式把一张标准表抄成 Excel(第一行表头),再:

    python -m tools.std_transcribe.xlsx_to_csv 表B1转录.xlsx datasets/pipe/t3-20801-tableB1.csv

做三件事:
1. 去掉空牌号行(表尾合计 / 空白行);
2. 把 `许用应力_*` 列统一挪到最右,顺序不变 —— 与 `app/design/pipe/data.py` 的读法一致;
3. 以 UTF-8 **带 BOM** 写出,Excel 双击打开中文表头不乱码。

只做格式转换,不改数值、不补缺值。转完请跑 `python -m tools.selftest` 与
`python -m pytest tests/ -q`;内置表更新后同步改 `datasets/data-manifest.md` 的行数。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _clean(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip().replace("\n", " ")


def convert(xlsx: Path, out: Path, *, grade_column: str = "牌号") -> tuple[int, int]:
    """xlsx → CSV,返回 (数据行数, 列数)。"""
    import openpyxl

    sheet = openpyxl.load_workbook(xlsx, data_only=True).active
    headers = [_clean(cell.value) for cell in sheet[1]]
    if grade_column not in headers:
        raise SystemExit(f"表头里没有「{grade_column}」列,现在的表头是:{headers[:10]}")

    keep = [i for i, name in enumerate(headers) if not name.startswith("许用应力_")]
    stress = [name for name in headers if name.startswith("许用应力_")]
    columns = [headers[i] for i in keep] + stress
    grade_at = headers.index(grade_column)

    rows: list[list[str]] = []
    for values in sheet.iter_rows(min_row=2, values_only=True):
        row = [_clean(values[i]) for i in keep]
        if not row[keep.index(grade_at)]:
            continue
        rows.append(row + [_clean(values[headers.index(name)]) for name in stress])

    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [",".join(columns)]
    for row in rows:
        lines.append(",".join(f'"{cell}"' if "," in cell else cell for cell in row))
    # utf-8-sig:带 BOM,Excel 双击打开中文列名不会乱码
    out.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return len(rows), len(columns)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="标准表转录 xlsx → CSV")
    parser.add_argument("xlsx", help="转录好的 xlsx")
    parser.add_argument("out", help="输出 CSV(如 datasets/pipe/t3-20801-tableB1.csv)")
    parser.add_argument("--grade-column", default="牌号", help="牌号列名(默认「牌号」)")
    args = parser.parse_args(argv)

    rows, columns = convert(Path(args.xlsx), Path(args.out), grade_column=args.grade_column)
    print(f"rows={rows} cols={columns} -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
