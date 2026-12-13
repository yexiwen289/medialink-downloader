"""小红书笔记解析：图文多图 / 视频无水印直链。

识别：
- https://www.xiaohongshu.com/explore/<note_id>
- https://www.xiaohongshu.com/discovery/item/<note_id>
- http://xhslink.com/<short>         短链（跟随跳转到 note_id）

解析：分享页 HTML 里的 __INITIAL_STATE__ → noteDetailMap[note_id].note
- 图文：imageList[].urlDefault / url / infoList[].url
- 视频：video.media.stream.h264[0].masterUrl

注意：小红书接口/字段常变，且部分笔记需登录；解析失败给明确错误，不硬编码未验证端点。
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

NOTE_ID_RE = re.compile(r"/(?:explore|discovery/item)/([0-9a-fA-F]{16,32})")


@register
class Xiaohongshu(BaseResolver):
    name = "xiaohongshu"
    result_type = "cloud"
    domains = ("xiaohongshu.com", "xhslink.com")

    @classmethod
    def match(cls, url: str) -> bool:
        host = (urlparse(url).hostname or "").lower()
        return any(host == d or host.endswith("." + d) for d in cls.domains)

    def _session(self) -> requests.Session:
        s = requests.Session()
        s.headers.update({"User-Agent": UA})
        # 登录态：有 cookie 时页面会返回完整图集/无水印视频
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
        s = self._session()
        try:
            r = s.get(url, timeout=20, allow_redirects=True)
            final_url = r.url

            # 短链跟随跳转后提取 note id
            m = NOTE_ID_RE.search(final_url) or NOTE_ID_RE.search(url)
            if not m:
                # 从 HTML 里找 note_id
                ids = re.findall(r'"note_id":"([0-9a-f]{20,32})"', r.text)
                m_ids = ids[:1]
                note_id = m_ids[0] if m_ids else ""
            else:
                note_id = m.group(1)

            # 提取 __INITIAL_STATE__
            state = self._initial_state(r.text)
            note = self._find_note(state, note_id)

            files, kind = self._extract(note)
            title = (note.get("title") or note.get("desc") or "小红书笔记")[:60]
            title = re.sub(r'[\\/:*?"<>|]', "_", title)

        except requests.RequestException as exc:
            raise ResolveError("network", f"小红书请求失败: {exc}", url) from exc

        if not files:
            raise ResolveError(
                "unsupported",
                "小红书直链未解析到（可能需登录或页面结构已变）；可尝试在浏览器打开后复制图片/视频直链",
                url,
            )

        return ResolveResult(
            type="cloud",
            filename=files[0].filename,
            size=files[0].size,
            direct_url=files[0].direct_url,
            headers={"Referer": "https://www.xiaohongshu.com/", "User-Agent": UA},
            files=files,
            extra={
                "crawler": "xiaohongshu",
                "note_id": note_id,
                "kind": kind,
                "title": title,
                "count": len(files),
                "author": (note.get("user") or {}).get("nickname", ""),
                "desc": note.get("desc", "")[:500],
                "likes": note.get("interactInfo", {}).get("likedCount", ""),
                "logged_in": bool((self.config.get("cookies", {}) or {}).get(self.name)),
            },
        )

    @staticmethod
    def _initial_state(html: str) -> dict:
        m = re.search(r"window\.__INITIAL_STATE__\s*=\s*(\{.+?\})</script>", html, re.S)
        if not m:
            m = re.search(r"__INITIAL_STATE__\s*=\s*(\{.+?\})\s*;", html, re.S)
        if not m:
            return {}
        try:
            return json.loads(m.group(1))
        except Exception:
            return {}

    @staticmethod
    def _find_note(state: dict, note_id: str) -> dict:
        if not state:
            return {}
        detail = (state.get("note") or {}).get("noteDetailMap") or state.get("noteDetailMap") or {}
        if note_id and note_id in detail:
            return ((detail[note_id] or {}).get("note") or {})
        # 取第一个有效 note
        for v in detail.values():
            note = (v or {}).get("note") or {}
            if note.get("imageList") or note.get("video"):
                return note
        return {}

    def _extract(self, note: dict) -> tuple[list[CloudFile], str]:
        files: list[CloudFile] = []
        # 图文
        for i, img in enumerate(note.get("imageList") or []):
            url = ""
            if isinstance(img, dict):
                info_list = img.get("infoList") or []
                url = (img.get("urlDefault") or img.get("url") or
                       (info_list[0].get("url") if info_list else ""))
            elif isinstance(img, str):
                url = img
            if url:
                files.append(CloudFile(
                    filename=f"xhs_{i+1}.jpg", direct_url=url,
                    headers={"Referer": "https://www.xiaohongshu.com/"}))
                # Live Photo 动图：同图集项可能带 video 字段
                live = img.get("livePhoto") or {} if isinstance(img, dict) else {}
                live_url = ""
                if isinstance(live, dict):
                    ls = ((live.get("media") or {}).get("stream") or {}).get("h264") or []
                    if ls and isinstance(ls[0], dict):
                        live_url = ls[0].get("masterUrl") or ""
                if live_url:
                    files.append(CloudFile(
                        filename=f"xhs_{i+1}_live.mp4", direct_url=live_url,
                        headers={"Referer": "https://www.xiaohongshu.com/"}))
        if files:
            return files, "live" if any("_live" in f.filename for f in files) else "image"

        # 视频
        video = note.get("video") or {}
        streams = (((video.get("media") or {}).get("stream") or {}).get("h264") or [])
        url = ""
        if streams and isinstance(streams[0], dict):
            url = streams[0].get("masterUrl") or streams[0].get("backupUrls", [""])[0]
        if not url:
            url = video.get("url") or video.get("masterUrl") or ""
        if url:
            files.append(CloudFile(
                filename="xhs_video.mp4", direct_url=url,
                headers={"Referer": "https://www.xiaohongshu.com/"}))
            return files, "video"
        return [], "unknown"
