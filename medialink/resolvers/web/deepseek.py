"""DeepSeek 对话解析器：私有会话 / 分享链接 → 完整对话文本。

DeepSeek 是 SPA，正文不在静态 HTML，且用 Bearer token 鉴权（token 在
localStorage.userToken，不在 cookie）。本解析器直接调 JSON API 拿对话：

- /a/chat/s/<uuid>  → 私有会话 → /api/v0/chat/history_messages?chat_session_id=<uuid>
- /s/<id>           → 分享     → /api/v0/share/content?share_id=<id>

配置：config.tokens.deepseek = localStorage.userToken 的 value 字段。
输出：对话文本放进 extra['page_text']（GUI 双击查看），并作为一个可下载文件。
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlparse

import requests

from ...base import BaseResolver
from ...models import CloudFile, ResolveError, ResolveResult
from ...registry import register

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"
BASE = "https://chat.deepseek.com"

SESSION_RE = re.compile(r"/a/chat/s/([0-9a-fA-F\-]{8,})")
SHARE_RE = re.compile(r"/(?:s|share)/([0-9a-zA-Z]{8,})")


@register
class DeepSeekResolver(BaseResolver):
    name = "deepseek"
    result_type = "web"
    domains = ("chat.deepseek.com", "deepseek.com")

    @classmethod
    def match(cls, url: str) -> bool:
        host = (urlparse(url).hostname or "").lower()
        if not (host == "chat.deepseek.com" or host.endswith(".deepseek.com")):
            return False
        return bool(SESSION_RE.search(url) or SHARE_RE.search(url))

    def _token(self) -> str:
        tok = (self.config.get("tokens", {}).get("deepseek", "")
               or self.config.get("cookies", {}).get("deepseek_token", ""))
        if not tok:
            raise ResolveError(
                "need_login",
                "私有对话需要 Bearer token：在登录的浏览器 Console 执行 "
                "copy(JSON.parse(localStorage.userToken).value) 后填入 config.yaml tokens.deepseek。"
                "（分享对话 /s/<id> 无需 token，可直接下载）",
                "",
            )
        return tok

    def _headers(self, need_auth: bool) -> dict:
        h = {
            "User-Agent": UA,
            "Accept": "application/json",
            "Referer": BASE + "/",
            "Origin": BASE,
        }
        if need_auth:
            h["Authorization"] = f"Bearer {self._token()}"
        return h

    def resolve(self, url: str) -> ResolveResult:
        # 两种情况：
        #   分享对话 /s/<id>        → 公共接口 share/content，无需登录
        #   私有对话 /a/chat/s/<id> → history_messages，需要 Bearer token
        m = SESSION_RE.search(url)
        is_private = bool(m)
        if is_private:
            key = m.group(1)
            endpoint = "/api/v0/chat/history_messages"
            params = {"chat_session_id": key}
            headers = self._headers(need_auth=True)  # 无 token 会抛 need_login
        else:
            sm = SHARE_RE.search(url)
            if not sm:
                raise ResolveError("unsupported", "DeepSeek 链接格式无法识别", url)
            key = sm.group(1)
            endpoint = "/api/v0/share/content"
            params = {"share_id": key}
            headers = self._headers(need_auth=False)  # 公共接口，不依赖 token

        try:
            r = requests.get(BASE + endpoint, headers=headers, params=params, timeout=25)
        except requests.RequestException as exc:
            raise ResolveError("network", f"DeepSeek 请求失败: {exc}", url) from exc

        try:
            data = r.json()
        except ValueError:
            raise ResolveError("unknown", f"DeepSeek 返回非 JSON (HTTP {r.status_code})", url)

        code = data.get("code")
        biz = (data.get("data") or {}).get("biz_code")
        if code != 0 or biz != 0:
            msg = (data.get("data") or {}).get("biz_msg") or data.get("msg") or "未知错误"
            if is_private and "share does not exist" in str(msg).lower():
                reason = "need_login"
                msg = "私有对话无法访问：请配置 token，或让对方把对话分享出来"
            else:
                reason = "need_login" if "auth" in str(msg).lower() or code in (40002, 40003) else "expired"
            raise ResolveError(reason, f"DeepSeek: {msg}", url)

        biz_data = (data.get("data") or {}).get("biz_data") or {}
        if is_private:
            session = biz_data.get("chat_session") or {}
            messages = biz_data.get("chat_messages") or biz_data.get("messages") or []
            title = session.get("title") or "DeepSeek 对话"
        else:
            content = biz_data.get("content") or biz_data
            messages = content.get("messages") or content.get("chat_messages") or []
            title = content.get("title") or "DeepSeek 分享"

        text = self._render(title, messages)
        safe_title = re.sub(r'[\\/:*?"<>|]', "_", title)[:60]
        filename = f"{safe_title}.txt"
        files = [CloudFile(
            filename=filename,
            size=len(text.encode("utf-8")),
            direct_url="",  # 无直链，内容由 extra.page_text 提供
            headers={},
        )]
        return ResolveResult(
            type="web",
            filename=filename,
            size=len(text.encode("utf-8")),
            metadata=None,
            files=files,
            extra={
                "crawler": "deepseek-api",
                "title": title,
                "message_count": len(messages),
                "private": is_private,
                "page_text": {
                    "title": title,
                    "text": text,
                    "char_count": len(text),
                    "url": url,
                    "source": "deepseek-api",
                },
                "deepseek_text": text,  # 供 pipeline 落盘
            },
        )

    def _render(self, title: str, messages: list[dict]) -> str:
        """把 chat_messages（含 fragments）渲染成可读对话文本。"""
        lines = [f"# {title}", ""]
        for msg in messages:
            role = msg.get("role", "")
            role_cn = "用户" if role == "USER" else ("助手" if role == "ASSISTANT" else role)
            lines.append(f"## {role_cn}  (message {msg.get('message_id', '?')})")
            text = self._message_text(msg)
            lines.append(text.strip())
            lines.append("")
        return "\n".join(lines).strip()

    def _message_text(self, msg: dict) -> str:
        """从 fragments 抽取文本：支持 content / text / markdown 等字段。"""
        parts: list[str] = []
        for frag in msg.get("fragments") or []:
            if not isinstance(frag, dict):
                continue
            # 常见结构：{"content": {"text": "..."}} / {"text": "..."} / {"content": [{"text":...}]}
            c = frag.get("content")
            if isinstance(c, str):
                parts.append(c)
            elif isinstance(c, list):
                for x in c:
                    if isinstance(x, str):
                        parts.append(x)
                    elif isinstance(x, dict):
                        for k in ("text", "content", "markdown"):
                            if isinstance(x.get(k), str):
                                parts.append(x[k])
                                break
            elif isinstance(c, dict):
                for k in ("text", "content", "markdown", "value"):
                    if isinstance(c.get(k), str):
                        parts.append(c[k])
                        break
            for k in ("text", "markdown"):
                v = frag.get(k)
                if isinstance(v, str):
                    parts.append(v)
        if not parts:
            # 兜底：JSON 序列化
            return json.dumps(msg.get("fragments") or msg, ensure_ascii=False, indent=2)
        return "\n".join(parts)
