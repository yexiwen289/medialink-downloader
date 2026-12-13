"""网易云音乐：纯 HTTP 抓元数据/封面/歌词；音频直链走公开 outer 接口。
加密 eapi/weapi 不做解密；VIP/加密流明确返回 need_login + drm 说明。
"""
from __future__ import annotations

import re

import requests

from ...base import BaseResolver
from ...models import Lyric, MusicMetadata, ResolveError, ResolveResult
from ...registry import register

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"


@register
class NetEase(BaseResolver):
    name = "netease"
    result_type = "music"
    domains = ("music.163.com", "163.com")

    def _song_id(self, url: str) -> str:
        m = re.search(r"[?&/]id=(\d+)|/song/(\d+)", url)
        if not m:
            raise ResolveError("unsupported", "无法从链接提取 song id", url)
        return m.group(1) or m.group(2)

    def resolve(self, url: str) -> ResolveResult:
        sid = self._song_id(url)
        s = requests.Session()
        s.headers.update({"User-Agent": UA, "Referer": "https://music.163.com/"})
        cookie = self.config.get("cookies", {}).get("netease", "")
        if cookie:
            s.headers["Cookie"] = cookie

        try:
            d = s.get(f"https://music.163.com/api/song/detail/?ids=[{sid}]", timeout=20).json()
            songs = d.get("songs") or []
            if not songs:
                raise ResolveError("expired", "歌曲不存在或已下架", url)
            song = songs[0]
            al = song.get("album") or {}
            ar = song.get("artists") or []
            meta = MusicMetadata(
                title=song.get("name", ""),
                artist=", ".join(a.get("name", "") for a in ar),
                album=al.get("name", ""),
                cover_url=al.get("picUrl", ""),
                duration_ms=song.get("duration", 0),
            )
            lr = s.get(f"https://music.163.com/api/song/lyric?id={sid}&lv=1&kv=1&tv=-1", timeout=20).json()
            meta.lyric = Lyric(lrc=(lr.get("lrc") or {}).get("lyric", ""),
                               translated=(lr.get("tlyric") or {}).get("lyric", ""))
        except requests.RequestException as exc:
            raise ResolveError("network", str(exc), url) from exc

        # 公开 outer 直链：非 VIP 歌曲可用；302 到 CDN mp3
        outer = f"https://music.163.com/song/media/outer/url?id={sid}.mp3"
        size = 0
        try:
            head = s.head(outer, allow_redirects=True, timeout=20)
            direct = head.url
            size = int(head.headers.get("Content-Length", 0) or 0)
        except requests.RequestException:
            direct = outer
        if "music.163.com" in direct or direct.rstrip("/").endswith("/404") or not direct:
            raise ResolveError(
                "drm",
                "该歌曲需要登录 Cookie + 公开接口签名（weapi/eapi）；当前 Cookie 缺少可用播放授权或该曲目为 VIP/独占。本项目不解密 DRM。路径：浏览器自动化捕获 /weapi/song/enhance/player/url/v1 的签名参数与响应后注入",
                url,
            )

        return ResolveResult(
            type="music",
            filename=f"{meta.artist} - {meta.title}.mp3",
            size=size,
            direct_url=direct,
            headers={"Referer": "https://music.163.com/", "User-Agent": UA},
            metadata=meta,
            extra={"song_id": sid},
        )
