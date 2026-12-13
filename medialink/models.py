"""统一数据模型。所有解析器只产出该结构，不直接落盘。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ResolveError(Exception):
    """解析失败。reason 为稳定枚举，message 面向用户。"""

    reason: str  # need_code | need_login | expired | unsupported | network | drm | unknown
    message: str
    url: str = ""

    def __str__(self) -> str:
        return f"[{self.reason}] {self.message}" + (f" ({self.url})" if self.url else "")


@dataclass
class Lyric:
    lrc: str = ""
    translated: str = ""


@dataclass
class MusicMetadata:
    title: str = ""
    artist: str = ""
    album: str = ""
    cover_url: str = ""
    lyric: Lyric = field(default_factory=Lyric)
    duration_ms: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class CloudFile:
    filename: str
    size: int = 0
    is_dir: bool = False
    path: str = ""
    direct_url: str = ""
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class ResolveResult:
    """resolve(url) 的统一返回。"""

    type: str  # video | cloud | music
    filename: str
    size: int = 0
    direct_url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    metadata: MusicMetadata | None = None
    files: list[CloudFile] = field(default_factory=list)  # 网盘多文件
    segments: list[str] = field(default_factory=list)  # 分段音频/视频，下载后合并
    container: str = ""  # m4a / aac / mp4 / flv ...
    extra: dict[str, Any] = field(default_factory=dict)
