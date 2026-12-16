"""按代码读取沪深交易所二级市场公募基金名录。"""
import io
import json
import re
import time
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from xml.etree import ElementTree as ET

import requests

SH_PAGE = "https://etf.sse.com.cn/fundlist/"
SZ_PAGE = "https://www.szse.cn/market/product/list/all/index.html"
SH_URL = "https://query.sse.com.cn/commonQuery.do?isPagination=false&sqlId=COMMON_JJZWZ_JJLB_L&FUND_CODE_ASC=1"
SZ_URL = "https://www.szse.cn/api/report/ShowReport?SHOWTYPE=xlsx&CATALOGID=1105&TABKEY=tab1"
SZ_ETF_URL = "https://www.szse.cn/api/report/ShowReport?SHOWTYPE=xlsx&CATALOGID=fund_etf&TABKEY=tab1"


def _get(url):
    for attempt in range(3):
        try:
            r = requests.get(url, headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/139.0.0.0",
                "Referer": SH_PAGE if url == SH_URL else SZ_PAGE
            }, timeout=(15, 20))
            r.raise_for_status()
            if not r.content.startswith((b"{", b"PK")):
                raise ValueError("交易所返回了非预期格式")
            return r.content
        except (ValueError, requests.RequestException):
            if attempt == 2:
                raise
            time.sleep(attempt + 1)


def _sheet(data):
    # 深交所导出文件的工作表标记为 A1，直接读行，避免按标记截断。
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        tree = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        texts = []
        if "xl/sharedStrings.xml" in z.namelist():
            texts = ["".join(t.itertext()) for t in ET.fromstring(z.read("xl/sharedStrings.xml"))]
        rows = []
        for row in tree.findall(".//{*}row"):
            cells = []
            for c in row.findall("{*}c"):
                value = "".join(c.itertext()).strip()
                cells.append(texts[int(value)] if c.get("t") == "s" else value)
            rows.append(cells)
        return rows


def _clean(value):
    return "" if value in (None, "-", "--") else str(value).strip()


def parse_listed(sh_data, sz_data, sz_etf_data=None):
    rows = []
    sh = json.loads(sh_data.decode("utf-8"))
    if sh.get("actionErrors") or sh.get("fieldErrors"):
        raise ValueError("上交所返回错误")
    for row in sh["result"]:
        # F300/F400 为申赎类，未纳入二级市场交易基金。
        kind = {"F1": "ETF", "F2": "LOF", "F6": "REIT"}.get(row["CATEGORY"][:2])
        if not kind:
            continue
        rows.append(dict(code=row["FUND_CODE"],
                         name=_clean(row["FUND_EXPANSION_ABBR"]) or row["FUND_ABBR"],
                         kind=kind, market="SH", listed=_clean(row["LISTING_DATE"]),
                         company=_clean(row["COMPANY_NAME"]), index=_clean(row["INDEX_NAME"])))
    etf = {}
    if sz_etf_data:
        sz_etf = _sheet(sz_etf_data)
        if sz_etf[0][:3] == ["证券代码", "证券简称", "拟合指数"]:
            etf = {row[0]: _clean(row[2]) for row in sz_etf[1:]}
    sz = _sheet(sz_data)
    if sz[0][:5] != ["基金代码", "基金简称", "基金类别", "投资类别", "上市日期"]:
        raise ValueError("深交所表头有变化，请核对")
    for row in sz[1:]:
        code, name, kind, _, day, _, company = row[:7]
        kind = {"不动产基金": "REIT", "基础设施基金": "REIT"}.get(kind, kind)
        rows.append(dict(code=code, name=name, kind=kind, market="SZ", listed=day,
                         company=company, index=etf.get(code, "")))
    counts = Counter(row["market"] for row in rows)
    if min(counts["SH"], counts["SZ"]) < 800 or len({row["code"] for row in rows}) != len(rows):
        raise ValueError("交易所名录有重复或严重缺失，保留原数据")
    if any(not re.fullmatch(r"\d{6}", r["code"]) or not r["name"] for r in rows):
        raise ValueError("基金代码或简称异常")
    return sorted(rows, key=lambda row: row["code"])


def fetch_listed():
    with ThreadPoolExecutor(max_workers=3) as pool:
        sh, sz, etf = (pool.submit(_get, url) for url in (SH_URL, SZ_URL, SZ_ETF_URL))
        try:
            extra = etf.result()
        except (ValueError, requests.RequestException):
            extra = None
        return parse_listed(sh.result(), sz.result(), extra)


if __name__ == "__main__":
    funds = fetch_listed()
    out = Path(__file__).with_name("listed.json")
    temporary = out.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(funds, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temporary.replace(out)
    print(len(funds), Counter((f["market"], f["kind"]) for f in funds))
