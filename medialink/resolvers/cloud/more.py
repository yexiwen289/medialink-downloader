"""补充网盘：UC / 迅雷 / 115 / 蓝奏云（含优享版）。

设计原则同 others.py：公开接口字段会变，未验证端点不硬编码为可用。
- 蓝奏云：分享页 HTML 里含文件直链线索，做尽力解析（无需配置端点）
- UC / 迅雷 / 115：走配置 cloud.endpoints.<name>，用户提供抓包接口
"""
from __future__ import annotations

import re
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from ...base import BaseResolver
from ...models import CloudFile, ResolveError, ResolveResult
from ...registry import register
from .others import SharePageResolver

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"


@register
class UC(SharePageResolver):
    name = "uc"
    domains = ("uc.cn", "drive.uc.cn")


@register
class Xunlei(SharePageResolver):
    name = "xunlei"
    domains = ("pan.xunlei.com", "xunlei.com")


@register
class Pan115(SharePageResolver):
    name = "115"
    domains = ("115.com", "115cdn.com")


@register
class Lanzou(SharePageResolver):
    """蓝奏云：分享页 HTML 尽力解析；解析不到时回退配置端点。"""
    name = "lanzou"
    domains = ("lanzoui.com", "lanzoux.com", "lanzouo.com", "llsss.cn", "lzq.cc")

    def resolve(self, url: str) -> ResolveResult:
        cookie = self.config.get("cookies", {}).get(self.name, "")
        s = requests.Session()
        s.headers.update({"User-Agent": UA, "Referer": url})
        if cookie:
            s.headers["Cookie"] = cookie

        # 1) 先看配置端点（用户抓包的稳定接口）
        endpoint = self.config.get("cloud", {}).get("endpoints", {}).get(self.name, "")
        if endpoint:
            code = self.config.get("cloud", {}).get("extract_code", "")
            try:
                data = s.get(endpoint, params={"url": url, "pwd": code}, timeout=20).json()
                items = data.get("list") or data.get("data", {}).get("list") or []
                if items:
                    files = [CloudFile(
                        filename=x.get("filename") or x.get("name", "file"),
                        size=int(x.get("size", 0)),
                        direct_url=x.get("dlink") or x.get("url", ""),
                        headers={"Referer": url},
                    ) for x in items]
                    if all(f.direct_url for f in files):
                        return ResolveResult(
                            type="cloud", filename=files[0].filename, size=files[0].size,
                            direct_url=files[0].direct_url, headers=files[0].headers, files=files)
            except Exception:
                pass

        # 2) 尽力解析分享页 HTML（蓝奏常见：iframe 里的 down 页面 + 隐藏 ajax 参数）
        try:
            r = s.get(url, timeout=20, allow_redirects=True)
            soup = BeautifulSoup(r.text, "html.parser")

            # 提取文件名与大小
            title_el = soup.select_one(".file-title, #filename, h2")
            name = title_el.get_text(strip=True) if title_el else "lanzou-file"

            # 常见直链模式：<a href=".../fn?..."> 或 iframe src=.../down.php...
            candidates = []
            for a in soup.find_all("a", href=True):
                href = a["href"]
                if any(k in href for k in ("/fn?", "/download?", "down.php", "ajax.php")):
                    candidates.append(urljoin(r.url, href))
            for iframe in soup.find_all("iframe", src=True):
                src = urljoin(r.url, iframe["src"])
                if "down" in src.lower():
                    # 跟进 iframe 页找下载按钮
                    try:
                        ir = s.get(src, timeout=15)
                        isoup = BeautifulSoup(ir.text, "html.parser")
                        for a in isoup.find_all("a", href=True):
                            if "down" in a.get_text(strip=True).lower() or "/fn?" in a["href"]:
                                candidates.append(urljoin(ir.url, a["href"]))
                    except Exception:
                        pass

            if candidates:
                # 用 HEAD 选一个返回文件的
                for u in candidates[:5]:
                    try:
                        h = s.head(u, timeout=10, allow_redirects=True)
                        ct = h.headers.get("Content-Type", "")
                        if ct and "text/html" not in ct:
                            return ResolveResult(
                                type="cloud", filename=name,
                                size=int(h.headers.get("Content-Length", 0)),
                                direct_url=u, headers={"Referer": r.url},
                                files=[CloudFile(filename=name, direct_url=u, headers={"Referer": r.url})])
                    except Exception:
                        continue
        except requests.RequestException as exc:
            raise ResolveError("network", str(exc), url) from exc

        raise ResolveError(
            "unsupported",
            "蓝奏云直链未解析到（该站接口常变）；请在 config.yaml cloud.endpoints.lanzou 配置抓包接口",
            url,
        )
