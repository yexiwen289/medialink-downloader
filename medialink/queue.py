"""下载队列管理：并发 / 暂停 / 继续 / 取消 / 进度回调。

纯 Python 状态机，GUI / CLI 共用。
- 每个任务一个 ThreadPoolExecutor worker，并发数 config.queue.concurrency
- 暂停：threading.Event 闸门，下载器每次写盘前 wait()（分片边界即时生效）
- 取消：设置任务 cancel 标记；闸门放行后下载线程检查标记抛取消异常
- 进度：downloader.set_progress_hook 全局钩子 → on_update(task)

粒度说明：暂停/取消在 HTTP 分片写盘边界生效（256KB），不是字节级即时中断。
"""
from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

from .models import ResolveError
from .registry import load_resolvers, resolve_all  # noqa: F401  (monkeypatchable)

STATUSES = ("waiting", "running", "paused", "done", "failed", "canceled")


@dataclass
class Task:
    id: str
    url: str
    status: str = "waiting"
    filename: str = ""
    done_bytes: int = 0
    total_bytes: int = 0
    saved: list[str] = field(default_factory=list)
    error: str = ""
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "url": self.url, "status": self.status,
            "filename": self.filename, "done_bytes": self.done_bytes,
            "total_bytes": self.total_bytes, "saved": self.saved,
            "error": self.error,
            "pct": int(self.done_bytes * 100 / self.total_bytes) if self.total_bytes else 0,
        }


class QueueManager:
    def __init__(self, config: dict | None = None, outdir: str = "downloads",
                 on_update: Callable[[Task], None] | None = None):
        self.cfg = config or {}
        self.outdir = outdir
        self.on_update = on_update
        self.tasks: dict[str, Task] = {}
        self._lock = threading.RLock()
        self._gate = threading.Event(); self._gate.set()  # 全局放行
        self._canceled: set[str] = set()
        self._concurrency = max(1, int(self.cfg.get("queue", {}).get("concurrency", 2)))
        self._pool = ThreadPoolExecutor(max_workers=self._concurrency)
        self._current: dict[str, str] = {}  # thread -> task id（简化：每任务独立）

    # ---------- 控制 ----------
    def add(self, url: str) -> Task:
        task = Task(id=uuid.uuid4().hex[:10], url=url)
        with self._lock:
            self.tasks[task.id] = task
        self._emit(task)
        self._pool.submit(self._run, task)
        return task

    def add_many(self, urls: list[str]) -> list[Task]:
        return [self.add(u) for u in urls]

    def pause(self, task_id: str = "") -> bool:
        """暂停全部（task_id 空）或单个任务。"""
        with self._lock:
            if task_id:
                t = self.tasks.get(task_id)
                if not t or t.status not in ("waiting", "running"):
                    return False
                t.status = "paused"
                self._emit(t)
            else:
                self._gate.clear()
                for t in self.tasks.values():
                    if t.status in ("waiting", "running"):
                        t.status = "paused"; self._emit(t)
        return True

    def resume(self, task_id: str = "") -> bool:
        with self._lock:
            if task_id:
                t = self.tasks.get(task_id)
                if not t or t.status != "paused":
                    return False
                t.status = "running"
                self._emit(t)
            else:
                self._gate.set()
                for t in self.tasks.values():
                    if t.status == "paused":
                        t.status = "running"; self._emit(t)
        return True

    def cancel(self, task_id: str) -> bool:
        with self._lock:
            t = self.tasks.get(task_id)
            if not t or t.status in ("done", "failed", "canceled"):
                return False
            self._canceled.add(task_id)
            t.status = "canceled"
            self._emit(t)
        return True

    def list(self) -> list[dict]:
        with self._lock:
            return [t.to_dict() for t in self.tasks.values()]

    def shutdown(self, wait: bool = False):
        self._pool.shutdown(wait=wait)

    # ---------- 内部 ----------
    def _emit(self, task: Task):
        if self.on_update:
            try:
                self.on_update(task)
            except Exception:
                pass

    def _run(self, task: Task):
        from .downloader.http import set_progress_hook
        from .postprocess.pipeline import process

        # 每个 worker 的进度钩子写到自己的 task（开工前设置，完成后还原）
        def hook(done, total):
            with self._lock:
                if task.id in self._canceled:
                    raise RuntimeError("canceled")
                if task.status == "paused":
                    self._gate.wait()  # 暂停闸门
                task.done_bytes, task.total_bytes = done, total
                self._emit(task)

        set_progress_hook(hook)
        try:
            with self._lock:
                if task.id in self._canceled:
                    task.status = "canceled"; self._emit(task); return
                task.status = "running"; self._emit(task)

            from .registry import resolve_all as _resolve  # 运行时取，便于测试 patch
            load_resolvers()
            from .ai import expand_input
            items = _resolve(expand_input(task.url, self.cfg), self.cfg)
            for url, result in items:
                if task.id in self._canceled:
                    raise RuntimeError("canceled")
                if isinstance(result, ResolveError):
                    raise RuntimeError(f"{result.reason}: {result.message}")
                task.filename = result.filename
                saved = process(result, self.outdir, self.cfg)
                with self._lock:
                    task.saved.extend(saved)
                    self._emit(task)
            with self._lock:
                task.status = "done"; self._emit(task)
        except Exception as exc:
            with self._lock:
                if task.id in self._canceled or "canceled" in str(exc):
                    task.status = "canceled"
                else:
                    task.status = "failed"; task.error = str(exc)
                self._emit(task)
        finally:
            set_progress_hook(None)
