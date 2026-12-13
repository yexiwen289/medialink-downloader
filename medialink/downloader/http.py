"""HTTP 下载：单连接 / HTTP Range 分片并发 / aria2 多连接。

速度策略（不绕过鉴权、不改会员限制，只用标准 HTTP 能力）：
- 直链支持 Accept-Ranges 时，按 connections 分片并发下载再顺序拼接。
  这是 aria2/IDM 的常规做法，能把单连接 100-200KB/s 提到多连接叠加。
- 不支持 Range 或文件过小时，回退单连接流式下载。
- aria2 仍保留，供已有 RPC 服务时使用。
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"


def make_session(headers: dict[str, str] | None = None, cookie: str = "") -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, **(headers or {})})
    if cookie:
        s.headers["Cookie"] = cookie
    return s


def download_http(url: str, dst: str, headers: dict[str, str] | None = None, cookie: str = "") -> str:
    """单连接流式下载（兼容所有直链）。"""
    session = make_session(headers, cookie)
    with session.get(url, stream=True, timeout=30) as resp:
        resp.raise_for_status()
        with open(dst, "wb") as f:
            for chunk in resp.iter_content(1 << 16):
                if chunk:
                    f.write(chunk)
    return dst


def _probe(url: str, headers: dict[str, str] | None, cookie: str) -> tuple[bool, int]:
    """返回 (是否支持 Range, 文件总大小)。用 Range 0-0 探测，避免 HEAD 被 412。"""
    h = dict(headers or {})
    h["Range"] = "bytes=0-0"
    session = make_session(h, cookie)
    try:
        with session.get(url, stream=True, timeout=30, allow_redirects=True) as r:
            if r.status_code != 206:
                return False, 0
            cr = r.headers.get("Content-Range", "")
            total = int(cr.rsplit("/", 1)[1]) if "/" in cr and cr.rsplit("/", 1)[1].strip().isdigit() else 0
            ar = r.headers.get("Accept-Ranges", "").lower()
            return (ar == "bytes" or bool(total)), total
    except requests.RequestException:
        return False, 0


def _fetch_range(
    url: str, start: int, end: int, dst: str, index: int,
    headers: dict[str, str] | None, cookie: str, retries: int = 3,
) -> None:
    """下载一个分片到 dst.part{index}，带重试。"""
    h = dict(headers or {})
    h["Range"] = f"bytes={start}-{end}"
    part = f"{dst}.part{index}"
    session = make_session(h, cookie)
    for attempt in range(retries):
        try:
            with session.get(url, stream=True, timeout=(15, 60)) as r:
                if r.status_code not in (200, 206):
                    raise RuntimeError(f"HTTP {r.status_code}")
                with open(part, "wb") as f:
                    for chunk in r.iter_content(1 << 18):  # 256KB buffer
                        if chunk:
                            f.write(chunk)
            expect = end - start + 1
            if os.path.getsize(part) != expect:
                raise RuntimeError(f"分片大小不符: {os.path.getsize(part)} != {expect}")
            return
        except Exception:
            if attempt == retries - 1:
                raise
            import time
            time.sleep(1 + attempt)


def download_range(
    url: str, dst: str, total: int, connections: int,
    headers: dict[str, str] | None, cookie: str,
) -> str:
    """HTTP Range 分片并发下载，顺序拼接。失败清理分片并抛错。"""
    n = max(1, min(int(connections), 32))
    chunk = (total + n - 1) // n
    ranges = []
    for i in range(n):
        start = i * chunk
        end = min(start + chunk - 1, total - 1)
        if start <= end:
            ranges.append((start, end, i))

    try:
        with ThreadPoolExecutor(max_workers=n) as pool:
            futures = [
                pool.submit(_fetch_range, url, s, e, dst, i, headers, cookie)
                for s, e, i in ranges
            ]
            for fut in futures:
                fut.result()

        with open(dst, "wb") as out:
            for _, _, i in ranges:
                part = f"{dst}.part{i}"
                with open(part, "rb") as f:
                    while True:
                        buf = f.read(1 << 20)
                        if not buf:
                            break
                        out.write(buf)
        return dst
    finally:
        for _, _, i in ranges:
            part = f"{dst}.part{i}"
            if os.path.exists(part):
                try:
                    os.remove(part)
                except OSError:
                    pass


def download_aria2(url: str, dst: str, cfg: dict, headers: dict[str, str] | None = None) -> str:
    """aria2 RPC 多连接下载。仅用于公开直链的常规并发加速，不绕过鉴权。"""
    rpc = cfg.get("aria2_rpc", "http://127.0.0.1:6800/jsonrpc")
    secret = cfg.get("aria2_secret", "")
    params: dict = {
        "max-connection-per-server": cfg.get("connections", 16),
        "split": cfg.get("connections", 16),
        "min-split-size": "1M",
        "header": [f"{k}: {v}" for k, v in (headers or {}).items()],
        "dir": str(Path(dst).parent),
        "out": Path(dst).name,
    }
    payload = {
        "jsonrpc": "2.0", "id": "medialink", "method": "aria2.addUri",
        "params": ([url], params),
    }
    if secret:
        payload["params"].insert(1, f"token:{secret}")
    r = requests.post(rpc, json=payload, timeout=15)
    r.raise_for_status()
    gid = r.json()["result"]
    import time
    while True:
        st = requests.post(
            rpc,
            json={
                "jsonrpc": "2.0", "id": "q", "method": "aria2.tellStatus",
                "params": ([f"token:{secret}", gid] if secret else [gid]),
            },
            timeout=15,
        ).json()["result"]
        if st["status"] == "complete":
            return dst
        if st["status"] == "error":
            raise RuntimeError(f"aria2 下载失败: {st.get('errorMessage')}")
        time.sleep(1)


def download(url: str, dst: str, cfg: dict | None = None, headers: dict[str, str] | None = None) -> str:
    """按配置选择下载方式。accelerate: auto(默认) | single | aria2。"""
    cfg = cfg or {}
    os.makedirs(Path(dst).parent, exist_ok=True)

    if cfg.get("accelerate") == "aria2" and cfg.get("aria2_rpc"):
        return download_aria2(url, dst, cfg, headers)

    cookie = cfg.get("cookie", "")
    if cfg.get("accelerate", "auto") != "single":
        conns = int(cfg.get("connections", 8))
        min_size = int(cfg.get("range_min_size", 1 << 20))  # <1MB 不分片
        supported, total = _probe(url, headers, cookie)
        if supported and total >= min_size and conns > 1:
            return download_range(url, dst, total, conns, headers, cookie)

    return download_http(url, dst, headers, cookie)
