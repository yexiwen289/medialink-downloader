"""所有视频平台共用 yt-dlp 解析：不自己逆向接口，稳定且合规。"""
from __future__ import annotations

from ...base import BaseResolver
from ...models import ResolveError, ResolveResult

try:
    import yt_dlp
except ImportError:
    yt_dlp = None


class YtDlpResolver(BaseResolver):
    result_type = "video"

    def extract_info(self, url: str) -> dict:
        if yt_dlp is None:
            raise ResolveError("unknown", "缺少依赖 yt-dlp：pip install yt-dlp", url)
        opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "cookiefile": self.config.get("cookie_file") or None,
        }
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                return ydl.extract_info(url, download=False)
        except Exception as exc:
            msg = str(exc)
            reason = "need_login" if any(k in msg.lower() for k in ("login", "sign in", "cookie", "members")) else (
                "expired" if any(k in msg.lower() for k in ("unavailable", "removed", "private", "404")) else "unknown"
            )
            raise ResolveError(reason, msg, url) from exc

    def resolve(self, url: str) -> ResolveResult:
        info = self.extract_info(url)
        fmts = [f for f in (info.get("formats") or []) if f.get("vcodec") != "none"]
        chosen = max(fmts, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0)) if fmts else {}
        return ResolveResult(
            type="video",
            filename=f"{info.get('title', 'video')}.{chosen.get('ext', 'mp4')}",
            size=chosen.get("filesize") or chosen.get("filesize_approx") or 0,
            direct_url=chosen.get("url") or info.get("url", ""),
            headers=chosen.get("http_headers") or {},
            container=chosen.get("ext", "mp4"),
            extra={"title": info.get("title"), "duration": info.get("duration")},
        )
