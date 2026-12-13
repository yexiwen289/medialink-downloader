"""夸克网盘：网页端公开接口（来自 pan.quark.cn 页面 JS / 公开实现，非编造）：
POST /1/clouddrive/share/sharepage/token  {pwd_id, passcode} -> stoken
GET  /1/clouddrive/share/sharepage/detail {pwd_id, stoken, pdir_fid,...} -> 文件列表
POST /1/clouddrive/file/share/download     {fids,pwd_id,stoken,fids_token} -> download_url
字段随前端版本变化；错误按实测 code 映射，不静默降级。
"""
from __future__ import annotations

import random
import re
import time
from urllib.parse import parse_qs, urlparse

import requests

from ...base import BaseResolver
from ...models import CloudFile, ResolveError, ResolveResult
from ...registry import register

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"
BASE = "https://drive-pc.quark.cn/1/clouddrive"

CODE_MAP = {
    41008: ("need_code", "需要提取码"),
    41004: ("expired", "文件不存在"),
    41006: ("expired", "分享不存在"),
    41011: ("expired", "分享地址已失效"),
    41012: ("expired", "分享已被取消"),
    41010: ("expired", "文件涉及违规内容"),
    41031: ("expired", "分享者被封禁，查看受限"),
    23018: ("unsupported", "文件超出网页端单文件下载大小限制，需客户端/会员"),
}


@register
class Quark(BaseResolver):
    name = "quark"
    result_type = "cloud"
    domains = ("pan.quark.cn",)

    def _session(self) -> requests.Session:
        s = requests.Session()
        s.headers.update({
            "User-Agent": UA,
            "Referer": "https://pan.quark.cn/",
            "Content-Type": "application/json",
            "Cookie": self.config.get("cookies", {}).get("quark", ""),
        })
        return s

    @staticmethod
    def _pwd_id(url: str) -> str:
        m = re.search(r"/s/([A-Za-z0-9]+)", url)
        if not m:
            raise ResolveError("unsupported", "无法从链接提取夸克分享 ID", url)
        return m.group(1)

    @staticmethod
    def _params(**kw) -> dict:
        return {
            "pr": "ucpro", "fr": "pc", "uc_param_str": "",
            "__dt": random.randint(100, 9999), "__t": int(time.time() * 1000),
            **kw,
        }

    @staticmethod
    def _check(data: dict, url: str) -> None:
        code = data.get("code")
        if code == 0:
            return
        reason, msg = CODE_MAP.get(code, ("unknown", data.get("message", f"code={code}")))
        raise ResolveError(reason, f"夸克: {msg}", url)

    def _token(self, s: requests.Session, pwd_id: str, passcode: str, url: str) -> str:
        r = s.post(
            f"{BASE}/share/sharepage/token",
            params=self._params(),
            json={"pwd_id": pwd_id, "passcode": passcode},
            timeout=20,
        )
        data = r.json()
        self._check(data, url)
        return (data.get("data") or {}).get("stoken", "")

    def _detail(self, s: requests.Session, pwd_id: str, stoken: str, pdir_fid: str, url: str) -> list[dict]:
        out: list[dict] = []
        page = 1
        while True:
            r = s.get(
                f"{BASE}/share/sharepage/detail",
                params=self._params(
                    pwd_id=pwd_id, stoken=stoken, pdir_fid=pdir_fid, force=0,
                    _page=page, _size=100, _fetch_total=1, _fetch_sub_dirs=1,
                    _sort="file_type:asc,updated_at:desc",
                ),
                timeout=20,
            )
            data = r.json()
            self._check(data, url)
            items = (data.get("data") or {}).get("list") or []
            out.extend(items)
            total = (data.get("metadata") or {}).get("_total", len(items))
            if page * 100 >= total or not items:
                return out
            page += 1

    def _walk(self, s: requests.Session, pwd_id: str, stoken: str, pdir_fid: str, url: str, depth: int = 0) -> list[dict]:
        """递归展开目录；最多 3 层，防止异常分享导致无限递归。"""
        if depth > 3:
            return []
        out = []
        for x in self._detail(s, pwd_id, stoken, pdir_fid, url):
            if x.get("dir"):
                out.extend(self._walk(s, pwd_id, stoken, x["fid"], url, depth + 1))
            else:
                out.append(x)
        return out

    def _download(self, s: requests.Session, pwd_id: str, stoken: str, item: dict, url: str) -> str:
        r = s.post(
            f"{BASE}/file/share/download",
            params=self._params(),
            json={
                "fids": [getattr(item, "fid", "")],
                "pwd_id": pwd_id,
                "stoken": stoken,
                "fids_token": [getattr(item, "token", "")],
            },
            timeout=20,
        )
        data = r.json()
        self._check(data, url)
        dlist = data.get("data") or []
        return dlist[0].get("download_url", "") if dlist else ""

    def resolve(self, url: str) -> ResolveResult:
        pwd_id = self._pwd_id(url)
        code = parse_qs(urlparse(url).query).get("pwd", [""])[0] or self.config.get("cloud", {}).get("extract_code", "")
        s = self._session()
        try:
            stoken = self._token(s, pwd_id, code, url)
            raw = self._detail(s, pwd_id, stoken, "0", url)
            files_raw = self._walk(s, pwd_id, stoken, "0", url) if any(x.get("dir") for x in raw) else raw
        except requests.RequestException as exc:
            raise ResolveError("network", str(exc), url) from exc
        if not files_raw:
            raise ResolveError("expired", "分享列表为空", url)

        files: list[CloudFile] = []
        for x in files_raw:
            f = CloudFile(
                filename=x.get("file_name", "file"),
                size=int(x.get("size", 0) or 0),
                is_dir=False,
                path=x.get("fid", ""),
                direct_url="",
                headers={
                    "Referer": "https://pan.quark.cn/",
                    "User-Agent": UA,
                    "Cookie": self.config.get("cookies", {}).get("quark", ""),
                },
            )
            setattr(f, "fid", x.get("fid", ""))
            setattr(f, "token", x.get("share_fid_token", ""))
            files.append(f)

        if not self.config.get("cookies", {}).get("quark"):
            raise ResolveError("need_login", "列表已读取；下载直链需登录 Cookie（cookies.quark）", url)

        # 大文件网页端受限（code 23018）；从最小文件开始试，保证至少拿到一个可下直链
        candidates = sorted(files, key=lambda f: f.size)
        for leaf in candidates:
            try:
                direct = self._download(s, pwd_id, stoken, leaf, url)
            except ResolveError as exc:
                if exc.reason == "unsupported":
                    continue
                raise
            if direct:
                leaf.direct_url = direct
                return ResolveResult(
                    type="cloud",
                    filename=leaf.filename,
                    size=leaf.size,
                    direct_url=direct,
                    headers=leaf.headers,
                    files=files,
                    extra={"pwd_id": pwd_id, "note": "多文件分享默认返回最小可下载文件；其余文件 direct_url 为空"},
                )
        raise ResolveError("unsupported", "所有文件均超出网页端下载限制或无法获取直链", url)
