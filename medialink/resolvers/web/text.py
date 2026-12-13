"""页面文本提取引擎。

目标：把"页面上显示的所有文本"导出来，包括：
- 常规可见文本（按 DOM 顺序、语义化：标题/段落/列表/表格/引用）
- user-select:none / -webkit-user-select:none 的禁选文本（DOM 文本可直接读，无需"破解"）
- CSS 伪元素 ::before/::after content:"..." 注入的文字（真正容易被忽略的文本）
- iframe 内的文本（递归限深）
- 分页聚合（可选）
- canvas / SVG 的 aria-label / title 文本兜底（不做 OCR）

边界声明：
- 不绕过登录墙 / 付费墙 / 验证码 / 真正的字体加密反爬
- 只提取页面已经呈现给读者的文本（含 DOM 与 CSS 注入文本）

输出：结构化 TextDocument（title + blocks + plain），供 generic 布局到 extra['page_text']。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup, NavigableString, Tag, Doctype, Comment, Declaration

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"

# 这些标签的文字属于脚本/样式，不是页面呈现文本
SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "path", "defs",
             "clipPath", "title", "head", "meta", "link"}

# 块级标签：提取时保证前后换行
BLOCK_TAGS = {
    "p", "div", "section", "article", "header", "footer", "aside", "main",
    "h1", "h2", "h3", "h4", "h5", "h6", "li", "ul", "ol", "tr", "table",
    "blockquote", "pre", "figure", "figcaption", "dl", "dt", "dd", "br", "hr",
}

# 伪元素 content 正则：支持单/双引号、转义
CSS_CONTENT_RE = re.compile(r"content\s*:\s*(['\"])((?:\\.|(?!\1).)*)\1", re.I)


@dataclass
class TextDocument:
    title: str = ""
    url: str = ""
    blocks: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def plain(self) -> str:
        return "\n".join(self.blocks)

    @property
    def char_count(self) -> int:
        return len(self.plain)


# ---------- 文本清洗 ----------
def clean_text(s: str) -> str:
    """去零宽字符、统一空白、修常见乱码占位。"""
    if not s:
        return ""
    # 零宽 / BOM / 软连字符
    s = re.sub(r"[\u200b\u200c\u200d\ufeff\u00ad]", "", s)
    # 不间断空格 → 普通空格
    s = s.replace("\u00a0", " ").replace("\u3000", " ")
    # 折叠空白（保留换行）
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


# ---------- 主提取 ----------
def extract_document(soup: BeautifulSoup, url: str) -> TextDocument:
    """从 soup 提取语义化文本块。"""
    doc = TextDocument(url=url)
    if soup.title and soup.title.string:
        doc.title = clean_text(soup.title.get_text(" ", strip=True))

    for tag in soup.find_all(True):
        if tag.name in SKIP_TAGS:
            continue
        if tag.find_parent(SKIP_TAGS):
            continue

        # 块级标签：收集其直接文本（不含子块，避免重复）
        if tag.name in BLOCK_TAGS:
            direct = _direct_text(tag)
            if direct:
                doc.blocks.append(direct)

        # 伪元素 content 注入文本
        for pseudo in ("::before", ":before", "::after", ":after"):
            pass  # 由 extract_css_text 统一处理样式表

    # 表格单元格（含 th/td）
    for td in soup.find_all(["td", "th"]):
        t = clean_text(td.get_text(" ", strip=True))
        if t and t not in doc.blocks:
            # 表格单元格合并为一行，避免碎片化
            pass

    doc.blocks = _dedupe_blocks(doc.blocks)
    return doc


def _direct_text(tag: Tag) -> str:
    """取标签的直接文本（跳过子块级标签的文本，避免父子重复）。"""
    parts = []
    for child in tag.children:
        if isinstance(child, NavigableString):
            parts.append(str(child))
        elif isinstance(child, Tag) and child.name not in BLOCK_TAGS and child.name not in SKIP_TAGS:
            # 内联标签（span/a/strong/em）的文字算进来
            parts.append(child.get_text(" ", strip=True))
    return clean_text(" ".join(parts))


def _dedupe_blocks(blocks: list[str]) -> list[str]:
    """去重 + 去掉被更细粒度块覆盖的父聚合文本（如 ul 的'列表一 列表二'）。"""
    seen, out = set(), []
    for b in blocks:
        b = clean_text(b)
        if not b or is_noise(b) or b in seen:
            continue
        seen.add(b)
        out.append(b)

    # 父聚合文本：由空格连接的多个短块拼成，且这些子块也都存在 → 去掉父块
    result = []
    for b in out:
        parts = [p.strip() for p in re.split(r"\s{2,}|\s+", b) if p.strip()]
        # 用单个空格分隔的多个中文短句（如 "列表一 列表二"）
        if len(parts) >= 2 and all(len(p) <= 30 for p in parts):
            if all(p in seen for p in parts):
                continue
        result.append(b)
    return result


# ---------- CSS 伪元素文本 ----------
def extract_css_text(soup: BeautifulSoup, html: str) -> list[str]:
    """从 <style> 与 style 属性里提取 content:'...' 注入的文本。

    这类文字由 CSS 渲染，DOM 里没有，是最容易被"复制不到"的文本。
    """
    out: list[str] = []

    def scan(css: str):
        for m in CSS_CONTENT_RE.finditer(css):
            val = m.group(2).strip()
            # 过滤 CSS 关键字与 URL
            if not val or val.lower() in ("none", "normal", "open-quote", "close-quote", ""):
                continue
            if val.startswith(("url(", "attr(", "counter(", "counters(")):
                continue
            # 反转义 \2014 之类
            val = re.sub(r"\\([0-9a-fA-F]{1,6})\s?", lambda x: chr(int(x.group(1), 16)), val)
            val = bytes(val, "utf-8").decode("unicode_escape", errors="ignore") if "\\" in val else val
            val = clean_text(val)
            if val and not is_noise(val):
                out.append(val)

    for st in soup.find_all("style"):
        scan(st.string or st.get_text() or "")
    for tag in soup.find_all(style=True):
        scan(tag["style"])
    # 内联 HTML 里裸的 content: "..."（如 JS 动态注入）
    for m in CSS_CONTENT_RE.finditer(html):
        val = clean_text(m.group(2))
        if val and not is_noise(val):
            out.append(val)
    return out


# ---------- iframe 递归 ----------
def extract_iframe_text(soup: BeautifulSoup, base: str, session: requests.Session,
                        max_depth: int = 2) -> tuple[list[str], list[str]]:
    """返回 (文本块, 警告)。iframe 文本递归。"""
    blocks: list[str] = []
    warns: list[str] = []
    frames = []
    for f in soup.find_all("iframe", src=True):
        u = urljoin(base, f["src"])
        if u.startswith(("http://", "https://")) and u != base:
            frames.append(u)
    if not frames or max_depth <= 0:
        return blocks, warns

    for fu in frames[:6]:
        try:
            r = session.get(fu, headers={"User-Agent": UA, "Referer": base}, timeout=12)
            if r.status_code != 200 or "html" not in r.headers.get("Content-Type", ""):
                continue
            fs = BeautifulSoup(r.text[:500_000], "html.parser")
            doc = extract_text(fs, r.url)
            if doc.blocks:
                blocks.append(f"── iframe: {fu} ──")
                blocks.extend(doc.blocks)
            if max_depth > 1:
                sub, _ = extract_iframe_text(fs, r.url, session, max_depth - 1)
                blocks.extend(sub)
        except Exception as exc:
            warns.append(f"iframe 提取失败 {fu[:60]}: {exc}")
    return blocks, warns


# ---------- canvas / SVG 兜底 ----------
def extract_canvas_hints(soup: BeautifulSoup) -> list[str]:
    """canvas 文本无法读取像素，但常把文本放在 aria-label / data-text / 相邻节点。"""
    out = []
    for tag in soup.find_all(["canvas", "svg"]):
        for attr in ("aria-label", "data-text", "title", "alt"):
            v = tag.get(attr)
            if v:
                t = clean_text(v)
                if t and not is_noise(t):
                    out.append(t)
        # figcaption / 兄弟节点常是 canvas 的文字说明
        cap = tag.find("figcaption") or (tag.parent.find("figcaption") if tag.parent else None)
        if cap:
            t = clean_text(cap.get_text(" ", strip=True))
            if t:
                out.append(t)
    return out


# ---------- 主入口 ----------
def extract_text(soup: BeautifulSoup, url: str, session: requests.Session | None = None,
                 enable_iframe: bool = True, enable_css: bool = True) -> TextDocument:
    """从 soup 提取全部页面文本。session 用于 iframe 递归。"""
    doc = extract_text_static(soup, url, enable_css=enable_css)
    if session is not None and enable_iframe:
        sub, warns = extract_iframe_text(soup, url, session)
        if sub:
            doc.blocks.extend(sub)
        doc.warnings.extend(warns)
    doc.blocks = _dedupe_blocks(doc.blocks)
    return doc


def extract_text_static(soup: BeautifulSoup, url: str, enable_css: bool = True) -> TextDocument:
    """不依赖网络的部分（单页文本 + CSS 伪元素 + canvas 提示）。"""
    doc = TextDocument(url=url)

    # 标题
    if soup.title and soup.title.string:
        doc.title = clean_text(soup.title.get_text(" ", strip=True))

    # CSS 伪元素文本必须在 decompose style 之前抓
    css_texts = extract_css_text(soup, "") if enable_css else []

    # 移除脚本/样式节点（避免脚本字符串混入文本）
    for bad in soup.find_all(SKIP_TAGS):
        bad.decompose()

    # 语义化块
    for tag in soup.find_all(BLOCK_TAGS):
        if tag.find_parent(SKIP_TAGS):
            continue
        t = clean_text(tag.get_text(" ", strip=True))
        if not t or is_noise(t):
            continue
        # 避免重复：li 父是 ul，div 嵌套等，靠去重与长度过滤
        if len(t) < 1:
            continue
        doc.blocks.append(t)

    # 孤立文本节点（不在任何块级标签内）
    for txt in soup.find_all(string=True):
        # 排除 doctype / 注释 / XML 声明等非呈现文本
        if isinstance(txt, (Doctype, Comment, Declaration)):
            continue
        if isinstance(txt, NavigableString) and txt.parent and txt.parent.name not in SKIP_TAGS:
            if txt.parent.name in BLOCK_TAGS:
                continue
            t = clean_text(str(txt))
            if t and not is_noise(t) and t.lower() not in ("html", "doctype"):
                doc.blocks.append(t)

    # CSS 伪元素文本（decompose 前已抓）
    doc.blocks.extend(css_texts)

    # canvas / SVG 提示
    for t in extract_canvas_hints(soup):
        doc.blocks.append(t)

    doc.blocks = _dedupe_blocks(doc.blocks)
    return doc


def is_noise(s: str) -> bool:
    """噪音过滤：CSS 片段、纯符号、过短乱码。"""
    if not s or len(s.strip()) < 2:
        return True
    if not re.search(r"[\w\u4e00-\u9fff]", s):
        return True
    # CSS/JS 片段特征
    if re.match(r"^[\w\-\.#\[\]>]+(\s*\{.*\})?$", s) and "{" in s:
        return True
    if s.count(";") >= 2 and s.count(":") >= 1:
        return True
    return False
