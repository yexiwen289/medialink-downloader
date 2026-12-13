"""medialink 命令行工具（完整版）。

用法：
    python -m medialink.cli_full platforms                 # 列出支持的平台
    python -m medialink.cli_full resolve <文案/链接...>     # 仅解析
    python -m medialink.cli_full download <文案/链接...>    # 解析并下载
    python -m medialink.cli_full check                      # 检查登录凭证状态

通用参数：
    -c/--config  配置文件（默认 config.yaml）
    -o/--outdir  下载目录（默认 downloads）
    --json       输出 JSON（默认人类可读）
    -f/--file    从文件读取链接（每行一条，可与位置参数混用）
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

import yaml

from .models import ResolveError, ResolveResult
from .registry import _REGISTRY, load_resolvers, resolve_all


def _load_config(path: str) -> dict:
    p = Path(path)
    cfg = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}
    if cfg.get("cookie_file") and not Path(cfg["cookie_file"]).is_absolute():
        cfg["cookie_file"] = str((p.parent / cfg["cookie_file"]).resolve())
    return cfg


def _collect_links(args) -> str:
    """合并位置参数与 --file 文件中的链接。"""
    parts = list(getattr(args, "links", []) or [])
    for fp in getattr(args, "file", []) or []:
        parts.append(Path(fp).read_text(encoding="utf-8"))
    return "\n".join(parts)


def _format_result(url: str, result: ResolveResult | ResolveError, as_json: bool) -> str:
    if isinstance(result, ResolveError):
        if as_json:
            return json.dumps({"url": url, "error": result.reason, "message": result.message}, ensure_ascii=False)
        return f"[!] {url}\n    {result.reason}: {result.message}"
    if as_json:
        data = asdict(result)
        if result.metadata:
            data["metadata"]["lyric"] = "<omitted>"
        return json.dumps({"url": url, **data}, ensure_ascii=False, default=str)
    size = f"{result.size / 1024 / 1024:.1f} MB" if result.size else "?"
    line = f"[+] {result.type:6} | {result.filename} ({size})"
    if result.files:
        line += f"\n    共 {len(result.files)} 个文件"
    n_extra = len((result.extra or {}).get("extra_files") or [])
    if n_extra:
        line += f"  [+通爬 {n_extra}]"
    pt = (result.extra or {}).get("page_text") or {}
    if pt.get("text"):
        line += f"  [文本 {pt.get('char_count', 0)} 字]"
    return line + f"\n    {result.direct_url[:100] or '(无直链)'}"


def cmd_platforms(args) -> int:
    load_resolvers()
    from collections import defaultdict

    grouped: dict[str, list[tuple[str, tuple[str, ...]]]] = defaultdict(list)
    for cls in _REGISTRY:
        grouped[getattr(cls, "result_type", "other")].append((cls.name, getattr(cls, "domains", ())))

    labels = {"video": "视频", "cloud": "网盘", "music": "音乐", "web": "通用爬取", "vcs": "代码仓库", "wiki": "百科", "p2p": "P2P"}
    try:
        from yt_dlp.extractor import gen_extractor_classes
        ytdlp_sites = len([c for c in gen_extractor_classes() if getattr(c, "_VALID_URL", None)])
    except Exception:
        ytdlp_sites = 0

    if args.json:
        out = {
            t: [{"name": n, "domains": list(d)} for n, d in v]
            for t, v in grouped.items()
        }
        print(json.dumps({
            "total": len(_REGISTRY),
            "ytdlp_sites": ytdlp_sites,
            "note": f"含 yt-dlp 兜底，可解析 {ytdlp_sites}+ 站点",
            "platforms": out,
        }, ensure_ascii=False, indent=2))
        return 0

    print(f"medialink 内置 {len(_REGISTRY)} 个平台 + yt-dlp 兜底（{ytdlp_sites}+ 站点）：\n")
    for t in ("video", "cloud", "music", "web", "vcs", "wiki", "p2p"):
        items = grouped.get(t, [])
        if not items:
            continue
        print(f"  {labels.get(t, t)} ({len(items)})")
        for name, domains in items:
            print(f"    - {name:16} {', '.join(domains[:3])}")
        print()
    if getattr(args, "all", False):
        from .resolvers.video.fallback import site_catalog
        sites = site_catalog()
        print(f"  yt-dlp 全部站点（{len(sites)}）：")
        for name, dom in sites:
            print(f"    {name:40} {dom}")
    return 0


def cmd_check(args) -> int:
    cfg = _load_config(args.config)
    cookies = cfg.get("cookies", {})
    tokens = cfg.get("tokens", {})

    rows = []
    for name in ("quark", "123pan", "baidu", "netease", "qqmusic"):
        c = bool(cookies.get(name))
        t = bool(tokens.get(name))
        if name == "123pan":
            rows.append((name, "token" if t else ("cookie" if c else "未配置"), t or c))
        else:
            rows.append((name, "cookie" if c else "未配置", c))
    rows.append(("cookie_file", "已配置" if cfg.get("cookie_file") else "未配置", bool(cfg.get("cookie_file"))))

    if args.json:
        print(json.dumps([{"item": n, "source": s, "ok": ok} for n, s, ok in rows], ensure_ascii=False, indent=2))
    else:
        print("登录凭证状态：")
        for n, s, ok in rows:
            mark = "✓" if ok else "✗"
            print(f"  {mark} {n:14} {s}")
    return 0


def cmd_resolve(args) -> int:
    load_resolvers()
    cfg = _load_config(args.config)
    text = _collect_links(args)
    if not text.strip():
        print("错误：请提供链接或使用 -f 指定文件", file=sys.stderr)
        return 2

    results = resolve_all(text, cfg, enrich=getattr(args, "enrich", False), text_mode=getattr(args, "text", False))
    failed = 0
    for url, result in results:
        print(_format_result(url, result, args.json))
        if isinstance(result, ResolveError):
            failed += 1
    return 1 if failed == len(results) else 0


def cmd_download(args) -> int:
    load_resolvers()
    from .postprocess.pipeline import process

    cfg = _load_config(args.config)
    text = _collect_links(args)
    if not text.strip():
        print("错误：请提供链接或使用 -f 指定文件", file=sys.stderr)
        return 2

    # Windows 通知中心：下载进度
    if cfg.get("notify", {}).get("enabled"):
        try:
            from . import notify
            from .downloader.http import set_progress_hook
            notify.configure(cfg)
            state = {"last": -1}

            def _on_progress(done, total):
                pct = int(done * 100 / total) if total else 0
                if pct >= state["last"] + 10 or pct == 100:
                    state["last"] = pct
                    notify.progress(pct, f"{done // 1024 // 1024}/{total // 1024 // 1024} MB")

            set_progress_hook(_on_progress)
        except Exception:
            pass

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    ok = fail = 0
    for url, result in resolve_all(text, cfg, enrich=getattr(args, "enrich", False), text_mode=getattr(args, "text", False)):
        if isinstance(result, ResolveError):
            print(_format_result(url, result, args.json))
            fail += 1
            continue
        try:
            saved = process(result, str(outdir), cfg)
        except Exception as exc:
            print(json.dumps({"url": url, "error": "postprocess", "message": str(exc)}, ensure_ascii=False)
                  if args.json else f"[!] {url}\n    postprocess: {exc}")
            fail += 1
            continue
        print(json.dumps({"url": url, "saved": saved}, ensure_ascii=False)
              if args.json else f"[✓] {result.filename}\n    -> {', '.join(saved)}")
        ok += 1
    if not args.json:
        print(f"\n完成：成功 {ok}，失败 {fail}")
    return 0 if ok else 1


def cmd_ai(args) -> int:
    """LLM 任务编排：自然语言 → 计划 → 执行。"""
    load_resolvers()
    from . import ai as aimod
    cfg = _load_config(args.config)
    prompt = " ".join(args.prompt).strip()
    if not prompt:
        print("错误：请提供指令，如 `ai 下载这个视频 https://...`", file=sys.stderr)
        return 2

    if not aimod.is_configured(cfg):
        print("错误：LLM 未配置。请在 config.yaml llm 段填 enabled/base_url/api_key/model", file=sys.stderr)
        return 2

    try:
        plan = aimod.plan(prompt, cfg)
    except Exception as exc:
        print(f"编排失败: {exc}", file=sys.stderr)
        return 1

    if not args.json:
        print(f"[计划] intent={plan['intent']} targets={plan['targets']}")
    results = aimod.execute(plan, cfg, enrich=getattr(args, "enrich", False), text_mode=getattr(args, "text", False))
    for url, result in results:
        print(_format_result(url, result, args.json))
    return 0 if any(not isinstance(r, ResolveError) for _, r in results) else 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="medialink", description="聚合解析下载：视频 / 网盘 / 音乐")
    ap.add_argument("--version", action="version", version="medialink 1.0")
    sub = ap.add_subparsers(dest="command", required=True)

    def common(p):
        p.add_argument("-c", "--config", default="config.yaml")
        p.add_argument("--json", action="store_true", help="JSON 输出")

    p = sub.add_parser("platforms", help="列出支持的平台")
    common(p)
    p.add_argument("--all", action="store_true", help="同时列出 yt-dlp 全部站点（1700+）")
    p.set_defaults(func=cmd_platforms)

    p = sub.add_parser("check", help="检查登录凭证")
    common(p)
    p.set_defaults(func=cmd_check)

    def link_args(p):
        common(p)
        p.add_argument("links", nargs="*", help="分享链接或含链接的文案")
        p.add_argument("-f", "--file", action="append", default=[], help="从文件读取链接（可多次）")
        p.add_argument("-e", "--enrich", action="store_true", help="平台解析后叠加通用爬取，补充额外资源")
        p.add_argument("-t", "--text", action="store_true", help="提取页面全部可见文本（含禁选文字/CSS 伪元素/iframe）")

    p = sub.add_parser("resolve", help="仅解析，输出直链")
    link_args(p)
    p.set_defaults(func=cmd_resolve)

    p = sub.add_parser("download", help="解析并下载")
    link_args(p)
    p.add_argument("-o", "--outdir", default="downloads")
    p.set_defaults(func=cmd_download)

    p = sub.add_parser("ai", help="LLM 自然语言任务编排（需配置 llm）")
    common(p)
    p.add_argument("prompt", nargs="+", help="自然语言指令")
    p.add_argument("-e", "--enrich", action="store_true")
    p.add_argument("-t", "--text", action="store_true")
    p.set_defaults(func=cmd_ai)
    return ap


def main() -> None:
    args = build_parser().parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
