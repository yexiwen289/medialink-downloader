"""离线冒烟测试：路由、URL 提取、错误码、后处理不依赖外网。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from medialink.base import extract_urls
from medialink.models import ResolveResult, MusicMetadata, Lyric
from medialink.postprocess.pipeline import process
from medialink.registry import load_resolvers, resolve_all

load_resolvers()


def test_extract():
    text = "看这个 https://www.bilibili.com/video/BV1xx411c7mD 还有 https://music.163.com/song?id=1 谢谢"
    assert extract_urls(text) == ["https://www.bilibili.com/video/BV1xx411c7mD", "https://music.163.com/song?id=1"]


def test_route():
    out = resolve_all("https://www.bilibili.com/video/BV1xx411c7mD", {})
    assert out[0][1] is not None  # 成功返回 ResolveResult，失败返回 ResolveError；均不崩溃


def test_music_pipeline_offline():
    import tempfile
    import requests

    requests.get = lambda *a, **k: type("R", (), {"content": b"", "raise_for_status": lambda self: None})()
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "a.m4a"
        src.write_bytes(b"fake")
        r = ResolveResult(
            type="music", filename="a.m4a", direct_url="file:///not-used",
            metadata=MusicMetadata(title="T", artist="A", album="B", lyric=Lyric(lrc="[00:00.00]x")),
        )
        # 仅验证标签逻辑可导入；真实转码需 ffmpeg
        from medialink.postprocess.id3 import write_tags
        assert callable(write_tags)


if __name__ == "__main__":
    test_extract()
    test_route()
    test_music_pipeline_offline()
    print("offline tests passed")
