"""生成组分中文名大表(datasets/names/cas-zh-names.csv)。

数据来源
--------
Wikidata 的化学物质条目:用 P231(CAS Registry Number)属性做键,取条目的中文标签
(zh / zh-cn / zh-hans …)。Wikidata 内容以 CC0 1.0 公有领域贡献发布,可随本仓库分发。

为什么走 QLever
--------------
官方 SPARQL 端点(query.wikidata.org)在本机网络下经常超时;弗赖堡大学的 QLever
公共接口载入的是同一份 Wikidata 数据,响应快很多。换端点用 `--endpoint`。

选取规则(宁缺勿错)
------------------
1. CAS 必须形状合法且校验位正确,否则丢弃;
2. 标签必须含汉字,否则丢弃(纯英文/数字标签对页面没有帮助);
3. 同一个 CAS 被多个条目声明时,取跨语言链接最多的条目(通常是主条目,
   例如「水」而不是「蒸馏水」);跨语言链接数只对这类歧义 CAS 单独查一次;
4. 同一 CAS 同一语言有多个标签时取最短的一条;
5. 简体优先:zh-cn > zh-hans > zh-sg > zh > zh-hant > zh-hk > zh-tw > zh-mo;
6. 仍有 900 多条标签是繁体(维基的 zh 标签繁简混存),写出前用 OpenCC 繁转简
   (需要 `pip install opencc-python-reimplemented`;没装则原样写出并提示)。

人工核对过的常用名(如「N,N-二甲基乙酰胺」)不写进这张表,而是留在
`app/component_names.py` 的 `CURATED_CN_BY_CAS` 里,运行时覆盖本表。

用法
----
    python -m tools.build_component_names
    python -m tools.build_component_names --endpoint https://query.wikidata.org/sparql
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_CSV = ROOT / "datasets" / "names" / "cas-zh-names.csv"

DEFAULT_ENDPOINT = "https://qlever.cs.uni-freiburg.de/api/wikidata"
DEFAULT_WIKI_API = "https://www.wikidata.org/w/api.php"

#: 简体优先的语言优先级
LANG_PRIORITY = ("zh-cn", "zh-hans", "zh-sg", "zh", "zh-hant", "zh-hk", "zh-tw", "zh-mo")

_CAS_RE = re.compile(r"^\d{2,7}-\d{2}-\d$")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

_PREFIXES = """
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
"""

_LANGS = ", ".join(f'"{lang}"' for lang in LANG_PRIORITY)

LABEL_QUERY = (
    _PREFIXES
    + f"""
SELECT ?c ?cas ?lang ?l WHERE {{
  ?c wdt:P231 ?cas .
  ?c rdfs:label ?l .
  FILTER(LANG(?l) IN ({_LANGS}))
  BIND(LANG(?l) AS ?lang)
}}
"""
)


def cas_checksum_ok(cas: str) -> bool:
    """CAS 校验位:从右往左 ×1,2,3… 求和取个位。"""
    digits = cas.replace("-", "")
    total = sum(int(ch) * (i + 1) for i, ch in enumerate(reversed(digits[:-1])))
    return total % 10 == int(digits[-1])


def _sparql(endpoint: str, query: str, timeout: int = 240) -> list[dict]:
    """发一次 SPARQL 查询,返回 bindings 列表。

    QLever 公共实例会限流(429,Retry-After 可能长达十几分钟):这里只做有限重试,
    被长时间限流时过一阵再跑。
    """
    url = endpoint + "?query=" + urllib.parse.quote(query)
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/sparql-results+json",
            "User-Agent": "CasebookBot/1.12 (component name table build)",
        },
    )
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read())
            return data["results"]["bindings"]
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
            wait = min(int(exc.headers.get("Retry-After") or 0) or 15 * (attempt + 1), 30)
            print(f"端点返回 {exc.code},等待 {wait}s 后重试…", file=sys.stderr)
            time.sleep(wait)
    raise last_err or RuntimeError("查询失败")  # pragma: no cover


def fetch_sitelinks(wiki_api: str, qids: list[str], timeout: int = 60) -> dict[str, int]:
    """用官网 MediaWiki API 取条目跨语言链接数(每次最多 50 个 QID)。"""
    counts: dict[str, int] = {}
    for i in range(0, len(qids), 50):
        chunk = "|".join(qids[i : i + 50])
        url = (
            wiki_api
            + "?action=wbgetentities&format=json&props=sitelinks&ids="
            + urllib.parse.quote(chunk)
        )
        req = urllib.request.Request(
            url, headers={"User-Agent": "CasebookBot/1.12 (component name table build)"}
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read())
        for qid, ent in (data.get("entities") or {}).items():
            counts[qid] = len(ent.get("sitelinks") or {})
    return counts


def fetch_rows(endpoint: str, wiki_api: str = DEFAULT_WIKI_API) -> list[dict]:
    """查 CAS + 中文标签 + 跨语言链接数,返回未筛选的原始行。"""
    label_raw = _sparql(endpoint, LABEL_QUERY)
    rows = [
        {
            "qid": b["c"]["value"].rsplit("/", 1)[-1],
            "cas": b["cas"]["value"].strip(),
            "lang": b["lang"]["value"],
            "label": b["l"]["value"].strip(),
        }
        for b in label_raw
    ]

    # 只有「一个 CAS 对应多个条目」时才需要跨语言链接数来挑主条目;单独查,量很小
    qids_by_cas: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        qids_by_cas[r["cas"]].add(r["qid"])
    ambiguous = sorted({q for qs in qids_by_cas.values() if len(qs) > 1 for q in qs})
    sitelinks = fetch_sitelinks(wiki_api, ambiguous) if ambiguous else {}
    for r in rows:
        r["sitelinks"] = sitelinks.get(r["qid"], 0)
    return rows


_CC = None
_CC_TRIED = False


def _simplified(text: str) -> str:
    """繁体 → 简体(OpenCC)。没装 opencc 就原样返回。"""
    global _CC, _CC_TRIED
    if not _CC_TRIED:
        _CC_TRIED = True
        try:
            from opencc import OpenCC

            _CC = OpenCC("t2s")
        except ImportError:
            print("未安装 opencc-python-reimplemented,繁体标签将原样写出", file=sys.stderr)
    return _CC.convert(text) if _CC else text


def pick_names(rows: list[dict]) -> tuple[list[dict], dict]:
    """按模块说明里的规则选出 CAS → {name, qid, lang};同时返回统计。"""
    stats = {"raw": len(rows), "bad_cas": 0, "no_cjk": 0}
    by_cas: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if not _CAS_RE.match(r["cas"]) or not cas_checksum_ok(r["cas"]):
            stats["bad_cas"] += 1
            continue
        if not _CJK_RE.search(r["label"]):
            stats["no_cjk"] += 1
            continue
        by_cas[r["cas"]].append(r)

    picked: list[dict] = []
    multi = 0
    for cas in sorted(by_cas):
        group = by_cas[cas]
        qids = {r["qid"] for r in group}
        if len(qids) > 1:
            multi += 1
        # 主条目:跨语言链接最多(并列时取 QID 数字小的,保证可复现)
        main_qid = min(
            qids,
            key=lambda q: (
                -max(r["sitelinks"] for r in group if r["qid"] == q),
                int(q[1:]),
            ),
        )
        cands = [r for r in group if r["qid"] == main_qid]
        best = min(
            cands,
            key=lambda r: (LANG_PRIORITY.index(r["lang"]), len(r["label"]), r["label"]),
        )
        picked.append(
            {
                "cas": cas,
                "name": _simplified(best["label"]),
                "qid": main_qid,
                "lang": best["lang"],
            }
        )
    stats["picked"] = len(picked)
    stats["multi_qid"] = multi
    return picked, stats


def write_csv(picked: list[dict], out: Path = OUT_CSV) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["cas", "zh_name", "wikidata_qid"])
        for row in picked:
            w.writerow([row["cas"], row["name"], row["qid"]])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从 Wikidata 生成组分中文名大表")
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT, help="SPARQL 端点")
    parser.add_argument("--out", default=str(OUT_CSV), help="输出 CSV 路径")
    args = parser.parse_args(argv)

    rows = fetch_rows(args.endpoint)
    picked, stats = pick_names(rows)
    write_csv(picked, Path(args.out))
    print(
        f"原始 {stats['raw']} 行,CAS 非法 {stats['bad_cas']},非中文 {stats['no_cjk']};"
        f"写出 {stats['picked']} 条(其中 {stats['multi_qid']} 个 CAS 有多个条目,"
        f"按主条目取值)→ {args.out}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
