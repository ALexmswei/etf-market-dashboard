# -*- coding: utf-8 -*-
"""三渠道免费一致预期采集（东财一致预期 / 同花顺盈利预测 / 东财研报聚合）。

输出 data/consensus.json：
  stocks: {code: {name, price: [{d,c}], channels: {em,ths,broker}, snapshots: [{date, em, ths, broker}]}}
近三年 PE NTM 历史 = 现价(前复权) ÷ 最新 NTM 一致预期 EPS（近似回算），
每日快照为真实记录，逐步积累。
"""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data" / "consensus.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/136.0 Safari/537.36",
    "Accept": "*/*",
}

STOCKS = {
    "000933": ("神火股份", "sz"),
    "000807": ("云铝股份", "sz"),
    "600595": ("中孚实业", "sh"),
    "601088": ("中国神华", "sh"),
    "601225": ("陕西煤业", "sh"),
    "600985": ("淮北矿业", "sh"),
    "601699": ("潞安环能", "sh"),
    "000983": ("山西焦煤", "sz"),
    "601898": ("中煤能源", "sh"),
    "600546": ("山煤国际", "sh"),
}


def http_get(url, referer=None, timeout=25, retries=3, params=None):
    last = None
    for attempt in range(retries):
        try:
            r = requests.get(url, params=params, headers={**HEADERS, **({"Referer": referer} if referer else {})}, timeout=timeout)
            r.raise_for_status()
            return r
        except Exception as error:  # noqa: BLE001
            last = error
            time.sleep(1 + attempt)
    raise RuntimeError(f"请求失败 {url}: {last}")


def ntm_eps(fy1, fy2, today=None):
    """NTM EPS：按 FY1 剩余月份加权 FY1/FY2。"""
    if not fy1:
        return fy2 or None
    if not fy2:
        return fy1
    today = today or date.today()
    fy1_end = date(today.year, 12, 31)
    remain_days = max(0, (fy1_end - today).days)
    w = remain_days / 365.0
    return round(fy1 * w + fy2 * (1 - w), 4)


def fetch_price(code, market):
    r = http_get(
        "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
        params={"param": f"{market}{code},day,,,760,qfq"},
    )
    data = r.json().get("data", {}).get(f"{market}{code}", {})
    rows = data.get("qfqday") or data.get("day") or []
    series = [{"d": row[0], "c": float(row[2])} for row in rows if row and len(row) > 2]
    if not series:
        raise RuntimeError("股价序列为空")
    return series


def fetch_em(code, market):
    """东方财富 F10 盈利预测（一致预期口径）。"""
    r = http_get(
        f"https://emweb.securities.eastmoney.com/PC_HSF10/ProfitForecast/PageAjax?code={market.upper()}{code}",
        referer="https://emweb.securities.eastmoney.com/",
    )
    data = r.json()
    chart = data.get("yctj_chart") or []
    years = []
    for row in chart:
        years.append({
            "year": row.get("YEAR"),
            "mark": row.get("YEAR_MARK"),
            "eps": row.get("EPS"),
            "pe": row.get("PE"),
            "np": row.get("PARENT_NETPROFIT"),
            "roe": row.get("ROE"),
        })
    forecasts = [y for y in years if y["mark"] == "E" and y["eps"]]
    orgs = (data.get("pjtj") or [{}])[0].get("RATING_ORG_NUM")
    fy1 = forecasts[0] if len(forecasts) > 0 else None
    fy2 = forecasts[1] if len(forecasts) > 1 else None
    return {
        "fy1": {"year": fy1["year"], "eps": fy1["eps"], "np": fy1["np"]} if fy1 else None,
        "fy2": {"year": fy2["year"], "eps": fy2["eps"], "np": fy2["np"]} if fy2 else None,
        "orgCount": orgs,
        "source": "东方财富",
    }


def fetch_ths(code):
    """同花顺 F10 盈利预测（worth 页内嵌数据）。"""
    r = http_get(f"https://basic.10jqka.com.cn/{code}/worth.html", referer="https://basic.10jqka.com.cn/")
    text = r.content.decode("gbk", errors="replace")
    m = re.search(r"\[\[\"\d{4}\",\"[\d.]+\",\"[\d.]+\",\"(?:SJ|YC)\"\][\s\S]*?\]\]", text)
    if not m:
        raise RuntimeError("同花顺页面未找到预测数据")
    rows = json.loads(m.group(0))
    forecasts = [row for row in rows if row[3] == "YC"]
    if not forecasts:
        raise RuntimeError("同花顺无预测年份")
    def pack(row):
        return {"year": int(row[0]), "eps": float(row[1]), "np": float(row[2])}
    return {
        "fy1": pack(forecasts[0]),
        "fy2": pack(forecasts[1]) if len(forecasts) > 1 else None,
        "orgCount": None,
        "source": "同花顺",
    }


def fetch_broker(code, market):
    """东财研报明细聚合（近200天卖方 EPS 平均，自算口径）。"""
    r = http_get(
        f"https://emweb.securities.eastmoney.com/PC_HSF10/ProfitForecast/PageAjax?code={market.upper()}{code}",
        referer="https://emweb.securities.eastmoney.com/",
    )
    rows = r.json().get("ycmx") or []
    cutoff = datetime.now() - timedelta(days=200)
    eps1_list, eps2_list = [], []
    for row in rows:
        try:
            pub = datetime.strptime(str(row.get("PUBLISH_DATE"))[:10], "%Y-%m-%d")
        except Exception:  # noqa: BLE001
            continue
        if pub < cutoff:
            continue
        if row.get("EPS2") is not None:
            eps1_list.append(float(row["EPS2"]))
        if row.get("EPS3") is not None:
            eps2_list.append(float(row["EPS3"]))
    if not eps1_list:
        raise RuntimeError("近200天无研报预测")
    avg = lambda xs: round(sum(xs) / len(xs), 4) if xs else None
    return {
        "fy1": {"year": None, "eps": avg(eps1_list), "np": None},
        "fy2": {"year": None, "eps": avg(eps2_list), "np": None} if eps2_list else None,
        "orgCount": len(eps1_list),
        "source": "卖方研报(自算)",
    }


def build_series(price, eps_ntm):
    return [{"d": p["d"], "v": round(p["c"] / eps_ntm, 2)} for p in price if eps_ntm]


def main():
    previous = {}
    if OUTPUT.exists():
        try:
            previous = json.loads(OUTPUT.read_text(encoding="utf-8")).get("stocks", {})
        except Exception:  # noqa: BLE001
            previous = {}
    today = date.today().isoformat()
    stocks = {}
    for code, (name, market) in STOCKS.items():
        entry = {"name": name, "channels": {}, "price": [], "snapshots": []}
        prev = previous.get(code, {})
        try:
            entry["price"] = fetch_price(code, market)
        except Exception as error:  # noqa: BLE001
            print(f"{name} 股价失败: {error}", flush=True)
            entry["price"] = prev.get("price", [])
        latest_close = entry["price"][-1]["c"] if entry["price"] else None
        for key, fn in (("em", fetch_em), ("ths", fetch_ths), ("broker", fetch_broker)):
            try:
                ch = fn(code, market) if fn is not fetch_ths else fn(code)
                eps_ntm = ntm_eps(
                    ch["fy1"]["eps"] if ch["fy1"] else None,
                    ch["fy2"]["eps"] if ch["fy2"] else None,
                )
                ch["ntm"] = {
                    "eps": eps_ntm,
                    "pe": round(latest_close / eps_ntm, 2) if (eps_ntm and latest_close) else None,
                }
                ch["series"] = build_series(entry["price"], eps_ntm) if eps_ntm else []
                entry["channels"][key] = ch
            except Exception as error:  # noqa: BLE001
                print(f"{name} {key} 失败: {error}", flush=True)
                if key in (prev.get("channels") or {}):
                    entry["channels"][key] = prev["channels"][key]
        # 今日快照
        snap = {"date": today}
        for key in ("em", "ths", "broker"):
            ch = entry["channels"].get(key)
            if ch and ch.get("ntm"):
                snap[key] = {"epsNtm": ch["ntm"]["eps"], "peNtm": ch["ntm"]["pe"]}
        old_snaps = [s for s in (prev.get("snapshots") or []) if s.get("date") != today]
        entry["snapshots"] = (old_snaps + [snap])[-1100:]
        stocks[code] = entry
        print(f"{name}: em={entry['channels'].get('em', {}).get('ntm', {}).get('pe')} "
              f"ths={entry['channels'].get('ths', {}).get('ntm', {}).get('pe')} "
              f"broker={entry['channels'].get('broker', {}).get('ntm', {}).get('pe')}", flush=True)
    payload = {
        "updatedAt": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"),
        "stocks": stocks,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"已写入 {OUTPUT.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
