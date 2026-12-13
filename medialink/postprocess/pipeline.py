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

    # GitHub 仓库克隆：依次尝试原始 URL + 镜像
    if extra_data.get("kind") == "clone":
        return _git_clone(extra_data, outdir, cfg)

    # 维基百科：正文 + HTML + PDF + 图片，全部落盘
    if extra_data.get("crawler") == "wikipedia":
        return _save_wiki(extra_data, result, outdir, cfg)

    # P2P：交给本机 Gopeed
    if extra_data.get("kind") == "p2p":
        return _gopeed_submit(extra_data["p2p"], outdir)

    saved = _process_core(result, outdir, cfg)
    extra = (result.extra or {}).get("extra_files") or []
    if extra:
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

    # 完整性校验：对实际下载的大文件校验，文本/任务信息文件跳过
    from ..checksum import maybe_verify
    cfg = cfg or {}
    if cfg.get("checksum", {}).get("enabled"):
        for p in saved:
            fp = Path(p)
            if not fp.is_file() or fp.stat().st_size < 1:
                continue
            if fp.suffix.lower() in (".txt", ".html", ".json", ".bak"):
                continue
            try:
                ok, actual, expected = maybe_verify(fp, cfg)
                if ok is False:
                    fp.with_suffix(fp.suffix + ".BAD").write_text(
                        f"checksum mismatch\nexpected: {expected}\nactual:   {actual}\n", encoding="utf-8")
                    raise RuntimeError(f"校验失败: {fp.name} 期望 {expected} 实际 {actual}")
            except RuntimeError:
                raise
            except Exception:
                pass  # 校验本身出错不阻塞下载
    return saved


def _gopeed_submit(p2p: dict, outdir: str) -> list[str]:
    """把 P2P 链接提交给本机 Gopeed，返回任务信息文件。"""
    from ..downloader import gopeed

    port = int(p2p.get("api_port", 9999))
    if not gopeed.is_running(port):
        raise RuntimeError("Gopeed 未运行或 API 未开启（127.0.0.1:%d）" % port)

    task_id = gopeed.add_task(
        p2p["url"], path=p2p.get("download_dir") or "", port=port,
    )
    if p2p.get("wait"):
        final = gopeed.wait_done(task_id, timeout=int(p2p.get("timeout", 3600)), port=port)
        status = str(final.get("status", ""))
    else:
        status = "submitted"

    from pathlib import Path
    from datetime import datetime
    Path(outdir).mkdir(parents=True, exist_ok=True)
    info = Path(outdir) / f"gopeed_{task_id}.txt"
    info.write_text(
        f"task_id: {task_id}\nurl: {p2p['url']}\nstatus: {status}\n"
        f"api: http://127.0.0.1:{port}/api/v1/tasks\ncreated: {datetime.now()}\n",
        encoding="utf-8",
    )
    return [str(info)]


def _save_wiki(extra: dict, result, outdir: str, cfg: dict | None = None) -> list[str]:
    """维基百科条目落盘：txt 正文 + html 网页 + pdf + 图片。"""
    from pathlib import Path

    cfg = cfg or {}
    Path(outdir).mkdir(parents=True, exist_ok=True)
    safe = Path(result.filename).stem or "wikipedia"
    saved = []

    # 1. 正文
    text = extra.get("wiki_text") or ""
    if text:
        p = Path(outdir) / f"{safe}.txt"
        p.write_text(text, encoding="utf-8")
        saved.append(str(p))

    # 2. HTML（加 basic 元信息，离线可读）
    html = extra.get("wiki_html") or ""
    if html:
        p = Path(outdir) / f"{safe}.html"
        head = f"<!doctype html><html><head><meta charset='utf-8'><title>{extra.get('title','')}</title></head><body>"
        p.write_text(head + html + "</body></html>", encoding="utf-8")
        saved.append(str(p))

    # 3. PDF
    pdf_url = extra.get("wiki_pdf_url") or ""
    if pdf_url:
        try:
            p = Path(outdir) / f"{safe}.pdf"
            download(pdf_url, str(p), cfg, {"User-Agent": "medialink/1.0"})
            saved.append(str(p))
        except Exception:
            pass

    # 4. 图片
    images = extra.get("wiki_images") or []
    if images:
        imgdir = Path(outdir) / f"{safe}_images"
        imgdir.mkdir(parents=True, exist_ok=True)
        for im in images:
            name = Path(im.get("filename") or "image").name
            try:
                p = imgdir / name
                download(im["direct_url"], str(p), cfg, {"User-Agent": "medialink/1.0"})
                saved.append(str(p))
            except Exception:
                continue
    return saved


def _git_clone(extra: dict, outdir: str, cfg: dict | None = None) -> list[str]:
    """git clone 仓库：原始 URL 优先，失败依次试镜像。"""
    import subprocess
    from pathlib import Path

    cfg = cfg or {}
    name = extra.get("repo_name") or "repo"
    dest = Path(outdir) / name
    if dest.exists():
        # 已存在：尝试 pull 更新
        try:
            subprocess.run(["git", "-C", str(dest), "pull", "--ff-only"],
                           check=True, capture_output=True, timeout=120)
            return [str(dest)]
        except Exception:
            dest = Path(outdir) / f"{name}_{int(__import__('time').time())}"

    urls = [extra.get("clone_url", "")] + list(extra.get("clone_mirrors") or [])
    timeout = int(cfg.get("github", {}).get("clone_timeout", 300))
    from ..net import git_proxy_args
    proxy_args = git_proxy_args(cfg)
    for u in urls:
        if not u:
            continue
        try:
            subprocess.run(["git"] + proxy_args + ["clone", "--depth", "1", u, str(dest)],
                           check=True, capture_output=True, timeout=timeout)
            return [str(dest)]
        except Exception:
            continue
    raise RuntimeError(f"git clone 失败（已尝试 {len(urls)} 个地址）")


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

    if result.type in ("cloud", "web", "vcs"):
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
