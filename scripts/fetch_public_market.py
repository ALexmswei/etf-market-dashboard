# -*- coding: utf-8 -*-
"""自有公开数据看板抓取脚本（不依赖 stockeasy 登录）。

数据源（全部公开）：
  - ETF 份额：上交所基金规模接口（沪深300/中证500/红利 ETF，均为上交所基金）
  - 融资融券：东方财富数据中心公开汇总（沪深交易所披露数据）
  - 煤炭价格：CCTD 中国煤炭市场网（复用 fetch_commodity_data.py）
  - 电解铝/氧化铝：SMM 上海有色网（复用 fetch_commodity_data.py）
  - 电解铜/碳酸锂：上期所/广期所主力合约日线（东方财富行情接口）

输出 data/market-data.json，结构与年华数据快照兼容，由 stockeasy-mirror.js 渲染。
"""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import date, timedelta, datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_commodity_data as commodity  # noqa: E402
import fetch_etf_data as etf  # noqa: E402  # 复用深交所接口

OUTPUT = ROOT / "data" / "market-data.json"
SSE_URL = "https://query.sse.com.cn/commonQuery.do"
SSE_SQL_ID = "COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L"
SSE_REFERER = "https://www.sse.com.cn/market/funddata/volumn/etfvolumn/"
START_DATE = date(2026, 1, 5)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/136.0 Safari/537.36"
    ),
    "Accept": "application/json,text/plain,*/*",
}

ETF_BOARDS = {
    "hs300_etf_shares": {
        "category": "沪深300",
        "funds": [
            ("510300", "沪深300ETF华泰柏瑞", "SSE"),
            ("510310", "沪深300ETF易方达", "SSE"),
            ("510330", "沪深300ETF华夏", "SSE"),
            ("510360", "沪深300ETF广发", "SSE"),
            ("515330", "沪深300ETF天弘", "SSE"),
        ],
    },
    "csi500_etf_shares": {
        "category": "中证500",
        "funds": [
            ("510500", "中证500ETF南方", "SSE"),
            ("510510", "中证500ETF广发", "SSE"),
            ("510580", "中证500ETF易方达", "SSE"),
            ("512500", "中证500ETF华夏", "SSE"),
            ("512510", "中证500ETF华泰柏瑞", "SSE"),
        ],
    },
    "dividend_etf_shares": {
        "category": "红利",
        "funds": [
            ("510880", "红利ETF华泰柏瑞", "SSE"),
            ("512890", "红利低波ETF华泰柏瑞", "SSE"),
            ("515180", "红利ETF易方达", "SSE"),
            ("515450", "红利低波50ETF南方", "SSE"),
            ("563020", "红利低波ETF易方达", "SSE"),
        ],
    },
    "cyb_etf_shares": {
        "category": "创业板",
        "funds": [
            ("159915", "创业板ETF易方达", "SZSE"),
            ("159948", "创业板ETF南方", "SZSE"),
            ("159949", "创业板50ETF华安", "SZSE"),
            ("159952", "创业板ETF广发", "SZSE"),
            ("159957", "创业板ETF华夏", "SZSE"),
        ],
    },
    "star_etf_shares": {
        "category": "科创50",
        "funds": [
            ("588000", "科创50ETF华夏", "SSE"),
            ("588080", "科创50ETF易方达", "SSE"),
            ("588170", "科创半导体ETF华夏", "SSE"),
            ("588200", "科创芯片ETF嘉实", "SSE"),
            ("588710", "科创半导体设备ETF华泰柏瑞", "SSE"),
        ],
    },
    "nonf_etf_shares": {
        "category": "有色",
        "funds": [
            ("512400", "有色金属ETF南方", "SSE"),
            ("512940", "有色ETF华安", "SSE"),
            ("516650", "有色金属ETF华夏", "SSE"),
            ("560290", "有色ETF景顺", "SSE"),
            ("560860", "工业有色ETF万家", "SSE"),
        ],
    },
}


def weekdays(start: date, end: date):
    current = start
    while current <= end:
        if current.weekday() < 5:
            yield current
        current += timedelta(days=1)


def request_json(session: requests.Session, url: str, params: dict, referer: str):
    last_error = None
    for attempt in range(3):
        try:
            response = session.get(
                url,
                params=params,
                headers={**HEADERS, "Referer": referer},
                timeout=30,
            )
            response.raise_for_status()
            text = response.text
            if text.startswith("jsonpCallback("):
                text = text[len("jsonpCallback(") : -1]
            return json.loads(text)
        except Exception as error:  # noqa: BLE001
            last_error = error
            time.sleep(0.5 + attempt)
    raise RuntimeError(f"请求失败 {url}: {last_error}")


def fetch_etf_shares(end_date: date) -> dict:
    """上交所基金按日抓取（一次请求覆盖全部上交所代码）；深交所基金按基金抓取。"""
    sse_codes = {
        code
        for board in ETF_BOARDS.values()
        for code, _name, exchange in board["funds"]
        if exchange == "SSE"
    }
    records: dict[tuple[str, str], float] = {}
    session = requests.Session()
    for day in weekdays(START_DATE, end_date):
        payload = request_json(
            session,
            SSE_URL,
            {
                "jsonCallBack": "jsonpCallback",
                "isPagination": "true",
                "pageHelp.pageSize": 2000,
                "pageHelp.pageNo": 1,
                "pageHelp.beginPage": 1,
                "pageHelp.cacheSize": 1,
                "pageHelp.endPage": 1,
                "sqlId": SSE_SQL_ID,
                "STAT_DATE": day.isoformat(),
            },
            SSE_REFERER,
        )
        data_rows = payload.get("pageHelp", {}).get("data", []) or []
        day_values = {}
        for row in data_rows:
            code = str(row.get("SEC_CODE", "")).zfill(6)
            if code in sse_codes and row.get("TOT_VOL") not in (None, "", "-"):
                day_values[code] = float(row["TOT_VOL"])  # 单位：万份
        if day_values:
            for code, value in day_values.items():
                records[(day.isoformat(), code)] = value
        if len(day_values) < len(sse_codes):
            print(f"SSE {day}: {len(day_values)}/{len(sse_codes)} 只基金有数据", flush=True)

    szse_codes = [
        code
        for board in ETF_BOARDS.values()
        for code, _name, exchange in board["funds"]
        if exchange == "SZSE"
    ]
    # 深交所接口限制单次查询跨度且有频率限制：30 天窗口 + 重试 + 间隔
    chunk_days = 30
    chunks = []
    cursor = START_DATE
    while cursor <= end_date:
        chunks.append((cursor, min(cursor + timedelta(days=chunk_days - 1), end_date)))
        cursor = cursor + timedelta(days=chunk_days)
    def fetch_szse_fund(code):
        values = {}
        for round_no in range(2):
            if round_no:
                print(f"SZSE {code}: 整体重试第{round_no}轮", flush=True)
                time.sleep(15)
            for chunk_start, chunk_end in chunks:
                chunk_values = None
                for attempt in range(4):
                    try:
                        chunk_values = etf.fetch_szse_code(
                            session, code, chunk_start, chunk_end
                        )
                        break
                    except RuntimeError as error:
                        print(
                            f"SZSE {code} {chunk_start}~{chunk_end} "
                            f"第{attempt + 1}次失败: {error}",
                            flush=True,
                        )
                        time.sleep(1.5 + attempt)
                if chunk_values:
                    values.update(chunk_values)
                time.sleep(0.4)
            if values:
                break
        return values

    for code in szse_codes:
        values = fetch_szse_fund(code)
        for day_str, value_yi in values.items():
            records[(day_str, code)] = round(value_yi * 10000, 4)  # 亿份 -> 万份
        print(f"SZSE {code}: {len(values)} 行", flush=True)

    series = {}
    for key, board in ETF_BOARDS.items():
        name_by_code = {code: name for code, name, _exchange in board["funds"]}
        rows = []
        for day_str, code in sorted(records.keys(), key=lambda k: (k[0], k[1])):
            if code not in name_by_code:
                continue
            rows.append(
                {
                    "日期": day_str,
                    "基金代码": int(code),
                    "基金简称": name_by_code[code],
                    "总份额(万份)": records[(day_str, code)],
                    "类别": board["category"],
                }
            )
        series[key] = rows
        print(f"{key}: {len(rows)} 行", flush=True)
    return series


def fetch_margin(rows_count: int = 300) -> list:
    """融资融券市场合计（东方财富数据中心公开汇总，口径：沪深北）。"""
    response = requests.get(
        "https://datacenter-web.eastmoney.com/api/data/v1/get",
        params={
            "reportName": "RPTA_RZRQ_LSHJ",
            "columns": "ALL",
            "sortColumns": "dim_date",
            "sortTypes": "-1",
            "pageSize": rows_count,
            "pageNumber": 1,
            "source": "WEB",
            "client": "WEB",
        },
        headers={**HEADERS, "Referer": "https://data.eastmoney.com/"},
        timeout=30,
    )
    response.raise_for_status()
    data = (response.json().get("result") or {}).get("data") or []
    rows = []
    for item in reversed(data):  # 升序
        rows.append(
            {
                "日期": str(item["DIM_DATE"])[:10],
                "融资余额(亿)": round(float(item["RZYE"]) / 1e8, 2),
                "融资买入额(亿)": round(float(item["RZMRE"]) / 1e8, 2),
                "融资偿还额(亿)": round(float(item["RZCHE"]) / 1e8, 2),
                "融券余量(亿股)": round(float(item["RQYL"]) / 1e8, 2),
                "融券余量金额(亿)": round(float(item["RQYE"]) / 1e8, 2),
                "融资融券余额(亿)": round(float(item["RZRQYE"]) / 1e8, 2),
            }
        )
    print(f"margin_data: {len(rows)} 行", flush=True)
    return rows


def fetch_futures_kline(symbol: str, limit: int = 500) -> list:
    """Sina futures daily kline (public). symbol: CU0 copper, LC0 lithium."""
    last_error = None
    for attempt in range(4):
        try:
            response = requests.get(
                'https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20t=/InnerFuturesNewService.getDailyKLine',
                params={"symbol": symbol},
                headers={
                    **HEADERS,
                    "Referer": "https://finance.sina.com.cn/",
                },
                timeout=30,
            )
            response.raise_for_status()
            text = response.text.strip()
            start = text.index("(")
            payload = text[start + 1 :].rstrip(")").rstrip(";").rstrip(")")
            parsed = json.loads(payload)
            break
        except Exception as error:  # noqa: BLE001
            last_error = error
            time.sleep(1.5 + attempt)
    else:
        raise RuntimeError(f"future kline failed {symbol}: {last_error}")
    rows = []
    for item in parsed:
        try:
            rows.append(
                {
                    "date": item["d"],
                    "open": float(item["o"]),
                    "close": float(item["c"]),
                    "high": float(item["h"]),
                    "low": float(item["l"]),
                }
            )
        except (KeyError, ValueError, TypeError):
            continue
    return rows[-limit:]


def build_copper() -> list:
    rows = fetch_futures_kline("CU0")
    out = []
    for i, row in enumerate(rows):
        change = round(row["close"] - rows[i - 1]["close"], 2) if i else None
        out.append(
            {
                "date": row["date"],
                "cu_avg": row["close"],
                "cu_min": row["low"],
                "cu_max": row["high"],
                "cu_change": change,
            }
        )
    print(f"copper: {len(out)} 行", flush=True)
    return out


def build_lithium() -> list:
    rows = fetch_futures_kline("LC0")
    out = [{"date": row["date"], "li_price": row["close"]} for row in rows]
    print(f"lithium: {len(out)} 行", flush=True)
    return out


def build_coal() -> list:
    history = commodity.fetch_cctd_history()
    rows = []
    for item in history.get("observations", []):
        rows.append(
            {
                "日期": item["date"],
                "Q5500K(元/吨)": item.get("q5500"),
                "Q5000K(元/吨)": item.get("q5000"),
                "Q4500K(元/吨)": item.get("q4500"),
            }
        )
    print(f"coal_data: {len(rows)} 行", flush=True)
    return rows


def build_aluminum() -> list:
    smm = commodity.fetch_smm_history()
    rows = []
    for item in smm.get("observations", []):
        rows.append(
            {
                "date": item["date"],
                "al_avg": item.get("a00Average"),
                "al_change": item.get("a00Change"),
                "ao_avg": item.get("aluminaAverage"),
                "ao_change": item.get("aluminaChange"),
            }
        )
    print(f"aluminum: {len(rows)} 行", flush=True)
    return rows


def main() -> int:
    end_date = date.today()
    series = {}
    series.update(fetch_etf_shares(end_date))
    def safe(key, builder):
        try:
            series[key] = builder()
        except Exception as error:  # noqa: BLE001
            print(f"{key} 抓取失败，本次跳过: {error}", flush=True)
            series[key] = []

    series["margin_data"] = fetch_margin()
    safe("coal_data", build_coal)
    safe("aluminum", build_aluminum)
    safe("copper", build_copper)
    safe("lithium", build_lithium)

    tz = timezone(timedelta(hours=8))
    payload = {
        "updatedAt": time.time() * 1000,
        "snapshotTime": datetime.now(tz).strftime("%Y-%m-%d %H:%M"),
        "sources": [
            "上海证券交易所 / 深圳证券交易所（ETF 规模）",
            "东方财富数据中心（融资融券汇总）、新浪财经（期货日线）",
            "CCTD 中国煤炭市场网",
            "SMM 上海有色网",
        ],
        "series": series,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    print(f"已写入 {OUTPUT.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
