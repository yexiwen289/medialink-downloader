"""LLM 任务编排：自然语言指令 → 结构化任务 → 调用现有解析器。

config.yaml:
  llm:
    enabled: true
    base_url: "https://api.openai.com/v1"   # OpenAI 兼容端点
    api_key: "sk-..."
    model: "gpt-4o-mini"

输出 JSON（严格）：
  {"intent": "download|wiki", "targets": ["<url 或查询词>"], "options": {...}}

无 API key / 调用失败时给明确错误，不静默降级成"啥也没做"。
"""
from __future__ import annotations

import json
import re

import requests

SYSTEM_PROMPT = """你是 medialink 下载工具的任务编排器。把用户的自然语言指令转换成 JSON 任务。
输出必须是纯 JSON（不要 markdown、不要解释），格式：
{"intent": "download" 或 "wiki", "targets": ["链接或查询词"], "options": {"enrich": false, "text": false}}
规则：
- intent=download：用户想下载某个链接/视频/网盘文件；targets 填原样 URL。
- intent=wiki：用户想查百科知识；targets 填查询词（不是 URL）。
- 用户给多个目标就列多个。
- options 只有用户明确要求时才置 true。
"""


def is_configured(config: dict) -> bool:
    cfg = (config or {}).get("llm", {}) or {}
    return bool(cfg.get("enabled") and cfg.get("api_key") and cfg.get("base_url"))


def plan(prompt: str, config: dict, timeout: int = 30) -> dict:
    """调 LLM 生成任务计划，返回解析后的 dict。"""
    cfg = (config or {}).get("llm", {}) or {}
    if not is_configured(config):
        raise RuntimeError("LLM 未配置：请在 config.yaml llm 段填 enabled/base_url/api_key/model")

    base = cfg["base_url"].rstrip("/")
    url = base + "/chat/completions"
    headers = {"Authorization": f"Bearer {cfg['api_key']}", "Content-Type": "application/json"}
    body = {
        "model": cfg.get("model", "gpt-4o-mini"),
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0,
    }
    try:
        from .net import get_proxies
        proxies = get_proxies(config, url)
    except Exception:
        proxies = {}

    r = requests.post(url, headers=headers, json=body, timeout=timeout, proxies=proxies)
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"]
    return parse_plan(content)


def parse_plan(text: str) -> dict:
    """从 LLM 输出里提取 JSON（容忍 ```json 包裹）。"""
    text = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    raw = m.group(1) if m else text
    if not raw.startswith("{"):
        i = raw.find("{")
        raw = raw[i:] if i >= 0 else raw
    try:
        # raw_decode 容忍 JSON 前后的解释文字
        plan, _ = json.JSONDecoder().raw_decode(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"LLM 输出不是合法 JSON: {exc}") from exc
    intent = str(plan.get("intent", "")).lower()
    if intent not in ("download", "wiki"):
        raise ValueError(f"LLM 输出未知 intent: {intent}")
    targets = plan.get("targets") or []
    if isinstance(targets, str):
        targets = [targets]
    targets = [str(t).strip() for t in targets if str(t).strip()]
    if not targets:
        raise ValueError("LLM 输出没有 targets")
    return {
        "intent": intent,
        "targets": targets,
        "options": plan.get("options") or {},
    }


def expand_input(text: str, config: dict) -> str:
    """若输入以 ai: 开头，调 LLM 编排，把指令转成可解析的目标文本；否则原样返回。"""
    text = (text or "").strip()
    if not text.lower().startswith("ai:"):
        return text
    prompt = text[3:].strip()
    if not prompt:
        return text
    plan = plan_llm(prompt, config)
    # wiki 意图：直接返回查询词（registry 会识别为自然语言）
    # download 意图：返回链接，每行一个
    return "\n".join(plan["targets"])


def plan_llm(prompt: str, config: dict, timeout: int = 30) -> dict:
    """plan 的别名（便于语义清晰）。"""
    return plan(prompt, config, timeout)


def execute(plan: dict, config: dict, enrich: bool = False, text_mode: bool = False):
    """执行计划：调用 resolve_all。返回 [(url, result)]。"""
    from .registry import resolve_all
    opts = plan.get("options") or {}
    targets = plan["targets"]
    if plan["intent"] == "wiki":
        # 维基查询转成 wiki: 前缀由 registry 自动处理（直接传查询词）
        return resolve_all("\n".join(targets), config,
                           enrich=bool(opts.get("enrich", enrich)),
                           text_mode=bool(opts.get("text", text_mode)))
    return resolve_all("\n".join(targets), config,
                       enrich=bool(opts.get("enrich", enrich)),
                       text_mode=bool(opts.get("text", text_mode)))
