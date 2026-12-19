# -*- coding: utf-8 -*-
"""六渠道免费一致预期采集（17只股票，四大类）。

渠道：
  em       东方财富 F10 一致预期汇总
  ths      同花顺 F10 盈利预测（机构均值）
  broker200 东财研报明细 · 近200天平均
  broker90  东财研报明细 · 近90天平均
  latest    最新一篇研报
  emdc      东方财富数据中心预测汇总
输出 data/consensus.json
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

CATEGORIES = [
    ("coal", "煤矿", [
        ("601088", "中国神华", "sh"), ("601225", "陕西煤业", "sh"), ("601898", "中煤能源", "sh"),
        ("601699", "潞安环能", "sh"), ("600546", "山煤国际", "sh"), ("600985", "淮北矿业", "sh"),
        ("000983", "山西焦煤", "sz"),
    ]),
    ("nonferrous", "有色金属", [
        ("000807", "云铝股份", "sz"), ("000933", "神火股份", "sz"), ("600595", "中孚实业", "sh"),
        ("601899", "紫金矿业", "sh"),
    ]),
    ("power", "电力", [
        ("600900", "长江电力", "sh"), ("600011", "华能国际", "sh"), ("001286", "陕西能源", "sz"),
        ("600863", "内蒙华电", "sh"),
    ]),
    ("other", "其他", [
        ("600989", "宝丰能源", "sh"), ("601155", "新城控股", "sh"),
    ]),
]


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
    if not fy1:
        return fy2 or None
    if not fy2:
        return fy1
    today = today or date.today()
    remain = max(0, (date(today.year, 12, 31) - today).days)
    w = remain / 365.0
    return round(fy1 * w + fy2 * (1 - w), 4)


def fetch_price(code, market):
    r = http_get("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
                 params={"param": f"{market}{code},day,,,760,qfq"})
    data = r.json().get("data", {}).get(f"{market}{code}", {})
    rows = data.get("qfqday") or data.get("day") or []
    series = [{"d": row[0], "c": float(row[2])} for row in rows if row and len(row) > 2]
    if not series:
        raise RuntimeError("股价序列为空")
    return series


def em_payload(code, market):
    return http_get(
        f"https://emweb.securities.eastmoney.com/PC_HSF10/ProfitForecast/PageAjax?code={market.upper()}{code}",
        referer="https://emweb.securities.eastmoney.com/",
    ).json()


def channel_em(payload):
    chart = payload.get("yctj_chart") or []
    forecasts = [r for r in chart if r.get("YEAR_MARK") == "E" and r.get("EPS")]
    orgs = (payload.get("pjtj") or [{}])[0].get("RATING_ORG_NUM")
    if not forecasts:
        raise RuntimeError("无一致预期")
    return {
        "fy1": {"year": forecasts[0]["YEAR"], "eps": forecasts[0]["EPS"], "np": forecasts[0].get("PARENT_NETPROFIT")},
        "fy2": {"year": forecasts[1]["YEAR"], "eps": forecasts[1]["EPS"], "np": forecasts[1].get("PARENT_NETPROFIT")} if len(forecasts) > 1 else None,
        "orgCount": orgs,
    }


def channel_ths(code):
    r = http_get(f"https://basic.10jqka.com.cn/{code}/worth.html", referer="https://basic.10jqka.com.cn/")
    text = r.content.decode("gbk", errors="replace")
    m = re.search(r"\[\[\"\d{4}\",\"[\d.]+\",\"[\d.]+\",\"(?:SJ|YC)\"\][\s\S]*?\]\]", text)
    if not m:
        raise RuntimeError("同花顺页面未找到预测数据")
    rows = json.loads(m.group(0))
    forecasts = [row for row in rows if row[3] == "YC"]
    if not forecasts:
        raise RuntimeError("同花顺无预测年份")
    pack = lambda row: {"year": int(row[0]), "eps": float(row[1]), "np": float(row[2])}
    return {
        "fy1": pack(forecasts[0]),
        "fy2": pack(forecasts[1]) if len(forecasts) > 1 else None,
        "orgCount": None,
    }


def broker_rows(payload):
    rows = []
    for row in payload.get("ycmx") or []:
        try:
            pub = datetime.strptime(str(row.get("PUBLISH_DATE"))[:10], "%Y-%m-%d")
        except Exception:  # noqa: BLE001
            continue
        rows.append({
            "date": pub.strftime("%Y-%m-%d"),
            "ts": pub,
            "org": row.get("ORG_NAME_ABBR"),
            "researcher": row.get("RESEARCHER"),
            "rating": row.get("RATING"),
            "epsFy1": row.get("EPS2"),
            "epsFy2": row.get("EPS3"),
            "npFy1": row.get("PARENT_NETPROFIT2"),
        })
    rows.sort(key=lambda x: x["ts"], reverse=True)
    return rows


def channel_broker(rows, days):
    cutoff = datetime.now() - timedelta(days=days)
    picked = [r for r in rows if r["ts"] >= cutoff and r["epsFy1"] is not None]
    if not picked:
        raise RuntimeError(f"近{days}天无研报预测")
    avg = lambda xs: round(sum(xs) / len(xs), 4) if xs else None
    return {
        "fy1": {"year": None, "eps": avg([r["epsFy1"] for r in picked]), "np": None},
        "fy2": {"year": None, "eps": avg([r["epsFy2"] for r in picked if r["epsFy2"] is not None]), "np": None} if any(r["epsFy2"] is not None for r in picked) else None,
        "orgCount": len(picked),
    }


def channel_latest(rows):
    picked = [r for r in rows if r["epsFy1"] is not None]
    if not picked:
        raise RuntimeError("无研报")
    latest = picked[0]
    return {
        "fy1": {"year": None, "eps": latest["epsFy1"], "np": latest["npFy1"]},
        "fy2": {"year": None, "eps": latest["epsFy2"], "np": None} if latest["epsFy2"] is not None else None,
        "orgCount": 1,
        "note": f"{latest['org']} · {latest['date']}",
    }


def channel_emdc(code):
    r = http_get(
        "https://datacenter-web.eastmoney.com/api/data/v1/get",
        referer="https://data.eastmoney.com/",
        params={"reportName": "RPT_WEB_RESPREDICT", "columns": "ALL",
                "filter": f'(SECURITY_CODE="{code}")', "pageSize": "2", "pageNumber": "1",
                "source": "WEB", "client": "WEB"},
    )
    rows = (r.json().get("result") or {}).get("data") or []
    if not rows:
        raise RuntimeError("数据中心无数据")
    row = rows[0]
    if row.get("EPS2") is None:
        raise RuntimeError("数据中心无预测EPS")
    return {
        "fy1": {"year": row.get("YEAR2"), "eps": row["EPS2"], "np": None},
        "fy2": {"year": row.get("YEAR3"), "eps": row.get("EPS3"), "np": None} if row.get("EPS3") is not None else None,
        "orgCount": row.get("RATING_ORG_NUM"),
    }


def build_series(price, eps_ntm):
    return [{"d": p["d"], "v": round(p["c"] / eps_ntm, 2)} for p in price] if eps_ntm else []


def main():
    previous = {}
    if OUTPUT.exists():
        try:
            previous = json.loads(OUTPUT.read_text(encoding="utf-8")).get("stocks", {})
        except Exception:  # noqa: BLE001
            previous = {}
    today = date.today().isoformat()
    stocks = {}
    for cat_key, cat_name, items in CATEGORIES:
        for code, name, market in items:
            entry = {"name": name, "category": cat_key, "channels": {}, "price": [], "brokers": [], "snapshots": []}
            prev = previous.get(code, {})
            try:
                entry["price"] = fetch_price(code, market)
            except Exception as error:  # noqa: BLE001
                print(f"{name} 股价失败: {error}", flush=True)
                entry["price"] = prev.get("price", [])
            latest_close = entry["price"][-1]["c"] if entry["price"] else None
            payload = None
            try:
                payload = em_payload(code, market)
            except Exception as error:  # noqa: BLE001
                print(f"{name} EM接口失败: {error}", flush=True)
            rows = broker_rows(payload) if payload else []
            entry["brokers"] = [{k: r[k] for k in ("date", "org", "researcher", "rating", "epsFy1", "epsFy2", "npFy1")} for r in rows[:40]]
            builders = [
                ("em", lambda: channel_em(payload) if payload else (_ for _ in ()).throw(RuntimeError("无EM数据"))),
                ("ths", lambda: channel_ths(code)),
                ("broker200", lambda: channel_broker(rows, 200)),
                ("broker90", lambda: channel_broker(rows, 90)),
                ("latest", lambda: channel_latest(rows)),
                ("emdc", lambda: channel_emdc(code)),
            ]
            for key, builder in builders:
                try:
                    ch = builder()
                    eps_ntm = ntm_eps(ch["fy1"]["eps"] if ch["fy1"] else None, ch["fy2"]["eps"] if ch["fy2"] else None)
                    ch["ntm"] = {"eps": eps_ntm, "pe": round(latest_close / eps_ntm, 2) if (eps_ntm and latest_close) else None}
                    ch["series"] = build_series(entry["price"], eps_ntm)
                    entry["channels"][key] = ch
                except Exception as error:  # noqa: BLE001
                    print(f"{name} {key} 失败: {error}", flush=True)
                    if key in (prev.get("channels") or {}):
                        entry["channels"][key] = prev["channels"][key]
            snap = {"date": today}
            for key, ch in entry["channels"].items():
                if ch.get("ntm"):
                    snap[key] = {"epsNtm": ch["ntm"]["eps"], "peNtm": ch["ntm"]["pe"]}
            old = [s for s in (prev.get("snapshots") or []) if s.get("date") != today]
            entry["snapshots"] = (old + [snap])[-1100:]
            stocks[code] = entry
            print(f"{name}: " + " ".join(f"{k}={v.get('ntm', {}).get('pe')}" for k, v in entry["channels"].items()), flush=True)
    payload = {
        "updatedAt": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"),
        "categories": [{"key": k, "name": n} for k, n, _ in CATEGORIES],
        "stocks": stocks,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"已写入 {OUTPUT.name}，共 {len(stocks)} 只")
    return 0


if __name__ == "__main__":
    sys.exit(main())
