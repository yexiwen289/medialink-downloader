"""Pixiv 插画/多图解析。

识别：
- https://www.pixiv.net/artworks/<id>
- https://www.pixiv.net/en/artworks/<id>
- https://pixiv.net/i/<id> 短链

取数方式（按可用性依次）：
1. Pixiv 公开 API `https://api.pixiv.icu/illust/<id>`（社区镜像，无需登录）
2. 作品页 HTML 里的 `__NEXT_DATA__` / meta[property=og:image]

当前网络对 pixiv.net 不可达，需 config.proxy 开代理；失败给明确 network 提示。
不硬编码未验证的私有端点。
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlparse

import requests

from ...base import BaseResolver
from ...models import CloudFile, ResolveError, ResolveResult
from ...registry import register

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"
ID_RE = re.compile(r"/(?:artworks|i)/(\d+)")
PUBLIC_API = "https://api.pixiv.icu/illust/"  # 社区公开镜像，可配置覆盖


@register
class Pixiv(BaseResolver):
    name = "pixiv"
    result_type = "cloud"
    domains = ("pixiv.net", "pixiv.com", "pximg.net")

    @classmethod
    def match(cls, url: str) -> bool:
        host = (urlparse(url).hostname or "").lower()
        return any(host == d or host.endswith("." + d) for d in cls.domains)

    def _session(self) -> requests.Session:
        s = requests.Session()
        s.headers.update({"User-Agent": UA, "Referer": "https://www.pixiv.net/"})
        cookie = (self.config.get("cookies", {}) or {}).get(self.name, "")
        if cookie:
            s.headers["Cookie"] = cookie
        try:
            from ...net import get_proxies
            p = get_proxies(self.config)
            if p:
                s.proxies.update(p)
        except Exception:
            pass
        return s

    def resolve(self, url: str) -> ResolveResult:
        m = ID_RE.search(url)
        if not m:
            raise ResolveError("unsupported", "无法从 Pixiv 链接提取作品 ID", url)
        illust_id = m.group(1)
        s = self._session()

        data = self._from_api(s, illust_id) or self._from_page(s, url)
        if not data:
            raise ResolveError(
                "network",
                "Pixiv 解析失败：直连可能被墙，请在 config.yaml proxy 段开启代理后重试",
                url,
            )

        files = []
        for i, u in enumerate(data["urls"]):
            files.append(CloudFile(
                filename=f"pixiv_{illust_id}_{i+1}.{data.get('ext', 'jpg')}",
                direct_url=u,
                headers={"Referer": "https://www.pixiv.net/"},
            ))
        title = re.sub(r'[\\/:*?"<>|]', "_", data.get("title", "pixiv") or "pixiv")[:60]
        return ResolveResult(
            type="cloud", filename=files[0].filename, size=files[0].size,
            direct_url=files[0].direct_url, headers=files[0].headers, files=files,
            extra={
                "crawler": "pixiv", "illust_id": illust_id, "title": title,
                "author": data.get("author", ""), "count": len(files),
                "source": data.get("source", ""),
            },
        )

    def _from_api(self, s: requests.Session, illust_id: str) -> dict | None:
        base = (self.config.get("pixiv", {}) or {}).get("api_base", PUBLIC_API)
        try:
            r = s.get(base.rstrip("/") + "/" + illust_id, timeout=20)
            if r.status_code != 200:
                return None
            d = r.json()
            urls = d.get("urls") or {}
            original = urls.get("original") or ([urls["regular"]] if urls.get("regular") else [])
            if not original:
                return None
            return {
                "urls": original,
                "title": d.get("title", ""),
                "author": (d.get("user") or {}).get("name", ""),
                "ext": str(original[0]).rsplit(".", 1)[-1].split("?")[0] or "jpg",
                "source": "api",
            }
        except Exception:
            return None

    def _from_page(self, s: requests.Session, url: str) -> dict | None:
        try:
            r = s.get(url, timeout=20)
            html = r.text
        except Exception:
            return None
        # og:image 给第一张
        m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)', html)
        urls = []
        if m:
            urls.append(m.group(1))
        # __NEXT_DATA__ 里的多图
        nd = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        if nd:
            try:
                data = json.loads(nd.group(1))
                raw = json.dumps(data, ensure_ascii=False)
                found = re.findall(r'https?://i\.pximg\.net/img-original/img/[^"\\]+?\.(?:jpg|png|gif)', raw)
                for u in found:
                    if u not in urls:
                        urls.append(u)
            except Exception:
                pass
        if not urls:
            return None
        title_m = re.search(r'<title>(.*?)</title>', html, re.S)
        return {
            "urls": urls,
            "title": (title_m.group(1).split(" | ")[0] if title_m else "pixiv"),
            "author": "",
            "ext": urls[0].rsplit(".", 1)[-1] or "jpg",
            "source": "page",
        }
