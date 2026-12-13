"""QQ音乐：公开 web 接口取元数据/歌词；vkey 签名直链需 cookie。
示例参数构造写在 docstring，不内嵌任何加密/破解逻辑。
"""
from __future__ import annotations

import re

import requests

from ...base import BaseResolver
from ...models import Lyric, MusicMetadata, ResolveError, ResolveResult
from ...registry import register

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"


@register
class QQMusic(BaseResolver):
    name = "qqmusic"
    result_type = "music"
    domains = ("y.qq.com", "c.y.qq.com", "qq.com")

    def _mid(self, url: str) -> str:
        m = re.search(r"/(?:song|n/)[s]?/([A-Za-z0-9]{14})", url) or re.search(r"songmid=([A-Za-z0-9]+)", url)
        if not m:
            raise ResolveError("unsupported", "无法从链接提取 song mid", url)
        return m.group(1)

    def resolve(self, url: str) -> ResolveResult:
        mid = self._mid(url)
        s = requests.Session()
        s.headers.update({"User-Agent": UA, "Referer": "https://y.qq.com/"})
        cookie = self.config.get("cookies", {}).get("qqmusic", "")
        if cookie:
            s.headers["Cookie"] = cookie
        try:
            d = s.get(
                "https://c.y.qq.com/v8/fcg-bin/fcg_play_single_song.fcg",
                params={"songmid": mid, "format": "json", "platform": "yqq"},
                timeout=20,
            ).json()
            song = (d.get("data") or [{}])[0]
            if not song:
                raise ResolveError("expired", "歌曲不存在", url)
            al = song.get("album") or {}
            singers = song.get("singer") or []
            artist = ", ".join(x.get("name", "") for x in singers) if isinstance(singers, list) else str(singers)
            meta = MusicMetadata(
                title=song.get("title", ""),
                artist=artist,
                album=al.get("title", ""),
                cover_url=f"https://y.gtimg.cn/music/photo_new/T002R800x800M000{al.get('mid','')}.jpg",
                duration_ms=int(song.get("interval", 0)) * 1000,
            )
            lr = s.get(
                "https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg",
                params={"songmid": mid, "format": "json", "nobase64": 1},
                timeout=20,
            ).json()
            meta.lyric = Lyric(lrc=lr.get("lyric", ""), translated=lr.get("trans", ""))
        except requests.RequestException as exc:
            raise ResolveError("network", str(exc), url) from exc

        # 直链参数构造（签名由网页端生成，本项目只复用浏览器 Cookie 调公开 express 接口）：
        # GET https://c.y.qq.com/base/fcgi-bin/fcg_music_express_mobile3.fcg
        #   params = {"format":"json","platform":"yqq","cid":205361747,
        #             "songmid":mid,"filename":f"C400{mid}.m4a","guid":<cookie qm_device_id>}
        # 响应 data.items[0].vkey -> https://dl.stream.qqmusic.qq.com/C400{mid}.m4a?vkey=...&guid=...&fromtag=66
        # VIP/加密曲目返回 drm，不破解签名或加密流。
        if not cookie:
            raise ResolveError(
                "need_login",
                "元数据/歌词可纯 HTTP 获取；音频直链需要登录 Cookie + vkey。配置 cookies.qqmusic 后重试",
                url,
            )
        from http.cookies import SimpleCookie

        jar = SimpleCookie()
        jar.load(cookie)
        guid_morsel = jar.get("qm_device_id") or jar.get("pac_uid")
        guid = guid_morsel.value if guid_morsel else "0"
        try:
            resp = s.get(
                "https://c.y.qq.com/base/fcgi-bin/fcg_music_express_mobile3.fcg",
                params={
                    "format": "json", "platform": "yqq", "cid": 205361747,
                    "songmid": mid, "filename": f"C400{mid}.m4a", "guid": guid,
                },
                timeout=20,
            ).json()
        except requests.RequestException as exc:
            raise ResolveError("network", str(exc), url) from exc
        items = (resp.get("data") or {}).get("items") or []
        vkey = items[0].get("vkey", "") if items else ""
        if not vkey:
            raise ResolveError(
                "drm",
                "当前 QQ音乐 Cookie 无 qm_keyst / vkey 授权（express 返回空）。需网页端登录后抓包获取有效 vkey，本项目不破解签名",
                url,
            )
        filename = f"C400{mid}.m4a"
        return ResolveResult(
            type="music",
            filename=f"{meta.artist} - {meta.title}.m4a",
            direct_url=f"https://dl.stream.qqmusic.qq.com/{filename}?vkey={vkey}&guid={guid}&fromtag=66",
            headers={"Referer": "https://y.qq.com/", "User-Agent": UA},
            metadata=meta,
            container="m4a",
            extra={"songmid": mid},
        )
