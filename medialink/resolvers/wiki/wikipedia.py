"""维基百科解析器：自然语言查询 → 条目正文 + 图片 + HTML + PDF。

触发：
- 自然语言输入（registry 转成 `wiki:<query>`）——用户查维基通常没有链接
- 直接贴维基百科 URL（zh/en.wikipedia.org/wiki/...）

产出（extra 携带，pipeline 落盘）：
- wiki_text: 条目纯文本（保留章节结构）
- wiki_html: 条目完整 HTML
- wiki_pdf_url: PDF 直链
- wiki_images: [{filename, direct_url}] 条目图片
- 同时写入 page_text 供 GUI 双击查看

网络：直连不通时按配置 wikipedia.mirrors 依次尝试（如 wikipedia 镜像/代理）。
"""
from __future__ import annotations

import json
import re
from urllib.parse import quote, urlparse, unquote

import requests

from ...base import BaseResolver
from ...models import CloudFile, ResolveError, ResolveResult
from ...registry import register

UA = "medialink/1.0 (https://github.com/yexiwen289/medialink-downloader) python-requests"

DEFAULT_BASES = [
    "https://zh.wikipedia.org",
    "https://en.wikipedia.org",
]


@register
class WikipediaResolver(BaseResolver):
    name = "wikipedia"
    result_type = "wiki"
    domains = ("wikipedia.org", "wikipedia.wiki", "wikiwand.com")

    @classmethod
    def match(cls, url: str) -> bool:
        if url.startswith("wiki:"):
            return True
        host = (urlparse(url).hostname or "").lower()
        return any(host == d or host.endswith("." + d) for d in cls.domains)

    def _bases(self) -> list[str]:
        cfg = self.config.get("wikipedia", {})
        return cfg.get("mirrors") or cfg.get("bases") or DEFAULT_BASES

    def _session(self) -> requests.Session:
        s = requests.Session()
        s.headers.update({"User-Agent": UA, "Accept": "application/json, text/html, */*"})
        try:
            from ...net import get_proxies
            proxies = get_proxies(self.config)
            if proxies:
                s.proxies.update(proxies)
        except Exception:
            pass
        return s

    def _pick_base(self, s: requests.Session) -> str:
        """选一个可达的 API base。"""
        for b in self._bases():
            b = b.rstrip("/")
            try:
                r = s.get(b + "/w/api.php", params={"action": "query", "format": "json", "meta": "siteinfo"},
                          timeout=int(self.config.get("wikipedia", {}).get("timeout", 15)))
                if r.status_code == 200 and r.text.lstrip().startswith("{"):
                    return b
            except Exception:
                continue
        raise ResolveError("network", "维基百科所有 API 地址均不可达，请在 config.yaml wikipedia.mirrors 配置可用镜像", "")

    def _query(self, s: requests.Session, base: str, q: str) -> str:
        """搜索词 → 条目标题。"""
        r = s.get(base + "/w/api.php", params={
            "action": "query", "list": "search", "srsearch": q,
            "format": "json", "srlimit": 1,
        }, timeout=20)
        data = r.json()
        hits = (data.get("query") or {}).get("search") or []
        if not hits:
            raise ResolveError("not_found", f"维基百科没有找到：{q}", "")
        return hits[0]["title"]

    def _title_from_url(self, url: str) -> str:
        p = urlparse(url)
        if "/wiki/" in p.path:
            return unquote(p.path.split("/wiki/", 1)[1]).replace("_", " ")
        return ""

    def resolve(self, url: str) -> ResolveResult:
        q = url[5:].strip() if url.startswith("wiki:") else self._title_from_url(url)
        if not q:
            raise ResolveError("unsupported", "无法从维基链接提取条目名", url)

        s = self._session()
        try:
            base = self._pick_base(s)
            title = q if not url.startswith("wiki:") else self._query(s, base, q)

            # 正文
            r = s.get(base + "/w/api.php", params={
                "action": "query", "prop": "extracts", "explaintext": 1,
                "titles": title, "format": "json", "redirects": 1,
            }, timeout=25)
            pages = (r.json().get("query") or {}).get("pages") or {}
            page = next(iter(pages.values()), {})
            text = page.get("extract", "")
            if not text:
                raise ResolveError("not_found", f"条目无正文：{title}", url)

            # HTML
            html = ""
            try:
                rh = s.get(base + "/w/api.php", params={
                    "action": "parse", "page": title, "prop": "text", "format": "json",
                }, timeout=25)
                html = ((rh.json().get("parse") or {}).get("text") or {}).get("*", "")
            except Exception:
                pass

            # 图片列表
            images = []
            try:
                ri = s.get(base + "/w/api.php", params={
                    "action": "query", "titles": title, "prop": "images",
                    "imlimit": 50, "format": "json",
                }, timeout=20)
                pgs = (ri.json().get("query") or {}).get("pages") or {}
                p0 = next(iter(pgs.values()), {})
                for im in p0.get("images", []):
                    fname = im.get("title", "").removeprefix("File:").removeprefix("文件:")
                    iu = s.get(base + "/w/api.php", params={
                        "action": "query", "titles": "File:" + fname,
                        "prop": "imageinfo", "iiprop": "url", "format": "json",
                    }, timeout=15)
                    info_pages = (iu.json().get("query") or {}).get("pages") or {}
                    info = next(iter(info_pages.values()), {})
                    ii = (info.get("imageinfo") or [{}])[0]
                    du = ii.get("url", "")
                    if du:
                        images.append({"filename": fname, "direct_url": du})
            except Exception:
                pass

            # PDF 直链
            pdf_url = f"{base}/api/rest_v1/page/pdf/{quote(title)}"

        except ResolveError:
            raise
        except Exception as exc:
            raise ResolveError("network", f"维基百科请求失败: {exc}", url) from exc
        finally:
            s.close()

        safe = re.sub(r'[\\/:*?"<>|]', "_", title)[:60]
        pt = {"title": title, "text": text, "char_count": len(text), "url": url, "source": "wikipedia"}
        return ResolveResult(
            type="wiki",
            filename=f"{safe}.txt",
            size=len(text.encode("utf-8")),
            files=[CloudFile(filename=f"{safe}.txt", size=len(text.encode("utf-8")))],
            extra={
                "crawler": "wikipedia",
                "title": title,
                "base": base,
                "wiki_text": text,
                "wiki_html": html,
                "wiki_pdf_url": pdf_url,
                "wiki_images": images,
                "page_text": pt,
            },
        )
