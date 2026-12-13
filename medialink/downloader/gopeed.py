"""Gopeed HTTP API 客户端：把 P2P 链接交给本机 Gopeed 下载。

Gopeed 默认在 127.0.0.1:9999 提供 REST API（本机回环，无鉴权）：
- GET  /api/v1/tasks          任务列表
- GET  /api/v1/tasks/<id>     单个任务
- POST /api/v1/tasks          添加任务 {"url":..., "path":..., "extra":{...}}
- DEL  /api/v1/tasks/<id>     删除任务

只做本机 API 调用，不实现 BT 协议本身。Gopeed 没运行时给明确提示。
"""
from __future__ import annotations

import time
from urllib.parse import urlparse

import requests

DEFAULT_PORT = 9999


def is_running(port: int = DEFAULT_PORT) -> bool:
    try:
        r = requests.get(f"http://127.0.0.1:{port}/api/v1/tasks", timeout=2)
        return r.status_code == 200 and r.text.lstrip().startswith("{")
    except Exception:
        return False


def get_config(port: int = DEFAULT_PORT) -> dict:
    try:
        r = requests.get(f"http://127.0.0.1:{port}/api/v1/config", timeout=5)
        return (r.json().get("data") or {}) if r.status_code == 200 else {}
    except Exception:
        return {}


def add_task(url: str, path: str = "", name: str = "", port: int = DEFAULT_PORT,
             extra: dict | None = None) -> str:
    """添加下载任务，返回 task id。

    Gopeed 新版 API 格式为 {"req": {"url":...}, "opts": {...}}。
    """
    req = {"url": url, "extra": None, "labels": None, "proxy": None, "skipVerifyCert": False}
    opts: dict = {"path": path or ""}
    if name:
        opts["name"] = name
    if extra:
        opts["extra"] = extra
    body = {"req": req, "opts": opts}
    r = requests.post(f"http://127.0.0.1:{port}/api/v1/tasks", json=body, timeout=10)
    r.raise_for_status()
    data = r.json()
    if data.get("code") not in (0, None):
        raise RuntimeError(f"Gopeed 添加任务失败: {data.get('msg')}")
    task = data.get("data") or {}
    return task.get("id", "") if isinstance(task, dict) else str(task)


def get_task(task_id: str, port: int = DEFAULT_PORT) -> dict | None:
    try:
        r = requests.get(f"http://127.0.0.1:{port}/api/v1/tasks/{task_id}", timeout=5)
        return (r.json().get("data") or {}) if r.status_code == 200 else None
    except Exception:
        return None


def wait_done(task_id: str, timeout: int = 3600, port: int = DEFAULT_PORT,
              interval: float = 2.0) -> dict:
    """轮询直到完成/出错，返回最终任务。"""
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        t = get_task(task_id, port)
        if t:
            last = t
            status = str(t.get("status", "")).lower()
            if "done" in status or "complete" in status or "finish" in status:
                return t
            if "error" in status or "fail" in status:
                raise RuntimeError(f"Gopeed 任务失败: {t.get('status')}")
        time.sleep(interval)
    return last
