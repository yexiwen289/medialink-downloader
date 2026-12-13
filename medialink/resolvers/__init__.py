from .video import builtin  # noqa: F401
from .cloud import baidu, others  # noqa: F401
from .music import netease, qqmusic, others  # noqa: F401
from .web import deepseek  # noqa: F401  DeepSeek 对话（须在兜底之前）
from .vcs import github  # noqa: F401  GitHub 镜像/克隆（须在兜底之前）
from .wiki import wikipedia  # noqa: F401  维基百科自然语言查询（须在兜底之前）
from .video import fallback  # noqa: F401  yt-dlp 全站兜底
from .web import generic  # noqa: F401  通用网页爬取（最后兜底）
