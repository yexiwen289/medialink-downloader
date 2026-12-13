"""通用网页媒体提取器集合。

每个提取器输入 (soup, html, base_url) 输出候选 URL 列表，职责单一。
主编排器 generic.py 负责去重、排序、元数据探测。
"""
from __future__ import annotations

import json
import re
from collections import OrderedDict
from urllib.parse import urljoin, urlparse, parse_qs

from bs4 import BeautifulSoup

# ---------- 资源类型定义 ----------
MEDIA_EXT: dict[str, tuple[str, ...]] = {
    "video": ("mp4", "m4v", "webm", "mkv", "mov", "avi", "flv", "wmv", "mpg", "mpeg", "ts", "ogv", "3gp"),
    "audio": ("mp3", "m4a", "aac", "flac", "ogg", "oga", "wav", "wma", "opus", "ape", "mid", "midi"),
    "stream": ("m3u8", "mpd", "m3u"),
    "image": ("jpg", "jpeg", "png", "gif", "webp", "bmp", "svg", "avif", "heic", "tiff"),
    "document": ("pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "epub", "mobi", "rtf"),
    "archive": ("zip", "rar", "7z", "tar", "gz", "bz2", "xz", "iso", "dmg", "tgz"),
    "software": ("exe", "msi", "apk", "deb", "rpm", "appimage", "dmg"),
    "subtitle": ("srt", "ass", "ssa", "vtt", "sub"),
    "torrent": ("torrent", "magnet"),
}
ALL_EXTS = tuple(e for exts in MEDIA_EXT.values() for e in exts)

# 优先提取的类型（下载价值高）
PRIORITY = {"video": 0, "stream": 1, "audio": 2, "document": 3, "archive": 4,
            "software": 5, "subtitle": 6, "image": 7, "torrent": 8}


def ext_of(url: str) -> str:
    """取 URL 路径的扩展名（小写，无点）。 magnet: 特判。"""
    if url.startswith("magnet:"):
        return "magnet"
    path = urlparse(url).path
    ext = path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1] else ""
    # 去查询串里的伪装后缀：接受 1-5 位字母数字（如 m3u8 / 3gp / mp4）
    return ext if (ext.isalnum() and not ext.isdigit()) and 1 <= len(ext) <= 5 else ""


def kind_of(url: str) -> str:
    ext = ext_of(url)
    for kind, exts in MEDIA_EXT.items():
        if ext in exts:
            return kind
    return "other"


def is_media(url: str) -> bool:
    return kind_of(url) != "other"


def priority_of(url: str) -> int:
    return PRIORITY.get(kind_of(url), 99)


def filename_from(url: str, attrs: dict | None = None) -> str:
    """从 URL / data-name / title 推断文件名。"""
    if attrs:
        for k in ("download", "data-name", "data-filename", "title", "aria-label"):
            v = attrs.get(k)
            if v and (is_media(v) or "." in v):
                return v.strip()
    name = urlparse(url).path.rstrip("/").rsplit("/", 1)[-1]
    return name or "download"


def _abs(base: str, value: str) -> str:
    """安全绝对化：跳过 javascript:/data:/blob:/mailto:。"""
    v = (value or "").strip()
    if not v or v.startswith(("javascript:", "data:", "blob:", "mailto:", "#", "about:")):
        return ""
    return urljoin(base, v)


# ============================ 提取器 ============================

def extract_media_tags(soup: BeautifulSoup, html: str, base: str) -> list[str]:
    """<video>/<audio>/<source>/<track>/<embed>/<object> 及其属性。"""
    out = []
    attrs_src = ("src", "data-src", "data-url", "data-original", "data-echo",
                 "data-lazy-src", "data-video", "data-file", "href", "poster")
    # iframe 不在这里收：它指向的是页面而非媒体，由 deep.extract_iframes 递归处理
    for tag in soup.find_all(["video", "audio", "source", "track", "embed", "object"]):
        for attr in attrs_src:
            v = tag.get(attr)
            if not v:
                continue
            for item in (v if isinstance(v, list) else [v]):
                u = _abs(base, item)
                if u:
                    out.append(u)
    return out


def extract_picture_srcset(soup: BeautifulSoup, html: str, base: str) -> list[str]:
    """<picture><source srcset> 与 <img srcset> 的候选（取最大尺寸那个）。"""
    out = []
    for tag in soup.find_all(["source", "img"]):
        ss = tag.get("srcset") or tag.get("data-srcset")
        if not ss:
            continue
        best = None
        best_w = -1
        for part in ss.split(","):
            bits = part.strip().split()
            if not bits:
                continue
            url = bits[0]
            w = 0
            if len(bits) > 1:
                m = re.match(r"(\d+)w", bits[1])
                w = int(m.group(1)) if m else 0
            if w >= best_w:
                best_w, best = w, url
        if best:
            u = _abs(base, best)
            if u:
                out.append(u)
    return out


def extract_meta(soup: BeautifulSoup, html: str, base: str) -> list[str]:
    """og / twitter / itemprop / 自定义 meta 中的媒体地址。"""
    keys = {
        "property": ("og:video", "og:video:url", "og:video:secure_url", "og:audio",
                     "og:audio:url", "og:audio:secure_url", "og:image", "og:image:url",
                     "og:file", "og:download", "twitter:player", "twitter:player:stream",
                     "twitter:image", "music:musicalbum", "video"),
        "name": ("twitter:player:stream", "twitter:image", "msapplication-TileImage",
                 "application-name", "video_url", "audio_url", "download_url", "file"),
        "itemprop": ("contentUrl", "embedUrl", "url", "thumbnailUrl", "audio", "video"),
    }
    out = []
    for attr, names in keys.items():
        for name in names:
            for tag in soup.find_all("meta", attrs={attr: name}):
                v = tag.get("content")
                if not v:
                    continue
                u = _abs(base, v)
                if u:
                    out.append(u)
    # <link rel="video_src" href> / preload
    for tag in soup.find_all("link", href=True):
        rel = " ".join(tag.get("rel") or []).lower()
        if any(k in rel for k in ("video", "audio", "preload", "media", "alternate")):
            u = _abs(base, tag["href"])
            if u:
                out.append(u)
    return out


def extract_jsonld(soup: BeautifulSoup, html: str, base: str) -> list[str]:
    """JSON-LD 结构化数据中的 contentUrl/embedUrl/url 等。"""
    out = []
    media_keys = {"contentUrl", "embedUrl", "url", "thumbnailUrl", "image",
                  "audio", "video", "downloadUrl", "file", "content"}
    for sc in soup.find_all("script", type=re.compile(r"ld\+json", re.I)):
        raw = sc.string or sc.get_text() or ""
        for text in _json_fragments(raw):
            try:
                obj = json.loads(text)
            except (json.JSONDecodeError, ValueError):
                continue
            def walk(x):
                if isinstance(x, dict):
                    for k, v in x.items():
                        if k in media_keys and isinstance(v, str):
                            u = _abs(base, v)
                            if u:
                                out.append(u)
                        elif isinstance(v, str) and is_media(v):
                            u = _abs(base, v)
                            if u:
                                out.append(u)
                        else:
                            walk(v)
                elif isinstance(x, list):
                    for v in x:
                        walk(v)
            walk(obj)
    return out


def _json_fragments(raw: str) -> list[str]:
    """JSON-LD 可能是数组、多个 JSON 对象拼接、或带 @graph。"""
    raw = raw.strip()
    if not raw:
        return []
    frags = [raw]
    # 处理 "}{" 拼接
    if raw.startswith("[") and raw.endswith("]"):
        try:
            arr = json.loads(raw)
            frags = [json.dumps(x) for x in arr] if isinstance(arr, list) else [raw]
        except json.JSONDecodeError:
            pass
    return frags


def extract_inline_json(soup: BeautifulSoup, html: str, base: str) -> list[str]:
    """从 <script> 里的 JS 变量 / Next.js __NEXT_DATA__ / 通用 JSON 挖 URL。"""
    out = []
    # 明确的 JSON script 块
    for sc in soup.find_all("script"):
        typ = (sc.get("type") or "").lower()
        raw = sc.string or sc.get_text() or ""
        if not raw:
            continue
        is_json = typ in ("application/json", "text/json") or "json" in typ
        is_state = any(k in raw for k in ("__NEXT_DATA__", "__INITIAL_STATE__",
                                          "__NUXT__", "window.__", "window._", "videoData", "mediaData"))
        if not (is_json or is_state):
            # 普通脚本只扫描明显的媒体 URL
            for m in _iter_media_urls(raw):
                out.append(_abs(base, m))
            continue
        # JSON 块：递归找所有媒体 URL 字符串
        for m in _iter_media_urls(raw):
            out.append(_abs(base, m))
        # 尝试 parse JSON 拿结构化字段
        try:
            obj = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            # JS 变量形式 window.__X = {...}; 截取 {..}
            m = re.search(r"=\s*(\{.*\})\s*;?\s*$", raw, re.S)
            if m:
                try:
                    obj = json.loads(m.group(1))
                except (json.JSONDecodeError, ValueError):
                    obj = None
            else:
                obj = None
        if obj is not None:
            keys = ("url", "src", "srcUrl", "playUrl", "videoUrl", "audioUrl",
                    "downloadUrl", "fileUrl", "mediaUrl", "contentUrl", "originUrl")
            def walk(x):
                if isinstance(x, dict):
                    for k, v in x.items():
                        if any(k.lower().endswith(kk.lower()) for kk in keys) and isinstance(v, str):
                            u = _abs(base, v)
                            if u:
                                out.append(u)
                        walk(v)
                elif isinstance(x, list):
                    for v in x:
                        walk(v)
            walk(obj)
    return out


_URL_RE = re.compile(
    r"""(?P<q>["'])(?P<url>https?:\\?/\\?/[^\s"'<>]+
        |//[^\s"'<>]+)(?P=q)""",
    re.X | re.I,
)
_RAW_MEDIA_RE = re.compile(
    r"https?://[^\s\"'<>\\]+?\.(?:%s)(?:\?[^\s\"'<>\\]*)?" % "|".join(ALL_EXTS),
    re.I,
)


def _iter_media_urls(text: str):
    """从原始 JS/HTML 文本迭代出媒体 URL（含转义 \\/ 还原）。"""
    seen = set()
    # 引号包裹的完整 URL
    for m in _URL_RE.finditer(text):
        url = m.group("url").replace("\\/", "/").replace("\\u002F", "/")
        if url.startswith("//"):
            url = "https:" + url
        if is_media(url) and url not in seen:
            seen.add(url)
            yield url
    # 裸媒体 URL
    for m in _RAW_MEDIA_RE.finditer(text):
        url = m.group(0).replace("\\/", "/")
        if url not in seen:
            seen.add(url)
            yield url


def extract_anchors(soup: BeautifulSoup, html: str, base: str) -> list[str]:
    """<a href> 指向媒体扩展名，或带 download 属性。"""
    out = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.startswith(("javascript:", "data:", "#", "mailto:")):
            continue
        if is_media(href) or a.has_attr("download") or "download" in " ".join(a.get("rel") or []):
            u = _abs(base, href)
            if u:
                out.append(u)
    return out


def extract_forms(soup: BeautifulSoup, html: str, base: str) -> list[str]:
    """<form action> 与 <input value> 中的媒体（某些下载站用隐藏字段）。"""
    out = []
    for form in soup.find_all("form", action=True):
        u = _abs(base, form["action"])
        if u and is_media(u):
            out.append(u)
    for inp in soup.find_all("input", value=True):
        v = inp["value"]
        if is_media(v):
            u = _abs(base, v)
            if u:
                out.append(u)
    return out


def extract_css_urls(soup: BeautifulSoup, html: str, base: str) -> list[str]:
    """style 属性与 <style> 标签里的 url(...)。"""
    out = []
    url_re = re.compile(r"url\(\s*['\"]?([^'\")\s]+)['\"]?\s*\)", re.I)
    for tag in soup.find_all(style=True):
        for m in url_re.finditer(tag["style"]):
            u = _abs(base, m.group(1))
            if u and is_media(u):
                out.append(u)
    for st in soup.find_all("style"):
        raw = st.string or st.get_text() or ""
        for m in url_re.finditer(raw):
            u = _abs(base, m.group(1))
            if u and is_media(u):
                out.append(u)
    return out


def extract_data_attrs(soup: BeautifulSoup, html: str, base: str) -> list[str]:
    """任意标签的 data-* 属性里藏的媒体 URL（懒加载常见）。"""
    out = []
    keys = ("data-src", "data-url", "data-href", "data-original", "data-video",
            "data-file", "data-path", "data-remote", "data-source", "data-medium")
    for tag in soup.find_all(True):
        for k in keys:
            v = tag.get(k)
            if v and isinstance(v, str):
                u = _abs(base, v)
                if u and is_media(u):
                    out.append(u)
    return out


ALL_EXTRACTORS = (
    extract_meta,
    extract_media_tags,
    extract_picture_srcset,
    extract_jsonld,
    extract_inline_json,
    extract_anchors,
    extract_forms,
    extract_css_urls,
    extract_data_attrs,
)
