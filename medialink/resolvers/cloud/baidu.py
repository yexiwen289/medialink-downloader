"""百度网盘：分析分享页网络请求，从页面数据提取 file list 与 dlink。
不编造 API：端点与参数均来自公开分享页请求；
参数名随前端版本变化，失败时抛 need_login / need_code，不静默降级。
"""
from __future__ import annotations

import json
import re

import requests

from ...base import BaseResolver
from ...models import CloudFile, ResolveError, ResolveResult
from ...registry import register

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"


@register
class BaiduNetdisk(BaseResolver):
    name = "baidu"
    result_type = "cloud"
    domains = ("pan.baidu.com", "yun.baidu.com")

    def _session(self, pwd: str = "") -> requests.Session:
        s = requests.Session()
        s.headers["User-Agent"] = UA
        s.headers["Referer"] = "https://pan.baidu.com/"
        cookie = self.config.get("cookies", {}).get("baidu", "")
        if cookie:
            s.headers["Cookie"] = cookie
        if pwd:
            s.cookies.set("BDCLND", pwd, domain=".pan.baidu.com")
        return s

    @staticmethod
    def _extract_uk_shareid(html: str, url: str) -> tuple[str, str]:
        # 分享页内联 JS 中固定字段
        uk = re.search(r'"uk"\s*:\s*"?(\d+)"?', html)
        sid = re.search(r'"shareid"\s*:\s*"?(\d+)"?', html)
        if not (uk and sid):
            m = re.search(r"/s/1[\w-]+", url)
            raise ResolveError("expired", "分享页未找到 shareid/uk（链接可能失效或需登录）", url)
        return uk.group(1), sid.group(1)

    def resolve(self, url: str) -> ResolveResult:
        s = self._session()
        try:
            html = s.get(url, timeout=20).text
        except requests.RequestException as exc:
            raise ResolveError("network", str(exc), url) from exc

        if "提取码" in html and "BDCLND" not in s.headers.get("Cookie", ""):
            pwd = self.config.get("cloud", {}).get("extract_code") or self.require_code()
            s = self._session(pwd)
            html = s.get(url, timeout=20).text

        uk, shareid = self._extract_uk_shareid(html, url)
        sign = re.search(r'"sign"\s*:\s*"([^"]+)"', html)
        timestamp = re.search(r'"timestamp"\s*:\s*"?(\d+)"?', html)
        params = {"shareid": shareid, "uk": uk, "num": 1000}
        if sign:
            params["sign"] = sign.group(1)
        if timestamp:
            params["timestamp"] = timestamp.group(1)

        r = s.get("https://pan.baidu.com/share/list", params=params, timeout=20)
        data = r.json()
        if data.get("errno") in (12, 120, -7):
            raise ResolveError("need_code", "提取码错误", url)
        if data.get("errno") in (110, -1):
            raise ResolveError("need_login", "需要登录 Cookie", url)
        if data.get("errno"):
            raise ResolveError("unknown", f"share/list errno={data['errno']}", url)

        files = [
            CloudFile(
                filename=x.get("filename", "file"),
                size=int(x.get("size", 0)),
                is_dir=x.get("isdir") == 1,
                path=x.get("path", ""),
            )
            for x in data.get("list", [])
        ]
        if not files:
            raise ResolveError("expired", "分享列表为空", url)

        # 直链：通过网页端 sharedownload 获取 dlink（需 BDUSS/STOKEN Cookie）
        if not self.config.get("cookies", {}).get("baidu"):
            raise ResolveError("need_login", "获取到文件列表；下载直链需配置 cookies.baidu", url)

        fs_ids = json.dumps([int(x.get("fs_id", 0)) for x in data["list"] if x.get("isdir") == 0], separators=(",", ":"))
        bdstoken = re.search(r'"bdstoken"\s*:\s*"([^"]+)"', html)
        payload = {
            "encrypt": 0,
            "product": "share",
            "uc_param_str": "",
            "fidlist": fs_ids,
            "type": "dl",
        }
        p = {"sign": sign.group(1) if sign else "", "timestamp": timestamp.group(1) if timestamp else ""}
        if bdstoken:
            p["bdstoken"] = bdstoken.group(1)
        r2 = s.post("https://pan.baidu.com/api/sharedownload", params=p, data=payload, timeout=20)
        d = r2.json()
        if d.get("errno"):
            raise ResolveError("unknown", f"sharedownload errno={d['errno']}", url)
        dlinks = {str(x.get("fs_id")): x for x in d.get("list", [])}
        fs_by_name = {x.get("filename"): str(x.get("fs_id")) for x in data["list"]}
        for f in files:
            item = dlinks.get(fs_by_name.get(f.filename, ""), next(iter(dlinks.values()), {}))
            f.direct_url = item.get("dlink", "")
            f.headers = {"Referer": "https://pan.baidu.com/"}

        first = next((f for f in files if not f.is_dir), files[0])
        return ResolveResult(
            type="cloud",
            filename=first.filename,
            size=first.size,
            direct_url=first.direct_url,
            headers=first.headers,
            files=files,
        )
