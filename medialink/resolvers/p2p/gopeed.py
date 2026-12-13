"""P2P 链接解析器：磁力 / ed2k / .torrent → 交给本机 Gopeed 下载。

识别：
- magnet:?xt=urn:btih:...          磁力链接
- ed2k://|file|...                电驴链接
- https?://.../*.torrent           种子 URL
- 本地 C:\\...\\x.torrent           本地种子文件（路径）

产出 extra['p2p'] = {url, kind, name}，pipeline 调 Gopeed API 添加任务。
Gopeed 未运行时给明确提示（需先启动 Gopeed 并开启 API）。
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlparse, unquote

from ...base import BaseResolver
from ...models import CloudFile, ResolveError, ResolveResult
from ...registry import register

from ...downloader import gopeed as gclient


@register
class P2PResolver(BaseResolver):
    name = "p2p"
    result_type = "p2p"
    domains = ("magnet:", "ed2k:", "*.torrent")  # 展示用；实际靠 match 覆写

    @classmethod
    def match(cls, url: str) -> bool:
        u = (url or "").strip()
        if u.startswith("magnet:") or u.startswith("ed2k:"):
            return True
        if u.lower().endswith(".torrent"):
            return True
        # 本地路径的 .torrent
        if re.match(r"^[A-Za-z]:[\\/].*\.torrent$", u, re.I):
            return True
        return False

    def resolve(self, url: str) -> ResolveResult:
        url = (url or "").strip()
        if url.startswith("magnet:"):
            kind = "magnet"
            name = self._magnet_name(url)
        elif url.startswith("ed2k:"):
            kind = "ed2k"
            name = self._ed2k_name(url)
        else:
            kind = "torrent"
            name = Path(url).name or "torrent"

        if not gclient.is_running():
            raise ResolveError(
                "need_gopeed",
                "P2P 下载需要本机 Gopeed 运行并开启 API（默认 127.0.0.1:9999）",
                url,
            )

        cfg = self.config.get("p2p", {})
        return ResolveResult(
            type="p2p",
            filename=name,
            files=[CloudFile(filename=name)],
            extra={
                "crawler": "gopeed",
                "kind": "p2p",
                "p2p": {
                    "url": url,
                    "protocol": kind,
                    "api_port": int(cfg.get("port", 9999)),
                    "download_dir": cfg.get("download_dir") or gclient.get_config().get("downloadDir", ""),
                    "wait": bool(cfg.get("wait", False)),  # True=阻塞等完成，False=提交即返回
                    "timeout": int(cfg.get("timeout", 3600)),
                },
            },
        )

    @staticmethod
    def _magnet_name(url: str) -> str:
        import urllib.parse as up
        q = up.parse_qs(urlparse(url).query)
        return q.get("dn", [""])[0] or "magnet"

    @staticmethod
    def _ed2k_name(url: str) -> str:
        # ed2k://|file|<name>|<size>|<hash>|/
        parts = url.split("|")
        return parts[2] if len(parts) > 2 and parts[2] else "ed2k"
