"""后处理总管线：video 转码 / cloud 落盘 / music 下载→合并→转封装→ID3。"""
from __future__ import annotations

from pathlib import Path

from ..downloader.http import download
from ..models import ResolveResult
from .ffmpeg import concat_segments, remux, transcode_video
from .id3 import write_tags


def process(result: ResolveResult, outdir: str, cfg: dict | None = None) -> list[str]:
    """主入口：跑平台主流程 + 下载叠加通爬发现的额外文件。"""
    extra_data = result.extra or {}

    # DeepSeek 对话：文本已在内存里，无直链，直接落盘并结束
    dtext = extra_data.get("deepseek_text")
    if dtext:
        Path(outdir).mkdir(parents=True, exist_ok=True)
        dst = Path(outdir) / (result.filename or "deepseek.txt")
        dst.write_text(dtext, encoding="utf-8")
        return [str(dst)]

    saved = _process_core(result, outdir, cfg)
    extra = (result.extra or {}).get("extra_files") or []
    if not extra:
        return saved
    # 通爬补充文件：避开与主结果同名，落到 _crawl 子目录
    crawl_dir = Path(outdir) / "_crawl"
    crawl_dir.mkdir(parents=True, exist_ok=True)
    cfg = cfg or {}
    for f in extra:
        name = Path(f.get("filename") or "download").name
        dst = crawl_dir / name
        try:
            download(f["direct_url"], str(dst), cfg, f.get("headers") or {})
            saved.append(str(dst))
        except Exception:
            continue  # 补充文件失败不影响主资源
    return saved


def _process_core(result: ResolveResult, outdir: str, cfg: dict | None = None) -> list[str]:
    cfg = cfg or {}
    Path(outdir).mkdir(parents=True, exist_ok=True)
    headers = result.headers or {}

    if result.type == "video":
        raw = str(Path(outdir) / result.filename)
        if result.segments:
            concat_segments(result.segments, raw)
        else:
            download(result.direct_url, raw, cfg, headers)
        if cfg.get("video_transcode"):
            out = str(Path(outdir) / (Path(result.filename).stem + ".mp4"))
            return [transcode_video(raw, out, cfg.get("video_preset", "h264"))]
        return [raw]

    if result.type in ("cloud", "web"):
        files = result.files or [
            type("F", (), {"filename": result.filename, "direct_url": result.direct_url, "headers": headers})()
        ]
        out = []
        for f in files:
            if not getattr(f, "direct_url", ""):
                continue  # 多文件分享仅已取直链的条目入管线
            dst = str(Path(outdir) / Path(f.filename).name)
            download(f.direct_url, dst, cfg, f.headers or headers)
            out.append(dst)
        if out:
            return out
        dst = str(Path(outdir) / Path(result.filename).name)
        download(result.direct_url, dst, cfg, headers)
        return [dst]

    if result.type == "music":
        meta = result.metadata
        tmpdir = Path(outdir) / ".tmp" / Path(result.filename).stem
        tmpdir.mkdir(parents=True, exist_ok=True)
        parts = []
        for i, u in enumerate(result.segments or [result.direct_url]):
            p = tmpdir / f"part{i:03d}.{result.container or 'm4a'}"
            download(u, str(p), cfg, headers)
            parts.append(str(p))
        if len(parts) == 1:
            merged = parts[0]
        else:
            merged = str(tmpdir / ("merged." + (result.container or "m4a")))
            concat_segments(parts, merged)
        ext = cfg.get("music_format", "mp3")
        final = str(Path(outdir) / (Path(result.filename).stem + "." + ext))
        if merged != final:
            remux(merged, final, ext)
        if meta:
            write_tags(final, meta)
        return [final]

    raise ValueError(f"未知类型: {result.type}")
