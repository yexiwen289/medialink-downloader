"""ffmpeg 管线：分段合并、转封装、视频转码。"""
from __future__ import annotations

import subprocess
from pathlib import Path


def _run(args: list[str]) -> None:
    p = subprocess.run(args, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"ffmpeg 失败: {p.stderr[-1500:]}")


def concat_segments(segments: list[str], out: str) -> str:
    """同类分片无损拼接（ffmpeg concat demuxer，要求编码参数一致）。"""
    listing = Path(out).with_suffix(".concat.txt")
    listing.write_text("".join(f"file '{str(Path(s).resolve()).replace(chr(39), chr(39)*4)}'\n" for s in segments), encoding="utf-8")
    _run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", out])
    return out


def remux(src: str, out: str, codec: str = "mp3") -> str:
    """转封装/转码。mp3/flac 目标由扩展名决定；AAC→mp3 需重编码。"""
    if codec == "mp3":
        _run(["ffmpeg", "-y", "-i", src, "-vn", "-c:a", "libmp3lame", "-b:a", "320k", out])
    elif codec == "flac":
        _run(["ffmpeg", "-y", "-i", src, "-vn", "-c:a", "flac", out])
    else:
        _run(["ffmpeg", "-y", "-i", src, "-c", "copy", out])
    return out


def transcode_video(src: str, out: str, preset: str = "h264") -> str:
    if preset == "h264":
        _run(["ffmpeg", "-y", "-i", src, "-c:v", "libx264", "-crf", "23", "-c:a", "aac", out])
    else:
        _run(["ffmpeg", "-y", "-i", src, "-c", "copy", out])
    return out
