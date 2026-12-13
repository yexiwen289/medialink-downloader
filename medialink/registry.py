"""域名路由：从解析器注册表按域名匹配。"""
from __future__ import annotations

from .base import BaseResolver, extract_urls, extract_queries
from .models import ResolveError, ResolveResult

_REGISTRY: list[type[BaseResolver]] = []


def register(cls: type[BaseResolver]) -> type[BaseResolver]:
    _REGISTRY.append(cls)
    return cls


def route(url: str) -> BaseResolver | None:
    for cls in _REGISTRY:
        if cls.match(url):
            return cls()


def _enrich(result: ResolveResult, url: str, config: dict) -> ResolveResult:
    """在平台解析结果基础上叠加通用爬取，追加额外直链。

    不破坏各平台主流程：通爬发现的链接放进 extra['extra_files']，
    由 pipeline 在主资源下载后统一下载。平台结果为主，通爬为辅。
    """
    web_cls = next((c for c in _REGISTRY if getattr(c, "name", "") == "web"), None)
    if web_cls is None:
        return result
    try:
        crawled = web_cls(config).resolve(url)
    except Exception:
        return result  # 通爬失败不影响平台主结果

    # 已知直链（主结果 + 平台 files），用于去重
    known = set()
    if result.direct_url:
        known.add(result.direct_url)
    for f in result.files:
        if getattr(f, "direct_url", ""):
            known.add(f.direct_url)

    extras = []
    for f in crawled.files:
        u = getattr(f, "direct_url", "")
        if not u or u in known:
            continue
        known.add(u)
        extras.append({
            "filename": getattr(f, "filename", "") or u.rsplit("/", 1)[-1] or "download",
            "direct_url": u,
            "headers": getattr(f, "headers", {}) or {},
            "size": getattr(f, "size", 0),
        })

    if extras:
        result.extra = dict(result.extra or {})
        result.extra["extra_files"] = extras
        result.extra["enriched"] = True
        result.extra["crawl_count"] = len(crawled.files)
    return result


def _extract_page_text(url: str, config: dict) -> dict | None:
    """text_mode 用：请求页面并提取全部可见文本（含禁选/CSS 伪元素/iframe）。

    静态 HTML 提取的文本过少时（SPA），自动降级到无头浏览器渲染（Edge/Chrome + cookie）。
    """
    from .resolvers.web.text import extract_text
    import requests

    web_cfg = config.get("web", {})
    s = requests.Session()
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
        "Referer": url, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    })
    from urllib.parse import urlparse
    domain = urlparse(url).hostname or ""
    cookie = (config.get("cookies", {}).get("web", "")
              or config.get("cookies", {}).get(domain, "")
              or config.get("cookie", ""))
    if cookie:
        s.headers["Cookie"] = cookie
    result = {"title": "", "text": "", "char_count": 0, "url": url, "warnings": []}
    try:
        r = s.get(url, timeout=25, allow_redirects=True)
        if r.status_code != 200:
            return {"title": "", "text": "", "char_count": 0, "url": url,
                    "error": f"HTTP {r.status_code}"}
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(r.text[:1_000_000], "html.parser")
        doc = extract_text(
            soup, r.url, session=s,
            enable_iframe=web_cfg.get("text_enable_iframe", True),
            enable_css=web_cfg.get("text_enable_css", True),
        )
        result.update({"title": doc.title, "text": doc.plain, "char_count": doc.char_count,
                       "blocks": len(doc.blocks), "url": r.url, "warnings": doc.warnings})
    except Exception as exc:
        result["error"] = str(exc)
    finally:
        s.close()

    # 静态文本太少 → SPA，降级到无头浏览器渲染
    min_chars = int(web_cfg.get("text_browser_min_chars", 120))
    if web_cfg.get("text_browser", True) and result["char_count"] < min_chars:
        try:
            from .resolvers.web.browser import render_page
            from bs4 import BeautifulSoup
            browser_text, final_url = render_page(url, cookie_str=cookie, domain=domain,
                                                  wait=float(web_cfg.get("text_browser_wait", 4)))
            if len(browser_text.strip()) > result["char_count"]:
                # innerText 已是干净文本，按行切块即可，不再过 soup
                from .resolvers.web.text import clean_text, is_noise
                lines = [clean_text(ln) for ln in browser_text.splitlines()]
                lines = [ln for ln in lines if ln and not is_noise(ln)]
                rendered_text = "\n".join(lines) or browser_text
                result.update({"text": rendered_text, "char_count": len(rendered_text),
                               "rendered": "headless-browser", "url": final_url})
                result["warnings"] = list(result.get("warnings") or []) + ["SPA 页面已用无头浏览器渲染"]
        except Exception as exc:
            result["warnings"] = list(result.get("warnings") or []) + [f"浏览器渲染失败: {exc}"]
    return result


def resolve_all(text: str, config: dict | None = None, enrich: bool = False,
                text_mode: bool = False) -> list[tuple[str, ResolveResult | ResolveError]]:
    """输入任意分享文案 -> [(url, result|error)]，单条失败不影响整体。

    enrich=True    平台解析后叠加通用爬取（追加额外直链）
    text_mode=True 提取页面全部可见文本到 extra['page_text']
    """
    config = config or {}
    # 多账号：把各平台主账号凭证注入 config（不覆盖用户手工配置），解析器无需改动
    try:
        from . import accounts
        acc_cookies, acc_tokens = accounts.all_credentials()
        config = dict(config)
        config["cookies"] = {**acc_cookies, **(config.get("cookies") or {})}
        config["tokens"] = {**acc_tokens, **(config.get("tokens") or {})}
    except Exception:
        pass

    results = []
    urls = extract_urls(text)

    # 自然语言输入 → 维基百科查询（伪 URL: wiki:<query>）
    queries = extract_queries(text, urls) if config.get("wikipedia", {}).get("auto_search", True) else []
    targets = urls + ["wiki:" + q for q in queries]

    for url in targets:
        cls = next((c for c in _REGISTRY if c.match(url)), None)
        if cls is None:
            results.append((url, ResolveError("unsupported", "无对应解析器", url)))
            continue
        try:
            res = cls(config).resolve(url)
            if enrich and not isinstance(res, ResolveError):
                res = _enrich(res, url, config)
            if text_mode and not isinstance(res, ResolveError):
                page_text = _extract_page_text(url, config)
                if page_text is not None:
                    res.extra = dict(res.extra or {})
                    res.extra["page_text"] = page_text
            results.append((url, res))
        except ResolveError as exc:
            results.append((url, exc))
        except Exception as exc:  # 不静默崩溃，统一包装
            results.append((url, ResolveError("unknown", str(exc), url)))
    return results


def load_resolvers() -> None:
    """导入各平台模块触发 @register。"""
    from .resolvers import video, cloud, music  # noqa: F401
