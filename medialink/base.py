"""解析器统一接口。每个平台一个实现类，不允许在解析器内落盘。"""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from urllib.parse import urlparse

from .models import ResolveError, ResolveResult


class BaseResolver(ABC):
    # 子类覆盖：平台名、type、域名后缀列表
    name = "base"
    result_type = "video"
    domains: tuple[str, ...] = ()

    def __init__(self, config: dict | None = None):
        self.config = config or {}

    @classmethod
    def match(cls, url: str) -> bool:
        host = (urlparse(url).hostname or "").lower()
        return any(host == d or host.endswith("." + d) for d in cls.domains)

    @abstractmethod
    def resolve(self, url: str) -> ResolveResult:
        """解析链接，失败时抛 ResolveError，禁止返回 None。"""
        raise NotImplementedError

    def require_cookie(self, key: str) -> str:
        cookie = self.config.get("cookies", {}).get(key, "")
        if not cookie:
            raise ResolveError(
                "need_login",
                f"{self.name} 需要已登录 Cookie，请在 config.yaml 的 cookies.{key} 配置",
                url="",
            )
        return cookie

    def require_code(self) -> str:
        code = self.config.get("cloud", {}).get("extract_code", "")
        if not code:
            raise ResolveError("need_code", f"{self.name} 分享需要提取码")
        return code


# 分享文案中提取 URL：兼容中文文案、包裹符号、短链
URL_RE = re.compile(
    r"(?:magnet:\?|ed2k://|https?://|www\.)[^\s<>\"'（）【】《》，,。；;、]+|"
    r"(?:bilibili|youtu\.be|youtube|douyin|kuaishou|tiktok|netease|qq\.com)\S+",
    re.I,
)


def extract_urls(text: str) -> list[str]:
    """轻量 URL 提取；后续由 router 按域名路由。"""
    out: list[str] = []
    for raw in URL_RE.findall(text or ""):
        url = raw.rstrip(".,!?;:)]}】》\"'")
        if url.startswith("www."):
            url = "https://" + url
        if url not in out:
            out.append(url)
    return out


def extract_queries(text: str, url_list: list[str] | None = None) -> list[str]:
    """从输入中提取「非 URL 的自然语言查询」（用于维基百科等搜索型解析）。

    按行切分：一行若不含 URL 且不是空行，整行当作一个查询词。
    """
    url_list = url_list if url_list is not None else extract_urls(text)
    queries = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if any(u in line for u in url_list):
            continue  # 含 URL 的行不当查询
        if line.startswith(("#", "//", "- ", "http")):
            continue
        if line not in queries:
            queries.append(line)
    return queries
