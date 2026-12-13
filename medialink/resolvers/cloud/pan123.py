"""123云盘：网页端公开接口（来自 www.123pan.com/umi.*.js 与公开实现）：
GET  https://api.123pan.cn/b/api/share/get              -> 文件列表
POST https://api.123pan.cn/b/api/share/download/info    -> 直链
参数 ShareKey/SharePwd/ParentFileId/Page/limit/orderBy/orderDirection/next

关键：网页端登录后 token 存在 localStorage 的 authorToken/accessToken，
以 `Authorization: Bearer <token>` 注入请求，不在 Cookie 里。
获取方式：浏览器登录 www.123pan.com → F12 → Console →
  localStorage.getItem('authorToken') || localStorage.getItem('accessToken')
填入 config.yaml 的 tokens.123pan 即可。Cookie 方式（sso-token）不可用。
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

import requests

from ...base import BaseResolver
from ...models import CloudFile, ResolveError, ResolveResult
from ...registry import register

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"
API = "https://api.123pan.cn/b/api"


@register
class Pan123(BaseResolver):
    name = "123pan"
    result_type = "cloud"
    domains = ("123pan.com", "123pan.cn", "123684.com", "123865.com")

    def _session(self) -> requests.Session:
        s = requests.Session()
        s.headers.update({
            "User-Agent": UA,
            "Referer": "https://www.123pan.com/",
            "Origin": "https://www.123pan.com",
            "platform": "web",
            "app-version": "3",
        })
        cookie = self.config.get("cookies", {}).get("123pan", "")
        if cookie:
            s.headers["Cookie"] = cookie
        token = self.config.get("tokens", {}).get("123pan", "")
        if token:
            s.headers["Authorization"] = f"Bearer {token}"
        return s

    @staticmethod
    def _share_key(url: str) -> str:
        # /s/XXXX 或 /123pan/XXXX
        m = re.search(r"/(?:s|123pan)/([A-Za-z0-9_-]+)", url)
        if not m:
            raise ResolveError("unsupported", "无法提取 shareKey", url)
        return m.group(1)

    @staticmethod
    def _check(data: dict, url: str) -> None:
        code = data.get("code")
        if code == 0:
            return
        msg = data.get("message", "")
        if code in (400, 1003, 1004):
            reason = "need_code" if "pwd" in msg.lower() or "密码" in msg or "提取码" in msg else "expired"
        elif code in (5112, 401):
            reason = "need_login"
        elif code == 5113:
            reason = "unsupported"
            msg = msg or "分享方提取流量包不足"
        else:
            reason = "unknown"
        raise ResolveError(reason, f"123pan code={code}: {msg}", url)

    def _list(self, s: requests.Session, key: str, pwd: str, parent: str, url: str) -> list[dict]:
        out: list[dict] = []
        page = 1
        while True:
            r = s.get(
                f"{API}/share/get",
                params={
                    "limit": 100, "next": 1, "orderBy": "share_id",
                    "orderDirection": "desc", "shareKey": key, "SharePwd": pwd,
                    "ParentFileId": parent, "Page": page,
                },
                timeout=20,
            )
            data = r.json()
            self._check(data, url)
            d = data.get("data") or {}
            items = d.get("InfoList") or []
            out.extend(items)
            if d.get("Expired"):
                raise ResolveError("expired", "分享已过期", url)
            if not items or str(d.get("Next", "-1")) == "-1":
                return out
            page += 1

    def _walk(self, s: requests.Session, key: str, pwd: str, parent: str, url: str, depth: int = 0) -> list[dict]:
        if depth > 3:
            return []
        out = []
        for x in self._list(s, key, pwd, parent, url):
            if x.get("Type") == 1:  # 文件夹
                out.extend(self._walk(s, key, pwd, str(x["FileId"]), url, depth + 1))
            else:
                out.append(x)
        return out

    def _direct(self, s: requests.Session, key: str, item: dict, url: str) -> str:
        body = {
            "ShareKey": key,
            "FileID": item["FileId"],
            "S3keyFlag": item.get("S3KeyFlag", ""),
            "Size": item.get("Size", 0),
            "Etag": item.get("Etag", ""),
        }
        r = s.post(f"{API}/share/download/info", json=body, timeout=20)
        data = r.json()
        self._check(data, url)
        d = data.get("data") or {}
        return d.get("DownloadUrl", "")

    def resolve(self, url: str) -> ResolveResult:
        key = self._share_key(url)
        pwd = parse_qs(urlparse(url).query).get("pwd", [""])[0] or self.config.get("cloud", {}).get("extract_code", "")
        s = self._session()
        try:
            raw = self._list(s, key, pwd, "0", url)
            files_raw = self._walk(s, key, pwd, "0", url) if any(x.get("Type") == 1 for x in raw) else raw
        except requests.RequestException as exc:
            raise ResolveError("network", str(exc), url) from exc
        if not files_raw:
            raise ResolveError("expired", "分享列表为空", url)

        files: list[CloudFile] = []
        for x in files_raw:
            f = CloudFile(
                filename=x.get("FileName", "file"),
                size=int(x.get("Size", 0) or 0),
                is_dir=False,
                path=str(x.get("FileId", "")),
                direct_url="",
                headers={"Referer": "https://www.123pan.com/", "User-Agent": UA},
            )
            setattr(f, "raw", x)
            files.append(f)

        # 若 FileId 被掩码为 0（付费/未登录），直链无法获取
        usable = [f for f in files if getattr(f, "raw", {}).get("FileId", 0)]
        if not usable:
            raise ResolveError(
                "need_login",
                "文件 FileId 被服务端掩码（付费/未登录分享）。当前 Cookie 缺 www.123pan.com 域的 token，仅 sso-token 不可用",
                url,
            )

        token = self.config.get("tokens", {}).get("123pan", "")
        if not token:
            for f in files:
                if getattr(f, "raw", {}).get("FileId", 0):
                    f.direct_url = ""
            raise ResolveError(
                "need_login",
                f"列表已读取（{len(files)} 个文件）；直链需登录 token。该 token 存于浏览器 localStorage（authorToken/accessToken），不在 Cookie 中。请登录 www.123pan.com 后 F12 控制台执行 localStorage.getItem('authorToken')||localStorage.getItem('accessToken')，填入 config.yaml 的 tokens.123pan",
                url,
            )

        from .pan123_staging import Pan123Staging

        staging = Pan123Staging(s, token, url)
        for leaf in sorted(usable, key=lambda f: f.size):
            raw = getattr(leaf, "raw")
            try:
                direct = self._direct(s, key, raw, url)
            except ResolveError as exc:
                if exc.reason != "unsupported" or "5113" not in exc.message:
                    raise
                # 分享方流量包不足 -> 转存到自有网盘 -> 下载 -> 清理
                if not self.config.get("cloud", {}).get("auto_stage", True):
                    raise ResolveError("unsupported", "分享方流量包不足（自动转存已关闭）", url)
                staging.transfer([raw], share_key=key, share_pwd=pwd, target=0)
                own = staging.list_own(parent=0)
                if not own:
                    raise ResolveError("unknown", "转存成功但未找到文件", url)
                staged = own[0]
                staging.staged_id = str(staged["FileId"])
                direct = staging.direct(staged)
                if not direct:
                    staging.cleanup()
                    raise ResolveError("unknown", "转存后无法获取直链", url)
                leaf.direct_url = direct
                leaf.headers["Authorization"] = f"Bearer {token}"
                return ResolveResult(
                    type="cloud",
                    filename=leaf.filename,
                    size=leaf.size,
                    direct_url=direct,
                    headers=leaf.headers,
                    files=files,
                    extra={
                        "share_key": key,
                        "note": "分享流量不足，已转存中转",
                        "staged_id": staging.staged_id,
                        "cleanup_hint": "下载后调用 Pan123Staging.cleanup(staged_id) 删除临时文件",
                    },
                )
            if direct:
                leaf.direct_url = direct
                leaf.headers["Authorization"] = f"Bearer {token}"
                return ResolveResult(
                    type="cloud",
                    filename=leaf.filename,
                    size=leaf.size,
                    direct_url=direct,
                    headers=leaf.headers,
                    files=files,
                    extra={"share_key": key, "note": "多文件仅最小文件取直链"},
                )
        raise ResolveError("need_login", "直链接口未返回下载地址", url)
