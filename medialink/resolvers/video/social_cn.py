"""国内视频/图文平台：微博 / AcFun / 知乎 / 爱奇艺 / 腾讯视频。

前四个 yt-dlp 已有提取器，本模块负责：
- 识别平台域名/分享文案
- 从文案里提取 yt-dlp 可识别的规范 URL（短链 t.cn 跟随跳转）
- 交给 YtDlpResolver 解析（复用其登录态/cookie/清晰度选择）

腾讯视频 yt-dlp 不支持，走页面 __NEXT_DATA__ / QipuId 提取播放直链，
失败给明确错误，不硬编码未验证接口。
"""
from __future__ import annotations

import re

import requests

from ...base import BaseResolver, URL_RE
from ...models import ResolveError, ResolveResult
from ...registry import register
from .ytdlp_base import YtDlpResolver

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"


class _SocialYtDlp(YtDlpResolver):
    """复用 yt-dlp，先从分享文案提取规范 URL。"""

    def resolve(self, url: str) -> ResolveResult:
        target = self._canonical(url)
        return super().resolve(target)

    def _canonical(self, url: str) -> str:
        # 输入可能是一整段分享文案，提取其中的 http(s) URL
        urls = [u.rstrip(".,!?;:)]}】》\"'") for u in URL_RE.findall(url or "")]
        for u in urls:
            if self.match(u) or any(d in u for d in self.domains):
                return u
        # 域名匹配但没提取到 URL：原样交给 yt-dlp
        return url


@register
class Weibo(_SocialYtDlp):
    name = "weibo"
    result_type = "video"
    domains = ("weibo.com", "weibo.cn", "t.cn")

    @classmethod
    def match(cls, url: str) -> bool:
        host = (urlparse_host(url) or "")
        return any(host == d or host.endswith("." + d) for d in cls.domains)

    def _canonical(self, url: str) -> str:
        url = super()._canonical(url)
        # t.cn 短链：跟随跳转到 weibo.com 正文
        if "t.cn" in url:
            try:
                r = requests.head(url, headers={"User-Agent": UA}, timeout=15, allow_redirects=True)
                if "weibo.com" in r.url:
                    return r.url
            except Exception:
                pass
        return url


@register
class AcFun(_SocialYtDlp):
    name = "acfun"
    result_type = "video"
    domains = ("acfun.cn",)


@register
class Zhihu(_SocialYtDlp):
    name = "zhihu"
    result_type = "video"
    domains = ("zhihu.com",)


@register
class Iqiyi(_SocialYtDlp):
    name = "iqiyi"
    result_type = "video"
    domains = ("iqiyi.com", "qipu.com")


def urlparse_host(url: str) -> str:
    from urllib.parse import urlparse
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


@register
class TencentVideo(BaseResolver):
    """腾讯视频：页面含 __NEXT_DATA__ / QipuId，尝试提取可播放直链。

    腾讯视频无公开稳定直链接口，多数需 VIP/登录；解析不到给明确提示。
    """
    name = "tencent_video"
    result_type = "video"
    domains = ("v.qq.com", "qq.com")

    @classmethod
    def match(cls, url: str) -> bool:
        host = urlparse_host(url)
        return host == "v.qq.com" or host.endswith(".v.qq.com")

    def resolve(self, url: str) -> ResolveResult:
        s = requests.Session()
        s.headers.update({"User-Agent": UA})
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
        try:
            r = s.get(url, timeout=20)
            html = r.text
        except requests.RequestException as exc:
            raise ResolveError("network", f"腾讯视频请求失败: {exc}", url) from exc

        # 尝试 yt-dlp 通用提取（某些腾讯链接 yt-dlp 已能处理）
        try:
            from .ytdlp_base import YtDlpResolver
            info = YtDlpResolver(self.config).extract_info(url)
            fmts = [f for f in (info.get("formats") or []) if f.get("vcodec") != "none"]
            chosen = max(fmts, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0)) if fmts else {}
            direct = chosen.get("url") or info.get("url", "")
            if direct:
                return ResolveResult(
                    type="video", filename=f"{info.get('title','tencent')}.mp4",
                    size=chosen.get("filesize") or 0, direct_url=direct,
                    headers=chosen.get("http_headers") or {}, container="mp4",
                    extra={"title": info.get("title", "")})
        except Exception:
            pass

        # 页面里的 m3u8/mp4 直链线索
        m = re.search(r'https?://[^"\'<>\s]+?\.(?:m3u8|mp4)(?:\?[^"\'<>\s]*)?', html)
        if m:
            direct = m.group(0).replace("\\u002F", "/").replace("\\/", "/")
            return ResolveResult(
                type="video", filename="tencent_video.mp4", direct_url=direct,
                headers={"Referer": url, "User-Agent": UA},
                extra={"title": (re.search(r'<title>(.*?)</title>', html, re.S) or [None, ""])[1][:60] if re.search(r'<title>(.*?)</title>', html, re.S) else ""})

        raise ResolveError(
            "need_login",
            "腾讯视频直链需登录/会员，未解析到可下载地址；请配置 cookies.tencent_video 后重试",
            url,
        )
