# -*- coding: utf-8 -*-
"""六渠道免费一致预期采集（17只股票，四大类）。

渠道：
  em       东方财富 F10 一致预期汇总
  ths      同花顺 F10 盈利预测（机构均值）
  broker200 东财研报明细 · 近200天平均
  broker90  东财研报明细 · 近90天平均
  broker365 东财研报明细 · 近365天平均
  latest    最新一篇研报

历史曲线（series）：
  逐日点对点重建（point-in-time）。每个交易日只用当日及此前已发布的券商研报预测
  （东财研报明细 + F10 盈利预测明细），按各渠道口径重算当日 NTM EPS，再除以当日
  不复权收盘价得到当日 PE NTM。免费数据源自 2025-03 起才有「当年+次年」双年度预测，
  此前不绘制、不做任何近似回填。最新一个点使用渠道当前值。
输出 data/consensus.json
"""
from __future__ import annotations

import json
import re
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import netutil  # noqa: E402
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

# 各渠道历史重建口径：窗口天数；ths 按机构去重（同花顺口径「N家机构」），latest 取最近一篇
HIST_WINDOWS = {"em": 183, "ths": 183, "broker90": 90, "broker200": 200, "broker365": 365}
CHANNELS = ["em", "ths", "broker200", "broker90", "broker365", "latest"]


def http_get(url, referer=None, timeout=25, retries=3, params=None):
    last = None
    for attempt in range(retries):
        try:
            r = requests.get(url, params=params, headers={**HEADERS, **({"Referer": referer} if referer else {})}, timeout=timeout)
            r.raise_for_status()
            time.sleep(0.25)   # 温和限速，避免被数据源限流（腾讯日K曾返回 501）
            return r
        except Exception as error:  # noqa: BLE001
            last = error
            time.sleep(1.5 * (attempt + 1))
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


def _sina_kline(code, market):
    """新浪日K（不复权收盘价）。"""
    r = http_get("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData",
                 referer="https://finance.sina.com.cn/",
                 params={"symbol": f"{market}{code}", "scale": "240", "ma": "no", "datalen": "800"})
    arr = r.json()
    series = [{"d": x["day"][:10], "c": float(x["close"])} for x in arr if isinstance(x, dict) and x.get("close")]
    if not series:
        raise RuntimeError("新浪日K为空")
    return series


def _em_kline(code, market):
    """备用：东财 push2his 日K（fqt=0 不复权）。"""
    secid = ("1." if market == "sh" else "0.") + code
    r = http_get("https://push2his.eastmoney.com/api/qt/stock/kline/get",
                 referer="https://quote.eastmoney.com/",
                 params={"secid": secid, "fields1": "f1,f2,f3", "fields2": "f51,f53",
                         "klt": "101", "fqt": "0", "beg": "20231001", "end": "20500101", "lmt": "840"})
    data = r.json().get("data") or {}
    series = []
    for k in data.get("klines") or []:
        parts = k.split(",")
        if len(parts) >= 2:
            series.append({"d": parts[0], "c": float(parts[1])})
    if not series:
        raise RuntimeError("东财日K为空")
    return series


def _tencent_kline(code, market):
    """备用：腾讯日K（不复权）。"""
    r = http_get("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
                 params={"param": f"{market}{code},day,,,800,"})
    data = r.json().get("data", {}).get(f"{market}{code}", {})
    rows = data.get("day") or data.get("qfqday") or []
    series = [{"d": row[0], "c": float(row[2])} for row in rows if row and len(row) > 2]
    if not series:
        raise RuntimeError("腾讯日K为空")
    return series


def fetch_price_raw(code, market):
    """不复权日K：历史 PE 必须用「当时真实收盘价 ÷ 当时一致预期」，前复权价会因分红而下偏。
    主源新浪，失败依次回退东财、腾讯。"""
    errors = []
    for fn in (_sina_kline, _em_kline, _tencent_kline):
        try:
            return fn(code, market)
        except Exception as error:  # noqa: BLE001
            errors.append(f"{fn.__name__}: {error}")
    raise RuntimeError(" | ".join(errors))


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


def channel_broker(reports, days, today=None):
    """研报窗口均值：用合并后的研报池（东财研报明细 + F10 明细），与历史重建同一口径。"""
    today = today or date.today()
    y = today.year
    lo = (today - timedelta(days=days)).isoformat()
    sel = [r for r in reports if lo <= r["d"] <= today.isoformat()]
    a = [r["fy"][y] for r in sel if y in r["fy"]]
    b = [r["fy"][y + 1] for r in sel if (y + 1) in r["fy"]]
    if not a:
        raise RuntimeError(f"近{days}天无研报预测")
    avg = lambda xs: round(sum(xs) / len(xs), 4) if xs else None
    return {
        "fy1": {"year": y, "eps": avg(a), "np": None},
        "fy2": {"year": y + 1, "eps": avg(b), "np": None} if b else None,
        "orgCount": len(sel),
    }


def channel_latest(reports, today=None):
    """最近一篇研报（合并研报池中发布日期最新、且含当年预测的一篇）。"""
    today = today or date.today()
    y = today.year
    picked = [r for r in reports if r["d"] <= today.isoformat() and y in r["fy"]]
    if not picked:
        raise RuntimeError("无研报")
    r = max(picked, key=lambda x: x["d"])
    return {
        "fy1": {"year": y, "eps": round(r["fy"][y], 4), "np": None},
        "fy2": {"year": y + 1, "eps": round(r["fy"][y + 1], 4), "np": None} if (y + 1) in r["fy"] else None,
        "orgCount": 1,
        "note": f"{r['org']} · {r['d']}",
    }


# ---------- 历史逐日重建（point-in-time） ----------

def report_history(code):
    """东财研报列表：每篇研报的发布日期 + 当年/次年/第三年 EPS 预测。"""
    rows = []
    page = 1
    while page <= 30:
        params = {"industryCode": "*", "pageSize": "100", "industry": "*", "rating": "", "ratingChange": "",
                  "beginTime": "", "endTime": "", "pageNo": str(page), "fields": "", "qType": "0", "orgCode": "",
                  "code": code, "rcode": "", "p": "1", "pageNum": str(page), "pageNumber": str(page)}
        j = http_get("https://reportapi.eastmoney.com/report/list", referer="https://data.eastmoney.com/", params=params).json()
        data = j.get("data") or []
        rows += data
        if page >= (j.get("TotalPage") or 1) or not data:
            break
        page += 1
    out = []
    for x in rows:
        try:
            pub = date.fromisoformat(str(x.get("publishDate"))[:10])
        except Exception:  # noqa: BLE001
            continue
        fy = {}
        for i, key in enumerate(("predictThisYearEps", "predictNextYearEps", "predictNextTwoYearEps")):
            v = x.get(key)
            if v not in (None, ""):
                try:
                    fy[pub.year + i] = float(v)
                except Exception:  # noqa: BLE001
                    pass
        if fy:
            out.append({"d": pub.isoformat(), "org": (x.get("orgSName") or x.get("orgName") or "").strip(), "fy": fy})
    return out


def ycmx_history(payload):
    """F10 盈利预测明细（近几个月逐篇，带发布日与分年度 EPS），补充研报列表最近覆盖的不足。"""
    out = []
    for x in (payload or {}).get("ycmx") or []:
        try:
            d = str(x.get("PUBLISH_DATE"))[:10]
            date.fromisoformat(d)
        except Exception:  # noqa: BLE001
            continue
        fy = {}
        for i in range(1, 5):
            y, mk, e = x.get(f"YEAR{i}"), x.get(f"YEAR_MARK{i}"), x.get(f"EPS{i}")
            if y and mk == "E" and e not in (None, ""):
                try:
                    fy[int(y)] = float(e)
                except Exception:  # noqa: BLE001
                    pass
        if fy:
            out.append({"d": d, "org": (x.get("ORG_NAME_ABBR") or "").strip(), "fy": fy})
    return out


def merge_reports(primary, extra):
    seen = {(r["d"], r["org"]) for r in primary}
    out = list(primary)
    for r in extra:
        key = (r["d"], r["org"])
        if key not in seen:
            out.append(r)
            seen.add(key)
    out.sort(key=lambda r: r["d"])
    return out


def pit_series(price_raw, reports, win=None, dedupe_org=False, latest_only=False):
    """逐日重建：t 日只用 publishDate <= t 的研报；无新研报时沿用上一有效 NTM EPS。
    仅当「当年预测 + 次年预测」都存在时才计算 NTM EPS（不接受单年度近似）。"""
    reps = sorted(reports, key=lambda r: r["d"])
    out = []
    last_eps = None
    for p in price_raw:
        t = date.fromisoformat(p["d"])
        y = t.year
        if latest_only:
            pool = [r for r in reps if r["d"] <= p["d"]]
            sel = [pool[-1]] if pool else []
        else:
            lo = (t - timedelta(days=win)).isoformat()
            sel = [r for r in reps if lo <= r["d"] <= p["d"]]
        if dedupe_org and sel:
            latest_by_org = {}
            for r in sel:
                latest_by_org[r["org"]] = r
            sel = list(latest_by_org.values())
        a = [r["fy"][y] for r in sel if y in r["fy"]]
        b = [r["fy"][y + 1] for r in sel if (y + 1) in r["fy"]]
        if a and b:
            w = max(0, (date(y, 12, 31) - t).days) / 365.0
            last_eps = w * (sum(a) / len(a)) + (1 - w) * (sum(b) / len(b))
        out.append({"d": p["d"], "v": round(p["c"] / last_eps, 2) if last_eps else None})
    return out


def build_history(price_raw, reports, channel):
    if channel == "latest":
        return pit_series(price_raw, reports, latest_only=True)
    return pit_series(price_raw, reports, win=HIST_WINDOWS.get(channel, 183), dedupe_org=(channel == "ths"))


def main():
    netutil.prefer_ipv4()
    previous = {}
    if OUTPUT.exists():
        try:
            previous = json.loads(OUTPUT.read_text(encoding="utf-8")).get("stocks", {})
        except Exception:  # noqa: BLE001
            previous = {}
    today = date.today().isoformat()
    stocks = {}
    starts = []
    for cat_key, cat_name, items in CATEGORIES:
        for code, name, market in items:
            entry = {"name": name, "category": cat_key, "channels": {}, "price": [], "brokers": [], "snapshots": []}
            prev = previous.get(code, {})
            price_raw = []
            try:
                price_raw = fetch_price_raw(code, market)
            except Exception as error:  # noqa: BLE001
                print(f"{name} 股价失败: {error}", flush=True)
            entry["price"] = price_raw or prev.get("price", [])
            latest_close = entry["price"][-1]["c"] if entry["price"] else None
            payload = None
            try:
                payload = em_payload(code, market)
            except Exception as error:  # noqa: BLE001
                print(f"{name} EM接口失败: {error}", flush=True)
            rows = broker_rows(payload) if payload else []
            entry["brokers"] = [{k: r[k] for k in ("date", "org", "researcher", "rating", "epsFy1", "epsFy2", "npFy1")} for r in rows[:40]]
            # 研报历史 → 逐日重建各渠道 PE NTM
            reports = []
            try:
                reports = report_history(code)
                reports = merge_reports(reports, ycmx_history(payload))
            except Exception as error:  # noqa: BLE001
                print(f"{name} 研报历史失败: {error}", flush=True)
            hist = {}
            if price_raw and reports:
                for key in CHANNELS:
                    hist[key] = build_history(price_raw, reports, key)
                # 所有渠道对齐到同一日期区间（各渠道均已有值的首日起）
                first_idx = {}
                for key in CHANNELS:
                    idx = next((i for i, x in enumerate(hist[key]) if x["v"] is not None), None)
                    first_idx[key] = idx
                if all(v is not None for v in first_idx.values()):
                    start = max(first_idx.values())
                    for key in CHANNELS:
                        hist[key] = hist[key][start:]
                    starts.append(hist["em"][0]["d"])
                else:
                    hist = {}
            builders = [
                ("em", lambda: channel_em(payload) if payload else (_ for _ in ()).throw(RuntimeError("无EM数据"))),
                ("ths", lambda: channel_ths(code)),
                ("broker200", lambda: channel_broker(reports, 200)),
                ("broker90", lambda: channel_broker(reports, 90)),
                ("broker365", lambda: channel_broker(reports, 365)),
                ("latest", lambda: channel_latest(reports)),
            ]
            for key, builder in builders:
                try:
                    ch = builder()
                    eps_ntm = ntm_eps(ch["fy1"]["eps"] if ch["fy1"] else None, ch["fy2"]["eps"] if ch["fy2"] else None)
                    ch["ntm"] = {"eps": eps_ntm, "pe": round(latest_close / eps_ntm, 2) if (eps_ntm and latest_close) else None}
                    series = hist.get(key) or ((prev.get("channels") or {}).get(key) or {}).get("series") or []
                    if series and ch["ntm"]["pe"] is not None:
                        series = [dict(p) for p in series]
                        series[-1]["v"] = ch["ntm"]["pe"]   # 最新点＝渠道当前值
                    ch["series"] = series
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
            n_series = len(entry["channels"].get("em", {}).get("series") or [])
            print(f"{name}: " + " ".join(f"{k}={v.get('ntm', {}).get('pe')}" for k, v in entry["channels"].items()) + f" | 历史{n_series}日", flush=True)
    payload = {
        "updatedAt": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"),
        "categories": [{"key": k, "name": n} for k, n, _ in CATEGORIES],
        "historyStart": min(starts) if starts else None,
        "historyMethod": "point-in-time 逐日重建：t 日仅用当日及之前已发布研报的当年+次年 EPS 预测，按渠道窗口（6个月/200天/90天/365天/最新一篇）重算 NTM EPS，再除以当日不复权收盘价；最新点为渠道当前值。",
        "stocks": stocks,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"已写入 {OUTPUT.name}，共 {len(stocks)} 只，历史起点 {payload['historyStart']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())