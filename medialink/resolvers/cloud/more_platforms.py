"""补充网盘：139 云盘（和彩云）/ 光鸭云盘 / 蓝奏云优享版。

公开接口字段常变且多需登录，未验证端点不硬编码为可用：
- 139 / 光鸭：走 config.cloud.endpoints.<name>（用户抓包接口）
- 蓝奏优享：复用 Lanzou 分享页解析逻辑，扩展 vip 域名
"""
from __future__ import annotations

from ...registry import register
from .more import Lanzou
from .others import SharePageResolver


@register
class Cloud139(SharePageResolver):
    name = "139"
    domains = ("139.com", "yun.139.com", "caiyun.139.com")


@register
class Guangya(SharePageResolver):
    """光鸭云盘：当前网络不可达，接口走配置端点。"""
    name = "guangya"
    domains = ("guayunpan.com", "guangya.cn")


@register
class LanzouVip(Lanzou):
    """蓝奏云优享版：分享页解析逻辑同 Lanzou，扩展 vip 域名。"""
    name = "lanzou_vip"
    domains = ("lanzouv.com", "lanzouvip.com", "lzq.cc")
