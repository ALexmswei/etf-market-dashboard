# -*- coding: utf-8 -*-
"""登录 stockeasy.top 并将仪表盘数据快照保存为静态 JSON，供镜像页使用。

凭据通过环境变量提供（GitHub Actions 中配置为 Secrets）：
  STOCKEASY_EMAIL
  STOCKEASY_PASSWORD
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests

BASE = "https://stockeasy.top"
OUTPUT = Path(__file__).resolve().parents[1] / "data" / "stockeasy-dash.json"


def main() -> int:
    email = os.environ.get("STOCKEASY_EMAIL")
    password = os.environ.get("STOCKEASY_PASSWORD")
    if not email or not password:
        print("STOCKEASY_EMAIL / STOCKEASY_PASSWORD 未配置，跳过年华数据刷新")
        return 0

    session = requests.Session()
    session.headers["User-Agent"] = "etf-market-dashboard/1.0"

    login = session.post(
        f"{BASE}/api/auth/login",
        json={"email": email, "password": password},
        timeout=30,
    )
    login.raise_for_status()
    if not login.json().get("ok"):
        print("登录失败，跳过年华数据刷新")
        return 0

    resp = session.get(f"{BASE}/api/dash/data", timeout=120)
    resp.raise_for_status()
    data = resp.json()

    tz = timezone(timedelta(hours=8))
    data["snapshotTime"] = datetime.now(tz).strftime("%Y-%m-%d %H:%M")
    OUTPUT.write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    print(f"已刷新年华数据快照 -> {OUTPUT.name}（{len(json.dumps(data))} 字节）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
