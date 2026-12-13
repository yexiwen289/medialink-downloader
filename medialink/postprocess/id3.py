"""下载后写入 ID3 标签（mutagen）。MP3→ID3，FLAC→Vorbis Comment。"""
from __future__ import annotations

import requests
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, USLT
from mutagen.mp3 import MP3

from ..models import MusicMetadata


def _fetch(url: str) -> bytes:
    return requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0"}).content


def write_tags(path: str, meta: MusicMetadata) -> str:
    if path.lower().endswith(".flac"):
        audio = FLAC(path)
        audio["title"] = meta.title
        audio["artist"] = meta.artist
        audio["album"] = meta.album
        if meta.lyric.lrc:
            audio["lyrics"] = meta.lyric.lrc
        if meta.cover_url:
            pic = Picture()
            pic.type = 3
            pic.mime = "image/jpeg"
            pic.data = _fetch(meta.cover_url)
            audio.add_picture(pic)
        audio.save()
        return path

    audio = MP3(path, ID3=ID3)
    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags
    tags.add(TIT2(encoding=3, text=meta.title))
    tags.add(TPE1(encoding=3, text=meta.artist))
    tags.add(TALB(encoding=3, text=meta.album))
    if meta.lyric.lrc:
        tags.add(USLT(encoding=3, lang="chi", desc="", text=meta.lyric.lrc))
    if meta.cover_url:
        tags.add(
            APIC(
                encoding=3,
                mime="image/jpeg",
                type=3,
                desc="Cover",
                data=_fetch(meta.cover_url),
            )
        )
    tags.save(path)
    return path
