"""Windows 通知中心进度条（可选依赖 win11toast）。

- 下载开始：弹一条带进度条的 toast
- 进度更新：win11toast 的 progress tag 更新同一条通知
- 完成/失败：更新 caption 并显示结果
- 未安装 win11toast 或非 Windows：静默降级（不影响下载）

config.notify.enabled 开关；notify.progress 开关。
"""
from __future__ import annotations

import sys
import threading

_APP_ID = "medialink"
_tag = "medialink-progress"
_enabled = False
_lock = threading.Lock()


def available() -> bool:
    return sys.platform == "win32" and _import() is not None


def _import():
    try:
        import win11toast
        return win11toast
    except Exception:
        return None


def configure(config: dict | None = None):
    global _enabled
    cfg = (config or {}).get("notify", {}) or {}
    _enabled = bool(cfg.get("enabled", False))


def start(title: str = "medialink 下载", caption: str = "准备中…") -> bool:
    """发起带进度条的通知。返回是否成功。"""
    if not _enabled or not available():
        return False
    try:
        with _lock:
            w = _import()
            w.toast(title, caption,
                    progress={"title": title, "value": "0", "caption": caption},
                    app_id=_APP_ID, tag=_tag,
                    on_failed=lambda *a: None, on_dismissed=lambda *a: None)
        return True
    except Exception:
        return False


def progress(value: float, caption: str = "", title: str = "medialink 下载") -> bool:
    """更新进度（0.0~1.0）。"""
    if not _enabled or not available():
        return False
    try:
        with _lock:
            w = _import()
            w.toast(title, caption or f"{int(value*100)}%",
                    progress={"title": title, "value": str(max(0, min(1, value))),
                              "caption": caption or f"{int(value*100)}%"},
                    app_id=_APP_ID, tag=_tag,
                    on_failed=lambda *a: None, on_dismissed=lambda *a: None)
        return True
    except Exception:
        return False


def done(title: str = "medialink 下载", caption: str = "完成") -> bool:
    if not _enabled or not available():
        return False
    try:
        with _lock:
            w = _import()
            w.toast(title, caption,
                    progress={"title": title, "value": "1", "caption": caption},
                    app_id=_APP_ID, tag=_tag,
                    on_failed=lambda *a: None, on_dismissed=lambda *a: None)
        return True
    except Exception:
        return False


def failed(title: str = "medialink 下载", caption: str = "失败") -> bool:
    if not _enabled or not available():
        return False
    try:
        with _lock:
            w = _import()
            w.toast(title, caption, app_id=_APP_ID, tag=_tag,
                    on_failed=lambda *a: None, on_dismissed=lambda *a: None)
        return True
    except Exception:
        return False
