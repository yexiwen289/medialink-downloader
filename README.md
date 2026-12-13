# medialink

一份可运行的链接解析 + 下载 + 后处理框架。输入任意分享文案，输出结构化结果并落盘。

## 安装

```bash
pip install -r requirements.txt   # 或 pip install -e .
python tools/import_cookies.py <浏览器导出的Cookie.json> config.yaml
```

`import_cookies.py` 按域名拆分 Cookie，过滤过期项，生成 `config.yaml` 与各平台 Cookie header，同时生成 yt-dlp 用的 `cookies.txt`。Cookie 文件含敏感信息，勿提交仓库。手动配置可复制 `config.example.yaml`。

**桌面 GUI**（PySide6）：

```bash
pip install "PySide6-Essentials>=6.6" -i https://pypi.org/simple   # 或 pip install -e ".[gui]"
python -m medialink.gui
```

三个标签页：解析/下载（链接输入、结果表、进度条）、支持平台（18 个）、凭证状态。解析与下载都在后台线程执行，不卡界面。

系统依赖：`ffmpeg`（合并分片 / 转封装 / 转码）。可选：`aria2`。

**下载加速**（免费范围内最大化速度，不绕过鉴权/会员限制）：
- `accelerate: auto`（默认）：直链支持 HTTP Range 时自动分片并发（标准协议能力，等同 aria2/IDM 的常规多连接），按 `connections` 并行下载再拼接；不支持 Range 或文件 < `range_min_size` 时自动回退单连接。
- `accelerate: single`：强制单连接。
- `accelerate: aria2`：用已有 aria2 RPC（`aria2_rpc` / `aria2_secret`）。
- 本地限速测试：1MB 文件单连接 6.3 MB/s → 8 连接 14 MB/s（约 2.2×），MD5 一致。真实提升取决于服务端是否按 IP 总限速。

## 使用

推荐用完整 CLI（子命令式）：

```bash
python -m medialink.cli_full platforms                 # 列出内置平台
python -m medialink.cli_full platforms --all           # 列出 yt-dlp 全部 1745 个站点
python -m medialink.cli_full check                     # 检查登录凭证
python -m medialink.cli_full resolve <链接...>          # 仅解析出直链
python -m medialink.cli_full download <链接...> -o dl   # 解析并下载
python -m medialink.cli_full resolve <链接...> -e       # 平台解析 + 叠加通爬补充
python -m medialink.cli_full resolve <链接...> -t       # 提取页面全部文本（含禁选/CSS伪元素）
python -m medialink.cli_full resolve -f links.txt --json # 从文件批量读取 + JSON 输出
```

旧的 `python -m medialink.cli "分享文案" -o downloads --resolve-only` 仍可用，每行输出一个 JSON。

**叠加通爬**：GUI 勾选「叠加通爬」或 CLI 加 `-e/--enrich`——对平台链接先用平台解析器解析，再叠加通用爬取补页面上其它资源。平台结果为主（主直链/类型/后处理不变），额外资源去重后放进 `extra['extra_files']`，pipeline 下载完主资源后统一下载。通爬失败不影响平台主结果。

**页面文本提取**：GUI 勾选「提取页面文本」或 CLI 加 `-t/--text`——导出页面显示的全部文本到 `extra['page_text']`（GUI 结果表双击该行查看/保存为 txt）。能力：语义化块（标题/段落/列表）、`user-select:none` 禁选文字、CSS `::before/::after` 的 `content` 注入文字、canvas/SVG 的 aria-label 提示、iframe 递归、doctype/脚本/样式噪音过滤。

**SPA 支持**：静态文本 < `text_browser_min_chars`(120) 时自动降级到无头浏览器（Edge/Chrome CDP，`websocket-client`），按域名注入配置里的 cookie，取渲染后的 `document.body.innerText`。实测 CDP 通路正常（能拿到 DeepSeek 未登录页文本）。**注意**：需有效登录 cookie；若 cookie 来自 Firefox 容器或已过期，服务端可能仍判定未登录，需重新导出有效 cookie。边界：不破解验证码/付费墙/字体加密。配置 `web.text_browser` / `text_browser_min_chars` / `text_browser_wait` / `text_enable_iframe` / `text_enable_css`。

**DeepSeek 对话**（两种情况）：
- **分享对话** `/s/<id>`：调公共接口 `/api/v0/share/content?share_id=<id>`，**无需登录**，任何人都能下载（实测空配置拿到 7516 字）。
- **私有对话** `/a/chat/s/<uuid>`：调 `/api/v0/chat/history_messages?chat_session_id=<uuid>`，需 Bearer token（DeepSeek 用 token 鉴权，非 cookie）。配置 `tokens.deepseek = JSON.parse(localStorage.userToken).value`（浏览器 Console 执行）。无 token 会明确提示 `need_login`。

两种接口返回的 messages 结构统一渲染成 Markdown（含角色和代码块），GUI 双击查看/下载为 .txt。实测私有对话 8357 字完整导出（含 C++ 代码）。

**GitHub 镜像与克隆**：`github` 解析器（独立「代码仓库」分类）
- **文件下载**：Release 资产、源码归档（`/archive/`）、Raw 文件（`raw.githubusercontent.com`、`/raw/`）自动套镜像加速。配置 `github.mirrors`（`ghproxy.net`/`gh-proxy.com`/`ghfast.top`），resolve 时 HEAD 探测第一个可用；`github.direct: true` 可直连。
- **仓库克隆**：仓库主页 / `.git` / Gist → `git clone --depth 1`，原始 URL 优先，失败依次试镜像；已存在的目录自动 `git pull --ff-only`。配置 `github.clone_timeout`。
- 实测：Raw 文件 9760 字节下载成功；仓库浅克隆成功（含 .git，HEAD 正确）。

**维基百科自然语言搜索**：直接输入查询词（如"量子纠缠"），无需链接——`wikipedia` 解析器自动把非 URL 输入当维基查询，搜索条目后产出**正文 txt + 完整 HTML + PDF + 条目图片**。配置 `wikipedia.auto_search`（默认 true）、`wikipedia.mirrors`（API base 列表，按顺序探测可达的）、`timeout`。直连被墙时需在 mirrors 里填可用镜像。本地模拟 API 端到端测试：四种文件全部落盘通过。

**追赶云析·第一批**：
- **下载内核**：Range 分片并发（≤32）+ **断点续传**（.partN + meta）+ **全局限速**（`speed_limit` KB/s，令牌桶）+ **慢连接自动换线**（`slow_threshold`）；aria2 保留。
- **P2P**：磁力 / ed2k / .torrent → 调本机 **Gopeed** API（默认 `127.0.0.1:9999`），提交任务即返回，`p2p.wait=true` 可阻塞等完成。实测真实磁力提交/删除稳定。
- **补高频网盘**：UC / 迅雷 / 115 / 蓝奏云（蓝奏尽力解析分享页，其余配 `cloud.endpoints.<name>`）。
- **GUI 增强**：深色/浅色主题切换（`ui.theme`）、解析历史 + 收藏（`~/.medialink/`）、剪贴板链接检测（`ui.clipboard_watch`）。

**追赶云析·第二批**：
- **GitHub 镜像测速**：并发实测各镜像 TTFB + 吞吐（含延迟计入有效速度），按速度降序选最快。`github.mirror_policy`: `fastest`(默认) / `fixed` / `custom` / `direct`，可设 `fixed_mirror` / `custom_mirrors`。测速明细存 `extra.mirror_speed`。本地三镜像测试：55ms 镜像排第一、505ms 排最后。
- **多账号 + 加密备份**：`~/.medialink/accounts.json` 存多账号（平台/备注/主账号/cookie/token），主账号自动注入解析凭证（兼容旧 config.yaml）。GUI「账号管理」页增删改/设主账号；认证备份用 PBKDF2(20万次)+Fernet 加密导出/导入 `.bak`，密码错误拒绝、明文不落盘。

**平台扩展批次**：内置 29 → **38 个平台**
- 视频/图文：微博（`t.cn` 短链跟随）、AcFun、知乎、爱奇艺（均复用 yt-dlp 提取器 + 分享文案提取）；腾讯视频（yt-dlp 无支持，页面 m3u8/mp4 线索提取，需登录/会员给明确提示）。
- Pixiv：作品 ID → 公开 API（`pixiv.api_base`）/页面 `__NEXT_DATA__`，多图直链；直连被墙需开 `proxy`。
- 网盘：139 云盘、光鸭云盘（配置端点）、蓝奏云优享版（复用蓝奏解析逻辑）。
- 小红书增强：登录态 cookie 注入、Live Photo 动图、作者/点赞元数据。

**下载队列**：GUI「下载队列」页——多链接批量加入，`queue.concurrency` 并发调度，暂停/继续（全部或单个）、取消、实时进度。暂停闸门在 HTTP 分片写盘边界生效（256KB 粒度，非字节级即时中断）。状态机在 `queue.py`，纯 Python 可测试。

**第三批功能（用户从 20 个候选中选）**：
- **全局代理**：`proxy.http/https/socks5`，下载/GitHub 测速/维基/网页请求/git clone 统一走代理，本机回环自动绕过。`net.py` 集中管理。
- **哈希校验**：`checksum.enabled/algorithm/expected`，下载后算 MD5/SHA1/SHA256，期望值来自配置/`.sha256` 旁文件/响应头；不匹配写 `.BAD` 文件并报错。
- **小红书解析**：`xiaohongshu` 解析器（第 29 个平台），图文多图/视频直链，短链跟随跳转；字段常变、失败给明确提示。
- **通知中心进度**：`notify.enabled`（需 win11toast），下载进度实时更新 Windows toast；系统不允许时静默降级。
- **LLM 任务编排**：`llm.base_url/api_key/model`（OpenAI 兼容），CLI `ai 下载这个视频 https://...`，GUI 输入 `ai: 指令`；自然语言 → JSON 计划 → 调现有解析器。未配置给明确提示。

**支持 29 个内置平台 + yt-dlp 全站兜底（1700+ 站点）**：
- 视频 6：B站/YouTube/抖音/快手/TikTok/X
- 网盘 4：百度/夸克/123云盘/Mega
- 音乐 8：网易云/QQ音乐/酷狗/酷我/Spotify/Apple Music/YouTube Music/SoundCloud
- 兜底 1：`ytdlp` —— 用 yt-dlp 的 `_VALID_URL` 正则匹配其余所有站点（Twitch / Vimeo / Instagram / Reddit / Dailymotion 等 1700+），最后加载不抢网盘/音乐链接。已排除 `GenericIE`（`.*` 会匹配一切），避免吃掉普通网页。
- 兜底 2：`web` —— 非平台链接用 BeautifulSoup 通用爬取（878 行，模块化）：
  - **10 类提取器**：`meta`(og/twitter/itemprop) · 媒体标签(video/audio/source/embed/object) · `<picture srcset>` · JSON-LD · 内联 JS(`__NEXT_DATA__`/`window.__*`/裸 URL) · `<a href>` · `<form>/<input>` · CSS `url()` · `data-*` 懒加载 · 站点定向规则
  - **深度能力**：iframe 递归（限深 2）、分页抓取（限 5 页）、m3u8/m3u/mpd 播放列表解析（自动选最高清变体或展开分片）
  - **智能处理**：URL 归一化去重（去 utm 等跟踪参数）、按媒体价值排序（视频>音频>文档>图片）、并发 HEAD 探测大小/类型、页面本身是直链直接返回
  - **配置**：`web.enable_deep` / `enable_pagination` / `max_pages` / `enable_probe`
  - 返回 `files` 列表批量下载。本地端到端测试：14 类来源全部命中。

端到端实测下载通过：B站、网易云普通曲目、夸克。123云盘转存中转链路已打通，下载受账号流量包限制（凌晨 2-9 点免流量）。

## 项目结构

```
medialink/
├── pyproject.toml
├── config.example.yaml
├── medialink/
│   ├── models.py              # ResolveResult / MusicMetadata / Lyric / ResolveError
│   ├── base.py                # BaseResolver 接口 + URL 提取
│   ├── registry.py            # 域名路由 + resolve_all
│   ├── cli.py
│   ├── downloader/http.py     # 流式下载 / aria2 加速
│   ├── postprocess/
│   │   ├── pipeline.py        # 三类后处理管线
│   │   ├── ffmpeg.py          # 分片合并 / 转封装 / 转码
│   │   └── id3.py             # mutagen 写标签
│   └── resolvers/
│       ├── video/             # yt-dlp 统一实现
│       ├── cloud/             # 分享页请求分析
│       └── music/             # 元数据 / 直链 / 歌词
└── tests/test_smoke.py
```

## 核心接口

```python
class BaseResolver(ABC):
    name: str
    result_type: str            # video | cloud | music
    domains: tuple[str, ...]

    @classmethod
    def match(cls, url: str) -> bool: ...

    @abstractmethod
    def resolve(self, url: str) -> ResolveResult: ...
```

`ResolveResult(type, filename, size, direct_url, headers, metadata, files, segments, container, extra)`。

新增平台：继承 `BaseResolver`，加 `@register`，实现 `resolve()`，失败抛 `ResolveError(reason, message)`。原因枚举：`need_code / need_login / expired / unsupported / network / drm / unknown`。

## 平台能力矩阵

| 类别 | 平台 | 解析方式 | 直链条件 |
|---|---|---|---|
| 视频 | B站/YouTube/抖音/快手/TikTok/X | yt-dlp | 公开内容可解析；高清/会员需 `cookie_file` |
| 网盘 | 百度 | 分享页 JS 参数 + `share/list` + `api/sharedownload` | 列表无需登录；dlink 需 Cookie；提取码写入 BDCLND |
| 网盘 | 夸克 | 网页端 `share/sharepage/token` → `detail` → `file/share/download` | 列表免登录；直链需 Cookie；支持提取码/递归目录/大文件限制 |
| 网盘 | 123云盘 | 网页端 `share/get` → `share/download/info`，支持提取码/递归目录 | 列表免登录；直链需 www.123pan.com 域 `token` Cookie |
| 网盘 | Mega | 抓包分享页请求后填 `cloud.endpoints` | Cookie + 提取码 |
| 音乐 | 网易云 | 公开 HTTP API 取元数据/LRC；`song/media/outer/url` 取 mp3 | VIP/eapi 流返回 `drm`，不解密 |
| 音乐 | QQ音乐 | 公开 HTTP API 取元数据/LRC | vkey 签名需 Cookie + 浏览器捕获 |
| 音乐 | 酷狗/酷我 | HTTP 元数据 | 签名 + Cookie |
| 音乐 | Spotify/Apple Music | 仅元数据 | DRM，不支持直链 |
| 音乐 | YouTube Music/SoundCloud | yt-dlp / 网页端 | 公开曲目可解析 |

## 后处理

- video：可选 ffmpeg 转码 h264。
- cloud：直链落盘，`accelerate: aria2` 时走多连接（仅公开直链的常规并发，不绕过鉴权或限速策略）。
- music：下载分片 → `ffmpeg concat` 合并 → `ffmpeg` 转封装 mp3/flac → `mutagen` 写 ID3（标题/歌手/专辑/封面/歌词）。

## 合规边界

- 不破解 DRM、不实现 weapi/eapi 加解密、不重算 QQ vkey 签名。加密流统一返回 `drm` 或 `need_login`，并给出「登录 Cookie + 浏览器自动化捕获公开接口请求」的实现路径。
- 网盘接口字段以实际分享页请求为准，未抓包验证的端点不硬编码；配置入口保留在 `config.yaml`。
- 仅用于个人合法获取内容，遵守各平台服务条款。
