# -*- coding: utf-8 -*-
"""网络辅助：优先 IPv4（带 DoH 补查）。

GitHub Actions 的托管运行器没有 IPv6 路由，而国内部分交易所/数据站点
（例如 www.szse.cn）会返回 AAAA 记录；当系统 DNS 先返回 IPv6 或只返回 IPv6 时，
requests/urllib3 会报 `[Errno 101] Network is unreachable`，导致抓取失败。
安装 prefer_ipv4() 后：
  1. 只要系统解析出了 IPv4 地址，就只返回 IPv4 结果；
  2. 系统只返回 IPv6（或没有返回 IPv4）时，用阿里/腾讯 DoH 补查 A 记录。
"""
from __future__ import annotations

import ipaddress
import socket
import threading

_ORIG_GETADDRINFO = socket.getaddrinfo
_DOH_ENDPOINTS = (
    "https://dns.alidns.com/resolve",
    "https://doh.pub/dns-query",
)
_DOH_HOSTS = {"dns.alidns.com", "doh.pub"}
_doh_cache: dict[str, str | None] = {}
_lock = threading.Lock()
_installed = False


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _doh_ipv4(host: str):
    key = host.lower()
    with _lock:
        if key in _doh_cache:
            return _doh_cache[key]
    ip = None
    try:
        import requests
    except Exception:  # noqa: BLE001
        requests = None
    if requests is not None:
        for url in _DOH_ENDPOINTS:
            try:
                response = requests.get(
                    url,
                    params={"name": host, "type": "A"},
                    headers={"accept": "application/dns-json"},
                    timeout=8,
                )
                for item in response.json().get("Answer") or []:
                    if item.get("type") not in (1, "1"):
                        continue
                    candidate = str(item.get("data") or "").strip()
                    try:
                        ipaddress.IPv4Address(candidate)
                    except ValueError:
                        continue
                    ip = candidate
                    break
                if ip:
                    break
            except Exception:  # noqa: BLE001
                continue
    with _lock:
        _doh_cache[key] = ip
    return ip


def _getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    infos = _ORIG_GETADDRINFO(host, port, family, type, proto, flags)
    v4 = [item for item in infos if item[0] == socket.AF_INET]
    if v4:
        return v4
    if (
        family in (0, socket.AF_UNSPEC)
        and isinstance(host, str)
        and host.lower() not in _DOH_HOSTS
        and not _is_ip_literal(host)
    ):
        ip = _doh_ipv4(host)
        if ip:
            socktype = type or socket.SOCK_STREAM
            prot = proto or (
                socket.IPPROTO_TCP if socktype == socket.SOCK_STREAM else 0
            )
            try:
                port_num = int(port)
            except (TypeError, ValueError):
                port_num = 443
            return [(socket.AF_INET, socktype, prot, "", (ip, port_num))]
    return infos


def prefer_ipv4() -> None:
    """让 requests/urllib3 建连时只走 IPv4；系统只解析出 IPv6 时用 DoH 补查 A 记录。"""
    global _installed
    if _installed:
        return
    socket.getaddrinfo = _getaddrinfo
    _installed = True
