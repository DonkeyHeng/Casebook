"""组分中文名:CAS 号 → 中文名(纯查表,无网络)。

两级表
------
1. **内置大表** `datasets/names/cas-zh-names.csv`(约 1.7 万条):来自 Wikidata
   化学物质条目的 P231(CAS 属性)与中文标签(CC0 公有领域),由
   `tools/build_component_names.py` 生成,随仓库与安装包分发;
2. **人工核对表** `CURATED_CN_BY_CAS`:只留常用名字与需要更准确称呼的条目,
   同一个 CAS 以这里为准(例如 7647-01-0 维基主条目叫「盐酸」,这里写「氯化氢」)。

为什么以 CAS 为主键
-------------------
同一个物质在不同模型里 ID 不一样(实测:同一个 1,3-丙二醇 在 case46 里叫 `PDO`,
在 case47 里叫 `1,3-PDO`;同一个丙烯酸 一处叫 `ACOOH`、另一处叫 `CAA`)。
按 ID 查必然串,按 CAS 查才稳定,所以表键是 CAS。

CAS 从哪来
----------
读 Aspen 时从 `\\Data\\Components\\<组分>` 取(见 app/aspen/reader.py 的
read_component_meta),跟工况一起存进 components 表。本模块只负责"CAS 认得谁"。

查不到时怎么办
--------------
野生/伪组分在 Aspen 里没有 CAS(实测 case46 的 `DIMHPA`、`3-HPA`,
case47 的 `ACETAL`、`C6H14O3`、`C6H10O3`);也有 CAS 合法但两表都没收录的物质。
它们一律查不到中文名,页面按约定只显示 Aspen 原名、不给悬浮。

怎么补名字
----------
* 常用/叫法有讲究的:往 `CURATED_CN_BY_CAS` 加一行,优先级最高;
* 批量更新:重跑 `python -m tools.build_component_names` 刷新大表;
* 大表里没有、又不想改代码:页面「补录 CAS」只补 CAS,中文名仍取决于两表是否收录。
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

# CAS 的标准形状:2–7 位数字 - 2 位 - 1 位校验码
_CAS_RE = re.compile(r"\d{2,7}-\d{2}-\d")

#: 内置大表(随仓库/安装包分发):仓库根目录下 datasets/names/cas-zh-names.csv
_NAMES_CSV = Path(__file__).resolve().parents[1] / "datasets" / "names" / "cas-zh-names.csv"


def _load_builtin_names(path: Path = _NAMES_CSV) -> dict[str, str]:
    """读内置大表;文件缺失(比如被手动删掉)时退回只剩人工核对表。"""
    try:
        with path.open("r", encoding="utf-8", newline="") as fh:
            return {
                row["cas"].strip(): row["zh_name"].strip()
                for row in csv.DictReader(fh)
                if row.get("cas") and row.get("zh_name")
            }
    except OSError:
        return {}


#: Wikidata 大表(CAS → 中文名)
BUILTIN_CN_BY_CAS: dict[str, str] = _load_builtin_names()

#: CAS 号 → 中文名(人工核对,优先级高于大表)。只用已验证过的条目;拿不准就不加。
CURATED_CN_BY_CAS: dict[str, str] = {
    # ---- 主产物 / 中间体 ----
    "504-63-2": "1,3-丙二醇",
    "57-55-6": "1,2-丙二醇",
    "56-81-5": "甘油",
    "107-21-1": "乙二醇",
    "79-10-7": "丙烯酸",
    "107-02-8": "丙烯醛",
    "100-73-2": "2-甲酰基-3,4-二氢-2H-吡喃",
    "868-77-9": "甲基丙烯酸羟乙酯",
    "116-09-6": "羟基丙酮",
    "105-57-7": "乙缩醛",
    # ---- 醇 / 酮 / 酸 ----
    "67-64-1": "丙酮",
    "67-63-0": "异丙醇",
    "71-23-8": "正丙醇",
    "107-18-6": "烯丙醇",
    "64-19-7": "乙酸",
    "108-21-4": "乙酸异丙酯",
    # ---- 轻烃 / 芳烃 / 环烃 ----
    "74-98-6": "丙烷",
    "115-07-1": "丙烯",
    "71-43-2": "苯",
    "108-88-3": "甲苯",
    "110-82-7": "环己烷",
    "110-83-8": "环己烯",
    "291-64-5": "环庚烷",
    # ---- 酰胺 / 极性溶剂 ----
    "127-19-5": "N,N-二甲基乙酰胺",
    # ---- 无机 / 公用工程 ----
    "7732-18-5": "水",
    "1333-74-0": "氢气",
    "7782-44-7": "氧气",
    "7727-37-9": "氮气",
    "7647-01-0": "氯化氢",
    "124-38-9": "二氧化碳",
    "630-08-0": "一氧化碳",
    "7440-37-1": "氩气",
    "7757-79-1": "硝酸钾",
    "7632-00-0": "亚硝酸钠",
}

#: 对外统一的 CAS → 中文名表:先大表,再人工核对覆盖
CN_BY_CAS: dict[str, str] = {**BUILTIN_CN_BY_CAS, **CURATED_CN_BY_CAS}


def extract_cas(value) -> str:
    """从一段文本里抠出 CAS 号;没有就返回空串。

    为什么需要它:Aspen 的别名/属性字段常把 CAS 写成 `CAS 64-19-7`、
    `CAS-64-19-7` 或带括号,直接整体当 CAS 用会一概判成"不是 CAS"。
    """
    match = _CAS_RE.search(str(value or ""))
    return match.group(0) if match else ""


def clean_cas(value) -> str:
    """把读到的 CAS 统一成 `64-19-7` 这种形态;不成立就返回空串。

    先按整体判断(去空白/引号后正好是 CAS),再退回"从文本里抠一个"。
    两条都不成立就当没有 —— 猜出来的 CAS 比没有更坏。
    """
    text = str(value or "").strip().strip('"').strip("'").strip()
    if not text:
        return ""
    if _CAS_RE.fullmatch(text):
        return text
    return extract_cas(text)


def cn_name(cas) -> str:
    """CAS → 中文名;查不到返回空串(调用方自己决定怎么兜底)。"""
    return CN_BY_CAS.get(clean_cas(cas), "")


def label(cas, fallback: str) -> str:
    """页面/导出用的单行标签:CAS 认得就给中文名,不认得退回 Aspen 原名。"""
    return cn_name(cas) or str(fallback or "").strip()


def cas_or_name(cas, fallback: str) -> str:
    """AI 包用的标识:有 CAS 用 CAS,没有才用 Aspen 原名。"""
    good = clean_cas(cas)
    return good or str(fallback or "").strip()
