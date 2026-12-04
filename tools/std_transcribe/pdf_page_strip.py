"""把 PDF 指定页裁成条带并拼图,用于人工核对「哪一页是哪张表」(可选维护工具)。

不参与程序运行,只在人工转录标准表时用来快速定位页码:

    python -m tools.std_transcribe.pdf_page_strip 标准.pdf out.png --pages 8-10 \
        --x0 0.13 --x1 0.28 --y0 0.10 --y1 0.96 --dpi 200 --rotate 90 --per 6

参数:
    --x0/--x1/--y0/--y1  相对页面宽高的裁切比例
    --rotate             90 = 顺时针转 90°(把竖排文字转正),0 = 不转
    --per                每张拼图放几页
    --dpi                渲染分辨率

依赖 `pdftoppm`(Poppler)与 Pillow。`pdftoppm` 按下面的顺序找:
`--pdftoppm` 参数 → 环境变量 `PDFTOPPM` → `PATH` → 常见 TeX Live / Poppler 安装目录。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_CANDIDATE_DIRS = (
    r"C:\Program Files\poppler\Library\bin",
    r"C:\Program Files\poppler\bin",
    r"C:\texlive\2025\bin\windows",
    "/usr/bin",
    "/usr/local/bin",
    "/opt/homebrew/bin",
)


def find_pdftoppm(explicit: str | None = None) -> Path:
    """按 参数 → 环境变量 → PATH → 常见目录 的顺序找 pdftoppm。"""
    for candidate in (explicit, os.environ.get("PDFTOPPM")):
        if candidate:
            path = Path(candidate)
            if path.is_file():
                return path
            raise SystemExit(f"找不到 pdftoppm:{candidate}")
    hit = shutil.which("pdftoppm")
    if hit:
        return Path(hit)
    for folder in _CANDIDATE_DIRS:
        for name in ("pdftoppm.exe", "pdftoppm"):
            path = Path(folder) / name
            if path.is_file():
                return path
    raise SystemExit("找不到 pdftoppm:装 Poppler 或用 --pdftoppm 指定路径")


def render(pdf: Path, page: int, dpi: int, outdir: Path, exe: Path) -> Path:
    prefix = outdir / f"p{page:04d}"
    cmd = [
        str(exe),
        "-f",
        str(page),
        "-l",
        str(page),
        "-r",
        str(dpi),
        "-png",
        str(pdf),
        str(prefix),
    ]
    result = subprocess.run(cmd, capture_output=True, check=False)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace")[:300]
        raise RuntimeError(f"pdftoppm 失败 第{page}页: {detail}")
    hits = sorted(outdir.glob(f"p{page:04d}*.png"))
    if not hits:
        raise RuntimeError(f"第{page}页没有产出 png")
    return hits[0]


def _contact_sheet(strips, layout: str, per: int) -> list:
    from PIL import Image, ImageDraw

    pad = 26
    label_w = 90
    sheets = []
    for start in range(0, len(strips), per):
        chunk = strips[start : start + per]
        if layout == "v":
            width = max(image.width for _, image in chunk) + label_w
            height = sum(image.height + pad for _, image in chunk) + 10
            canvas = Image.new("RGB", (width, height), "white")
            draw = ImageDraw.Draw(canvas)
            y = 5
            for page, image in chunk:
                draw.text((6, y + image.height // 2 - 6), f"第{page}页", fill="black")
                canvas.paste(image, (label_w - 10, y))
                y += image.height + pad
                draw.line([(0, y - 13), (width, y - 13)], fill=(200, 200, 200))
        else:
            width = sum(image.width + pad for _, image in chunk) + 10
            height = max(image.height for _, image in chunk) + label_w
            canvas = Image.new("RGB", (width, height), "white")
            draw = ImageDraw.Draw(canvas)
            x = 5
            for page, image in chunk:
                draw.text((x + 4, 6), str(page), fill="black")
                canvas.paste(image, (x, label_w - 20))
                x += image.width + pad
                draw.line([(x - 13, 0), (x - 13, height)], fill=(200, 200, 200))
        sheets.append(canvas)
    return sheets


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PDF 页 → 条带拼图")
    parser.add_argument("pdf")
    parser.add_argument("out")
    parser.add_argument("--pages", required=True, help="页码范围,如 8-10")
    parser.add_argument("--x0", type=float, default=0.0)
    parser.add_argument("--x1", type=float, default=1.0)
    parser.add_argument("--y0", type=float, default=0.0)
    parser.add_argument("--y1", type=float, default=1.0)
    parser.add_argument("--dpi", type=int, default=200)
    parser.add_argument("--rotate", type=int, default=0, choices=[0, 90])
    parser.add_argument("--per", type=int, default=6)
    parser.add_argument("--layout", choices=["v", "h"], default="v")
    parser.add_argument("--scale-h", type=int, default=200)
    parser.add_argument("--scale-w", type=int, default=0, help="按宽度缩放(优先于 --scale-h)")
    parser.add_argument("--pdftoppm", default=None, help="pdftoppm 可执行文件路径")
    args = parser.parse_args(argv)

    from PIL import Image

    exe = find_pdftoppm(args.pdftoppm)
    pdf = Path(args.pdf)
    low, high = args.pages.split("-")
    pages = list(range(int(low), int(high) + 1))
    out = Path(args.out)

    strips = []
    with tempfile.TemporaryDirectory(prefix="casebook-pdf-strip-") as tmp:
        tmpdir = Path(tmp)
        for page in pages:
            path = render(pdf, page, args.dpi, tmpdir, exe)
            image = Image.open(path).convert("RGB")
            width, height = image.size
            box = (
                int(args.x0 * width),
                int(args.y0 * height),
                int(args.x1 * width),
                int(args.y1 * height),
            )
            crop = image.crop(box)
            if args.rotate == 90:
                crop = crop.rotate(-90, expand=True)
            if args.scale_w:
                ratio = args.scale_w / crop.width
                crop = crop.resize((args.scale_w, max(1, int(crop.height * ratio))), Image.LANCZOS)
            else:
                ratio = args.scale_h / crop.height
                crop = crop.resize((max(1, int(crop.width * ratio)), args.scale_h), Image.LANCZOS)
            strips.append((page, crop))
            path.unlink(missing_ok=True)

    sheets = _contact_sheet(strips, args.layout, max(1, args.per))
    for index, sheet in enumerate(sheets):
        suffix = "" if len(sheets) == 1 else f"-{index + 1}"
        target = out.with_name(out.stem + suffix + out.suffix)
        sheet.save(target)
        print("写入", target, sheet.size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
