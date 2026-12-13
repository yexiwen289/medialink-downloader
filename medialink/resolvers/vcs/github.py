"""GitHub 解析器：镜像加速下载 + 仓库克隆。

识别：
- 仓库主页 / .git / Gist   → 克隆（extra['clone']，由 pipeline 调 git clone）
- Release 资产 / 源码归档 / Raw 文件 → 直链下载（自动套镜像）

镜像：config.github.mirrors 列表，按顺序探测第一个可用。
镜像拼接方式：<mirror_prefix><原始 URL>，如
  https://ghproxy.net/https://raw.githubusercontent.com/u/r/main/f
  https://ghproxy.net/https://github.com/u/r.git   (clone)
"""
from __future__ import annotations

import re
from urllib.parse import urlparse, unquote

import requests

from ...base import BaseResolver
from ...models import CloudFile, ResolveError, ResolveResult
from ...registry import register

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"

DEFAULT_MIRRORS = [
    "https://ghproxy.net/",
    "https://gh-proxy.com/",
    "https://ghfast.top/",
]

# 明确是"文件"的路径特征
FILE_PATTERNS = (
    re.compile(r"/releases/download/"),
    re.compile(r"/archive/refs/"),
    re.compile(r"/archive/"),
    re.compile(r"/raw/"),
    re.compile(r"/releases/latest/download/"),
)


@register
class GitHubResolver(BaseResolver):
    name = "github"
    result_type = "vcs"
    domains = ("github.com", "raw.githubusercontent.com",
               "codeload.github.com", "gist.github.com", "objects.githubusercontent.com")

    @classmethod
    def match(cls, url: str) -> bool:
        host = (urlparse(url).hostname or "").lower()
        return any(host == d or host.endswith("." + d) for d in cls.domains)

    def _mirrors(self) -> list[str]:
        configured = self.config.get("github", {}).get("mirrors") or DEFAULT_MIRRORS
        return [m if m.endswith("/") else m + "/" for m in configured]

    def _direct_mode(self) -> bool:
        return bool(self.config.get("github", {}).get("direct", False))

    def _pick_mirror(self, sample_url: str) -> tuple[str, list[dict]]:
        """按配置测速选镜像，返回 (镜像前缀 或 '' 直连, 测速结果列表)。"""
        from ...downloader import github_speed
        try:
            mirror, results = github_speed.choose(self.config.get("github", {}), self.config)
            return mirror, [r.to_dict() for r in results]
        except Exception:
            return "", []

    def resolve(self, url: str) -> ResolveResult:
        url = url.rstrip("/")
        p = urlparse(url)
        host = (p.hostname or "").lower()

        # ---------- 克隆场景 ----------
        is_clone = (
            url.endswith(".git")
            or host == "gist.github.com"
            or (host == "github.com" and self._is_repo_root(p.path))
        )
        if is_clone:
            return self._clone_result(url)

        # ---------- 文件下载场景 ----------
        if not self._is_file_url(url, host, p.path):
            # github.com/user/repo 非根路径但非已知文件 → 仍当 clone（如 tree/blob 去掉后）
            return self._clone_result(url)

        filename = self._filename(url, p)
        mirror, speed_results = self._pick_mirror(url)
        direct = (mirror + url) if mirror else url
        return ResolveResult(
            type="vcs",
            filename=filename,
            direct_url=direct,
            headers={"User-Agent": UA},
            extra={
                "crawler": "github",
                "mirror": mirror or "(direct)",
                "mirror_speed": speed_results,
                "original_url": url,
                "kind": "file",
            },
        )

    @staticmethod
    def _is_repo_root(path: str) -> bool:
        parts = [x for x in path.split("/") if x]
        return len(parts) == 2  # /user/repo

    def _is_file_url(self, url: str, host: str, path: str) -> bool:
        if host in ("raw.githubusercontent.com", "codeload.github.com",
                    "objects.githubusercontent.com"):
            return True
        if host == "github.com" and any(pat.search(path) for pat in FILE_PATTERNS):
            return True
        return False

    @staticmethod
    def _filename(url: str, p) -> str:
        # releases/download/<tag>/<file>
        m = re.search(r"/releases/download/[^/]+/([^/?]+)", p.path)
        if m:
            return unquote(m.group(1))
        # raw / archive
        name = unquote(p.path.rstrip("/").rsplit("/", 1)[-1])
        if name and "." in name:
            return name
        if "/archive/" in p.path:
            repo = p.path.split("/")[2] if len(p.path.split("/")) > 2 else "repo"
            return f"{repo}.zip"
        return name or "download"

    def _clone_result(self, url: str) -> ResolveResult:
        """仓库克隆：返回可克隆 URL + 按测速排序的镜像，由 pipeline 依次尝试。"""
        from ...downloader import github_speed
        clone_url = url[:-4] if url.endswith(".git") else url
        if not clone_url.endswith(".git"):
            clone_url += ".git"
        mirror_prefix, speed_results = self._pick_mirror(url)
        # 测速可用的镜像优先，其余按配置顺序；去重
        prefixes = []
        if mirror_prefix:
            prefixes.append(mirror_prefix)
        prefixes += [m for m in self._mirrors() if m not in prefixes]
        mirrors = [m + clone_url for m in prefixes]
        repo_name = clone_url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git") or "repo"
        return ResolveResult(
            type="vcs",
            filename=repo_name,
            direct_url="",  # 克隆不走 HTTP 下载
            headers={},
            extra={
                "crawler": "github",
                "kind": "clone",
                "clone_url": clone_url,
                "clone_mirrors": mirrors,
                "mirror_speed": speed_results,
                "repo_name": repo_name,
            },
        )


if __name__ == "__main__":
    import sys
    u = sys.argv[1] if len(sys.argv) > 1 else ""
    if u:
        r = GitHubResolver({}).resolve(u)
        print("type:", r.type, "filename:", r.filename)
        print("direct:", r.direct_url)
        print("extra:", r.extra)
