"""GitHub 镜像并发测速：实测延迟 + 下载速度，按速度选最快。

对每个镜像下载同一小样本文件（默认 GitHub raw 的 README），
测 TTFB（延迟）与实际吞吐（B/s），返回排序后的结果列表。

策略（config.github.mirror_policy）：
- fastest：并发测所有，按速度降序（默认）
- fixed：用 fixed_mirror
- custom：用 custom_mirrors 顺序探测第一个可用
- direct：不测，直连

不缓存结果（每次 resolve 现测）；GUI 可单独调用测速展示。
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, asdict

import requests

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"

DEFAULT_MIRRORS = [
    "https://ghproxy.net/",
    "https://gh-proxy.com/",
    "https://ghfast.top/",
]

# 测速样本：公开的 GitHub raw 小文件（README），各镜像都能代理
SAMPLE_URL = "https://raw.githubusercontent.com/yexiwen289/medialink-downloader/master/README.md"


@dataclass
class SpeedResult:
    mirror: str
    ok: bool
    latency_ms: int = 0      # TTFB
    speed_bps: float = 0     # 下载速度 B/s
    size: int = 0
    error: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def test_mirror(mirror: str, sample_url: str = SAMPLE_URL, timeout: int = 12, config: dict | None = None) -> SpeedResult:
    """测单个镜像：TTFB + 吞吐。"""
    url = mirror.rstrip("/") + "/" + sample_url if not sample_url.startswith(mirror) else sample_url
    try:
        from ..net import get_proxies
        proxies = get_proxies(config, url)
        t0 = time.monotonic()
        with requests.get(url, headers={"User-Agent": UA}, stream=True, timeout=timeout,
                          proxies=proxies, allow_redirects=True) as r:
            ttfb = (time.monotonic() - t0) * 1000
            if r.status_code >= 400 or "text/html" in r.headers.get("Content-Type", ""):
                return SpeedResult(mirror=mirror, ok=False, error=f"HTTP {r.status_code}/HTML")
            n = 0
            for chunk in r.iter_content(1 << 16):
                n += len(chunk)
            # 有效速度把 TTFB 计入总时间：高延迟镜像不会被误判为快
            total_dt = max(0.001, time.monotonic() - t0)
            return SpeedResult(
                mirror=mirror, ok=True, latency_ms=int(ttfb),
                speed_bps=n / total_dt if total_dt > 0 else 0, size=n,
            )
    except Exception as exc:
        return SpeedResult(mirror=mirror, ok=False, error=type(exc).__name__)


def test_all(mirrors: list[str], sample_url: str = SAMPLE_URL, timeout: int = 12, config: dict | None = None) -> list[SpeedResult]:
    """并发测所有镜像，按速度降序返回（可用优先）。"""
    results = []
    with ThreadPoolExecutor(max_workers=min(8, len(mirrors) or 1)) as pool:
        futs = {pool.submit(test_mirror, m, sample_url, timeout, config): m for m in mirrors}
        for fut in as_completed(futs):
            results.append(fut.result())
    results.sort(key=lambda r: (r.ok, r.speed_bps))
    results.reverse()
    return results


def choose(config: dict, global_config: dict | None = None) -> tuple[str, list[SpeedResult]]:
    """按配置选镜像，返回 (镜像前缀 或 '' 表示直连, 测速结果列表)。

    config 为 config['github'] 段。
    """
    policy = config.get("mirror_policy", "fastest")
    if policy == "direct" or config.get("direct"):
        return "", []

    custom = config.get("custom_mirrors") or []
    mirrors = [m if m.endswith("/") else m + "/" for m in (custom or config.get("mirrors") or DEFAULT_MIRRORS)]

    if policy == "fixed":
        fixed = config.get("fixed_mirror", "")
        if fixed:
            return (fixed if fixed.endswith("/") else fixed + "/"), []

    if policy == "custom":
        # 顺序探测第一个可用
        for m in mirrors:
            r = test_mirror(m, config=global_config)
            if r.ok:
                return m, [r]
        return "", [SpeedResult(mirror=m, ok=False, error="unavailable") for m in mirrors]

    # fastest（默认）：并发测速选最快
    results = test_all(mirrors, config=global_config)
    usable = [r for r in results if r.ok and r.speed_bps > 0]
    return (usable[0].mirror if usable else ""), results
