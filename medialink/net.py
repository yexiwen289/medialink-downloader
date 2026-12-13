"""统一网络配置：HTTP / HTTPS / SOCKS5 代理。

config.yaml:
  proxy:
    enabled: true
    http: "http://127.0.0.1:7890"
    https: "http://127.0.0.1:7890"
    # 或单项 socks5: "socks5://127.0.0.1:1080"
    bypass_local: true   # 本机回环地址不走代理（默认 true）

返回 requests 用的 proxies dict；无配置返回 {}。
"""
from __future__ import annotations

from urllib.parse import urlparse

# 本机回环 host
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def is_local(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
        return host in LOCAL_HOSTS or host.startswith("127.") or host.startswith("192.168.")
    except Exception:
        return False


def get_proxies(config: dict | None = None, url: str = "") -> dict:
    """返回 requests proxies dict。未启用/本机地址返回 {}。"""
    cfg = (config or {}).get("proxy", {}) or {}
    if not cfg.get("enabled"):
        return {}
    if cfg.get("bypass_local", True) and url and is_local(url):
        return {}
    proxies = {}
    for scheme in ("http", "https"):
        val = cfg.get(scheme, "")
        if not val and cfg.get("socks5"):
            val = cfg["socks5"]
        if val:
            proxies[scheme] = val
    return proxies


def git_proxy_args(config: dict | None = None) -> list[str]:
    """返回 git -c 使用的代理参数（git clone 走代理）。"""
    proxies = get_proxies(config)
    if not proxies:
        return []
    url = proxies.get("https") or proxies.get("http")
    return ["-c", f"http.proxy={url}", "-c", f"https.proxy={url}"]
