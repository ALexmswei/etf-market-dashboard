# -*- coding: utf-8 -*-
"""自有公开数据看板抓取脚本（不依赖 stockeasy 登录）。

数据源（全部公开）：
  - ETF 份额：上交所基金规模接口（沪深300/中证500/红利 ETF，均为上交所基金）
  - 融资融券：东方财富数据中心公开汇总（沪深交易所披露数据）
  - 煤炭价格：CCTD 中国煤炭市场网（复用 fetch_commodity_data.py）
  - 喷吹煤竞拍成交价：中国太原煤炭交易中心「市场快讯」（fetch_pci_coal.py）
  - 电解铝/氧化铝：SMM 上海有色网（复用 fetch_commodity_data.py）
  - 电解铜/碳酸锂：上期所/广期所主力合约日线（东方财富行情接口）

输出 data/market-data.json，结构与年华数据快照兼容，由 stockeasy-mirror.js 渲染。
"""
from __future__ import annotations

import io
import json
import re
import sys
import time
from datetime import date, timedelta, datetime, timezone
from pathlib import Path

import requests

try:
    import fitz  # PyMuPDF: 解析长电季度公告 PDF
except ImportError:  # pragma: no cover
    fitz = None
try:
    import openpyxl  # 解析外管局官方储备资产 xlsx
except ImportError:  # pragma: no cover
    openpyxl = None

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_commodity_data as commodity  # noqa: E402
import fetch_etf_data as etf  # noqa: E402  # 复用深交所接口
import fetch_pci_coal as pci_coal  # noqa: E402
import netutil  # noqa: E402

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
    for attempt in range(4):
        try:
            response = session.get(
                url,
                params=params,
                headers={**HEADERS, "Referer": referer},
                timeout=(10, 30),
            )
            response.raise_for_status()
            text = response.text
            if text.startswith("jsonpCallback("):
                text = text[len("jsonpCallback(") : -1]
            return json.loads(text)
        except Exception as error:  # noqa: BLE001
            last_error = error
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"请求失败 {url}: {last_error}")


def fetch_etf_shares(end_date: date, previous: dict | None = None) -> dict:
    """上交所基金按日抓取（一次请求覆盖全部上交所代码）；深交所基金按基金抓取。"""
    sse_codes = {
        code
        for board in ETF_BOARDS.values()
        for code, _name, exchange in board["funds"]
        if exchange == "SSE"
    }
    records: dict[tuple[str, str], float] = {}
    # 先用上次结果打底：某个代码/日期本次抓取失败时，自然沿用旧值而不是丢数据
    for rows in (previous or {}).values():
        for row in rows or []:
            try:
                day_str = str(row["日期"])[:10]
                code = str(row["基金代码"]).zfill(6)
                value = float(row["总份额(万份)"])
            except (KeyError, TypeError, ValueError):
                continue
            records[(day_str, code)] = value
    # 已有历史时只回补最近 14 天：既避免每次重抓整年（GitHub 运行器上很慢），
    # 也大幅减少深交所接口的请求数，降低被限流/拒绝连接的概率。
    latest_existing = max(
        (date.fromisoformat(day_str) for day_str, _code in records), default=None
    )
    refresh_start = (
        max(START_DATE, latest_existing - timedelta(days=14))
        if latest_existing
        else START_DATE
    )
    session = requests.Session()
    for day in weekdays(refresh_start, end_date):
        try:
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
        except Exception as error:  # noqa: BLE001
            print(f"SSE {day} 抓取失败，保留旧数据: {error}", flush=True)
            continue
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
    szse_deadline = time.time() + 10 * 60
    chunk_days = 30
    chunks = []
    cursor = refresh_start
    while cursor <= end_date:
        chunks.append((cursor, min(cursor + timedelta(days=chunk_days - 1), end_date)))
        cursor = cursor + timedelta(days=chunk_days)
    def fetch_szse_fund(code):
        values = {}
        for round_no in range(2):
            if round_no:
                print(f"SZSE {code}: 整体重试第{round_no}轮", flush=True)
                time.sleep(10)
            for chunk_start, chunk_end in chunks:
                if time.time() > szse_deadline:
                    print(f"SZSE {code}: 超过时间预算，跳过剩余分片", flush=True)
                    return values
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
                        time.sleep(1.2 + attempt)
                if chunk_values:
                    values.update(chunk_values)
                time.sleep(0.4)
            if values:
                break
        return values

    for code in szse_codes:
        if time.time() > szse_deadline:
            print(f"SZSE {code}: 超过时间预算，保留上次数据", flush=True)
            break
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


def build_pci_coal(previous: list) -> list:
    """喷吹煤竞拍成交价：增量抓取太原煤炭交易中心快讯，与上次数据合并去重。"""
    return pci_coal.merge_history(previous)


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


def fetch_yangtze_power() -> list:
    """长江电力季度发电量公告（巨潮资讯公开PDF），提取来水与发电量。"""
    if fitz is None:
        raise RuntimeError("PyMuPDF 未安装")
    session = requests.Session()
    session.headers.update(HEADERS)
    response = session.post(
        "http://www.cninfo.com.cn/new/hisAnnouncement/query",
        headers={
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Referer": "http://www.cninfo.com.cn/new/disclosure/stock?stockCode=600900",
        },
        data={
            "pageNum": "1",
            "pageSize": "50",
            "column": "sse",
            "tabName": "fulltext",
            "plate": "sh",
            "stock": "600900,gssh0600900",
            "searchkey": "发电量",
            "secDate": "",
            "category": "",
            "trade": "",
            "seDate": "2020-01-01~2099-12-31",
            "sortName": "",
            "sortType": "",
            "isHLtitle": "true",
        },
        timeout=30,
    )
    response.raise_for_status()
    announcements = (response.json().get("announcements") or [])
    quarter_map = {"一季度": "第一季度", "半年度": "半年度", "三季度": "第三季度", "四季度": "第四季度"}
    quarter_code = {"一季度": "Q1", "半年度": "Q2", "三季度": "Q3", "四季度": "Q4"}
    rows = []
    for ann in announcements:
        title = re.sub(r"<[^>]+>", "", ann.get("announcementTitle") or "")
        year_m = re.search(r"(\d{4})\s*年", title)
        q_m = next((q for q in quarter_map if q in title), None)
        if not (year_m and q_m):
            continue
        url = "http://static.cninfo.com.cn/" + ann["adjunctUrl"]
        try:
            pdf = session.get(url, timeout=40)
            doc = fitz.open(stream=pdf.content, filetype="pdf")
            text = "".join(page.get_text() for page in doc)
        except Exception as error:  # noqa: BLE001
            print(f"公告解析失败 {title}: {error}", flush=True)
            continue
        flat = re.sub(r"\s+", "", text)
        inflow_m = re.search(
            r"三峡水库来水总量约(\d+(?:\.\d+)?)亿立方米，较上年同期偏(丰|枯)(\d+(?:\.\d+)?)%", flat
        )
        gen_m = re.search(
            r"第[一二三四]季度公司境内所属六座梯级电站总发电量约(\d+(?:\.\d+)?)亿千瓦时，"
            r"较上年同期(增加|减少)(\d+(?:\.\d+)?)%",
            flat,
        )
        sx_m = re.search(r"三峡电站(-?\d+(?:\.\d+)?)(-?\d+(?:\.\d+)?)(-?\d+(?:\.\d+)?)(-?\d+(?:\.\d+)?)", flat)
        total_m = re.search(r"合计(-?\d+(?:\.\d+)?)(-?\d+(?:\.\d+)?)(-?\d+(?:\.\d+)?)(-?\d+(?:\.\d+)?)", flat)
        if not (inflow_m or gen_m or sx_m):
            continue
        report_date = datetime.fromtimestamp(ann["announcementTime"] / 1000).strftime("%Y-%m-%d")
        rows.append(
            {
                "period_code_q": f"{year_m.group(1)}{quarter_code[q_m]}",
                "period_name_q": quarter_map[q_m],
                "report_date": report_date,
                "title": title,
                "inflow": float(inflow_m.group(1)) if inflow_m else None,
                "inflow_yoy": (
                    float(inflow_m.group(3)) * (1 if inflow_m.group(2) == "丰" else -1)
                    if inflow_m
                    else None
                ),
                "total_gen_q": float(gen_m.group(1)) if gen_m else (
                    float(total_m.group(1)) if total_m else None
                ),
                "total_gen_q_yoy": (
                    float(gen_m.group(3)) * (1 if gen_m.group(2) == "增加" else -1)
                    if gen_m
                    else (float(total_m.group(2)) if total_m else None)
                ),
                "sanxia_q": float(sx_m.group(1)) if sx_m else None,
                "sanxia_q_yoy": float(sx_m.group(2)) if sx_m else None,
            }
        )
    rows.sort(key=lambda r: r["report_date"])
    print(f"yangtze_power: {len(rows)} 行", flush=True)
    return rows


def fetch_gold_reserve() -> list:
    """央行黄金储备：外管局《官方储备资产》当年度表格（黄金按亿美元估值）。"""
    if openpyxl is None:
        raise RuntimeError("openpyxl 未安装")
    session = requests.Session()
    session.headers.update(HEADERS)
    home = session.get("https://www.safe.gov.cn/safe/index.html", timeout=30)
    home.encoding = "utf-8"
    link_m = re.search(r'href="([^"]+)"[^>]*>[^<]*官方储备资产[^<]*<', home.text)
    if not link_m:
        raise RuntimeError("外管局首页未找到《官方储备资产》入口")
    page_url = "https://www.safe.gov.cn" + link_m.group(1)
    page = session.get(page_url, timeout=30)
    page.encoding = "utf-8"
    xlsx_m = re.search(r'href="([^"]+\.xlsx)"', page.text)
    if not xlsx_m:
        raise RuntimeError("储备资产页面未找到 xlsx 附件")
    xlsx_url = "https://www.safe.gov.cn" + xlsx_m.group(1)
    workbook = openpyxl.load_workbook(
        io.BytesIO(session.get(xlsx_url, timeout=60).content), data_only=True
    )
    sheet = workbook.active
    header = None
    gold_row = None
    for row in sheet.iter_rows(values_only=True):
        cells = list(row)
        if header is None and any(isinstance(c, str) and "Item" in c for c in cells):
            header = cells
            continue
        if header and any(isinstance(c, str) and "黄金" in c for c in cells):
            gold_row = cells
            break
    if not (header and gold_row):
        raise RuntimeError("储备资产表未解析到黄金行")
    rows = []
    for idx, cell in enumerate(header):
        if isinstance(cell, (int, float)) and 1900 < cell < 2100:
            month = f"{int(cell)}.{int(round((cell - int(cell)) * 100)):02d}"
            raw = gold_row[idx] if idx < len(gold_row) else None
            if isinstance(raw, (int, float)):
                value = float(raw)
            elif isinstance(raw, str):
                try:
                    value = float(raw.replace("\xa0", "").strip())
                except ValueError:
                    continue
            else:
                continue
            rows.append({"date": month, "gold_usd": round(value, 2)})
    print(f"gold_reserve: {len(rows)} 行", flush=True)
    return rows


THREE_GORGES_URL = "http://www.cjh.com.cn/sqindex.html"
THREE_GORGES_HISTORY = ROOT / "data" / "three-gorges-history.json"


def fetch_three_gorges_level() -> list:
    """三峡水库实时水位：长江水文网 sqindex 内嵌 JSON，按日留存历史。"""
    session = requests.Session()
    session.headers.update(HEADERS)
    response = session.get(THREE_GORGES_URL, timeout=30)
    response.encoding = "utf-8"
    data_m = re.search(r"var\s+sssq\s*=\s*(\[.*?\]);", response.text, re.S)
    if not data_m:
        raise RuntimeError("长江水文网页面未找到水情数据")
    stations = json.loads(data_m.group(1))
    station = next((s for s in stations if str(s.get("stcd")) == "60106980"), None)
    if not station:
        raise RuntimeError("未找到三峡水库测站数据")
    ts = int(station.get("tm", 0)) // 1000
    latest = {
        "timestamp": ts,
        "datetime": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"),
        "level": float(station.get("z")) if station.get("z") not in (None, "") else None,
        "inflow": float(station["q"]) if station.get("q") not in (None, "") else None,
        "outflow": float(station["oq"]) if station.get("oq") not in (None, "") else None,
    }
    history = {"rows": []}
    if THREE_GORGES_HISTORY.exists():
        try:
            history = json.loads(THREE_GORGES_HISTORY.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            history = {"rows": []}
    rows = history.get("rows", [])
    if not rows or rows[-1].get("timestamp") != latest["timestamp"]:
        rows.append(latest)
        rows = rows[-400:]
        history = {
            "updatedAt": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"),
            "rows": rows,
        }
        THREE_GORGES_HISTORY.write_text(
            json.dumps(history, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
    print(f"three_gorges_level: {len(rows)} 行（最新 {latest['datetime']}）", flush=True)
    return rows


def main() -> int:
    netutil.prefer_ipv4()
    end_date = date.today()
    series = {}
    previous = {}
    if OUTPUT.exists():
        try:
            previous = json.loads(OUTPUT.read_text(encoding="utf-8")).get("series", {})
        except Exception:  # noqa: BLE001
            previous = {}

    def safe(key, builder):
        try:
            series[key] = builder()
        except Exception as error:  # noqa: BLE001
            fallback = previous.get(key, [])
            print(f"{key} 抓取失败，沿用上次数据 {len(fallback)} 条: {error}", flush=True)
            series[key] = fallback

    try:
        series.update(fetch_etf_shares(end_date, previous))
    except Exception as error:  # noqa: BLE001
        print(f"ETF 份额抓取失败，沿用上次数据: {error}", flush=True)
        for key in ETF_BOARDS:
            series[key] = previous.get(key, [])

    safe("margin_data", fetch_margin)
    safe("coal_data", build_coal)
    safe("pci_coal", lambda: build_pci_coal(previous.get("pci_coal", [])))
    safe("aluminum", build_aluminum)
    safe("copper", build_copper)
    safe("lithium", build_lithium)
    safe("yangtze_power", fetch_yangtze_power)
    safe("gold_reserve", fetch_gold_reserve)
    safe("three_gorges_level", fetch_three_gorges_level)

    tz = timezone(timedelta(hours=8))
    payload = {
        "updatedAt": time.time() * 1000,
        "snapshotTime": datetime.now(tz).strftime("%Y-%m-%d %H:%M"),
        "sources": [
            "上海证券交易所 / 深圳证券交易所（ETF 规模）",
            "东方财富数据中心（融资融券汇总）、新浪财经（期货日线）",
            "CCTD 中国煤炭市场网",
            "中国太原煤炭交易中心（喷吹煤竞拍成交）",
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
