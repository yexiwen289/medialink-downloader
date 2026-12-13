"""其余音乐平台：统一说明解析路径，能力矩阵见 README。"""
from __future__ import annotations

import requests

from ...base import BaseResolver
from ...models import MusicMetadata, ResolveError, ResolveResult
from ...registry import register

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"


class ExternalResolver(BaseResolver):
    result_type = "music"
    hint = ""

    def resolve(self, url: str) -> ResolveResult:
        # 元数据可先由 oEmbed / 网页 meta 标签提取（纯 HTTP）
        try:
            html = requests.get(url, timeout=20, headers={"User-Agent": UA}).text
        except requests.RequestException as exc:
            raise ResolveError("network", str(exc), url) from exc
        import re

        title = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', html)
        cover = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', html)
        meta = MusicMetadata(title=title.group(1) if title else "", cover_url=cover.group(1) if cover else "")
        raise ResolveError("unsupported", self.hint or "该平台音频直链需登录 Cookie + 浏览器自动化", url)


@register
class Kugou(ExternalResolver):
    name = "kugou"
    domains = ("kugou.com",)
    hint = "酷狗：元数据可 HTTP；音频 hash 需网页端签名，VIP 需 Cookie，不破解加密流"


@register
class Kuwo(ExternalResolver):
    name = "kuwo"
    domains = ("kuwo.cn",)
    hint = "酷我：需 Cookie + 页面签名；不支持 DRM 解密"


@register
class Spotify(ExternalResolver):
    name = "spotify"
    domains = ("open.spotify.com", "spotify.com")
    hint = "Spotify：仅开放 API 元数据；音频为 DRM 加密，需商业授权，不解析直链"


@register
class AppleMusic(ExternalResolver):
    name = "apple_music"
    domains = ("music.apple.com",)
    hint = "Apple Music：FairPlay DRM，无公开直链；仅解析元数据"


@register
class YouTubeMusic(ExternalResolver):
    name = "youtube_music"
    domains = ("music.youtube.com",)
    hint = "YouTube Music：可通过 yt-dlp 解析公开音频流；会员内容需 Cookie"


@register
class SoundCloud(ExternalResolver):
    name = "soundcloud"
    domains = ("soundcloud.com",)
    hint = "SoundCloud：公开曲目可网页端解析；私密曲目需 Cookie"
