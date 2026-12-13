"""无头浏览器渲染模块（CDP / Edge 或 Chrome）。

用途：SPA 页面（如 DeepSeek 分享对话）正文不在静态 HTML 里，
必须用浏览器渲染 + 登录 cookie 才能拿到 document.body.innerText。

实现：subprocess 启动 Edge --remote-debugging-port，读 DevToolsActivePort，
用 websocket-client 走 CDP：注入 cookie → 导航 → 等 JS 渲染 → 取 innerText。

零 Playwright 依赖；只依赖 websocket-client（纯 Python）。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

try:
    import websocket  # websocket-client
except ImportError:
    websocket = None

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"


def find_browser() -> str:
    """探测 Edge / Chrome 可执行文件。"""
    candidates = [
        os.environ.get("EDGE_PATH", ""),
        os.environ.get("CHROME_PATH", ""),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for c in candidates:
        if c and Path(c).exists():
            return c
    return shutil.which("msedge") or shutil.which("chrome") or ""


def parse_cookie_header(cookie_str: str, domain: str) -> list[dict]:
    """把 "k=v; k2=v2" 的 Cookie 头转成 CDP setCookie 参数。"""
    cookies = []
    for part in (cookie_str or "").split(";"):
        part = part.strip()
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        cookies.append({
            "name": k.strip(), "value": v.strip(),
            "domain": domain, "path": "/",
            "url": f"https://{domain}/",
        })
    return cookies


class CDPBrowser:
    def __init__(self, executable: str = "", headless: bool = True):
        self.exe = executable or find_browser()
        if not self.exe:
            raise RuntimeError("未找到 Edge/Chrome 浏览器")
        if websocket is None:
            raise RuntimeError("缺少 websocket-client：pip install websocket-client")
        self.headless = headless
        self.proc = None
        self.ws = None
        self._id = 0
        self.profile = tempfile.mkdtemp(prefix="medialink-cdp-")

    def start(self) -> int:
        args = [
            self.exe,
            "--remote-debugging-port=0",
            f"--user-data-dir={self.profile}",
            "--no-first-run", "--no-default-browser-check",
            "--disable-extensions", "--disable-gpu",
            "--disable-background-networking",
            f"--user-agent={UA}",
            "about:blank",
        ]
        if self.headless:
            args.insert(1, "--headless=new")
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        port_file = Path(self.profile) / "DevToolsActivePort"
        deadline = time.time() + 20
        while time.time() < deadline:
            if port_file.exists():
                lines = port_file.read_text(encoding="utf-8", errors="ignore").splitlines()
                if lines and lines[0].isdigit():
                    return int(lines[0])
            time.sleep(0.2)
        raise RuntimeError("CDP 端口启动超时")

    def connect(self, port: int):
        # 取第一个 page target
        targets = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=10).read())
        page = next((t for t in targets if t.get("type") == "page"), targets[0])
        self.ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=30,
                                              suppress_origin=True)
        self._call("Page.enable")
        self._call("Network.enable")
        self._call("Runtime.enable")

    def _call(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        msg = {"id": self._id, "method": method, "params": params or {}}
        self.ws.send(json.dumps(msg))
        while True:
            resp = json.loads(self.ws.recv())
            if resp.get("id") == self._id:
                if "error" in resp:
                    raise RuntimeError(f"CDP {method} 失败: {resp['error']}")
                return resp.get("result", {})

    def set_cookies(self, cookies: list[dict]):
        for c in cookies:
            try:
                self._call("Network.setCookie", c)
            except Exception:
                pass

    def render(self, url: str, wait: float = 3.0, max_wait: float = 25.0) -> tuple[str, str]:
        """导航到 url，等待渲染，返回 (inner_text, final_url)。"""
        self._call("Page.navigate", {"url": url})
        deadline = time.time() + max_wait
        last_state = ""
        while time.time() < deadline:
            time.sleep(wait if not last_state else min(wait, 1.0))
            try:
                res = self._call("Runtime.evaluate", {
                    "expression": "({t: document.body ? document.body.innerText : '', u: location.href, "
                                  "s: document.readyState})",
                    "returnByValue": True,
                })
                val = (res.get("result") or {}).get("value") or {}
                text = val.get("t", "") or ""
                last_state = val.get("s", "")
                if text.strip() and last_state == "complete":
                    return text, val.get("u", url)
            except Exception:
                continue
        # 超时返回已拿到的文本
        try:
            res = self._call("Runtime.evaluate", {
                "expression": "document.body ? document.body.innerText : ''", "returnByValue": True})
            return (res.get("result") or {}).get("value", "") or "", url
        except Exception:
            return "", url

    def close(self):
        if self.ws:
            try:
                self.ws.close()
            except Exception:
                pass
        if self.proc:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=5)
            except Exception:
                self.proc.kill()
        try:
            shutil.rmtree(self.profile, ignore_errors=True)
        except Exception:
            pass


def render_page(url: str, cookie_str: str = "", domain: str = "",
                wait: float = 3.0) -> tuple[str, str]:
    """便捷入口：渲染页面取 innerText。返回 (text, final_url)。失败返回 ('', url)。"""
    browser = None
    try:
        browser = CDPBrowser()
        port = browser.start()
        browser.connect(port)
        if cookie_str and domain:
            browser.set_cookies(parse_cookie_header(cookie_str, domain))
        return browser.render(url, wait=wait)
    except Exception:
        return "", url
    finally:
        if browser:
            browser.close()


if __name__ == "__main__":
    import sys
    u = sys.argv[1] if len(sys.argv) > 1 else ""
    if u:
        txt, final = render_page(u)
        print("FINAL:", final)
        print("TEXT LEN:", len(txt))
        print(txt[:2000])
