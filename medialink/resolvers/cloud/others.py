"""其他网盘：统一走「分享页请求分析 + 配置入口」骨架。
公开接口字段会变，未验证的端点一律不硬编码为可用；返回明确错误。
"""
from __future__ import annotations

import re

import requests

from ...base import BaseResolver
from ...models import CloudFile, ResolveError, ResolveResult
from ...registry import register

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"


class SharePageResolver(BaseResolver):
    result_type = "cloud"
    page_host = ""
    list_endpoint = ""  # 由用户按当前页面网络请求填入 config.cloud.endpoints
    code_cookie = ""

    def resolve(self, url: str) -> ResolveResult:
        code = self.config.get("cloud", {}).get("extract_code") or self.require_code()
        cookie = self.config.get("cookies", {}).get(self.name, "")
        if not cookie:
            raise ResolveError("need_login", f"{self.name} 需要已登录 Cookie", url)
        endpoint = self.config.get("cloud", {}).get("endpoints", {}).get(self.name, "")
        if not endpoint or not self.list_endpoint:
            raise ResolveError(
                "unsupported",
                f"{self.name} 未配置列表接口；请抓包分享页网络请求后填入 config.yaml cloud.endpoints.{self.name}",
                url,
            )
        s = requests.Session()
        s.headers.update({"User-Agent": UA, "Referer": url, "Cookie": cookie})
        if self.code_cookie:
            s.cookies.set(self.code_cookie, code)
        try:
            data = s.get(endpoint, params={"url": url, "pwd": code}, timeout=20).json()
        except requests.RequestException as exc:
            raise ResolveError("network", str(exc), url) from exc
        items = data.get("list") or data.get("data", {}).get("list") or []
        if not items:
            raise ResolveError("expired", "未提取到文件列表", url)
        files = []
        for x in items:
            files.append(
                CloudFile(
                    filename=x.get("filename") or x.get("name", "file"),
                    size=int(x.get("size", 0)),
                    is_dir=False,
                    path="",
                    direct_url=x.get("dlink") or x.get("url") or "",
                    headers={"Referer": url},
                )
            )
        if not all(f.direct_url for f in files):
            raise ResolveError("need_login", "列表可读但直链需登录 Cookie/提取码", url)
        f0 = files[0]
        return ResolveResult(type="cloud", filename=f0.filename, size=f0.size,
                             direct_url=f0.direct_url, headers=f0.headers, files=files)


@register
class Mega(SharePageResolver):
    name = "mega"
    domains = ("mega.nz", "mega.co.nz")
