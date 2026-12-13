"""通用爬取的深度能力：iframe 递归 / 播放列表 / 分页 / 站点规则 / 元数据探测。"""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse, parse_qsl, urlencode, urlunparse

import requests
from bs4 import BeautifulSoup

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"

# ============================ 站点规则库 ============================
# 常见站点的针对性选择器/属性。命中域名时用更精确的规则补充。
SITE_RULES: dict[str, dict] = {
    "youtube.com": {"selectors": ["ytd-video-primary-info-renderer"]},
    "vimeo.com": {"json_key": "config_url"},
    "bilibili.com": {"json_keys": ["playinfo", "videoData", "__INITIAL_STATE__"]},
    "twitter.com": {"selectors": ["[data-testid='video'] video"]},
    "x.com": {"selectors": ["[data-testid='video'] video"]},
    "instagram.com": {"meta": ["og:video"]},
    "reddit.com": {"selectors": ["video[src]", "source[src]"]},
    "tiktok.com": {"json_key": "__UNIVERSAL_DATA_FOR_REHYDRATION__"},
    "archive.org": {"selectors": ["a[href*='/download/']"]},
    "pan.baidu.com": {"json_keys": ["dlink", "download"]},
    "1drv.ms": {"selectors": ["a[href*='download']"]},
    "mediafire.com": {"selectors": ["a.download_link"]},
    "wetransfer.com": {"json_key": "download_url"},
    "mega.nz": {"json_key": "download"},
}

# 分页链接选择器（按优先级）
PAGINATION_SELECTORS = (
    "a[rel='next']", "a.next", ".pagination a.next", ".pager a.next",
    "a[class*='next']", "a[aria-label*='next' i]", "a[title*='next' i]",
    "a:has-text('下一页')", "a[href*='page=']", "a[href*='p=']",
)

# m3u8 变体播放列表的分辨率偏好
QUALITY_ORDER = ("1080", "720", "480", "360", "240")


# ============================ iframe 递归 ============================
def extract_iframes(soup: BeautifulSoup, base: str, max_depth: int = 2) -> list[str]:
    """递归抓取 iframe 内的媒体资源。返回媒体 URL（非 iframe 页本身）。
    max_depth 控制递归深度，避免无限递归。
    """
    out: list[str] = []
    frames = []
    for f in soup.find_all("iframe", src=True):
        u = urljoin(base, f["src"])
        if u.startswith(("http://", "https://")) and u != base:
            frames.append(u)
    if not frames or max_depth <= 0:
        return out

    from .extractors import ALL_EXTRACTORS, _abs

    for frame_url in frames[:8]:  # 上限防止滥用
        try:
            r = requests.get(frame_url, headers={"User-Agent": UA, "Referer": base},
                             timeout=12, allow_redirects=True)
            if r.status_code != 200 or "html" not in r.headers.get("Content-Type", ""):
                continue
            fs = BeautifulSoup(r.text[:500_000], "html.parser")
            for fn in ALL_EXTRACTORS:
                for u in fn(fs, r.text, r.url):
                    if u:
                        out.append(u)
            if max_depth > 1:
                out.extend(extract_iframes(fs, r.url, max_depth - 1))
        except Exception:
            continue
    return out


# ============================ m3u8 / m3u / mpd ============================
def parse_playlist(url: str, content: str) -> list[str]:
    """解析 HLS m3u8 / mpd，返回可用媒体 URL。

    主播放列表（含 EXT-X-STREAM-INF）→ 选最高清晰度的变体 URL。
    媒体播放列表（含 .ts 分片）→ 返回分片（供下载器合并）。
    """
    lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
    if not lines:
        return []

    # HLS 主播放列表：变体
    variants: list[tuple[int, str]] = []
    for i, ln in enumerate(lines):
        if ln.startswith("#EXT-X-STREAM-INF"):
            m = re.search(r"(?:BANDWIDTH|RESOLUTION)[^\d]*(\d+)", ln)
            score = int(m.group(1)) if m else 0
            # 分辨率优先
            res = re.search(r"RESOLUTION=\d+x(\d+)", ln)
            if res:
                h = int(res.group(1))
                score = max(score, h * 1000)
            for nxt in lines[i + 1:i + 3]:
                if nxt and not nxt.startswith("#"):
                    variants.append((score, urljoin(url, nxt)))
                    break
    if variants:
        variants.sort(key=lambda x: -x[0])
        return [variants[0][1]]

    # 分片（.ts / .m4s）
    segs = [urljoin(url, ln) for ln in lines if not ln.startswith("#") and re.search(r"\.(ts|m4s)(\?|$)", ln)]
    if segs:
        return segs

    # MPD (DASH) 里的 BaseURL / Representation
    dash = re.findall(r"<BaseURL>([^<]+)</BaseURL>", content)
    return [urljoin(url, x.strip()) for x in dash if x.strip()]


def fetch_playlist(url: str, session: requests.Session) -> list[str]:
    try:
        r = session.get(url, timeout=15)
        if r.status_code == 200 and len(r.text) < 500_000:
            return parse_playlist(url, r.text)
    except Exception:
        pass
    return []


# ============================ 分页 ============================
def extract_next_page(soup: BeautifulSoup, base: str) -> str:
    """找出下一页 URL，找不到返回空。"""
    for sel in PAGINATION_SELECTORS:
        # 简易 CSS 选择器实现（bs4 select 支持大部分）
        try:
            for a in soup.select(sel):
                href = a.get("href") if a.has_attr("href") else None
                if href:
                    u = urljoin(base, href)
                    pu, bu = urlparse(u), urlparse(base)
                    if pu.netloc == bu.netloc and u != base:
                        return u
        except Exception:
            continue
    return ""


def crawl_pages(start: str, session: requests.Session, max_pages: int = 5) -> list[str]:
    """沿分页链接抓取多个页面，返回页面 URL 列表（含起始页）。"""
    pages = [start]
    seen = {start}
    current = start
    for _ in range(max_pages - 1):
        try:
            r = session.get(current, timeout=15, allow_redirects=True)
            if r.status_code != 200 or "html" not in r.headers.get("Content-Type", ""):
                break
            soup = BeautifulSoup(r.text[:500_000], "html.parser")
            nxt = extract_next_page(soup, r.url)
            if not nxt or nxt in seen:
                break
            seen.add(nxt)
            pages.append(nxt)
            current = nxt
        except Exception:
            break
    return pages


# ============================ 站点规则应用 ============================
def site_rule_for(url: str) -> dict:
    """按域名后缀匹配站点规则。"""
    host = (urlparse(url).hostname or "").lower()
    for domain, rule in SITE_RULES.items():
        if host == domain or host.endswith("." + domain):
            return rule
    return {}


def apply_site_rule(soup: BeautifulSoup, html: str, base: str, rule: dict) -> list[str]:
    """按站点规则定向抽取。"""
    out: list[str] = []
    from .extractors import is_media
    for sel in rule.get("selectors", []):
        try:
            for tag in soup.select(sel):
                for attr in ("src", "href", "data-src", "data-url"):
                    v = tag.get(attr)
                    if v:
                        u = urljoin(base, v)
                        if is_media(u):
                            out.append(u)
        except Exception:
            continue
    # JSON 键名定向
    keys = rule.get("json_keys") or ([rule["json_key"]] if rule.get("json_key") else [])
    if keys:
        def find_key(x):
            if isinstance(x, dict):
                for k, v in x.items():
                    if k in keys and isinstance(v, str):
                        out.append(urljoin(base, v))
                    find_key(v)
            elif isinstance(x, list):
                for v in x:
                    find_key(v)
        import json
        for sc in soup.find_all("script"):
            raw = sc.string or sc.get_text() or ""
            if not any(k in raw for k in keys):
                continue
            try:
                find_key(json.loads(raw))
            except Exception:
                for m in re.finditer(r'"(%s)"\s*:\s*"([^"]+)"' % "|".join(map(re.escape, keys)), raw):
                    out.append(urljoin(base, m.group(2)))
    return out


# ============================ 元数据探测 ============================
def probe_metadata(url: str, session: requests.Session, headers: dict | None = None) -> dict:
    """HEAD 请求探测 Content-Length / Content-Type / 最终 URL。失败返回空字段。"""
    info = {"size": 0, "content_type": "", "final_url": url}
    try:
        r = session.head(url, headers=headers or {"User-Agent": UA}, timeout=12,
                         allow_redirects=True)
        info["final_url"] = r.url
        info["content_type"] = r.headers.get("Content-Type", "")
        length = r.headers.get("Content-Length")
        if length:
            info["size"] = int(length)
        r.close()
    except Exception:
        # 某些服务器禁 HEAD，退回 GET Range 0-0
        try:
            h = {"User-Agent": UA, "Range": "bytes=0-0", **(headers or {})}
            r = session.get(url, headers=h, timeout=12, stream=True, allow_redirects=True)
            info["final_url"] = r.url
            info["content_type"] = r.headers.get("Content-Type", "")
            cr = r.headers.get("Content-Range", "")
            if "/" in cr:
                total = cr.rsplit("/", 1)[1]
                if total.isdigit():
                    info["size"] = int(total)
            r.close()
        except Exception:
            pass
    return info


# ============================ URL 清洗 ============================
TRACK_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
                "fbclid", "gclid", "ref", "ref_src", "spm", "from"}


def normalize_url(url: str) -> str:
    """去跟踪参数、去 fragment，用于去重。不改变实际请求 URL。"""
    p = urlparse(url)
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if k.lower() not in TRACK_PARAMS]
    return urlunparse(p._replace(query=urlencode(q), fragment=""))
