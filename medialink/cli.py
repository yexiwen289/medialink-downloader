"""CLI：medialink "分享文案" [-o 输出目录]"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

from .models import ResolveError
from .postprocess.pipeline import process
from .registry import load_resolvers, resolve_all


def main() -> None:
    load_resolvers()
    ap = argparse.ArgumentParser(prog="medialink")
    ap.add_argument("text", help="任意分享文案，可含多个链接")
    ap.add_argument("-o", "--outdir", default="downloads")
    ap.add_argument("-c", "--config", default="config.yaml")
    ap.add_argument("--resolve-only", action="store_true", help="仅解析不下载")
    args = ap.parse_args()

    cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8")) if Path(args.config).exists() else {}
    if cfg.get("cookie_file") and not Path(cfg["cookie_file"]).is_absolute():
        cfg["cookie_file"] = str((Path(args.config).parent / cfg["cookie_file"]).resolve())
    for url, result in resolve_all(args.text, cfg):
        if isinstance(result, ResolveError):
            print(json.dumps({"url": url, "error": result.reason, "message": result.message}, ensure_ascii=False))
            continue
        from dataclasses import asdict

        data = asdict(result)
        if result.metadata:
            m = result.metadata.__dict__.copy()
            m["lyric"] = "<omitted>"  # 完整歌词写入 ID3，控制台不打印
            data["metadata"] = m
            data["lyric_preview"] = (result.metadata.lyric.lrc[:60] + "...") if result.metadata.lyric.lrc else ""
        print(json.dumps({"url": url, **data}, ensure_ascii=False, default=str))
        if not args.resolve_only:
            try:
                print(json.dumps({"saved": process(result, args.outdir, cfg)}, ensure_ascii=False))
            except Exception as exc:
                print(json.dumps({"url": url, "error": "postprocess", "message": str(exc)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
