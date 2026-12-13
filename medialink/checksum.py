"""下载完整性校验：MD5 / SHA1 / SHA256。

期望值来源优先级：
1. config.checksum.expected（用户指定，单文件场景）
2. 文件旁 <file>.sha256 / <file>.md5（站点附带的校验文件）
3. 下载时服务器响应头（X-Checksum / X-File-Hash / Digest）
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

ALGOS = ("sha256", "sha1", "md5")


def compute_hash(path: str | Path, algo: str = "sha256", chunk: int = 1 << 20) -> str:
    """流式计算文件哈希，返回十六进制小写。"""
    algo = algo.lower()
    if algo not in ALGOS:
        raise ValueError(f"不支持的哈希算法: {algo}")
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def expected_from_sidecar(path: str | Path, algo: str = "sha256") -> str:
    """查文件旁的 .sha256/.md5 校验文件，返回期望哈希。"""
    p = Path(path)
    for candidate in (Path(str(p) + "." + algo), p.with_suffix("." + algo), p.parent / (p.name + "." + algo)):
        if candidate.exists():
            try:
                text = candidate.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r"\b([0-9a-fA-F]{32,64})\b", text)
                if m:
                    return m.group(1).lower()
            except Exception:
                pass
    return ""


def expected_from_headers(headers: dict) -> tuple[str, str]:
    """从响应头提取期望哈希，返回 (哈希, 算法)。"""
    headers = {k.lower(): v for k, v in (headers or {}).items()}
    for key in ("x-checksum", "x-file-hash", "x-sha256", "x-md5", "digest"):
        val = headers.get(key, "")
        if not val:
            continue
        m = re.search(r"\b([0-9a-fA-F]{32,64})\b", val)
        if m:
            h = m.group(1).lower()
            algo = "md5" if len(h) == 32 else ("sha1" if len(h) == 40 else "sha256")
            return h, algo
    return "", ""


def verify_file(path: str | Path, expected: str, algo: str = "sha256") -> tuple[bool, str]:
    """校验文件哈希。返回 (是否匹配, 实际哈希)。"""
    actual = compute_hash(path, algo)
    return actual.lower() == expected.lower().strip(), actual


def maybe_verify(path: str | Path, config: dict | None = None,
                 headers: dict | None = None) -> tuple[bool | None, str, str]:
    """按配置决定是否校验。返回 (结果 None=未校验/True/False, 实际哈希, 期望哈希)。

    未启用或没找到期望值时返回 (None, "", "")，不阻塞下载。
    """
    cfg = (config or {}).get("checksum", {}) or {}
    if not cfg.get("enabled"):
        return None, "", ""
    algo = (cfg.get("algorithm") or "sha256").lower()
    if algo not in ALGOS:
        algo = "sha256"
    expected = cfg.get("expected", "")
    if not expected:
        h_val, h_algo = expected_from_headers(headers)
        if h_val:
            expected, algo = h_val, h_algo
    if not expected:
        expected = expected_from_sidecar(path, algo)
    if not expected:
        return None, "", ""
    ok, actual = verify_file(path, expected, algo)
    return ok, actual, expected
