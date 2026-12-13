"""视频平台注册：B站/YouTube/抖音/快手/TikTok/X 全部走 yt-dlp。"""
from ...registry import register
from .ytdlp_base import YtDlpResolver


@register
class Bilibili(YtDlpResolver):
    name = "bilibili"
    domains = ("bilibili.com", "b23.tv")


@register
class YouTube(YtDlpResolver):
    name = "youtube"
    domains = ("youtube.com", "youtu.be")


@register
class Douyin(YtDlpResolver):
    name = "douyin"
    domains = ("douyin.com",)


@register
class Kuaishou(YtDlpResolver):
    name = "kuaishou"
    domains = ("kuaishou.com", "chenzhongtech.com")


@register
class TikTok(YtDlpResolver):
    name = "tiktok"
    domains = ("tiktok.com", "vm.tiktok.com")


@register
class X(YtDlpResolver):
    name = "x"
    domains = ("x.com", "twitter.com")
