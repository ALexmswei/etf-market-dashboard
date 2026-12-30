# -*- coding: utf-8 -*-
"""喷吹煤竞拍成交价 —— 中国太原煤炭交易中心「市场快讯」公开列表。

列表页：
  https://www.ctctc.cn/main/news/flashnewlist.jspx?nodeid=323&kw=喷吹&tag=&pageNumber=N
每条快讯形如：
  喷吹煤竞价快讯：12月30日，晋中左权地区喷吹精煤（发热量≥6400硫≤1.4灰≤12挥发11-16水≤12）
  成交均价1252元/吨，较上个交易日（12月26日）上涨1元/吨。

本模块只做两件事：
  1. 抓取并解析「喷吹煤竞价快讯」列表（按发布时间倒序，分页）；
  2. 与已有历史合并、去重、按成交日期排序，得到可长期累积的竞拍成交记录。

被 fetch_public_market.py 调用，写入 market-data.json 的 series.pci_coal。
"""
from __future__ import annotations

import re
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import netutil  # noqa: E402

LIST_URL = "https://www.ctctc.cn/main/news/flashnewlist.jspx"
KEYWORD = "喷吹"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/136.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,*/*",
    "Accept-Language": "zh-CN,zh;q=0.9",
}

ITEM_RE = re.compile(
    r"<li>\s*<div class=\"list-data\">(.*?)</div>\s*"
    r"<div class=\"list-desc\">\s*<p>(.*?)</p>",
    re.S,
)
NEWS_RE = re.compile(
    r"喷吹煤竞价快讯[：:]\s*(\d{1,3})\s*月\s*(\d{1,2})\s*日\s*[，,]\s*"
    r"(.+?)\s*[（(]\s*(.+?)\s*[）)]\s*(.*?)\s*成交均价价?\s*(\d+)\s*元/吨(.*)"
)
KIND_RE = re.compile(r"^(.*?)(?:地区|区)?\s*(低硫)?\s*(无烟喷吹精煤|喷吹精煤|喷吹原煤|喷吹煤|贫瘦精煤)$")


def fetch_page(session: requests.Session, page: int):
    """抓取一页搜索结果，返回 [(发布时间, 快讯正文), ...]。"""
    last_error = None
    for attempt in range(4):
        try:
            response = session.get(
                LIST_URL,
                params={"nodeid": "323", "kw": KEYWORD, "tag": "", "pageNumber": page},
                headers=HEADERS,
                timeout=(10, 30),
            )
            response.raise_for_status()
            html = response.text
            items = []
            for match in ITEM_RE.finditer(html):
                published = match.group(1).replace("&nbsp;", " ").strip()
                text = re.sub(r"<[^>]+>", "", match.group(2)).strip()
                published = re.sub(r"\s+", " ", published)
                if text:
                    items.append((published, text))
            return items
        except Exception as error:  # noqa: BLE001
            last_error = error
            time.sleep(0.8 + attempt)
    raise RuntimeError(f"太原煤炭交易中心列表页 {page} 抓取失败: {last_error}")


def normalize_region(area: str):
    """把「晋中左权地区喷吹精煤」「长治屯留区喷吹原煤」拆成 (地区, 品种)。"""
    area = area.strip()
    match = KIND_RE.match(area)
    if not match:
        return area, ""
    region = (match.group(1) or "").strip()
    kind = match.group(3)
    return region or area, kind


def resolve_date(month: int, day: int, published: str):
    """成交日期通常等于或略早于发布日期；跨年或明显笔误（如「112月1日」）做修正。"""
    pub = date.fromisoformat(published[:10])
    while month > 12:
        month = int(str(month)[1:])
    try:
        trade_date = date(pub.year, month, day)
    except ValueError:
        return None
    if trade_date > pub:
        try:
            trade_date = date(pub.year - 1, month, day)
        except ValueError:
            return None
    return trade_date


def parse_news(published: str, text: str):
    if "喷吹煤竞价快讯" not in text:
        return None
    match = NEWS_RE.search(text)
    if not match:
        return None
    month, day = int(match.group(1)), int(match.group(2))
    trade_date = resolve_date(month, day, published)
    if trade_date is None:
        return None
    region, kind = normalize_region(match.group(3))
    spec = match.group(4).strip()
    mid = match.group(5).strip()
    if "港" in mid:
        region = f"{region}·港口平仓"
    price = int(match.group(6))
    tail = match.group(7) or ""
    change = None
    change_match = re.search(r"(上涨|下跌)\s*(\d+)\s*元/吨", tail)
    if change_match:
        change = int(change_match.group(2)) * (1 if change_match.group(1) == "上涨" else -1)
    elif "持平" in tail:
        change = 0
    return {
        "date": trade_date.isoformat(),
        "region": region,
        "kind": kind,
        "price": price,
        "change": change,
        "spec": spec,
        "published": published,
    }


def record_key(row: dict):
    """同一天、同地区、同品种、同成交价视为同一条快讯（列表里偶有重复发布）。"""
    return (row.get("date"), row.get("region"), row.get("kind"), row.get("price"))


def merge_history(previous, max_incremental_pages: int = 12, max_full_pages: int = 120):
    previous = [row for row in (previous or []) if isinstance(row, dict) and row.get("date")]
    latest_date = max((row["date"] for row in previous), default=None)
    cutoff = (
        (date.fromisoformat(latest_date) - timedelta(days=10)).isoformat()
        if latest_date
        else None
    )
    page_limit = max_incremental_pages if previous else max_full_pages

    session = requests.Session()
    fetched = []
    for page in range(1, page_limit + 1):
        items = fetch_page(session, page)
        if not items:
            break
        page_rows = []
        for published, text in items:
            row = parse_news(published, text)
            if row:
                page_rows.append(row)
        fetched.extend(page_rows)
        # 列表按发布时间倒序：翻到足够旧（或已无新内容）即可停止
        oldest_published = min((published[:10] for published, _text in items), default=None)
        if cutoff and oldest_published and oldest_published < cutoff:
            break
        if len(items) < 10:
            break
        time.sleep(0.35)

    merged = {}
    for row in previous:
        merged[record_key(row)] = row
    added = 0
    for row in fetched:
        key = record_key(row)
        if key not in merged:
            merged[key] = row
            added += 1
    rows = sorted(merged.values(), key=lambda row: (row["date"], row.get("published") or ""))
    print(
        f"pci_coal: 抓取 {len(fetched)} 条，新增 {added} 条，累计 {len(rows)} 条"
        f"（{rows[0]['date'] if rows else '-'} ~ {rows[-1]['date'] if rows else '-'}）",
        flush=True,
    )
    if not rows:
        raise RuntimeError("喷吹煤竞拍数据为空")
    return rows


def main():
    netutil.prefer_ipv4()
    rows = merge_history([])
    print("sample:", rows[-1])


if __name__ == "__main__":
    main()
