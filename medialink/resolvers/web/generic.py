"""通用网页爬取解析器（主编排器）。

非平台链接的最终兜底：用 BeautifulSoup + 多提取器 + 深度能力从普通网页挖出媒体。

能力：
- 10 类提取器：meta / 媒体标签 / srcset / JSON-LD / 内联 JS / 链接 / 表单 / CSS / data-* / 站点规则
- iframe 递归（限深 2）、分页抓取（限 5 页）
- m3u8 / m3u / mpd 播放列表解析
- 并发 HEAD 探测大小与 Content-Type
- URL 归一化去重、按媒体价值排序
- 页面本身是直链时直接返回
- 配置 web.enable_deep / web.max_pages / web.enable_probe 可控

返回 result_type="web"，files 列表交给 pipeline 的 web 分支下载。
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse, unquote

import requests
from bs4 import BeautifulSoup

from ...base import BaseResolver
from ...models import CloudFile, ResolveError, ResolveResult
from ...registry import register
from . import extractors as ex
from . import deep

UA = ex_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"

MEDIA_CT = ("video/", "audio/", "application/octet-stream", "application/x-download",
            "application/pdf", "application/zip", "application/x-rar")


@register
class GenericWebCrawler(BaseResolver):
    name = "web"
    result_type = "web"
    domains = ()  # 兜底：匹配所有 http(s)，加载顺序放最后

    @classmethod
    def match(cls, url: str) -> bool:
        u = urlparse(url)
        return u.scheme in ("http", "https") and bool(u.netloc)

    # ---------- 配置 ----------
    def _opt(self, key: str, default):
        return self.config.get("web", {}).get(key, default)

    # ---------- 主流程 ----------
    def resolve(self, url: str) -> ResolveResult:
        session = self._session(url)

        # 1. 页面本身是媒体直链
        direct = self._fetch_and_check_direct(url, session)
        if direct is not None:
            return direct

        # 2. 抓页面
        r = self._get_page(url, session)
        html = r.text
        final_url = r.url
        soup = BeautifulSoup(html, "html.parser")
        r.close()

        if not html:
            raise ResolveError("unknown", "通用爬取：页面无内容", url)

        # 3. 多提取器并行式收集（顺序执行，各提取器内部已优化）
        candidates: list[str] = []

        # 3a. 站点定向规则
        rule = deep.site_rule_for(final_url)
        if rule:
            candidates.extend(deep.apply_site_rule(soup, html, final_url, rule))

        # 3b. 通用提取器
        for fn in ex.ALL_EXTRACTORS:
            try:
                candidates.extend(fn(soup, html, final_url))
            except Exception:
                continue

        # 3c. 深度：iframe 递归
        if self._opt("enable_deep", True):
            try:
                candidates.extend(deep.extract_iframes(soup, final_url, max_depth=2))
            except Exception:
                pass

        # 3d. 深度：分页
        if self._opt("enable_pagination", True):
            pages = deep.crawl_pages(final_url, session, max_pages=int(self._opt("max_pages", 5)))
            for page in pages[1:]:
                try:
                    pr = session.get(page, timeout=15)
                    ps = BeautifulSoup(pr.text[:500_000], "html.parser")
                    for fn in ex.ALL_EXTRACTORS:
                        try:
                            candidates.extend(fn(ps, pr.text, pr.url))
                        except Exception:
                            continue
                except Exception:
                    continue

        # 4. 清洗去重
        urls = self._dedupe(candidates)
        if not urls:
            title = (soup.title.get_text(strip=True) if soup.title else "") or urlparse(url).netloc
            raise ResolveError(
                "unsupported",
                f"通用爬取未发现媒体（标题：{title[:40]}）",
                url,
            )

        # 5. 播放列表展开
        urls = self._expand_playlists(urls, session)

        # 6. 元数据探测（并发）
        infos = self._probe_all(urls, session) if self._opt("enable_probe", True) else {}

        # 7. 排序（价值高优先）并构建结果
        urls.sort(key=lambda u: (ex.priority_of(u), u))
        title_hint = soup.title.get_text(strip=True) if soup.title else ""
        result = self._build_result(url, final_url, urls, infos, title_hint)
        session.close()
        return result

    # ---------- 步骤实现 ----------
    def _session(self, url: str) -> requests.Session:
        s = requests.Session()
        s.headers.update({"User-Agent": UA, "Referer": url, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"})
        cookie = self.config.get("cookies", {}).get("web", "") or self.config.get("cookie", "")
        if cookie:
            s.headers["Cookie"] = cookie
        return s

    def _get_page(self, url: str, session: requests.Session) -> requests.Response:
        try:
            r = session.get(url, timeout=25, stream=True, allow_redirects=True)
            r.raise_for_status()
            return r
        except requests.RequestException as exc:
            raise ResolveError("network", f"通用爬取请求失败: {exc}", url) from exc

    def _fetch_and_check_direct(self, url: str, session: requests.Session):
        """页面本身是媒体直链 → 直接构造单文件结果。"""
        if not (ex.is_media(url) or self._looks_like_media_url(url)):
            return None
        try:
            r = session.get(url, timeout=20, stream=True, allow_redirects=True)
            ct = r.headers.get("Content-Type", "").lower()
            if any(c in ct for c in MEDIA_CT) or ex.is_media(r.url):
                info = deep.probe_metadata(r.url, session, {"User-Agent": UA})
                fname = unquote(urlparse(r.url).path.rsplit("/", 1)[-1]) or "download"
                size = int(r.headers.get("Content-Length") or info["size"] or 0)
                r.close()
                return self._build_result(url, r.url, [r.url], {r.url: {"size": size, "content_type": ct}}, "")
            r.close()
        except Exception:
            pass
        return None

    @staticmethod
    def _looks_like_media_url(url: str) -> bool:
        """无扩展名但路径含媒体关键词（如 /download/file?id=1）。"""
        p = urlparse(url).path.lower()
        return any(k in p for k in ("/download", "/media", "/video", "/audio", "/file/"))

    def _dedupe(self, candidates: list[str]) -> list[str]:
        """归一化去重：去跟踪参数、去 fragment、拒绝非 http(s)、拒绝过短。"""
        out: list[str] = []
        seen: set[str] = set()
        for c in candidates:
            c = (c or "").strip()
            if not isinstance(c, str):
                continue
            c = c.replace("\\/", "/").replace("\\u002F", "/")
            if not c.startswith(("http://", "https://")):
                continue
            if len(c) < 12:
                continue
            key = deep.normalize_url(c)
            if key in seen:
                continue
            seen.add(key)
            out.append(c)
        return out

    def _expand_playlists(self, urls: list[str], session: requests.Session) -> list[str]:
        """展开 m3u8/m3u/mpd：替换为解析出的变体或分片。"""
        out = []
        for u in urls:
            kind = ex.kind_of(u)
            if kind == "stream":
                segs = deep.fetch_playlist(u, session)
                if segs:
                    out.extend(segs[:500])  # 分片上限
                    continue
            out.append(u)
        return out

    def _probe_all(self, urls: list[str], session: requests.Session) -> dict:
        """并发 HEAD 探测元数据。限制 12 并发、最多 60 个，避免拖慢。"""
        targets = urls[:60]
        result: dict[str, dict] = {}
        with ThreadPoolExecutor(max_workers=min(12, len(targets) or 1)) as pool:
            futures = {pool.submit(deep.probe_metadata, u, session): u for u in targets}
            for fut in as_completed(futures):
                u = futures[fut]
                try:
                    result[u] = fut.result()
                except Exception:
                    result[u] = {}
        return result

    def _build_result(self, source_url: str, final_url: str, urls: list[str],
                      infos: dict, title_hint: str) -> ResolveResult:
        files: list[CloudFile] = []
        for u in urls:
            info = infos.get(u, {}) or {}
            name = ex.filename_from(u)
            if not name or name in ("download", "index"):
                # 用来源标题兜底命名
                base = re.sub(r'[\\/:*?"<>|]', "_", title_hint)[:40]
                ext = ex.ext_of(u) or "bin"
                name = f"{base or 'media'}.{ext}"
            files.append(CloudFile(
                filename=name,
                size=int(info.get("size", 0) or 0),
                direct_url=u,
                headers={"Referer": source_url, "User-Agent": UA},
            ))
        total = sum(f.size for f in files)
        return ResolveResult(
            type="web",
            filename=files[0].filename if files else (title_hint or "download"),
            size=total,
            direct_url=files[0].direct_url if files else "",
            headers={"Referer": source_url, "User-Agent": UA},
            files=files,
            extra={
                "crawler": "beautifulsoup-multi-extractor",
                "source": source_url,
                "final_url": final_url,
                "count": len(files),
                "deep": self._opt("enable_deep", True),
                "probed": bool(infos),
            },
        )


if __name__ == "__main__":
    # 直接运行可做快速自测：python -m medialink.resolvers.web.generic <url>
    import sys
    u = sys.argv[1] if len(sys.argv) > 1 else ""
    if u:
        res = GenericWebCrawler({}).resolve(u)
        print("count:", len(res.files))
        for f in res.files[:20]:
            print(f"  {ex.kind_of(f.direct_url):9} {f.size:>10} {f.filename[:40]:40} {f.direct_url[:90]}")
