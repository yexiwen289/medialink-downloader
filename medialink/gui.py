"""medialink 桌面 GUI（PySide6）。

运行：python -m medialink.gui
设计：侧边栏导航 + 卡片式内容 + 现代配色（QSS）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml
from PySide6.QtCore import QObject, Qt, Signal, QThread
from PySide6.QtGui import QFont, QIcon, QPixmap, QPainter, QColor
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTextEdit, QPushButton, QLabel, QTableWidget, QTableWidgetItem,
    QFileDialog, QMessageBox, QStackedWidget, QProgressBar, QCheckBox,
    QHeaderView, QLineEdit, QFrame, QSizePolicy, QDialog, QInputDialog,
)

from .models import ResolveError
from .registry import _REGISTRY, load_resolvers, resolve_all


# ============================ 样式 ============================
STYLE = """
* { font-family: "Microsoft YaHei", "Segoe UI", sans-serif; }

QMainWindow { background: #EEF1F7; }

/* 侧边栏 */
QWidget#sidebar { background: #1E2440; border: none; }
QLabel#logo { color: #FFFFFF; font-size: 23px; font-weight: 800; letter-spacing: 0.5px; }
QLabel#logoMark { color: #7C6BF0; font-size: 26px; font-weight: 800; }
QLabel#logoSub { color: #8E97BE; font-size: 10px; letter-spacing: 1px; }
QLabel#sideFoot { color: #5C6590; font-size: 10px; }

QPushButton#nav {
    background: transparent; color: #AEB6D4; border: none;
    text-align: left; padding: 13px 18px; border-radius: 10px;
    font-size: 14px; font-weight: 600;
}
QPushButton#nav:hover { background: #2A3157; color: #FFFFFF; }
QPushButton#nav:checked { background: #4F5BD5; color: #FFFFFF; }
QPushButton#nav:checked:hover { background: #5865E0; }

/* 内容区 */
QWidget#content { background: #EEF1F7; }
QLabel#pageTitle { color: #1A2140; font-size: 25px; font-weight: 800; }
QLabel#pageSub { color: #7C86A7; font-size: 12px; }
QLabel#cardTitle { color: #232B4D; font-size: 14px; font-weight: 700; }
QLabel#hint { color: #939BB6; font-size: 11px; }
QLabel#fieldLabel { color: #586181; font-size: 12px; font-weight: 600; }
QLabel#pathLabel { color: #475274; font-size: 11px; background: #F1F3F9; border: 1px solid #E1E5F0; border-radius: 6px; padding: 6px 10px; }
QLabel#status { color: #4F5BD5; font-size: 12px; font-weight: 700; padding: 6px 12px; background: #E6E9FC; border-radius: 14px; }
QLabel#statNum { color: #4F5BD5; font-size: 26px; font-weight: 800; }
QLabel#statLabel { color: #828CA9; font-size: 11px; }

/* 卡片 */
QFrame#card {
    background: #FFFFFF; border: 1px solid #E3E7F1;
    border-radius: 14px;
}

/* 按钮 */
QPushButton#primary {
    background: #4F5BD5; color: white; border: none;
    border-radius: 9px; padding: 11px 30px; font-size: 14px; font-weight: 700;
}
QPushButton#primary:hover { background: #414CC7; }
QPushButton#primary:pressed { background: #3640AE; }
QPushButton#primary:disabled { background: #B9BED4; color: #EDEFF5; }
QPushButton#secondary {
    background: #FFFFFF; color: #4F5BD5; border: 1px solid #C9CFF0;
    border-radius: 9px; padding: 11px 28px; font-size: 14px; font-weight: 700;
}
QPushButton#secondary:hover { background: #F3F5FF; border-color: #4F5BD5; }
QPushButton#secondary:disabled { color: #B9BED4; border-color: #E1E5F0; }
QPushButton#ghost {
    background: #F1F3F9; color: #586181; border: none;
    border-radius: 7px; padding: 7px 15px; font-size: 12px; font-weight: 600;
}
QPushButton#ghost:hover { background: #E6E9F4; color: #2A3157; }

/* 输入 */
QTextEdit#input, QLineEdit#search {
    background: #FAFBFE; border: 1px solid #DFE4F0; border-radius: 9px;
    padding: 10px 12px; font-size: 13px; color: #232B4D;
    selection-background-color: #4F5BD5;
}
QTextEdit#input:focus, QLineEdit#search:focus { border: 1px solid #4F5BD5; background: #FFFFFF; }
QCheckBox#chk { color: #586181; font-size: 12px; }
QCheckBox#chk::indicator { width: 15px; height: 15px; border-radius: 4px; border: 1px solid #C4CBDD; background: white; }
QCheckBox#chk::indicator:checked { background: #4F5BD5; border-color: #4F5BD5; }

/* 进度条 */
QProgressBar { background: #E6E9F4; border-radius: 8px; height: 9px; text-align: center; color: transparent; }
QProgressBar::chunk { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #4F5BD5, stop:1 #7C6BF0); border-radius: 8px; }
QProgressBar#hidden { background: transparent; }

/* 表格 */
QTableWidget {
    background: #FFFFFF; alternate-background-color: #F8F9FD;
    border: 1px solid #E3E7F1; border-radius: 10px;
    gridline-color: #EEF0F6; font-size: 12px; color: #33406B;
    selection-background-color: #E6E9FC; selection-color: #232B4D;
}
QHeaderView::section {
    background: #F4F6FB; color: #6B7597; font-size: 11px; font-weight: 700;
    padding: 9px 10px; border: none; border-bottom: 1px solid #E3E7F1;
}
QTableWidget::item { padding: 7px 8px; border: none; }
QTableWidget::item:selected { background: #E6E9FC; }

/* Tab */
QTabWidget::pane { border: none; background: transparent; }
QTabBar::tab {
    background: transparent; color: #8A93B0; padding: 10px 20px;
    font-size: 13px; font-weight: 700; border-bottom: 3px solid transparent;
    margin-right: 6px;
}
QTabBar::tab:selected { color: #4F5BD5; border-bottom-color: #4F5BD5; }
QTabBar::tab:hover { color: #4F5BD5; }
"""

# 深色模式：覆盖内容区/卡片/表格/输入/按钮配色，侧边栏沿用
DARK_OVERRIDE = """
QMainWindow { background: #141828; }
QWidget#content { background: #141828; }
QLabel#pageTitle { color: #EDF0FF; }
QLabel#pageSub { color: #8E97BE; }
QLabel#cardTitle { color: #D8DEF5; }
QLabel#hint { color: #6F789E; }
QLabel#fieldLabel { color: #A8B1D0; }
QLabel#pathLabel { color: #C3CBEA; background: #1E2440; border: 1px solid #333B5E; }
QLabel#status { color: #AAB4FF; background: #252C50; }
QLabel#statNum { color: #8C97FF; }
QLabel#statLabel { color: #7A84A8; }
QFrame#card { background: #1C2138; border: 1px solid #2F3757; }
QPushButton#primary { background: #5B67E0; }
QPushButton#secondary { background: #1C2138; color: #AAB4FF; border: 1px solid #3A446F; }
QPushButton#ghost { background: #252C48; color: #B0B9DA; }
QTextEdit#input, QLineEdit#search { background: #171C30; color: #E2E7FA; border: 1px solid #333B5E; }
QTextEdit#input:focus, QLineEdit#search:focus { background: #1C2238; border-color: #6B76E8; }
QCheckBox#chk { color: #A8B1D0; }
QProgressBar { background: #252C48; }
QTableWidget { background: #1C2138; alternate-background-color: #20263E; color: #D8DEF5;
    border: 1px solid #2F3757; gridline-color: #2A3150;
    selection-background-color: #333C6B; selection-color: #FFFFFF; }
QHeaderView::section { background: #242B45; color: #9AA4C8; border-bottom: 1px solid #323A5C; }
QTableWidget::item:selected { background: #333C6B; }
QTabBar::tab { color: #8A93B0; }
QTabBar::tab:selected { color: #AAB4FF; border-bottom-color: #6B76E8; }
"""


def build_style(theme: str) -> str:
    return STYLE + (DARK_OVERRIDE if theme == "dark" else "")


def _badge(text: str, ok: bool) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setForeground(QColor("#0B8A5B" if ok else "#D64550"))
    f = item.font()
    f.setBold(True)
    item.setFont(f)
    return item


def load_cfg(path: str) -> dict:
    p = Path(path)
    if not p.exists():
        return {}
    cfg = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if cfg.get("cookie_file") and not Path(cfg["cookie_file"]).is_absolute():
        cfg["cookie_file"] = str((p.parent / cfg["cookie_file"]).resolve())
    return cfg


# ============================ 后台任务 ============================
class ResolveWorker(QObject):
    done = Signal(list)
    error = Signal(str)

    def __init__(self, text: str, cfg: dict, enrich: bool = False, text_mode: bool = False):
        super().__init__()
        self.text, self.cfg, self.enrich, self.text_mode = text, cfg, enrich, text_mode

    def run(self):
        try:
            load_resolvers()
            from .ai import expand_input
            text = expand_input(self.text, self.cfg)
            self.done.emit(resolve_all(text, self.cfg, enrich=self.enrich, text_mode=self.text_mode))
        except Exception as exc:
            self.error.emit(str(exc))


class DownloadWorker(QObject):
    progress = Signal(int, int, str)
    done = Signal(list)

    def __init__(self, text: str, cfg: dict, outdir: str, enrich: bool = False, text_mode: bool = False):
        super().__init__()
        self.text, self.cfg, self.outdir, self.enrich, self.text_mode = text, cfg, outdir, enrich, text_mode
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        from .postprocess.pipeline import process

        load_resolvers()
        from .ai import expand_input
        items = resolve_all(expand_input(self.text, self.cfg), self.cfg, enrich=getattr(self, "enrich", False), text_mode=getattr(self, "text_mode", False))
        results = []
        total = len(items)
        for i, (url, result) in enumerate(items, 1):
            if self._cancelled:
                break
            if isinstance(result, ResolveError):
                results.append({"url": url, "ok": False, "msg": f"{result.reason}: {result.message}"})
                self.progress.emit(i, total, f"{result.reason}: {url}")
                continue
            self.progress.emit(i, total, f"正在下载 {result.filename} ...")
            try:
                saved = process(result, self.outdir, self.cfg)
                results.append({"url": url, "ok": True, "msg": ", ".join(saved)})
                self.progress.emit(i, total, f"完成 {result.filename}")
            except Exception as exc:
                results.append({"url": url, "ok": False, "msg": str(exc)})
                self.progress.emit(i, total, f"失败 {result.filename}: {exc}")
        self.done.emit(results)


class WorkerThread(QThread):
    def __init__(self, worker: QObject):
        super().__init__()
        self.worker = worker

    def run(self):
        try:
            self.worker.run()
        except Exception as exc:
            if hasattr(self.worker, "error"):
                self.worker.error.emit(str(exc))


# ============================ 主窗口 ============================
class MainWindow(QMainWindow):
    @staticmethod
    def _load_json(path: Path, default):
        try:
            return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default
        except Exception:
            return default

    @staticmethod
    def _save_json(path: Path, data):
        try:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def __init__(self):
        super().__init__()
        self.setWindowTitle("medialink · 聚合解析下载")
        self.resize(1180, 780)
        self.setMinimumSize(940, 620)
        self.cfg_path = str(Path.cwd() / "config.yaml")
        self.cfg = load_cfg(self.cfg_path)
        self.outdir = str(Path.cwd() / "downloads")
        self._thread = None
        # 本地状态：历史/收藏（不放 config.yaml，避免混凭证）
        self.state_dir = Path.home() / ".medialink"
        self.state_dir.mkdir(exist_ok=True)
        self.history_path = self.state_dir / "history.json"
        self.fav_path = self.state_dir / "favorites.json"
        self.history = self._load_json(self.history_path, [])
        self.favorites = self._load_json(self.fav_path, [])
        self.theme = self.cfg.get("ui", {}).get("theme", "light")

        root = QWidget()
        root.setObjectName("content")
        self.setCentralWidget(root)
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._sidebar())
        lay.addWidget(self._content(), 1)
        self.setStyleSheet(build_style(self.theme))
        self._refresh_status()  # 须在 _content 建好 status_table 之后
        self._init_clipboard_watch()

    # ---------- 侧边栏 ----------
    def _sidebar(self) -> QWidget:
        s = QWidget()
        s.setObjectName("sidebar")
        s.setFixedWidth(224)
        v = QVBoxLayout(s)
        v.setContentsMargins(20, 26, 16, 20)
        v.setSpacing(6)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        mark = QLabel("◈")
        mark.setObjectName("logoMark")
        brand = QLabel("medialink")
        brand.setObjectName("logo")
        brand_row.addWidget(mark)
        brand_row.addWidget(brand, 1)
        v.addLayout(brand_row)
        sub = QLabel("M E D I A   R E S O L V E R")
        sub.setObjectName("logoSub")
        v.addWidget(sub)
        v.addSpacing(30)

        self.nav_btns = []
        for icon, text in [("▣", "解析 / 下载"), ("◈", "支持平台"), ("⚿", "凭证状态"),
                           ("◷", "历史 / 收藏"), ("♙", "账号管理"), ("⇊", "下载队列")]:
            b = QPushButton(f"  {icon}   {text}")
            b.setObjectName("nav")
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, i=len(self.nav_btns): self._switch(i))
            self.nav_btns.append(b)
            v.addWidget(b)
        self.nav_btns[0].setChecked(True)

        v.addStretch(1)
        # 主题切换
        theme_text = "☾ 深色模式" if self.theme == "light" else "☀ 浅色模式"
        self.b_theme = QPushButton("  " + theme_text)
        self.b_theme.setObjectName("nav")
        self.b_theme.clicked.connect(self._toggle_theme)
        v.addWidget(self.b_theme)
        foot = QLabel("v1.0  ·  PySide6")
        foot.setObjectName("sideFoot")
        v.addWidget(foot)
        return s

    # ---------- 内容区 ----------
    def _content(self) -> QWidget:
        c = QWidget()
        c.setObjectName("content")
        v = QVBoxLayout(c)
        v.setContentsMargins(32, 26, 32, 26)
        v.setSpacing(18)

        self.page_title = QLabel("解析 / 下载")
        self.page_title.setObjectName("pageTitle")
        self.page_sub = QLabel("粘贴分享链接，解析直链或直接下载到本地")
        self.page_sub.setObjectName("pageSub")
        v.addWidget(self.page_title)
        v.addWidget(self.page_sub)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._page_main())
        self.stack.addWidget(self._page_platforms())
        self.stack.addWidget(self._page_status())
        self.stack.addWidget(self._page_history())
        self.stack.addWidget(self._page_accounts())
        self.stack.addWidget(self._page_queue())
        v.addWidget(self.stack, 1)
        return c

    def _switch(self, i: int):
        self.stack.setCurrentIndex(i)
        for n, b in enumerate(self.nav_btns):
            b.setChecked(n == i)
        titles = [
            ("解析 / 下载", "粘贴分享链接，解析直链或直接下载到本地"),
            ("支持平台", "内置解析器与 yt-dlp 全站支持列表"),
            ("凭证状态", "各平台登录凭证的配置情况"),
            ("历史 / 收藏", "最近解析记录与收藏的链接"),
            ("账号管理", "多账号管理与加密认证备份"),
            ("下载队列", "批量任务的并发下载与暂停/继续/取消"),
        ]
        self.page_title.setText(titles[i][0])
        self.page_sub.setText(titles[i][1])

    def _card(self, title: str | None = None) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("card")
        v = QVBoxLayout(card)
        v.setContentsMargins(20, 18, 20, 18)
        v.setSpacing(12)
        if title:
            t = QLabel(title)
            t.setObjectName("cardTitle")
            v.addWidget(t)
        return card, v

    # ---------- 页1：解析 / 下载 ----------
    def _page_main(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)

        # 输入卡片
        card1, c1 = self._card("分享链接")
        hint = QLabel("每行一条，或直接粘贴整段分享文案")
        hint.setObjectName("hint")
        c1.addWidget(hint)
        self.input = QTextEdit()
        self.input.setObjectName("input")
        self.input.setPlaceholderText("https://www.bilibili.com/video/BVxxx\nhttps://pan.quark.cn/s/xxxx\n维基查询直接输关键词；LLM 编排以 ai: 开头")
        self.input.setFixedHeight(106)
        c1.addWidget(self.input)
        v.addWidget(card1)

        # 路径卡片
        card2, c2 = self._card("路径设置")
        row = QHBoxLayout()
        row.setSpacing(14)
        left = QVBoxLayout()
        left.setSpacing(5)
        lc = QLabel("配置文件"); lc.setObjectName("fieldLabel")
        self.cfg_label = QLabel(self.cfg_path); self.cfg_label.setObjectName("pathLabel")
        left.addWidget(lc); left.addWidget(self.cfg_label)
        right = QVBoxLayout()
        right.setSpacing(5)
        rc = QLabel("输出目录"); rc.setObjectName("fieldLabel")
        self.out_label = QLabel(self.outdir); self.out_label.setObjectName("pathLabel")
        right.addWidget(rc); right.addWidget(self.out_label)
        row.addLayout(left, 1); row.addLayout(right, 1)
        c2.addLayout(row)

        brow = QHBoxLayout()
        b_cfg = QPushButton("选择配置文件"); b_cfg.setObjectName("ghost"); b_cfg.clicked.connect(self._choose_config)
        b_out = QPushButton("选择输出目录"); b_out.setObjectName("ghost"); b_out.clicked.connect(self._choose_outdir)
        brow.addWidget(b_cfg); brow.addWidget(b_out); brow.addStretch(1)
        c2.addLayout(brow)
        v.addWidget(card2)

        # 操作栏
        act = QHBoxLayout()
        act.setSpacing(12)
        b_resolve = QPushButton("解析直链"); b_resolve.setObjectName("secondary"); b_resolve.clicked.connect(self._do_resolve)
        self.b_download = QPushButton("开始下载"); self.b_download.setObjectName("primary"); self.b_download.clicked.connect(self._do_download)
        self.chk_enrich = QCheckBox("叠加通爬"); self.chk_enrich.setObjectName("chk")
        self.chk_enrich.setToolTip("在平台解析器基础上，再用通用爬取补充页面里的其他资源")
        self.chk_text = QCheckBox("提取页面文本"); self.chk_text.setObjectName("chk")
        self.chk_text.setToolTip("导出页面全部可见文本（含禁选文字、CSS 伪元素文字、iframe 文本），结果里双击查看")
        self.chk_json = QCheckBox("JSON"); self.chk_json.setObjectName("chk")
        act.addWidget(b_resolve); act.addWidget(self.b_download)
        act.addWidget(self.chk_enrich); act.addWidget(self.chk_text); act.addWidget(self.chk_json)
        act.addStretch(1)
        self.status = QLabel("就绪"); self.status.setObjectName("status")
        act.addWidget(self.status)
        v.addLayout(act)

        self.progress = QProgressBar()
        self.progress.setVisible(False)
        v.addWidget(self.progress)

        # 结果表
        card3, c3 = self._card("结果")
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["状态", "类型", "文件名", "大小", "文本", "直链 / 信息"])
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 76)
        self.table.setColumnWidth(1, 84)
        self.table.setColumnWidth(2, 220)
        self.table.setColumnWidth(3, 90)
        self.table.setColumnWidth(4, 80)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.doubleClicked.connect(self._show_page_text)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        c3.addWidget(self.table)
        self.empty_hint = QLabel("粘贴链接后点击「解析直链」或「开始下载」，结果会显示在这里")
        self.empty_hint.setObjectName("hint")
        self.empty_hint.setAlignment(Qt.AlignCenter)
        c3.addWidget(self.empty_hint)
        v.addWidget(card3, 1)
        return w

    # ---------- 页2：支持平台 ----------
    def _page_platforms(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        load_resolvers()

        from .resolvers.video.fallback import site_catalog
        self._sites = site_catalog()

        # 统计卡
        stats = QHBoxLayout()
        stats.setSpacing(14)
        for num, label in [(str(len(_REGISTRY)), "内置解析器"),
                           (str(len(self._sites)), "yt-dlp 站点"),
                           ("4", "资源类别")]:
            card, cv = self._card()
            cv.setSpacing(2)
            n = QLabel(num); n.setObjectName("statNum")
            l = QLabel(label); l.setObjectName("statLabel")
            cv.addWidget(n); cv.addWidget(l)
            stats.addWidget(card, 1)
        v.addLayout(stats)

        # 内置平台
        card1, c1 = self._card("内置解析器")
        builtin = QTableWidget(len(_REGISTRY), 3)
        builtin.setHorizontalHeaderLabels(["类型", "平台", "域名"])
        labels = {"video": "视频", "cloud": "网盘", "music": "音乐", "web": "通用爬取", "vcs": "代码仓库", "wiki": "百科", "p2p": "P2P"}
        r = 0
        for typ in ("video", "cloud", "music", "web", "vcs", "wiki", "p2p"):
            for cls in _REGISTRY:
                if getattr(cls, "result_type", "") != typ:
                    continue
                builtin.setItem(r, 0, QTableWidgetItem(labels.get(typ, typ)))
                builtin.setItem(r, 1, QTableWidgetItem(cls.name))
                dom = "yt-dlp 全站兜底" if cls.name == "ytdlp" else ", ".join(getattr(cls, "domains", ()))
                builtin.setItem(r, 2, QTableWidgetItem(dom))
                r += 1
        builtin.resizeRowsToContents()
        builtin.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        builtin.setFixedHeight(208)
        builtin.setAlternatingRowColors(True)
        builtin.verticalHeader().setVisible(False)
        c1.addWidget(builtin)
        v.addWidget(card1)

        # 站点搜索
        card2, c2 = self._card(f"yt-dlp 全站列表 · {len(self._sites)} 个")
        sh = QHBoxLayout()
        self.site_search = QLineEdit()
        self.site_search.setObjectName("search")
        self.site_search.setPlaceholderText("搜索站点，如 YouTube / Twitch / Bilibili ...")
        self.site_search.textChanged.connect(self._filter_sites)
        sh.addWidget(self.site_search)
        c2.addLayout(sh)

        self.site_table = QTableWidget(0, 2)
        self.site_table.setHorizontalHeaderLabels(["站点", "域名提示"])
        self.site_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.site_table.setColumnWidth(1, 180)
        self.site_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.site_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.site_table.setAlternatingRowColors(True)
        self.site_table.verticalHeader().setVisible(False)
        self._fill_sites(self._sites)
        c2.addWidget(self.site_table)
        v.addWidget(card2, 1)
        return w

    def _fill_sites(self, sites):
        self.site_table.setRowCount(len(sites))
        for i, (name, dom) in enumerate(sites):
            self.site_table.setItem(i, 0, QTableWidgetItem(name))
            self.site_table.setItem(i, 1, QTableWidgetItem(dom))

    def _filter_sites(self, text: str):
        q = (text or "").strip().lower()
        sites = self._sites if not q else [(n, d) for n, d in self._sites if q in n.lower() or q in d.lower()]
        self._fill_sites(sites)

    # ---------- 页3：凭证状态 ----------
    def _page_status(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        card, cv = self._card("登录凭证")
        head = QHBoxLayout()
        head.addStretch(1)
        btn = QPushButton("刷新状态"); btn.setObjectName("ghost"); btn.clicked.connect(self._refresh_status)
        head.addWidget(btn)
        cv.addLayout(head)

        self.status_table = QTableWidget(0, 3)
        self.status_table.setHorizontalHeaderLabels(["平台", "凭证方式", "状态"])
        self.status_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.status_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.status_table.setAlternatingRowColors(True)
        self.status_table.verticalHeader().setVisible(False)
        cv.addWidget(self.status_table)
        v.addWidget(card, 1)
        return w

    def _refresh_status(self):
        from . import accounts
        cookies = self.cfg.get("cookies", {})
        tokens = self.cfg.get("tokens", {})
        accs = accounts.list_accounts()
        rows = []
        # 已配置凭证的平台（config 旧方式 + 多账号）
        names = list(dict.fromkeys(
            list(cookies.keys()) + list(tokens.keys()) + [a.get("platform", "") for a in accs]
        ))
        names = [n for n in names if n]
        for name in names:
            n_acc = len([a for a in accs if a.get("platform") == name])
            c = bool(cookies.get(name)) or any(a.get("cookie") for a in accs if a.get("platform") == name)
            t = bool(tokens.get(name)) or any(a.get("token") for a in accs if a.get("platform") == name)
            src = ("token" if t else "") + ("+cookie" if c else "")
            src = src.lstrip("+") or "-"
            if n_acc > 1:
                src += f" ({n_acc} 账号)"
            rows.append((name, src, c or t))
        rows.append(("cookie_file", "yt-dlp", bool(self.cfg.get("cookie_file"))))
        t = self.status_table
        t.setRowCount(len(rows))
        for i, (name, src, ok) in enumerate(rows):
            t.setItem(i, 0, QTableWidgetItem(name))
            t.setItem(i, 1, QTableWidgetItem(src))
            t.setItem(i, 2, _badge("已配置" if ok else "未配置", ok))
        t.resizeRowsToContents()

    # ---------- 事件 ----------
    # ---------- 主题 / 历史 / 收藏 / 剪贴板 ----------
    def _toggle_theme(self):
        self.theme = "dark" if self.theme == "light" else "light"
        self.setStyleSheet(build_style(self.theme))
        self.b_theme.setText("  " + ("☾ 深色模式" if self.theme == "light" else "☀ 浅色模式"))
        cfg = dict(self.cfg)
        cfg.setdefault("ui", {})["theme"] = self.theme
        Path(self.cfg_path).write_text(
            yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
        self.cfg = cfg

    def _page_history(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        c, cv = self._card("解析历史")
        cv.addWidget(QLabel("最近解析成功的链接（本地保存，可收藏）"))
        self.history_table = QTableWidget(0, 4)
        self.history_table.setHorizontalHeaderLabels(["时间", "平台", "名称", "链接"])
        self.history_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.history_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.history_table.setSelectionBehavior(QTableWidget.SelectRows)
        cv.addWidget(self.history_table)
        row = QHBoxLayout()
        b_fav = QPushButton("收藏选中"); b_fav.setObjectName("secondary"); b_fav.clicked.connect(self._fav_selected)
        b_open = QPushButton("填入输入框"); b_open.setObjectName("ghost"); b_open.clicked.connect(self._history_to_input)
        b_clear = QPushButton("清空历史"); b_clear.setObjectName("ghost"); b_clear.clicked.connect(self._clear_history)
        row.addWidget(b_fav); row.addWidget(b_open); row.addStretch(1); row.addWidget(b_clear)
        cv.addLayout(row)
        v.addWidget(c)

        cf, vf = self._card("收藏")
        self.fav_table = QTableWidget(0, 3)
        self.fav_table.setHorizontalHeaderLabels(["名称", "平台", "链接"])
        self.fav_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.fav_table.setEditTriggers(QTableWidget.NoEditTriggers)
        vf.addWidget(self.fav_table)
        v.addWidget(cf)
        self._refresh_history()
        return w

    def _page_queue(self) -> QWidget:
        from .queue import QueueManager
        w = QWidget()
        v = QVBoxLayout(w)
        c, cv = self._card("下载队列")
        cv.addWidget(QLabel("粘贴多个链接加入队列，可并发下载、暂停/继续、取消。并发数在 config.yaml queue.concurrency 配置。"))

        self.queue_table = QTableWidget(0, 6)
        self.queue_table.setHorizontalHeaderLabels(["ID", "状态", "进度", "文件名", "链接", "备注"])
        self.queue_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.queue_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.queue_table.setSelectionBehavior(QTableWidget.SelectRows)
        cv.addWidget(self.queue_table)

        row = QHBoxLayout()
        self.queue_input = QLineEdit(); self.queue_input.setPlaceholderText("粘贴链接后点加入，或用主输入框解析后批量加入")
        b_add = QPushButton("加入队列"); b_add.setObjectName("primary"); b_add.clicked.connect(self._queue_add)
        b_pause = QPushButton("暂停全部"); b_pause.setObjectName("secondary"); b_pause.clicked.connect(lambda: self._queue_pause(False))
        b_resume = QPushButton("继续全部"); b_resume.setObjectName("secondary"); b_resume.clicked.connect(self._queue_resume_all)
        b_p1 = QPushButton("暂停选中"); b_p1.setObjectName("ghost"); b_p1.clicked.connect(lambda: self._queue_pause(True))
        b_cancel = QPushButton("取消选中"); b_cancel.setObjectName("ghost"); b_cancel.clicked.connect(self._queue_cancel)
        row.addWidget(self.queue_input, 1); row.addWidget(b_add); row.addWidget(b_pause)
        row.addWidget(b_resume); row.addWidget(b_p1); row.addWidget(b_cancel)
        cv.addLayout(row)
        v.addWidget(c)

        # 队列管理器（延迟初始化，避免无谓线程）
        self._qmgr = None
        from PySide6.QtCore import QTimer
        self._qtimer = QTimer(self)
        self._qtimer.timeout.connect(self._refresh_queue)
        self._qtimer.start(700)
        return w

    def _ensure_qmgr(self):
        from .queue import QueueManager
        if self._qmgr is None:
            self._qmgr = QueueManager(self.cfg, self.outdir)
        return self._qmgr

    def _queue_add(self):
        text = self.queue_input.text().strip()
        if not text:
            return
        from .base import extract_urls
        urls = extract_urls(text) or [text]
        mgr = self._ensure_qmgr()
        for u in urls:
            mgr.add(u)
        self.queue_input.clear()
        self._refresh_queue()

    def _queue_pause(self, selected: bool):
        mgr = self._ensure_qmgr()
        tid = ""
        if selected:
            rows = self.queue_table.selectionModel().selectedRows()
            if rows:
                tid = self.queue_table.item(rows[0].row(), 0).text()
        mgr.pause(tid)
        self._refresh_queue()

    def _queue_resume_all(self):
        self._ensure_qmgr().resume()
        self._refresh_queue()

    def _queue_cancel(self):
        rows = self.queue_table.selectionModel().selectedRows()
        if not rows:
            return
        tid = self.queue_table.item(rows[0].row(), 0).text()
        self._ensure_qmgr().cancel(tid)
        self._refresh_queue()

    def _refresh_queue(self):
        if not hasattr(self, "queue_table") or self._qmgr is None:
            return
        tasks = self._qmgr.list()
        self.queue_table.setRowCount(0)
        for t in tasks:
            r = self.queue_table.rowCount()
            self.queue_table.insertRow(r)
            vals = [t["id"], t["status"], f"{t['pct']}%", t["filename"],
                    t["url"], t.get("error", "")[:50]]
            for c0, val in enumerate(vals):
                self.queue_table.setItem(r, c0, QTableWidgetItem(str(val)))

    def _page_accounts(self) -> QWidget:
        from . import accounts
        w = QWidget()
        v = QVBoxLayout(w)
        c, cv = self._card("多账号管理")
        cv.addWidget(QLabel("每个平台可存多个账号，主账号优先用于解析。凭证加密存本地 ~/.medialink/accounts.json"))

        self.acc_table = QTableWidget(0, 6)
        self.acc_table.setHorizontalHeaderLabels(["平台", "备注", "主账号", "凭证", "来源", "说明"])
        self.acc_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.acc_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.acc_table.setSelectionBehavior(QTableWidget.SelectRows)
        cv.addWidget(self.acc_table)

        row = QHBoxLayout()
        b_add = QPushButton("添加账号"); b_add.setObjectName("primary"); b_add.clicked.connect(self._acc_add)
        b_edit = QPushButton("编辑"); b_edit.setObjectName("secondary"); b_edit.clicked.connect(self._acc_edit)
        b_primary = QPushButton("设为主账号"); b_primary.setObjectName("secondary"); b_primary.clicked.connect(self._acc_primary)
        b_del = QPushButton("删除"); b_del.setObjectName("ghost"); b_del.clicked.connect(self._acc_del)
        row.addWidget(b_add); row.addWidget(b_edit); row.addWidget(b_primary); row.addWidget(b_del); row.addStretch(1)
        cv.addLayout(row)
        v.addWidget(c)

        cb, cvb = self._card("认证备份（加密导出 / 导入）")
        cvb.addWidget(QLabel("用密码加密全部账号，导出的 .bak 文件可安全换机恢复"))
        brow = QHBoxLayout()
        b_export = QPushButton("导出备份"); b_export.setObjectName("secondary"); b_export.clicked.connect(self._acc_export)
        b_import = QPushButton("导入备份"); b_import.setObjectName("secondary"); b_import.clicked.connect(self._acc_import)
        brow.addWidget(b_export); brow.addWidget(b_import); brow.addStretch(1)
        cvb.addLayout(brow)
        v.addWidget(cb)
        self._refresh_accounts()
        return w

    def _refresh_accounts(self):
        from . import accounts
        if not hasattr(self, "acc_table"):
            return
        accs = accounts.merged_accounts(self.cfg)
        self._acc_rows = accs  # 供选中时取回完整信息
        self.acc_table.setRowCount(0)
        for a in accs:
            r = self.acc_table.rowCount()
            self.acc_table.insertRow(r)
            cred = []
            if a.get("cookie"):
                cred.append("cookie")
            if a.get("token"):
                cred.append("token")
            cred = "+".join(cred) or "-"
            primary = "★" if a.get("is_primary") else "-"
            src = "config" if a.get("source") == "config" else "账号库"
            vals = [a.get("platform", ""), a.get("alias", ""), primary, cred,
                    src, a.get("note", "")]
            for c0, val in enumerate(vals):
                self.acc_table.setItem(r, c0, QTableWidgetItem(str(val)))

    def _acc_selected(self):
        rows = self.acc_table.selectionModel().selectedRows()
        if not rows:
            QMessageBox.information(self, "提示", "请先选中一个账号")
            return None
        rows_data = getattr(self, "_acc_rows", [])
        idx = rows[0].row()
        return rows_data[idx] if idx < len(rows_data) else None

    def _acc_add(self):
        from . import accounts
        from PySide6.QtWidgets import QDialog, QFormLayout, QLineEdit
        dlg = QDialog(self); dlg.setWindowTitle("添加账号"); dlg.resize(420, 300)
        form = QFormLayout(dlg)
        plat = QLineEdit(); alias = QLineEdit(); cookie = QLineEdit(); token = QLineEdit(); note = QLineEdit()
        primary = QCheckBox("设为主账号")
        form.addRow("平台:", plat); form.addRow("备注:", alias); form.addRow("Cookie:", cookie)
        form.addRow("Token:", token); form.addRow("说明:", note); form.addRow("", primary)
        row = QHBoxLayout()
        ok = QPushButton("保存"); ok.setObjectName("primary"); cancel = QPushButton("取消"); cancel.setObjectName("ghost")
        ok.clicked.connect(dlg.accept); cancel.clicked.connect(dlg.reject)
        row.addStretch(1); row.addWidget(cancel); row.addWidget(ok); form.addRow(row)
        if dlg.exec() != QDialog.Accepted or not plat.text().strip():
            return
        accounts.add_account(plat.text().strip(), cookie.text().strip(), token.text().strip(),
                             alias.text().strip(), primary.isChecked(), note.text().strip())
        self._refresh_accounts()
        self._refresh_status()

    def _acc_edit(self):
        from . import accounts
        acc = self._acc_selected()
        if not acc:
            return
        from PySide6.QtWidgets import QDialog, QFormLayout, QLineEdit
        dlg = QDialog(self); dlg.setWindowTitle("编辑账号"); dlg.resize(420, 300)
        form = QFormLayout(dlg)
        alias = QLineEdit(acc.get("alias", "")); cookie = QLineEdit(acc.get("cookie", ""))
        token = QLineEdit(acc.get("token", "")); note = QLineEdit(acc.get("note", ""))
        form.addRow("备注:", alias); form.addRow("Cookie:", cookie); form.addRow("Token:", token); form.addRow("说明:", note)
        row = QHBoxLayout()
        ok = QPushButton("保存"); ok.setObjectName("primary"); cancel = QPushButton("取消"); cancel.setObjectName("ghost")
        ok.clicked.connect(dlg.accept); cancel.clicked.connect(dlg.reject)
        row.addStretch(1); row.addWidget(cancel); row.addWidget(ok); form.addRow(row)
        if dlg.exec() != QDialog.Accepted:
            return
        fields = dict(alias=alias.text().strip(), cookie=cookie.text().strip(),
                      token=token.text().strip(), note=note.text().strip())
        if acc.get("source") == "config":
            # 从 config 迁入账号库后再编辑
            accounts.add_account(acc["platform"], fields["cookie"], fields["token"],
                                 fields["alias"], True, fields["note"])
            accounts.remove_config_credential(acc["platform"], self.cfg, Path(self.cfg_path))
            self.cfg = __import__("yaml").safe_load(Path(self.cfg_path).read_text(encoding="utf-8"))
        else:
            accounts.update_account(acc["id"], **fields)
        self._refresh_accounts()
        self._refresh_status()

    def _acc_primary(self):
        from . import accounts
        acc = self._acc_selected()
        if not acc:
            return
        if acc.get("source") == "config":
            # 迁入账号库并设主，然后清掉 config 里的凭证避免双份
            accounts.add_account(acc["platform"], acc.get("cookie", ""), acc.get("token", ""),
                                 acc.get("alias", ""), True, acc.get("note", ""))
            accounts.remove_config_credential(acc["platform"], self.cfg, Path(self.cfg_path))
            self.cfg = __import__("yaml").safe_load(Path(self.cfg_path).read_text(encoding="utf-8"))
        else:
            accounts.set_primary(acc["id"])
        self._refresh_accounts()
        self._refresh_status()

    def _acc_del(self):
        from . import accounts
        acc = self._acc_selected()
        if not acc or QMessageBox.question(self, "确认", "删除该账号？") != QMessageBox.Yes:
            return
        if acc.get("source") == "config":
            accounts.remove_config_credential(acc["platform"], self.cfg, Path(self.cfg_path))
            self.cfg = __import__("yaml").safe_load(Path(self.cfg_path).read_text(encoding="utf-8"))
        else:
            accounts.remove_account(acc["id"])
        self._refresh_accounts()
        self._refresh_status()

    def _acc_export(self):
        from . import accounts
        from PySide6.QtWidgets import QInputDialog
        pwd, ok = QInputDialog.getText(self, "设置备份密码", "输入密码加密备份（请牢记）：", QLineEdit.Password)
        if not ok or not pwd:
            return
        p, _ = QFileDialog.getSaveFileName(self, "导出备份", str(Path.home() / "medialink-backup.bak"), "备份 (*.bak)")
        if p:
            try:
                accounts.export_backup(pwd, p)
                QMessageBox.information(self, "已导出", f"加密备份已保存到：{p}")
            except Exception as exc:
                QMessageBox.warning(self, "失败", str(exc))

    def _acc_import(self):
        from . import accounts
        from PySide6.QtWidgets import QInputDialog
        p, _ = QFileDialog.getOpenFileName(self, "选择备份", str(Path.home()), "备份 (*.bak)")
        if not p:
            return
        pwd, ok = QInputDialog.getText(self, "备份密码", "输入备份密码：", QLineEdit.Password)
        if not ok:
            return
        try:
            n = accounts.import_backup(pwd, p)
            QMessageBox.information(self, "已导入", f"恢复 {n} 个账号")
            self._refresh_accounts()
            self._refresh_status()
        except ValueError as exc:
            QMessageBox.warning(self, "失败", str(exc))

    def _refresh_history(self):
        for table, data in ((self.history_table, self.history), (self.fav_table, self.favorites)):
            if table is None:
                continue
            table.setRowCount(0)
            for item in data:
                r = table.rowCount()
                table.insertRow(r)
                vals = [item.get("time", ""), item.get("type", ""), item.get("filename", ""), item.get("url", "")]
                if table is self.fav_table:
                    vals = [item.get("filename", ""), item.get("type", ""), item.get("url", "")]
                for c, val in enumerate(vals):
                    table.setItem(r, c, QTableWidgetItem(str(val)))

    def _record_history(self, url: str, result):
        if not hasattr(result, "extra"):
            return
        entry = {"time": __import__("datetime").datetime.now().strftime("%m-%d %H:%M"),
                 "url": url, "type": getattr(result, "type", ""),
                 "filename": getattr(result, "filename", "")}
        self.history = [x for x in self.history if x.get("url") != url]
        self.history.insert(0, entry)
        self.history = self.history[:200]
        self._save_json(self.history_path, self.history)
        self._refresh_history()

    def _fav_selected(self):
        rows = self.history_table.selectionModel().selectedRows()
        if not rows:
            QMessageBox.information(self, "提示", "请先选中一行历史记录")
            return
        item = dict(self.history[rows[0].row()])
        if not any(x.get("url") == item.get("url") for x in self.favorites):
            self.favorites.insert(0, item)
            self._save_json(self.fav_path, self.favorites)
            self._refresh_history()

    def _history_to_input(self):
        rows = self.history_table.selectionModel().selectedRows() or self.fav_table.selectionModel().selectedRows()
        if not rows:
            return
        table = self.history_table if rows[0].model() is self.history_table.model() else self.fav_table
        data = self.history if table is self.history_table else self.favorites
        url = data[rows[0].row()].get("url", "")
        self.input.setPlainText(url)
        self._switch(0)

    def _clear_history(self):
        if QMessageBox.question(self, "确认", "清空所有解析历史？（收藏保留）") == QMessageBox.Yes:
            self.history = []
            self._save_json(self.history_path, self.history)
            self._refresh_history()

    def _init_clipboard_watch(self):
        if not self.cfg.get("ui", {}).get("clipboard_watch", False):
            return
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        self._clipboard = QApplication.clipboard()
        self._last_clip = self._clipboard.text()
        self._clip_timer = QTimer(self)
        self._clip_timer.timeout.connect(self._check_clipboard)
        self._clip_timer.start(1500)  # 1.5 秒扫描一次

    def _check_clipboard(self):
        from .base import extract_urls
        text = self._clipboard.text().strip()
        if text == self._last_clip:
            return
        self._last_clip = text
        urls = extract_urls(text)
        if urls and any(u not in self.input.toPlainText() for u in urls):
            self.status.setText(f"剪贴板发现链接：{urls[0][:40]}")

    # ---------- 首次启动：浏览器 cookie 授权导入 ----------
    def _check_first_run(self):
        """首次启动询问是否导入本机浏览器 cookie（用户显式允许才执行）。"""
        from . import cookie_import
        marker = Path(self.cfg_path).parent / ".cookies_imported"
        if marker.exists():
            return

        browsers = cookie_import.detect_browsers()
        name_map = {"firefox": "Firefox", "chromium": "Edge / Chrome"}
        found = ", ".join(name_map.get(b, b) for b in browsers) or "未检测到浏览器"

        dlg = QDialog(self)
        dlg.setWindowTitle("首次启动设置 · 导入浏览器 Cookie")
        dlg.setMinimumWidth(480)
        v = QVBoxLayout(dlg)
        title = QLabel("导入浏览器登录状态")
        title.setObjectName("cardTitle")
        v.addWidget(title)
        msg = QLabel(
            f"检测到浏览器：{found}\n\n"
            "medialink 可以读取本机浏览器中已保存的登录 Cookie，\n"
            "用于下载需要登录的平台内容（网盘、音乐、视频等）。\n\n"
            "• 只读取匹配支持平台的 Cookie，不读取其它网站数据\n"
            "• 全部在本机处理，不会上传到任何服务器\n"
            "• 只读取副本，不会修改浏览器\n\n"
            "是否允许导入？之后不会再询问。"
        )
        msg.setWordWrap(True)
        v.addWidget(msg)

        row = QHBoxLayout()
        b_allow = QPushButton("允许并导入"); b_allow.setObjectName("primary")
        b_skip = QPushButton("暂不导入"); b_skip.setObjectName("ghost")
        row.addStretch(1); row.addWidget(b_skip); row.addWidget(b_allow)
        v.addLayout(row)

        def finish(allowed: bool):
            if allowed:
                try:
                    imported = cookie_import.import_all(browsers)
                    cfg = yaml.safe_load(Path(self.cfg_path).read_text(encoding="utf-8")) if Path(self.cfg_path).exists() else {}
                    cfg.setdefault("cookies", {})
                    # 合并：浏览器导出的作为基础，用户已手工配置的优先保留
                    for plat, header in imported.items():
                        if not cfg["cookies"].get(plat):
                            cfg["cookies"][plat] = header
                    Path(self.cfg_path).write_text(
                        yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
                    self.cfg = cfg
                    self._refresh_status()
                    QMessageBox.information(dlg, "导入完成",
                                            f"已从浏览器导入 {len(imported)} 个平台的登录 Cookie。")
                except Exception as exc:
                    QMessageBox.warning(dlg, "导入失败", f"读取浏览器 Cookie 失败：{exc}\n可稍后在配置文件中手工填写。")
            marker.write_text("done", encoding="utf-8")
            dlg.accept()

        b_allow.clicked.connect(lambda: finish(True))
        b_skip.clicked.connect(lambda: finish(False))
        dlg.exec()

    def _choose_config(self):
        p, _ = QFileDialog.getOpenFileName(self, "选择配置文件", self.cfg_path, "YAML (*.yaml *.yml)")
        if p:
            self.cfg_path = p
            self.cfg = load_cfg(p)
            self.cfg_label.setText(p)
            self._refresh_status()

    def _choose_outdir(self):
        p = QFileDialog.getExistingDirectory(self, "选择输出目录", self.outdir)
        if p:
            self.outdir = p
            self.out_label.setText(p)

    def _busy(self, busy: bool):
        self.b_download.setEnabled(not busy)
        for b in self.findChildren(QPushButton):
            if b.text() == "解析直链":
                b.setEnabled(not busy)
        self.progress.setVisible(busy)

    def _start(self, worker: QObject, finished_cb):
        self._thread = WorkerThread(worker)
        worker.done.connect(lambda r: (self._busy(False), finished_cb(r)))
        if hasattr(worker, "error"):
            worker.error.connect(lambda m: (self._busy(False), QMessageBox.warning(self, "错误", m)))
        if hasattr(worker, "progress"):
            worker.progress.connect(self._on_progress)
        self._thread.started.connect(lambda: (self._busy(True), self.status.setText("处理中...")))
        self._thread.finished.connect(lambda: setattr(self, "_thread", None))
        self._thread.start()

    def _on_progress(self, cur, total, msg):
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(cur)
        self.status.setText(msg)

    def _do_resolve(self):
        text = self.input.toPlainText().strip()
        if not text:
            QMessageBox.information(self, "提示", "请输入链接")
            return
        self._start(ResolveWorker(text, self.cfg, enrich=self.chk_enrich.isChecked(), text_mode=self.chk_text.isChecked()), self._show_results)

    def _show_results(self, items):
        self.empty_hint.setVisible(not items)
        self.table.setRowCount(0)
        for url, result in items:
            r = self.table.rowCount()
            self.table.insertRow(r)
            if isinstance(result, ResolveError):
                vals = [("失败", False), ("-", False), ("-", False), ("-", False), ("-", False), (f"{result.reason}: {result.message}", False)]
            else:
                size = f"{result.size / 1024 / 1024:.1f} MB" if result.size else "-"
                pt = (result.extra or {}).get("page_text") or {}
                text_col = f"{pt.get('char_count', 0)} 字" if pt.get("text") else "-"
                n_extra = len((result.extra or {}).get("extra_files") or [])
                info = result.direct_url or "-"
                if n_extra:
                    info = f"+通爬 {n_extra} 个  ·  {info}"
                vals = [("成功", True), (result.type, True), (result.filename, True),
                        (size, True), (text_col, True), (info, True)]
            for c, (val, ok) in enumerate(vals):
                self.table.setItem(r, c, _badge(val, ok) if c == 0 else QTableWidgetItem(str(val)))
            # 保存结果对象供双击查看页面文本
            self.table.item(r, 0).setData(Qt.UserRole, result)
            if not isinstance(result, ResolveError):
                self._record_history(url, result)
        self.status.setText(f"解析完成 · {len(items)} 条")

    def _show_page_text(self, index):
        """双击结果行 → 查看/保存该 URL 提取到的页面文本。"""
        row = index.row()
        item = self.table.item(row, 0)
        result = item.data(Qt.UserRole) if item else None
        pt = (getattr(result, "extra", {}) or {}).get("page_text") if result else None
        if not pt or not pt.get("text"):
            QMessageBox.information(self, "提示", "该行没有页面文本。请先勾选「提取页面文本」再解析。")
            return

        from PySide6.QtWidgets import QDialog, QTextEdit, QVBoxLayout, QHBoxLayout, QPushButton
        dlg = QDialog(self)
        dlg.setWindowTitle(f"页面文本 · {pt.get('char_count', 0)} 字")
        dlg.resize(760, 620)
        v = QVBoxLayout(dlg)
        info = QLabel(f"来源：{pt.get('url', '')}   标题：{pt.get('title', '')}")
        info.setObjectName("hint")
        v.addWidget(info)
        view = QTextEdit()
        view.setReadOnly(True)
        view.setPlainText(pt["text"])
        view.setObjectName("input")
        v.addWidget(view)

        def save():
            p, _ = QFileDialog.getSaveFileName(dlg, "保存文本",
                                                str(Path(self.outdir) / "page_text.txt"),
                                                "文本 (*.txt *.md)")
            if p:
                Path(p).write_text(pt["text"], encoding="utf-8")
                QMessageBox.information(dlg, "已保存", p)

        h = QHBoxLayout()
        b_save = QPushButton("保存为文件"); b_save.setObjectName("primary"); b_save.clicked.connect(save)
        b_close = QPushButton("关闭"); b_close.setObjectName("ghost"); b_close.clicked.connect(dlg.accept)
        h.addWidget(b_save); h.addStretch(1); h.addWidget(b_close)
        v.addLayout(h)
        dlg.exec()

    def _do_download(self):
        text = self.input.toPlainText().strip()
        if not text:
            QMessageBox.information(self, "提示", "请输入链接")
            return
        Path(self.outdir).mkdir(parents=True, exist_ok=True)
        self._start(DownloadWorker(text, self.cfg, self.outdir, enrich=self.chk_enrich.isChecked(), text_mode=self.chk_text.isChecked()), self._show_downloads)

    def _show_downloads(self, results):
        self.empty_hint.setVisible(not results)
        self.table.setRowCount(0)
        for x in results:
            r = self.table.rowCount()
            self.table.insertRow(r)
            ok = x["ok"]
            self.table.setItem(r, 0, _badge("成功" if ok else "失败", ok))
            self.table.setItem(r, 1, QTableWidgetItem("download"))
            self.table.setItem(r, 2, QTableWidgetItem("-"))
            self.table.setItem(r, 3, QTableWidgetItem("-"))
            self.table.setItem(r, 4, QTableWidgetItem("-"))
            self.table.setItem(r, 5, QTableWidgetItem(x["msg"]))
        n_ok = sum(1 for x in results if x["ok"])
        self.status.setText(f"下载完成 · 成功 {n_ok} / {len(results)}")


def main():
    app = QApplication(sys.argv)
    app.setFont(QFont("Microsoft YaHei", 9))
    win = MainWindow()
    win.show()
    win._check_first_run()  # 首次启动：显式授权后才读浏览器 cookie
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
