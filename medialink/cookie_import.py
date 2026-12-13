"""从本机浏览器导入 cookie（须用户显式授权后调用）。

支持：
- Firefox：cookies.sqlite 明文，零依赖
- Chrome / Edge：Network/Cookies 加密（v10/v11：DPAPI 解 key + AES-GCM），需 pywin32 + cryptography

隐私原则：
- 只读 cookie 数据库副本，不修改浏览器
- 仅导出 PLATFORM_DOMAINS 里配置的平台域名，不读取其它站点
- 不上传任何数据；仅在用户点击"允许"后执行
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

# 平台 → 匹配域名后缀（与 config.yaml cookies.* 对应）
PLATFORM_DOMAINS: dict[str, tuple[str, ...]] = {
    "baidu": ("baidu.com",),
    "quark": ("quark.cn", "quarkdrive.com.cn"),
    "123pan": ("123pan.com", "123pan.cn"),
    "mega": ("mega.nz",),
    "netease": ("netease.com", "163.com"),
    "qqmusic": ("qq.com",),
    "kugou": ("kugou.com",),
    "kuwo": ("kuwo.cn",),
    "douyin": ("douyin.com",),
    "kuaishou": ("kuaishou.com",),
    "bilibili": ("bilibili.com",),
    "youtube": ("youtube.com",),
    "deepseek": ("deepseek.com",),
}


def _host_match(host: str, suffixes: tuple[str, ...]) -> bool:
    h = host.lstrip(".").lower()
    return any(h == s or h.endswith("." + s) for s in suffixes)


def _platform_for(host: str) -> str:
    for plat, suffixes in PLATFORM_DOMAINS.items():
        if _host_match(host, suffixes):
            return plat
    return ""


def _header(cookies: list[tuple[str, str]]) -> str:
    """按 name 去重（保留最后），生成 Cookie 头。"""
    d = dict()
    for n, v in cookies:
        if n and v:
            d[n] = v
    return "; ".join(f"{k}={v}" for k, v in d.items())


# ---------- Firefox ----------
def firefox_paths() -> list[Path]:
    appdata = Path(os.environ.get("APPDATA", ""))
    base = appdata / "Mozilla" / "Firefox" / "Profiles"
    if not base.exists():
        return []
    out = []
    for d in base.iterdir():
        if not d.is_dir():
            continue
        for rel in ("cookies.sqlite", "Network/cookies.sqlite"):
            p = d / rel
            if p.exists():
                out.append(p)
    return out


def read_firefox(path: Path) -> dict[str, str]:
    """Firefox 明文 cookie → {platform: header}。"""
    tmp = Path(tempfile.gettempdir()) / f"medialink_ff_{os.getpid()}.sqlite"
    try:
        shutil.copy2(path, tmp)
        con = sqlite3.connect(str(tmp))
        rows = con.execute(
            "select host, name, value from moz_cookies where value is not null and value != ''"
        ).fetchall()
        con.close()
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass

    buckets: dict[str, list[tuple[str, str]]] = {}
    for host, name, value in rows:
        plat = _platform_for(host or "")
        if plat:
            buckets.setdefault(plat, []).append((name, value))
    return {p: _header(v) for p, v in buckets.items()}


# ---------- Chromium (Edge / Chrome) ----------
def chromium_paths() -> list[tuple[str, Path, Path]]:
    """返回 [(browser, cookies_db, local_state)]。"""
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    out = []
    for browser, base in (
        ("edge", local / "Microsoft" / "Edge" / "User Data"),
        ("chrome", local / "Google" / "Chrome" / "User Data"),
    ):
        ls = base / "Local State"
        if not ls.exists():
            continue
        for d in base.iterdir():
            if not d.is_dir() or not (d.name == "Default" or d.name.startswith("Profile")):
                continue
            for rel in ("Network/Cookies", "Cookies"):
                p = d / rel
                if p.exists():
                    out.append((browser, p, ls))
    return out


def _chromium_key(local_state: Path) -> bytes:
    """从 Local State 取 os_crypt.encrypted_key，DPAPI 解出 AES key。"""
    import win32crypt
    data = json.loads(local_state.read_text(encoding="utf-8", errors="ignore"))
    key_b64 = (data.get("os_crypt") or {}).get("encrypted_key", "")
    raw = base64.b64decode(key_b64)
    if raw.startswith(b"DPAPI"):
        raw = raw[5:]
    return win32crypt.CryptUnprotectData(raw, None, None, None, 0)[1]


def _decrypt_chromium(value: bytes, key: bytes) -> str:
    """解密 Chromium cookie 的 encrypted_value（v10/v11 AES-GCM）。"""
    if not value:
        return ""
    if value.startswith((b"v10", b"v11")):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        nonce, ct = value[3:15], value[15:]
        return AESGCM(key).decrypt(nonce, ct, None).decode("utf-8", errors="ignore")
    # 老版本 DPAPI
    import win32crypt
    return win32crypt.CryptUnprotectData(value, None, None, None, 0)[1].decode("utf-8", errors="ignore")


def read_chromium(db: Path, local_state: Path) -> dict[str, str]:
    """Chrome/Edge 加密 cookie → {platform: header}。失败返回空。"""
    try:
        key = _chromium_key(local_state)
    except Exception:
        return {}
    tmp = Path(tempfile.gettempdir()) / f"medialink_cr_{os.getpid()}.sqlite"
    try:
        shutil.copy2(db, tmp)
        con = sqlite3.connect(str(tmp))
        rows = con.execute("select host_key, name, encrypted_value from cookies").fetchall()
        con.close()
    except Exception:
        return {}
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass

    buckets: dict[str, list[tuple[str, str]]] = {}
    for host, name, enc in rows:
        plat = _platform_for(host or "")
        if not plat:
            continue
        try:
            val = _decrypt_chromium(enc, key)
        except Exception:
            continue
        if val:
            buckets.setdefault(plat, []).append((name, val))
    return {p: _header(v) for p, v in buckets.items()}


# ---------- 汇总 ----------
def detect_browsers() -> list[str]:
    kinds = []
    if firefox_paths():
        kinds.append("firefox")
    if chromium_paths():
        kinds.append("chromium")
    return kinds


def import_all(sources: list[str] | None = None) -> dict[str, str]:
    """从指定浏览器导入全部平台 cookie，返回 {platform: header}。

    sources: ['firefox','chromium']，None 表示全部。
    """
    sources = sources or detect_browsers()
    merged: dict[str, list[tuple[str, str]]] = {}

    def merge(d: dict[str, str]):
        for plat, header in d.items():
            for part in header.split("; "):
                if "=" in part:
                    k, v = part.split("=", 1)
                    merged.setdefault(plat, []).append((k, v))

    if "firefox" in sources:
        for p in firefox_paths():
            try:
                merge(read_firefox(p))
            except Exception:
                continue
    if "chromium" in sources:
        for browser, db, ls in chromium_paths():
            try:
                merge(read_chromium(db, ls))
            except Exception:
                continue
    return {p: _header(v) for p, v in merged.items()}


if __name__ == "__main__":
    print("detected:", detect_browsers())
    result = import_all()
    for plat, header in sorted(result.items()):
        print(f"  {plat:10} {len(header):>5} chars, {header.count('=')} cookies")
