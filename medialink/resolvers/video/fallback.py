"""yt-dlp 全站兜底解析器。

yt-dlp 内置 1700+ 站点的提取器。前面已注册的 6 个视频平台 + 4 个网盘 + 8 个音乐
平台优先匹配；本兜底在最后加载，处理其余所有 yt-dlp 能识别的链接
（Twitch / Vimeo / Instagram / Reddit / 哔哩哔哩漫画等）。

不硬编码域名：直接用 yt-dlp 各 extractor 的 _VALID_URL 正则做匹配。
"""
from __future__ import annotations

import re

from ...registry import register
from .ytdlp_base import YtDlpResolver

try:
    from yt_dlp.extractor import gen_extractor_classes
except ImportError:
    gen_extractor_classes = None

_PATTERNS = None
_CATALOG = None


def _domain_hint(pattern) -> str:
    """从 _VALID_URL 正则里尽力抽一个主域名作为展示提示。"""
    try:
        txt = pattern.pattern if hasattr(pattern, "pattern") else str(pattern)
    except Exception:
        return ""
    # 匹配常见域名字面量；排除过短的伪域名（如 vid.pl 这类正则片段噪音）
    import re as _re
    for m in _re.finditer(r"(?:[a-z0-9-]{2,}\.)+(?:com|net|org|tv|io|cn|co|de|fr|jp|ru|uk|cc|me|info|biz|us|ca|au|nl|se|no|it|es|pl)", txt, _re.I):
        dom = m.group(0).lower()
        if len(dom) >= 6:
            return dom
    return ""


def site_catalog() -> list[tuple[str, str]]:
    """返回 yt-dlp 全部站点 [(名称, 域名提示)]，供 GUI/CLI 展示。"""
    global _CATALOG
    if _CATALOG is None:
        _CATALOG = []
        if gen_extractor_classes:
            seen = set()
            for cls in gen_extractor_classes():
                if cls.__name__ == "GenericIE":
                    continue
                if not getattr(cls, "_VALID_URL", None):
                    continue
                try:
                    name = cls.ie_key()  # 短标识，如 YouTube / Twitch / Bilibili
                except Exception:
                    name = cls.__name__.replace("IE", "")
                if name in seen:
                    continue
                seen.add(name)
                _CATALOG.append((name, _domain_hint(cls._VALID_URL)))
    return _CATALOG


def _patterns():
    global _PATTERNS
    if _PATTERNS is None:
        _PATTERNS = []
        if gen_extractor_classes:
            for cls in gen_extractor_classes():
                # GenericIE 的 _VALID_URL=.* 会匹配任何链接，排除它，
                # 让普通网页落到 web 通用爬取解析器
                if cls.__name__ == "GenericIE":
                    continue
                p = getattr(cls, "_VALID_URL", None)
                if not p:
                    continue
                # _VALID_URL 可能是 str / re.Pattern / list[str]
                if isinstance(p, (list, tuple)):
                    candidates = list(p)
                else:
                    candidates = [p]
                for c in candidates:
                    try:
                        compiled = c if hasattr(c, "search") else re.compile(c, re.I)
                    except (re.error, TypeError):
                        continue
                    _PATTERNS.append((cls.__name__, compiled))
    return _PATTERNS


@register
class YtDlpFallback(YtDlpResolver):
    name = "ytdlp"
    result_type = "video"
    domains = ()  # 无固定域名，靠 yt-dlp 正则

    @classmethod
    def match(cls, url: str) -> bool:
        if not url or not isinstance(url, str):
            return False
        for _name, pattern in _patterns():
            try:
                if pattern.search(url):
                    return True
            except Exception:
                continue
        return False
