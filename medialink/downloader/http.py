"""HTTP 下载：单连接 / HTTP Range 分片并发 / 断点续传 / 全局限速 / aria2。

速度策略（不绕过鉴权、不改会员限制，只用标准 HTTP 能力）：
- 直链支持 Accept-Ranges 时，按 connections 分片并发下载再顺序拼接。
- 断点续传：每个分片写 .partN + .partN.meta，重跑时从已完成偏移继续 Range。
- 全局限速：令牌桶，所有分片共享一个 RateLimiter（config.speed_limit KB/s）。
- 慢连接换线：分片速度持续低于阈值时重建连接（必要时换备用 host）。
- 不支持 Range 或文件过小时，回退单连接流式下载（也支持限速+续传）。
"""
from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import requests

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"

# 全局进度钩子 set_progress_hook(cb)：cb(done_bytes, total_bytes)
_progress_hook = None
# 全局暂停闸门：暂停时下载线程阻塞在写盘前
_pause_gate = None


def set_pause_gate(gate):
    """gate: 带 .wait() 的 threading.Event；set()=放行，clear()=暂停。"""
    global _pause_gate
    _pause_gate = gate


def _check_gate():
    if _pause_gate is not None:
        _pause_gate.wait()


def set_progress_hook(cb):
    global _progress_hook
    _progress_hook = cb


def _tick(done: int, total: int):
    if _progress_hook and total:
        try:
            _progress_hook(done, total)
        except Exception:
            pass


# ---------------- 限速器（令牌桶，全局共享） ----------------
class RateLimiter:
    """线程安全的令牌桶。rate=0 表示不限速。"""

    def __init__(self, rate_bytes: int = 0):
        self.rate = max(0, int(rate_bytes))
        # 初始只给小突发（≤64KB）：限速对小文件也生效，同时避免首字节卡顿
        self._tokens = float(min(self.rate, 64 * 1024)) if self.rate else 0.0
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def acquire(self, n: int):
        if self.rate <= 0:
            return
        while n > 0:
            with self._lock:
                now = time.monotonic()
                self._tokens = min(self.rate, self._tokens + (now - self._last) * self.rate)
                self._last = now
                if self._tokens >= n:
                    self._tokens -= n
                    return
                take = max(0, int(self._tokens))
                self._tokens -= take
                n -= take
            if n > 0:
                time.sleep(max(0.01, n / self.rate))


def make_session(headers: dict[str, str] | None = None, cookie: str = "",
                 config: dict | None = None, url: str = "") -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, **(headers or {})})
    if cookie:
        s.headers["Cookie"] = cookie
    try:
        from ..net import get_proxies
        proxies = get_proxies(config, url)
        if proxies:
            s.proxies.update(proxies)
    except Exception:
        pass
    return s


def download_http(url: str, dst: str, headers: dict[str, str] | None = None, cookie: str = "",
                  limiter: RateLimiter | None = None, config: dict | None = None) -> str:
    """单连接流式下载（兼容所有直链）。支持断点续传（服务端接受 Range）。"""
    session = make_session(headers, cookie, config, url)
    h = dict(headers or {})
    meta_path = dst + ".meta"
    offset = 0
    if Path(meta_path).exists() and Path(dst).exists():
        try:
            m = json.loads(Path(meta_path).read_text(encoding="utf-8"))
            if m.get("url") == url and m.get("complete") is False:
                offset = Path(dst).stat().st_size
                h["Range"] = f"bytes={offset}-"
        except Exception:
            offset = 0

    mode = "ab" if offset else "wb"
    with session.get(url, headers=h, stream=True, timeout=30) as resp:
        # 服务端忽略 Range 返回 200 → 从头覆盖
        if offset and resp.status_code == 200:
            mode = "wb"
            offset = 0
        resp.raise_for_status()
        Path(meta_path).write_text(json.dumps({"url": url, "complete": False}), encoding="utf-8")
        done = offset
        total = int(resp.headers.get("Content-Length", 0)) + offset if resp.headers.get("Content-Length") else 0
        with open(dst, mode) as f:
            for chunk in resp.iter_content(1 << 16):
                if chunk:
                    _check_gate()
                    f.write(chunk)
                    done += len(chunk)
                    if limiter:
                        limiter.acquire(len(chunk))
                    _tick(done, total)
    Path(meta_path).write_text(json.dumps({"url": url, "complete": True}), encoding="utf-8")
    return dst


def _probe(url: str, headers: dict[str, str] | None, cookie: str, config: dict | None = None) -> tuple[bool, int]:
    """返回 (是否支持 Range, 文件总大小)。用 Range 0-0 探测，避免 HEAD 被 412。"""
    h = dict(headers or {})
    h["Range"] = "bytes=0-0"
    session = make_session(h, cookie, config, url)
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


def _speed(url: str) -> str:
    """慢连接换线：换 scheme（https<->http）或去 www 作为备用 host。"""
    p = urlparse(url)
    host = p.hostname or ""
    if host.startswith("www."):
        alt = host[4:]
    else:
        alt = "www." + host
    return urlunparse(p._replace(netloc=alt))


def _fetch_range(
    url: str, start: int, end: int, dst: str, index: int,
    headers: dict[str, str] | None, cookie: str, limiter: RateLimiter,
    slow_threshold: int = 0, retries: int = 3, config: dict | None = None,
) -> None:
    """下载一个分片到 dst.part{index}，带断点续传、限速、慢连接换线。"""
    part = f"{dst}.part{index}"
    meta = f"{dst}.part{index}.meta"
    p = Path(part)

    # 断点续传：读 meta 校验本分片范围
    cur = start
    if p.exists() and Path(meta).exists():
        try:
            m = json.loads(Path(meta).read_text(encoding="utf-8"))
            if m.get("start") == start and m.get("end") == end and m.get("url") == url:
                cur = start + p.stat().st_size
                if cur > end:
                    cur = start  # 数据异常，重下
        except Exception:
            cur = start

    attempt = 0
    target_url = url
    while cur <= end and attempt < retries:
        h = dict(headers or {})
        h["Range"] = f"bytes={cur}-{end}"
        mode = "ab" if cur > start else "wb"
        try:
            with make_session(h, cookie, config, target_url).get(target_url, stream=True, timeout=(15, 60)) as r:
                if r.status_code not in (200, 206):
                    raise RuntimeError(f"HTTP {r.status_code}")
                if r.status_code == 200 and cur > start:
                    mode, cur = "wb", start  # 服务端忽略 Range
                Path(meta).write_text(json.dumps(
                    {"url": url, "start": start, "end": end, "done": False}), encoding="utf-8")
                chunk_start = time.monotonic()
                chunk_bytes = 0
                mode = "ab" if cur > start else "wb"
                with open(part, mode) as f:
                    for chunk in r.iter_content(1 << 18):
                        if not chunk:
                            continue
                        _check_gate()
                        f.write(chunk)
                        cur += len(chunk)
                        chunk_bytes += len(chunk)
                        if limiter:
                            limiter.acquire(len(chunk))
                        _tick(cur, end + 1)
                        # 慢连接检测：每 4 秒评估一次瞬时速度
                        elapsed = time.monotonic() - chunk_start
                        if slow_threshold and elapsed >= 4:
                            speed = chunk_bytes / elapsed  # B/s
                            if speed < slow_threshold and attempt < retries - 1:
                                raise RuntimeError(f"慢连接 {int(speed)}B/s，换线重试")
                            chunk_start, chunk_bytes = time.monotonic(), 0
            if cur > end:
                Path(meta).write_text(json.dumps(
                    {"url": url, "start": start, "end": end, "done": True}), encoding="utf-8")
                return
            raise RuntimeError(f"分片未完成: {cur} <= {end}")
        except Exception:
            attempt += 1
            if attempt >= retries:
                raise
            target_url = _speed(target_url) if attempt % 2 == 0 else url
            time.sleep(1 + attempt)


def download_range(
    url: str, dst: str, total: int, connections: int,
    headers: dict[str, str] | None, cookie: str,
    limiter: RateLimiter | None = None, slow_threshold: int = 0,
    config: dict | None = None,
) -> str:
    """HTTP Range 分片并发下载，断点续传，顺序拼接。"""
    n = max(1, min(int(connections), 32))
    chunk = (total + n - 1) // n
    ranges = []
    for i in range(n):
        s = i * chunk
        e = min(s + chunk - 1, total - 1)
        if s <= e:
            ranges.append((s, e, i))

    limiter = limiter or RateLimiter(0)
    try:
        with ThreadPoolExecutor(max_workers=n) as pool:
            futures = [
                pool.submit(_fetch_range, url, s, e, dst, i, headers, cookie, limiter, slow_threshold, config)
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
            for suffix in ("", ".meta"):
                p = f"{dst}.part{i}{suffix}"
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass


def download_aria2(url: str, dst: str, cfg: dict, headers: dict[str, str] | None = None) -> str:
    """aria2 RPC 多连接下载：仅用于公开直链，不绕过鉴权。"""
    rpc = cfg.get("aria2_rpc", "http://127.0.0.1:6800/jsonrpc")
    secret = cfg.get("aria2_secret", "")
    params: dict = {
        "max-connection-per-server": cfg.get("connections", 16),
        "split": cfg.get("connections", 16),
        "min-split-size": "1M",
        "header": [f"{k}: {v}" for k, v in (headers or {}).items()],
        "dir": str(Path(dst).parent),
        "out": Path(dst).name,
        "continue": True,
    }
    payload = {"jsonrpc": "2.0", "id": "medialink", "method": "aria2.addUri", "params": ([url], params)}
    if secret:
        payload["params"].insert(1, f"token:{secret}")
    r = requests.post(rpc, json=payload, timeout=15)
    r.raise_for_status()
    gid = r.json()["result"]
    while True:
        st = requests.post(rpc, json={
            "jsonrpc": "2.0", "id": "q", "method": "aria2.tellStatus",
            "params": ([f"token:{secret}", gid] if secret else [gid]),
        }, timeout=15).json()["result"]
        if st["status"] == "complete":
            return dst
        if st["status"] == "error":
            raise RuntimeError(f"aria2 下载失败: {st.get('errorMessage')}")
        time.sleep(1)


def download(url: str, dst: str, cfg: dict | None = None, headers: dict[str, str] | None = None) -> str:
    """按配置选择下载方式。accelerate: auto(默认) | single | aria2。"""
    cfg = cfg or {}
    Path(dst).parent.mkdir(parents=True, exist_ok=True)

    if cfg.get("accelerate") == "aria2" and cfg.get("aria2_rpc"):
        return download_aria2(url, dst, cfg, headers)

    cookie = cfg.get("cookie", "")
    # 全局限速：speed_limit KB/s → B/s（0 不限速）
    limiter = RateLimiter(int(cfg.get("speed_limit", 0)) * 1024)
    slow_threshold = int(cfg.get("slow_threshold", 0))  # B/s，0 关闭

    if cfg.get("accelerate", "auto") != "single":
        conns = int(cfg.get("connections", 8))
        min_size = int(cfg.get("range_min_size", 1 << 20))
        supported, total = _probe(url, headers, cookie, cfg)
        if supported and total >= min_size and conns > 1:
            return download_range(url, dst, total, conns, headers, cookie, limiter, slow_threshold, cfg)

    return download_http(url, dst, headers, cookie, limiter, cfg)
