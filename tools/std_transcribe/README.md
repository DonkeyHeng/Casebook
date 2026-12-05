# tools/std_transcribe/ — 标准表人工转录的可选工具

> **面向开发者**：本目录为源码/测试/维护脚本，普通软件使用者无需阅读或修改此处内容。

主程序**不需要**这里的任何脚本:内置表已在 `datasets/`，开箱即用。仅在重建某张表、
或补录内置表未覆盖的冷门牌号时使用。

| 脚本 | 作用 | 依赖 |
| --- | --- | --- |
| `xlsx_to_csv.py` | 把转录好的 xlsx 转成导入用 CSV（去空行、`许用应力_*` 列挪到最右、UTF-8 BOM） | `openpyxl` |
| `pdf_page_strip.py` | 把 PDF 指定页裁成条带并拼图，人工核对“哪一页是哪张表” | `pdftoppm`（Poppler）+ `Pillow` |

```bash
python -m tools.std_transcribe.xlsx_to_csv 表B1转录.xlsx datasets/pipe/t3-20801-tableB1.csv
python -m tools.std_transcribe.pdf_page_strip 标准.pdf out.png --pages 8-10 --x0 0.13 --x1 0.28 --rotate 90
```

## 边界

- 只做格式转换与页面裁切，**不改数值、不补缺值、不内置任何标准原文**。
- 转完 / 改完内置表：跑 `python -m tools.selftest` 与 `python -m pytest tests/ -q`，
  并把 `datasets/data-manifest.md`、`datasets/sources.json` 的行数与哈希一起更新。
- 提交前跑 `python -m tools.check_public_safe --all`：不要把带本机路径、聊天记录路径的
  临时脚本一起提交。
