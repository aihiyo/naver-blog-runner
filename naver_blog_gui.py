#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
네이버 블로그 러너 — Windows용 GUI (Python 표준 라이브러리 tkinter/ttk 만 사용)

- 실행: start_gui.bat 더블클릭 (또는 pythonw naver_blog_gui.pyw)
- 기능
  · 상단 바: 전체 시작 / 전체 중지 / 새 원고 받기 (git pull) / 🛍️ 브랜드 커넥트 동기화 / 테마 전환
  · 전체 시작 때 브랜드 커넥트 동기화(brand_connect.py)를 백그라운드로 한 번 자동 실행
    (실패해도 러너 시작·원고 작성은 그대로 계속)
  · 계정 카드 (moonikotin 9222 · gkwlgh20 9224): 크롬 CDP 상태, 러너 상태, 대기 원고 수,
    [크롬 열기] / [러너 시작·중지]
  · 탭: 대기 원고(jobs/pending) · 최근 완료(jobs/done) · 실패(jobs/failed) — 파일명·계정·제목·모드·상태·시각
  · 🎬 유튜브 탭: youtube-uploader 폴더(../youtube-uploader 자동 탐색 또는 [폴더 선택] → gui_config.json 저장),
    크롬 CDP 9226 상태, 대기/완료/실패 건수, 최근 결과, [유튜브 크롬 열기] · [로그인/채널 확인 --check] ·
    [유튜브 업로드 실행(git pull → youtube_runner.py)] · [실행 중지] · [새로고침] · [폴더 열기],
    대기 작업(jobs/pending) · 최근 결과(jobs/results) 목록. 블로그 러너(9222·9224)와는 완전히 별개다.
  · 실시간 로그: python -u (버퍼링 없음) 로 받은 러너 출력을 한 줄씩 즉시 표시,
    전체 / moonikotin / gkwlgh20 / 유튜브 / 시스템 필터, 자동 스크롤 토글, 로그 지우기
  · 창을 닫으면 실행 중인 러너 subprocess 를 확인 후 정리 (크롬은 로그인 유지 위해 그대로 둠)
"""

from __future__ import annotations

import ctypes
import os
import queue
import sys
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox, ttk

import gui_core

APP_TITLE = "네이버 블로그 러너"

THEMES = {
    "dark": {
        "bg": "#0b1120",
        "surface": "#111827",
        "surface2": "#1f2937",
        "surface3": "#2b3a52",
        "border": "#334155",
        "text": "#f1f5f9",
        "muted": "#94a3b8",
        "accent": "#3b82f6",
        "accent_hover": "#2563eb",
        "accent_text": "#ffffff",
        "danger_btn": "#ef4444",
        "danger_btn_hover": "#dc2626",
        "danger_btn_text": "#ffffff",
        "success": "#34d399",
        "warn": "#fbbf24",
        "danger": "#f87171",
        "btn": "#334155",
        "btn_hover": "#475569",
        "btn_disabled": "#1f2937",
        "log_bg": "#0a101d",
        "log_text": "#e2e8f0",
        "log_sys": "#93c5fd",
        "log_warn": "#fcd34d",
        "log_err": "#fca5a5",
        "log_debug": "#94a3b8",
        "muted_dot": "#475569",
        "select": "#1d4ed8",
    },
    "light": {
        "bg": "#eef2f7",
        "surface": "#ffffff",
        "surface2": "#f1f5f9",
        "surface3": "#e2e8f0",
        "border": "#cbd5e1",
        "text": "#0f172a",
        "muted": "#64748b",
        "accent": "#2563eb",
        "accent_hover": "#1d4ed8",
        "accent_text": "#ffffff",
        "danger_btn": "#dc2626",
        "danger_btn_hover": "#b91c1c",
        "danger_btn_text": "#ffffff",
        "success": "#059669",
        "warn": "#b45309",
        "danger": "#dc2626",
        "btn": "#e2e8f0",
        "btn_hover": "#cbd5e1",
        "btn_disabled": "#f1f5f9",
        "log_bg": "#f8fafc",
        "log_text": "#1e293b",
        "log_sys": "#1d4ed8",
        "log_warn": "#b45309",
        "log_err": "#b91c1c",
        "log_debug": "#64748b",
        "muted_dot": "#94a3b8",
        "select": "#bfdbfe",
    },
}

RUNNER_STATE_TEXT = {
    "stopped": "중지됨",
    "starting": "시작 중...",
    "running": "실행 중",
    "stopping": "중지 중...",
    "login_required": "login_required — 로그인 필요",
    "error": "오류 — 로그 확인",
}


class RunnerGuiApp:
    POLL_MS = 80
    CDP_POLL_SECONDS = 2.0
    JOBS_POLL_MS = 4000
    CHROME_WAIT_SECONDS = 20.0
    MAX_VISIBLE_LINES = 3000
    MAX_RENDER_LINES = 1500

    def __init__(self, tk_root=None, root_dir=None, start_workers: bool = True):
        self.root_dir = Path(root_dir).resolve() if root_dir else gui_core.ROOT
        self.cfg = gui_core.load_config(self.root_dir)
        self.accounts = list(gui_core.DEFAULT_ACCOUNTS)
        self.ports = gui_core.account_ports(self.cfg, self.accounts)
        # 유튜브 업로더(youtube-uploader) — 블로그 러너와 별개 폴더·크롬(CDP 9226)
        self.gui_cfg = gui_core.load_gui_config(self.root_dir)
        self.yt_dir, self.yt_source = gui_core.detect_youtube_dir(self.root_dir, self.gui_cfg)
        self.yt_cfg = gui_core.read_youtube_config(self.yt_dir)
        self.yt_port = gui_core.youtube_port(self.yt_dir, self.yt_cfg)
        self._yt_exists = gui_core.is_youtube_dir(self.yt_dir)
        self._yt_cdp = None
        self._yt_signature = None
        self._yt_stop_requested = False
        self.yt_view = None
        self.yt_tabs: dict = {}
        self.yt_trees: list = []
        self.theme_name = "dark"
        self.colors = dict(THEMES[self.theme_name])

        self.events: queue.Queue = queue.Queue()
        self.log_buffer = gui_core.LogBuffer(maxlen=5000)
        self.log_filter = gui_core.SOURCE_ALL
        self._visible_log_lines = 0
        self._theme_bindings: list = []
        self._cdp_state = {a: None for a in self.accounts}
        self._runner_state = {a: "stopped" for a in self.accounts}
        self._pending_counts = {a: 0 for a in self.accounts}
        self._done_counts = {a: 0 for a in self.accounts}
        self._oneshot_busy: set = set()
        self._batch_busy = False
        self._closing = False
        self._job_signature = None
        self.jobs_view = None
        self._pump_after_id = None
        self._jobs_after_id = None
        self._workers_stop = threading.Event()
        self._chrome_popen = None  # 테스트에서 교체 가능
        self.cards: dict = {}

        self.mgr = gui_core.ProcessManager(self.root_dir, self._emit, python_exe=sys.executable)

        self.tk_root = tk_root if tk_root is not None else tk.Tk()
        self._init_fonts()
        self.style = ttk.Style(self.tk_root)
        self._build_ui()
        self._apply_theme()
        self._bind_events()
        self._update_top_buttons()
        self._update_all_cards()
        self.refresh_jobs(force=True)
        self.refresh_youtube(force=True)
        self._system_log("네이버 블로그 러너 GUI 시작 — [전체 시작]으로 크롬·러너를 켤 수 있습니다.")

        if start_workers:
            self._start_background_workers()
        self._schedule_timers()

    # ------------------------------------------------------------ 글꼴 / 테마

    def _init_fonts(self) -> None:
        try:
            families = set(tkfont.families(self.tk_root))
        except Exception:
            families = set()

        def pick(candidates):
            for name in candidates:
                if name in families:
                    return name
            return None

        ui_family = pick([
            "Malgun Gothic", "맑은 고딕", "Noto Sans CJK KR", "Noto Sans KR",
            "Apple SD Gothic Neo", "Segoe UI", "Arial",
        ])
        mono_family = pick(["D2Coding", "JetBrains Mono", "Consolas", "Courier New", "DejaVu Sans Mono"])
        self._ui_family = ui_family
        self._mono_family = mono_family

        def make(size, weight=None, mono=False):
            kw = {"size": size}
            if weight:
                kw["weight"] = weight
            fam = mono_family if mono else ui_family
            if fam:
                kw["family"] = fam
            return tkfont.Font(**kw)

        self.font_title = make(17, "bold")
        self.font_card = make(14, "bold")
        self.font_section = make(11, "bold")
        self.font_section_small = make(9, "bold")
        self.font_body = make(10)
        self.font_small = make(9)
        self.font_button = make(10, "bold")
        self.font_log = make(9, mono=True)

    def _bind(self, widget, **options):
        """위젯 색을 팔레트 키로 묶어 둔다 → 테마를 바꿀 때 한 번에 다시 칠한다."""
        self._theme_bindings.append((widget, options))
        self._apply_bindings(widget, options)
        return widget

    def _apply_bindings(self, widget, options) -> None:
        resolved = {opt: self.colors[key] for opt, key in options.items()}
        if resolved:
            widget.configure(**resolved)

    def _apply_theme(self) -> None:
        c = self.colors
        self.tk_root.configure(bg=c["bg"])
        for widget, options in self._theme_bindings:
            self._apply_bindings(widget, options)
        self._configure_styles()
        self._configure_log_tags()
        self._configure_tree_tags()
        self.theme_btn.configure(text="밝게 보기" if self.theme_name == "dark" else "어둡게 보기")
        self._update_all_cards()
        self._update_youtube_ui()
        self._rerender_log()

    def toggle_theme(self) -> None:
        self.theme_name = "light" if self.theme_name == "dark" else "dark"
        self.colors = dict(THEMES[self.theme_name])
        self._apply_theme()

    def _configure_styles(self) -> None:
        c = self.colors
        style = self.style
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(".", font=self.font_body)
        style.configure(
            "Card.TButton", background=c["btn"], foreground=c["text"], font=self.font_button,
            padding=(12, 6), borderwidth=0, relief="flat", focusthickness=0,
        )
        style.map(
            "Card.TButton",
            background=[("disabled", c["btn_disabled"]), ("active", c["btn_hover"])],
            foreground=[("disabled", c["muted"])],
        )
        style.configure(
            "Accent.TButton", background=c["accent"], foreground=c["accent_text"], font=self.font_button,
            padding=(14, 7), borderwidth=0, relief="flat", focusthickness=0,
        )
        style.map(
            "Accent.TButton",
            background=[("disabled", c["btn_disabled"]), ("active", c["accent_hover"])],
            foreground=[("disabled", c["muted"])],
        )
        style.configure(
            "Danger.TButton", background=c["danger_btn"], foreground=c["danger_btn_text"], font=self.font_button,
            padding=(14, 7), borderwidth=0, relief="flat", focusthickness=0,
        )
        style.map(
            "Danger.TButton",
            background=[("disabled", c["btn_disabled"]), ("active", c["danger_btn_hover"])],
            foreground=[("disabled", c["muted"])],
        )
        style.configure(
            "Filter.TButton", background=c["surface2"], foreground=c["muted"], font=self.font_small,
            padding=(10, 4), borderwidth=0, relief="flat", focusthickness=0,
        )
        style.map(
            "Filter.TButton",
            background=[("active", c["surface3"])],
            foreground=[("active", c["text"])],
        )
        style.configure(
            "FilterOn.TButton", background=c["accent"], foreground=c["accent_text"], font=self.font_section_small,
            padding=(10, 4), borderwidth=0, relief="flat", focusthickness=0,
        )
        style.map("FilterOn.TButton", background=[("active", c["accent_hover"])])
        style.configure(
            "Vertical.TScrollbar",
            background=c["border"], troughcolor=c["surface2"], bordercolor=c["surface2"],
            arrowcolor=c["muted"], darkcolor=c["border"], lightcolor=c["border"], relief="flat",
        )
        style.configure(
            "TNotebook", background=c["surface"], borderwidth=0, tabmargins=(2, 4, 2, 0),
        )
        style.configure(
            "TNotebook.Tab", background=c["surface2"], foreground=c["muted"],
            padding=(14, 6), font=self.font_section, borderwidth=0,
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", c["surface"]), ("active", c["surface3"])],
            foreground=[("selected", c["text"]), ("active", c["text"])],
        )
        style.configure(
            "Treeview", background=c["surface"], fieldbackground=c["surface"], foreground=c["text"],
            font=self.font_body, rowheight=28, borderwidth=0, relief="flat",
        )
        style.configure(
            "Treeview.Heading", background=c["surface2"], foreground=c["muted"],
            font=self.font_section_small, relief="flat", padding=(8, 6), borderwidth=0,
        )
        style.map("Treeview.Heading", background=[("active", c["surface3"])])
        style.map(
            "Treeview",
            background=[("selected", c["select"])],
            foreground=[("selected", c["text"])],
        )
        style.configure(
            "TCheckbutton", background=c["surface"], foreground=c["muted"],
            font=self.font_small, focuscolor=c["surface"],
        )
        style.map(
            "TCheckbutton",
            background=[("active", c["surface"])],
            foreground=[("active", c["text"])],
        )

    def _configure_log_tags(self) -> None:
        c = self.colors
        self.log_text.tag_configure("info", foreground=c["log_text"])
        self.log_text.tag_configure("sys", foreground=c["log_sys"])
        self.log_text.tag_configure("warn", foreground=c["log_warn"])
        self.log_text.tag_configure("err", foreground=c["log_err"])
        self.log_text.tag_configure("debug", foreground=c["log_debug"])

    def _configure_tree_tags(self) -> None:
        c = self.colors
        tag_colors = {
            "pending": c["text"],
            "done": c["text"],
            "drafted": c["success"],
            "published": c["success"],
            "uploaded": c["success"],
            "failed": c["danger"],
            "login_required": c["warn"],
            "aborted_channel": c["warn"],
            "error": c["danger"],
            "empty": c["muted"],
        }
        trees = [info["tree"] for info in self.jobs_tabs.values()]
        trees.extend(self.yt_trees or [])
        for tree in trees:
            for key, color in tag_colors.items():
                tree.tag_configure(key, foreground=color)

    # ------------------------------------------------------------ UI 구성

    def _card(self, parent):
        outer = tk.Frame(parent, highlightthickness=1, bd=0)
        self._bind(outer, bg="surface", highlightbackground="border", highlightcolor="border")
        return outer

    def _build_ui(self) -> None:
        self.tk_root.title(APP_TITLE)
        try:
            screen_w = int(self.tk_root.winfo_screenwidth())
            screen_h = int(self.tk_root.winfo_screenheight())
            width = max(920, min(1180, screen_w - 80))
            height = max(620, min(840, screen_h - 110))
            x = max(0, (screen_w - width) // 2)
            y = max(0, (screen_h - height) // 2)
            self.tk_root.geometry(f"{width}x{height}+{x}+{y}")
            self.tk_root.minsize(min(960, width), min(640, height))
        except Exception:
            self.tk_root.geometry("1180x840")
            self.tk_root.minsize(980, 720)

        self.container = tk.Frame(self.tk_root)
        self.container.pack(fill="both", expand=True, padx=16, pady=14)
        self._bind(self.container, bg="bg")
        self.container.columnconfigure(0, weight=1)
        self.container.rowconfigure(0, weight=0)
        self.container.rowconfigure(1, weight=0)
        self.container.rowconfigure(2, weight=3)
        self.container.rowconfigure(3, weight=4)

        self._build_header()
        self._build_cards()
        self._build_jobs()
        self._build_log()

    def _build_header(self) -> None:
        header = self._card(self.container)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        header.columnconfigure(0, weight=1)

        left = tk.Frame(header)
        left.grid(row=0, column=0, sticky="w", padx=18, pady=12)
        self._bind(left, bg="surface")
        title = tk.Label(left, text=APP_TITLE, font=self.font_title, anchor="w")
        title.pack(anchor="w")
        self._bind(title, bg="surface", fg="text")
        subtitle = tk.Label(
            left,
            text="moonikotin · gkwlgh20 · 🎬 유튜브 9226  ·  실시간 로그 · 원고 대기열 · 크롬 CDP 상태",
            font=self.font_small, anchor="w",
        )
        subtitle.pack(anchor="w", pady=(2, 0))
        self._bind(subtitle, bg="surface", fg="muted")

        btns = tk.Frame(header)
        btns.grid(row=0, column=1, sticky="e", padx=14, pady=12)
        self._bind(btns, bg="surface")
        self.top_start_btn = ttk.Button(btns, text="▶  전체 시작", command=self.start_all, style="Accent.TButton")
        self.top_stop_btn = ttk.Button(btns, text="■  전체 중지", command=self.stop_all, style="Danger.TButton")
        self.top_git_btn = ttk.Button(btns, text="↓ 새 원고 받기 (git pull)", command=self.do_git_pull, style="Card.TButton")
        self.top_brand_btn = ttk.Button(btns, text="🛍️ 브랜드 커넥트 동기화", command=self.do_brand_connect, style="Card.TButton")
        self.theme_btn = ttk.Button(btns, text="밝게 보기", command=self.toggle_theme, style="Card.TButton")
        for btn in (self.top_start_btn, self.top_stop_btn, self.top_git_btn, self.top_brand_btn, self.theme_btn):
            btn.pack(side="left", padx=4)

    def _build_cards(self) -> None:
        row = tk.Frame(self.container)
        row.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        self._bind(row, bg="bg")
        count = len(self.accounts)
        for idx, acct in enumerate(self.accounts):
            row.columnconfigure(idx, weight=1)
            card = self._card(row)
            if idx == 0:
                padx = (0, 6) if count > 1 else 0
            elif idx == count - 1:
                padx = (6, 0)
            else:
                padx = (6, 6)
            card.grid(row=0, column=idx, sticky="nsew", padx=padx)
            self._build_account_card(card, acct)

    def _build_account_card(self, card, account: str) -> None:
        inner = tk.Frame(card)
        inner.pack(fill="both", expand=True, padx=16, pady=12)
        self._bind(inner, bg="surface")
        inner.columnconfigure(2, weight=1)

        name = tk.Label(inner, text=account, font=self.font_card, anchor="w")
        name.grid(row=0, column=0, columnspan=2, sticky="w")
        self._bind(name, bg="surface", fg="text")
        pill = tk.Label(inner, text=f"CDP {self.ports[account]}", font=self.font_small, padx=8, pady=2)
        pill.grid(row=0, column=2, sticky="e")
        self._bind(pill, bg="surface2", fg="muted")

        def status_row(row_idx, label):
            lab = tk.Label(inner, text=label, font=self.font_small, anchor="w")
            lab.grid(row=row_idx, column=0, sticky="w", pady=(8, 0))
            self._bind(lab, bg="surface", fg="muted")
            dot = tk.Label(inner, text="●", font=self.font_small, anchor="w")
            dot.grid(row=row_idx, column=1, sticky="w", padx=(4, 4), pady=(8, 0))
            self._bind(dot, bg="surface", fg="muted")
            txt = tk.Label(inner, text="확인 중...", font=self.font_body, anchor="w")
            txt.grid(row=row_idx, column=2, sticky="w", pady=(8, 0))
            self._bind(txt, bg="surface", fg="text")
            return dot, txt

        chrome_dot, chrome_text = status_row(1, "크롬 CDP")
        runner_dot, runner_text = status_row(2, "러너")

        jobs_lab = tk.Label(inner, text="원고", font=self.font_small, anchor="w")
        jobs_lab.grid(row=3, column=0, sticky="w", pady=(8, 0))
        self._bind(jobs_lab, bg="surface", fg="muted")
        jobs_text = tk.Label(inner, text="대기 원고 0건 · 최근 완료 0건", font=self.font_small, anchor="w")
        jobs_text.grid(row=3, column=1, columnspan=2, sticky="w", pady=(8, 0))
        self._bind(jobs_text, bg="surface", fg="muted")

        btns = tk.Frame(inner)
        btns.grid(row=4, column=0, columnspan=3, sticky="w", pady=(12, 0))
        self._bind(btns, bg="surface")
        chrome_btn = ttk.Button(
            btns, text="크롬 열기", width=12,
            command=lambda a=account: self.open_chrome_for(a), style="Card.TButton",
        )
        runner_btn = ttk.Button(
            btns, text="러너 시작", width=12,
            command=lambda a=account: self.toggle_runner(a), style="Accent.TButton",
        )
        chrome_btn.pack(side="left")
        runner_btn.pack(side="left", padx=(8, 0))

        self.cards[account] = {
            "chrome_dot": chrome_dot,
            "chrome_text": chrome_text,
            "runner_dot": runner_dot,
            "runner_text": runner_text,
            "jobs_text": jobs_text,
            "chrome_btn": chrome_btn,
            "runner_btn": runner_btn,
        }

    def _setup_job_tree(self, tree) -> None:
        columns = [
            ("filename", "파일명", 240, "w"),
            ("account", "계정", 92, "center"),
            ("title", "제목", 420, "w"),
            ("mode", "모드", 70, "center"),
            ("status", "상태", 130, "center"),
            ("time", "시각", 98, "center"),
        ]
        for col, text, width, anchor in columns:
            tree.heading(col, text=text, anchor=anchor)
            tree.column(col, width=width, minwidth=50, anchor=anchor, stretch=(col == "title"))

    def _build_jobs(self) -> None:
        card = self._card(self.container)
        card.grid(row=2, column=0, sticky="nsew", pady=(0, 12))
        card.rowconfigure(0, weight=1)
        card.columnconfigure(0, weight=1)

        self.notebook = ttk.Notebook(card)
        self.notebook.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
        self.jobs_tabs: dict = {}
        specs = (
            ("pending", "대기 원고", "대기 중인 원고가 없습니다."),
            ("done", "최근 완료", "완료된 원고가 아직 없습니다."),
            ("failed", "실패", "실패한 원고가 없습니다."),
        )
        for kind, label, empty_msg in specs:
            tab = tk.Frame(self.notebook)
            self._bind(tab, bg="surface")
            tab.columnconfigure(0, weight=1)
            tab.rowconfigure(1, weight=1)

            bar = tk.Frame(tab)
            bar.grid(row=0, column=0, columnspan=2, sticky="ew", padx=6, pady=(8, 6))
            self._bind(bar, bg="surface")
            count_lbl = tk.Label(bar, text="0건", font=self.font_small, anchor="w")
            count_lbl.pack(side="left")
            self._bind(count_lbl, bg="surface", fg="muted")
            refresh_btn = ttk.Button(
                bar, text="새로고침", command=lambda: self.refresh_jobs(force=True), style="Filter.TButton",
            )
            refresh_btn.pack(side="right")

            tree = ttk.Treeview(
                tab, columns=("filename", "account", "title", "mode", "status", "time"),
                show="headings", selectmode="browse", height=6,
            )
            self._setup_job_tree(tree)
            tree.grid(row=1, column=0, sticky="nsew", padx=(6, 0), pady=(0, 8))
            scrollbar = ttk.Scrollbar(tab, orient="vertical", command=tree.yview)
            tree.configure(yscrollcommand=scrollbar.set)
            scrollbar.grid(row=1, column=1, sticky="ns", padx=(0, 6), pady=(0, 8))

            self.notebook.add(tab, text=f"  {label} (0)  ")
            self.jobs_tabs[kind] = {
                "tab": tab,
                "tree": tree,
                "label": label,
                "count": count_lbl,
                "empty": empty_msg,
            }
        self.pending_tree = self.jobs_tabs["pending"]["tree"]
        self.done_tree = self.jobs_tabs["done"]["tree"]
        self.failed_tree = self.jobs_tabs["failed"]["tree"]
        self._build_youtube_tab(self.notebook)

    # ------------------------------------------------------------ 🎬 유튜브 탭

    def _build_youtube_tab(self, notebook) -> None:
        """youtube-uploader(CDP 9226) 제어·모니터링 탭. 폴더가 없어도 절대 죽지 않고 안내만 보여준다."""
        tab = tk.Frame(notebook)
        self._bind(tab, bg="surface")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(4, weight=1)
        self.yt_tab = tab

        # 0) 폴더 경로 + [폴더 선택] / [📂 폴더 열기]
        path_bar = tk.Frame(tab)
        path_bar.grid(row=0, column=0, sticky="ew", padx=6, pady=(8, 2))
        self._bind(path_bar, bg="surface")
        folder_lab = tk.Label(path_bar, text="유튜브 폴더", font=self.font_small, anchor="w")
        self._bind(folder_lab, bg="surface", fg="muted")
        self.yt_path_label = tk.Label(path_bar, text=str(self.yt_dir), font=self.font_small, anchor="w")
        self._bind(self.yt_path_label, bg="surface", fg="text")
        self.yt_open_btn = ttk.Button(
            path_bar, text="📂 폴더 열기", command=self.do_yt_open_folder, style="Filter.TButton",
        )
        self.yt_pick_btn = ttk.Button(
            path_bar, text="폴더 선택", command=self.do_yt_pick_folder, style="Filter.TButton",
        )
        # 버튼을 먼저 자리에 잡아 두어 긴 경로 때문에 버튼이 밀리지 않게 한다
        self.yt_open_btn.pack(side="right")
        self.yt_pick_btn.pack(side="right", padx=(0, 6))
        folder_lab.pack(side="left")
        self.yt_path_label.pack(side="left", padx=(8, 8))

        # 1) 상태: 크롬 CDP 9226 + 대기/완료/실패 건수
        status_bar = tk.Frame(tab)
        status_bar.grid(row=1, column=0, sticky="ew", padx=6, pady=(2, 2))
        self._bind(status_bar, bg="surface")
        cdp_lab = tk.Label(status_bar, text="크롬 CDP", font=self.font_small, anchor="w")
        cdp_lab.pack(side="left")
        self._bind(cdp_lab, bg="surface", fg="muted")
        self.yt_cdp_dot = tk.Label(status_bar, text="●", font=self.font_small, anchor="w")
        self.yt_cdp_dot.pack(side="left", padx=(6, 4))
        self._bind(self.yt_cdp_dot, bg="surface", fg="muted")
        self.yt_cdp_text = tk.Label(status_bar, text="확인 중...", font=self.font_small, anchor="w")
        self.yt_cdp_text.pack(side="left")
        self._bind(self.yt_cdp_text, bg="surface", fg="text")
        self.yt_counts_label = tk.Label(
            status_bar, text="대기 0건 · 완료 0건 · 실패 0건", font=self.font_small, anchor="w",
        )
        self.yt_counts_label.pack(side="left", padx=(16, 0))
        self._bind(self.yt_counts_label, bg="surface", fg="muted")

        # 2) 최근 결과 / 안내 문구
        info_bar = tk.Frame(tab)
        info_bar.grid(row=2, column=0, sticky="ew", padx=6, pady=(2, 2))
        self._bind(info_bar, bg="surface")
        self.yt_info_label = tk.Label(
            info_bar, text="최근 결과: —", font=self.font_small, anchor="w", justify="left",
        )
        self.yt_info_label.pack(side="left")
        self._bind(self.yt_info_label, bg="surface", fg="muted")

        # 3) 원클릭 버튼
        act = tk.Frame(tab)
        act.grid(row=3, column=0, sticky="ew", padx=6, pady=(4, 6))
        self._bind(act, bg="surface")
        self.yt_chrome_btn = ttk.Button(
            act, text=f"▶ 유튜브 크롬 열기 ({self.yt_port})", command=self.do_yt_open_chrome, style="Accent.TButton",
        )
        self.yt_check_btn = ttk.Button(
            act, text="🔍 로그인/채널 확인", command=self.do_yt_check, style="Card.TButton",
        )
        self.yt_upload_btn = ttk.Button(
            act, text="⬆ 유튜브 업로드 실행", command=self.do_yt_upload, style="Card.TButton",
        )
        self.yt_stop_btn = ttk.Button(
            act, text="■ 실행 중지", command=self.do_yt_stop, style="Danger.TButton",
        )
        self.yt_refresh_btn = ttk.Button(
            act, text="↻ 새로고침", command=self.do_yt_refresh, style="Filter.TButton",
        )
        for btn in (
            self.yt_chrome_btn, self.yt_check_btn, self.yt_upload_btn, self.yt_stop_btn, self.yt_refresh_btn,
        ):
            btn.pack(side="left", padx=(0, 6))

        # 4) 대기 작업 · 최근 결과 (내부 탭)
        self.yt_notebook = ttk.Notebook(tab)
        self.yt_notebook.grid(row=4, column=0, sticky="nsew", padx=6, pady=(0, 8))
        self.yt_tabs = {}
        self.yt_trees = []
        specs = (
            (
                "pending", "대기 작업", "대기 중인 유튜브 작업이 없습니다.",
                (
                    ("filename", "파일명", 250, "w", False),
                    ("title", "제목", 380, "w", True),
                    ("expected", "기대 채널", 130, "center", False),
                    ("visibility", "공개", 70, "center", False),
                    ("time", "등록", 90, "center", False),
                ),
            ),
            (
                "results", "최근 결과", "아직 유튜브 결과가 없습니다.",
                (
                    ("status", "상태", 120, "center", False),
                    ("channel", "채널", 130, "center", False),
                    ("title", "제목", 250, "w", True),
                    ("url", "결과 URL", 210, "w", False),
                    ("error", "오류 요약", 240, "w", True),
                    ("time", "시각", 90, "center", False),
                ),
            ),
        )
        for kind, label, empty_msg, columns in specs:
            sub = tk.Frame(self.yt_notebook)
            self._bind(sub, bg="surface")
            sub.columnconfigure(0, weight=1)
            sub.rowconfigure(1, weight=1)

            bar = tk.Frame(sub)
            bar.grid(row=0, column=0, columnspan=2, sticky="ew", padx=6, pady=(6, 4))
            self._bind(bar, bg="surface")
            count_lbl = tk.Label(bar, text="0건", font=self.font_small, anchor="w")
            count_lbl.pack(side="left")
            self._bind(count_lbl, bg="surface", fg="muted")
            refresh_btn = ttk.Button(
                bar, text="새로고침", command=self.do_yt_refresh, style="Filter.TButton",
            )
            refresh_btn.pack(side="right")

            col_ids = tuple(col[0] for col in columns)
            tree = ttk.Treeview(sub, columns=col_ids, show="headings", selectmode="browse", height=5)
            for col, text, width, anchor, stretch in columns:
                tree.heading(col, text=text, anchor=anchor)
                tree.column(col, width=width, minwidth=50, anchor=anchor, stretch=stretch)
            tree.grid(row=1, column=0, sticky="nsew", padx=(6, 0), pady=(0, 6))
            scrollbar = ttk.Scrollbar(sub, orient="vertical", command=tree.yview)
            tree.configure(yscrollcommand=scrollbar.set)
            scrollbar.grid(row=1, column=1, sticky="ns", padx=(0, 6), pady=(0, 6))

            self.yt_notebook.add(sub, text=f"  {label} (0)  ")
            self.yt_tabs[kind] = {
                "tab": sub,
                "tree": tree,
                "label": label,
                "count": count_lbl,
                "empty": empty_msg,
            }
            self.yt_trees.append(tree)
        self.yt_pending_tree = self.yt_tabs["pending"]["tree"]
        self.yt_results_tree = self.yt_tabs["results"]["tree"]
        notebook.add(tab, text=f"  {gui_core.YOUTUBE_TAB_LABEL}  ")

    def _build_log(self) -> None:
        card = self._card(self.container)
        card.grid(row=3, column=0, sticky="nsew")
        card.rowconfigure(1, weight=1)
        card.columnconfigure(0, weight=1)

        bar = tk.Frame(card)
        bar.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 6))
        self._bind(bar, bg="surface")

        title = tk.Label(bar, text="실시간 로그", font=self.font_section, anchor="w")
        title.pack(side="left")
        self._bind(title, bg="surface", fg="text")

        filters = tk.Frame(bar)
        filters.pack(side="left", padx=(16, 0))
        self._bind(filters, bg="surface")
        self.filter_buttons: dict = {}
        for src in [gui_core.SOURCE_ALL, *self.accounts, gui_core.SOURCE_YOUTUBE, gui_core.SOURCE_SYSTEM]:
            btn = ttk.Button(
                filters, text=src,
                command=lambda s=src: self._set_log_filter(s),
                style="FilterOn.TButton" if src == self.log_filter else "Filter.TButton",
            )
            btn.pack(side="left", padx=3)
            self.filter_buttons[src] = btn

        right = tk.Frame(bar)
        right.pack(side="right")
        self._bind(right, bg="surface")
        clear_btn = ttk.Button(right, text="로그 지우기", command=self.clear_log, style="Filter.TButton")
        clear_btn.pack(side="right", padx=(8, 0))
        self.autoscroll_var = tk.BooleanVar(value=True)
        autoscroll = ttk.Checkbutton(
            right, text="자동 스크롤", variable=self.autoscroll_var, command=self._on_autoscroll_toggle,
        )
        autoscroll.pack(side="right")

        text_frame = tk.Frame(card)
        text_frame.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))
        self._bind(text_frame, bg="surface")
        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)

        self.log_text = tk.Text(
            text_frame, wrap="word", relief="flat", bd=0, highlightthickness=0,
            font=self.font_log, padx=10, pady=8, state="disabled", spacing1=1, spacing3=1,
        )
        self.log_text.grid(row=0, column=0, sticky="nsew")
        self._bind(
            self.log_text,
            bg="log_bg", fg="log_text", insertbackground="log_text",
            selectbackground="accent", highlightbackground="border",
        )
        scrollbar = ttk.Scrollbar(text_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scrollbar.set)
        scrollbar.grid(row=0, column=1, sticky="ns")

    def _bind_events(self) -> None:
        try:
            self.tk_root.protocol("WM_DELETE_WINDOW", self.on_close)
        except Exception:
            pass

    # ------------------------------------------------------------ 이벤트(스레드 → 메인)

    def _emit(self, kind: str, **payload) -> None:
        self.events.put((kind, payload))

    def _start_background_workers(self) -> None:
        threading.Thread(target=self._cdp_worker, daemon=True).start()

    def _cdp_worker(self) -> None:
        while not self._workers_stop.is_set():
            status = {}
            for acct in self.accounts:
                if self._workers_stop.is_set():
                    return
                status[acct] = gui_core.check_cdp(self.ports[acct])
            self._emit("cdp", status=status)
            if self._yt_exists:
                self._emit("yt_cdp", up=gui_core.check_cdp(self.yt_port))
            if self._workers_stop.wait(self.CDP_POLL_SECONDS):
                return

    def _schedule_timers(self) -> None:
        self._pump_after_id = self.tk_root.after(self.POLL_MS, self._pump_events)
        self._jobs_after_id = self.tk_root.after(self.JOBS_POLL_MS, self._jobs_poll_tick)

    def _jobs_poll_tick(self) -> None:
        if self._closing:
            return
        try:
            self.refresh_jobs(force=False)
            self.refresh_youtube(force=False)
        except Exception:
            pass
        self._jobs_after_id = self.tk_root.after(self.JOBS_POLL_MS, self._jobs_poll_tick)

    def _pump_events(self) -> None:
        if self._closing:
            return
        need_scroll = False
        processed = 0
        while processed < 400:
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                break
            processed += 1
            try:
                if kind == "log":
                    source = payload.get("source", gui_core.SOURCE_SYSTEM)
                    rec = self._append_log(source, payload.get("text", ""))
                    need_scroll = True
                    if source == gui_core.SOURCE_YOUTUBE:
                        if rec is not None and "결과 저장" in rec.text:
                            self.refresh_youtube(force=True)
                    elif source != gui_core.SOURCE_SYSTEM and "결과 저장" in (rec.text if rec else ""):
                        self.refresh_jobs(force=True)
                elif kind == "status":
                    acct = payload.get("account")
                    state = payload.get("runner")
                    if acct in self._runner_state:
                        self._runner_state[acct] = state
                        self._update_card(acct)
                elif kind == "cdp":
                    status = payload.get("status") or {}
                    for acct, up in status.items():
                        if acct in self._cdp_state:
                            self._cdp_state[acct] = bool(up)
                    self._update_all_cards()
                elif kind == "yt_cdp":
                    up = payload.get("up")
                    self._yt_cdp = None if up is None else bool(up)
                    self._update_youtube_ui()
                elif kind == "oneshot":
                    key = payload.get("key")
                    running = bool(payload.get("running"))
                    rc = payload.get("rc")
                    if running:
                        self._oneshot_busy.add(key)
                    else:
                        self._oneshot_busy.discard(key)
                        if key == "yt_pull":
                            # git pull 이 끝나면(성공 여부와 무관하게) youtube_runner.py 업로드를 이어서 시작한다.
                            if rc not in (0, None):
                                self._system_log(
                                    f"유튜브 git pull 이 완료되지 않았습니다 (코드 {rc}) — 로컬 상태로 업로드를 계속합니다.",
                                    "WARN",
                                )
                            if not self._yt_stop_requested:
                                self._start_yt_upload_oneshot()
                    self._update_top_buttons()
                    if not running and key == "git_pull" and rc == 0:
                        self.refresh_jobs(force=True)
                        pending_n = len(self.jobs_view.pending) if self.jobs_view else 0
                        self._system_log(f"새 원고 받기 완료 — 대기 원고 {pending_n}건.")
                    if not running and key == "brand_connect":
                        if rc == 3:
                            self._system_log(
                                "브랜드 커넥트 동기화를 건너뛰었습니다 — 다른 러너가 원고를 쓰는 중입니다. "
                                "잠시 후 [🛍️ 브랜드 커넥트 동기화]로 다시 실행할 수 있습니다.", "WARN",
                            )
                        elif rc not in (0, None):
                            self._system_log(
                                "브랜드 커넥트 동기화가 완료되지 않았습니다(미로그인·네트워크 등 — 위 로그 확인). "
                                "블로그 러너는 그대로 계속 동작합니다.", "WARN",
                            )
                    if not running and key == "yt_upload":
                        self._on_yt_upload_finished(rc)
                    if not running and key == "yt_check":
                        self._on_yt_check_finished(rc)
                elif kind == "batch":
                    self._batch_busy = False
                    self._update_top_buttons()
            except Exception as exc:
                self._system_log(
                    f"이벤트 처리 오류: {type(exc).__name__}: {exc}", "ERROR",
                )
        if need_scroll and self.autoscroll_var.get():
            self.log_text.see("end")
        if not self._closing:
            self._pump_after_id = self.tk_root.after(self.POLL_MS, self._pump_events)

    # ------------------------------------------------------------ 로그

    def _matches_filter(self, source: str) -> bool:
        return self.log_filter == gui_core.SOURCE_ALL or source == self.log_filter

    def _record_tag(self, rec: gui_core.LogRecord) -> str:
        if rec.source == gui_core.SOURCE_SYSTEM:
            if rec.level == "ERROR":
                return "err"
            if rec.level == "WARN":
                return "warn"
            return "sys"
        return {"ERROR": "err", "WARN": "warn", "SYS": "sys", "DEBUG": "debug"}.get(rec.level, "info")

    def _insert_record(self, rec: gui_core.LogRecord) -> None:
        tag = self._record_tag(rec)
        self.log_text.configure(state="normal")
        self.log_text.insert("end", rec.text + "\n", (tag,))
        self.log_text.configure(state="disabled")
        self._visible_log_lines += 1
        if self._visible_log_lines > self.MAX_VISIBLE_LINES:
            excess = self._visible_log_lines - self.MAX_VISIBLE_LINES
            self.log_text.configure(state="normal")
            self.log_text.delete("1.0", f"{excess + 1}.0")
            self.log_text.configure(state="disabled")
            self._visible_log_lines = self.MAX_VISIBLE_LINES

    def _append_log(self, source: str, text: str):
        line = gui_core.strip_ansi(str(text or "")).rstrip("\r\n")
        rec = self.log_buffer.append(source, line)
        if self._matches_filter(source):
            self._insert_record(rec)
        return rec

    def _system_log(self, message: str, level: str = "SYS") -> None:
        rec = self._append_log(gui_core.SOURCE_SYSTEM, gui_core.system_line(message, level))
        if self.autoscroll_var.get():
            self.log_text.see("end")
        return rec

    def _rerender_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        records = self.log_buffer.filtered(self.log_filter)
        if len(records) > self.MAX_RENDER_LINES:
            records = records[-self.MAX_RENDER_LINES:]
        for rec in records:
            self.log_text.insert("end", rec.text + "\n", (self._record_tag(rec),))
        self.log_text.configure(state="disabled")
        self._visible_log_lines = len(records)
        if self.autoscroll_var.get():
            self.log_text.see("end")

    def _set_log_filter(self, source: str) -> None:
        if source == self.log_filter:
            return
        self.log_filter = source
        for src, btn in self.filter_buttons.items():
            btn.configure(style="FilterOn.TButton" if src == source else "Filter.TButton")
        self._rerender_log()

    def _on_autoscroll_toggle(self) -> None:
        if self.autoscroll_var.get():
            self.log_text.see("end")

    def clear_log(self) -> None:
        self.log_buffer.clear()
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")
        self._visible_log_lines = 0

    # ------------------------------------------------------------ 상태 표시

    def _update_card(self, account: str) -> None:
        widgets = self.cards.get(account)
        if not widgets:
            return
        c = self.colors
        cdp = self._cdp_state.get(account)
        if cdp is True:
            self._set_label(widgets["chrome_dot"], fg=c["success"])
            self._set_label(widgets["chrome_text"], text=f"실행 중 (CDP {self.ports[account]})", fg=c["text"])
        elif cdp is False:
            self._set_label(widgets["chrome_dot"], fg=c["muted_dot"])
            self._set_label(widgets["chrome_text"], text=f"미실행 (CDP {self.ports[account]})", fg=c["muted"])
        else:
            self._set_label(widgets["chrome_dot"], fg=c["warn"])
            self._set_label(widgets["chrome_text"], text=f"확인 중... (CDP {self.ports[account]})", fg=c["muted"])

        state = self._runner_state.get(account, "stopped")
        color_key = {
            "stopped": "muted_dot", "starting": "warn", "running": "success",
            "stopping": "warn", "login_required": "warn", "error": "danger",
        }.get(state, "muted_dot")
        fg_key = {
            "stopped": "muted", "starting": "warn", "running": "success",
            "stopping": "warn", "login_required": "warn", "error": "danger",
        }.get(state, "muted")
        self._set_label(widgets["runner_dot"], fg=c[color_key])
        self._set_label(widgets["runner_text"], text=RUNNER_STATE_TEXT.get(state, state), fg=c[fg_key])

        btn = widgets["runner_btn"]
        if state in ("running", "starting", "stopping"):
            btn.configure(text="러너 중지", style="Danger.TButton", state="disabled" if state == "stopping" else "normal")
        else:
            btn.configure(text="러너 시작", style="Accent.TButton", state="normal")

        pend = self._pending_counts.get(account, 0)
        done = self._done_counts.get(account, 0)
        self._set_label(widgets["jobs_text"], text=f"대기 원고 {pend}건 · 최근 완료 {done}건", fg=c["muted"])

    def _update_all_cards(self) -> None:
        for acct in self.accounts:
            self._update_card(acct)

    def _set_label(self, label, **kwargs) -> None:
        label.configure(**kwargs)

    def _update_top_buttons(self) -> None:
        batch_state = "disabled" if self._batch_busy else "normal"
        self.top_start_btn.configure(state=batch_state)
        self.top_stop_btn.configure(state=batch_state)
        self.top_git_btn.configure(state="disabled" if "git_pull" in self._oneshot_busy else "normal")
        self.top_brand_btn.configure(state="disabled" if "brand_connect" in self._oneshot_busy else "normal")
        self._update_youtube_buttons()

    # ------------------------------------------------------------ 원고 목록

    def refresh_jobs(self, force: bool = False) -> bool:
        signature = gui_core.jobs_signature(self.root_dir)
        if not force and signature == self._job_signature:
            return False
        self._job_signature = signature
        try:
            view = gui_core.collect_jobs(
                self.root_dir,
                default_account=str(self.cfg.get("default_blog_id") or ""),
                accounts=self.accounts,
            )
        except Exception as exc:
            self._system_log(f"원고 목록을 읽지 못했습니다: {type(exc).__name__}: {exc}", "ERROR")
            return False
        self.jobs_view = view
        self._update_jobs_ui()
        return True

    def _update_jobs_ui(self) -> None:
        view = self.jobs_view
        if view is None:
            return
        sets = {"pending": view.pending, "done": view.done, "failed": view.failed}
        for kind, info in self.jobs_tabs.items():
            entries = sets.get(kind, [])
            self.notebook.tab(info["tab"], text=f"  {info['label']} ({len(entries)})  ")
            newest = entries[0].time_label if entries else ""
            info["count"].configure(text=f"{len(entries)}건" + (f" · 최신 {newest}" if newest else ""))
            tree = info["tree"]
            children = tree.get_children()
            if children:
                tree.delete(*children)
            if not entries:
                tree.insert("", "end", values=("", "", info["empty"], "", "", ""), tags=("empty",))
            else:
                for entry in entries:
                    tree.insert(
                        "", "end",
                        values=(
                            entry.filename, entry.account, entry.title,
                            entry.mode_label, entry.status_label, entry.time_label,
                        ),
                        tags=(entry.status_key,),
                    )
        self._pending_counts, self._done_counts = gui_core.account_counts(view, self.accounts)
        self._update_all_cards()

    # ------------------------------------------------------------ 동작

    def start_all(self) -> None:
        if self._batch_busy:
            self._system_log("전체 시작/중지가 이미 진행 중입니다.")
            return
        self._batch_busy = True
        self._update_top_buttons()
        threading.Thread(target=self._start_all_worker, daemon=True).start()

    def _launch_chrome(self, account: str):
        return gui_core.open_chrome(account, self.cfg, popen=self._chrome_popen)

    def _emit_system(self, message: str, level: str = "SYS") -> None:
        self._emit("log", source=gui_core.SOURCE_SYSTEM, text=gui_core.system_line(message, level))

    def _start_all_worker(self) -> None:
        try:
            self._emit_system("전체 시작 — 크롬 2개 → 러너 2개 순서로 시작합니다.")
            launched = {}
            for acct in self.accounts:
                try:
                    ok, msg = self._launch_chrome(acct)
                except Exception as exc:
                    ok, msg = False, f"{acct} 크롬 실행 오류: {type(exc).__name__}: {exc}"
                launched[acct] = bool(ok)
                self._emit_system(msg, "INFO" if ok else "WARN")

            if any(launched.values()):
                wait_ports = {a: self.ports[a] for a in self.accounts if launched.get(a)}
                self._emit_system("크롬 디버깅 포트를 기다리는 중...", "INFO")
                results = gui_core.wait_for_ports(wait_ports, timeout=self.CHROME_WAIT_SECONDS, interval=0.7)
                for acct, up in results.items():
                    if up:
                        self._emit_system(f"{acct} 크롬 연결 확인 (CDP {self.ports[acct]}).", "INFO")
                    else:
                        self._emit_system(
                            f"{acct} 크롬 연결 대기 시간 초과 (CDP {self.ports[acct]}) — 크롬 창과 네이버 로그인을 확인하세요.",
                            "WARN",
                        )
            else:
                self._emit_system("크롬을 열지 못해 포트 대기를 건너뜁니다 — 크롬 창과 로그인을 확인하세요.", "WARN")

            # 브랜드 커넥트 자동 동기화(한 번) — 먼저 시작해 쓰기 잠금을 잡게 하고,
            # 실패하거나 못 잡아도 아래 러너 시작은 절대 막지 않는다.
            try:
                self._start_brand_connect_auto()
            except Exception as exc:
                self._emit_system(
                    f"브랜드 커넥트 자동 동기화를 시작하지 못했습니다(러너는 계속 시작): {type(exc).__name__}: {exc}",
                    "WARN",
                )

            for acct in self.accounts:
                self.mgr.start_runner(acct)
        finally:
            self._emit("batch", key="start_all", running=False)

    def stop_all(self) -> None:
        if self._batch_busy:
            self._system_log("전체 시작/중지가 이미 진행 중입니다.")
            return
        self._batch_busy = True
        self._update_top_buttons()
        threading.Thread(target=self._stop_all_worker, daemon=True).start()

    def _stop_all_worker(self) -> None:
        try:
            self._emit_system("전체 중지 — 실행 중인 러너를 모두 중지합니다. (크롬은 로그인 유지 위해 그대로 둡니다)")
            self.mgr.stop_all(self.accounts)
        finally:
            self._emit("batch", key="stop_all", running=False)

    def toggle_runner(self, account: str) -> None:
        state = self.mgr.state(account)
        if state in ("running", "starting", "stopping"):
            if state == "stopping":
                return
            threading.Thread(target=self.mgr.stop_runner, args=(account,), daemon=True).start()
        else:
            self.mgr.start_runner(account)

    def open_chrome_for(self, account: str) -> None:
        threading.Thread(target=self._open_chrome_worker, args=(account,), daemon=True).start()

    def _open_chrome_worker(self, account: str) -> None:
        try:
            ok, msg = self._launch_chrome(account)
        except Exception as exc:
            ok, msg = False, f"{account} 크롬 실행 오류: {type(exc).__name__}: {exc}"
        self._emit_system(msg, "INFO" if ok else "ERROR")
        if not ok:
            return
        if gui_core.check_cdp(self.ports[account]):
            self._emit("cdp", status={account: True})
            return
        up = gui_core.wait_for_ports({account: self.ports[account]}, timeout=self.CHROME_WAIT_SECONDS, interval=0.7)
        if up.get(account):
            self._emit("cdp", status={account: True})
            self._emit_system(f"{account} 크롬 연결 확인 (CDP {self.ports[account]}).", "INFO")
        else:
            self._emit(
                "log", source=gui_core.SOURCE_SYSTEM,
                text=gui_core.system_line(
                    f"{account} 크롬이 연결되지 않았습니다 — 크롬 창과 네이버 로그인 상태를 확인하세요.", "WARN"
                ),
            )

    def do_git_pull(self) -> None:
        cmd = gui_core.build_git_pull_command(self.mgr.python_exe)
        self.mgr.run_oneshot("git_pull", cmd, label="새 원고 받기 (git pull)")

    def do_brand_connect(self) -> None:
        if self.mgr.is_oneshot_running("brand_connect"):
            self._system_log("브랜드 커넥트 동기화가 이미 진행 중입니다.")
            return
        # 수동 버튼도 크롬(9222)이 꺼져 있으면 먼저 띄우고, brand_connect.py 가 CDP 를 기다리게 한다.
        acct = gui_core.brand_connect_accounts(self.cfg)[0]
        try:
            ok, msg = self._launch_chrome(acct)
            self._emit_system(msg, "INFO" if ok else "WARN")
        except Exception as exc:
            self._emit_system(f"{acct} 크롬 실행 오류: {type(exc).__name__}: {exc}", "WARN")
        cmd = gui_core.build_brand_connect_manual_command(self.mgr.python_exe, self.root_dir)
        self.mgr.run_oneshot("brand_connect", cmd, label="브랜드 커넥트 동기화")

    def _start_brand_connect_auto(self) -> bool:
        """전체 시작과 함께 브랜드 커넥트 동기화를 백그라운드에서 한 번 실행한다."""
        if self.mgr.is_oneshot_running("brand_connect"):
            self._emit_system("브랜드 커넥트 동기화가 이미 진행 중이라 자동 실행은 건너뜁니다.", "INFO")
            return False
        cmd = gui_core.build_brand_connect_auto_command(self.mgr.python_exe, self.root_dir)
        return self.mgr.run_oneshot("brand_connect", cmd, label="브랜드 커넥트 자동 동기화")

    # ------------------------------------------------------------ 🎬 유튜브 (youtube-uploader)

    def _yt_log(self, message: str, level: str = "SYS") -> None:
        self._system_log(f"[유튜브] {message}", level)

    def _yt_any_busy(self) -> bool:
        return any(
            k in self._oneshot_busy or self.mgr.is_oneshot_running(k)
            for k in ("yt_pull", "yt_upload", "yt_check")
        )

    def _update_youtube_buttons(self) -> None:
        if not getattr(self, "yt_upload_btn", None):
            return
        exists = bool(self._yt_exists)
        busy_pull = "yt_pull" in self._oneshot_busy or self.mgr.is_oneshot_running("yt_pull")
        busy_upload = "yt_upload" in self._oneshot_busy or self.mgr.is_oneshot_running("yt_upload")
        busy_check = "yt_check" in self._oneshot_busy or self.mgr.is_oneshot_running("yt_check")
        uploading = busy_pull or busy_upload
        any_busy = uploading or busy_check
        self.yt_pick_btn.configure(state="normal")
        self.yt_open_btn.configure(state="normal" if exists else "disabled")
        self.yt_refresh_btn.configure(state="normal" if exists else "disabled")
        self.yt_chrome_btn.configure(state="normal" if exists else "disabled")
        self.yt_check_btn.configure(state="normal" if exists and not any_busy else "disabled")
        self.yt_upload_btn.configure(state="normal" if exists and not any_busy else "disabled")
        self.yt_stop_btn.configure(state="normal" if any_busy else "disabled")

    def _update_youtube_ui(self) -> None:
        if not getattr(self, "yt_tab", None):
            return
        c = self.colors
        exists = bool(self._yt_exists)
        self._set_label(
            self.yt_path_label,
            text=str(self.yt_dir) + ("" if exists else "   (폴더 없음)"),
            fg=c["text"] if exists else c["warn"],
        )
        self.yt_chrome_btn.configure(text=f"▶ 유튜브 크롬 열기 ({self.yt_port})")

        view = self.yt_view
        if not exists:
            self._set_label(self.yt_cdp_dot, fg=c["muted_dot"])
            self._set_label(self.yt_cdp_text, text=f"폴더 없음 (CDP {self.yt_port})", fg=c["muted"])
            self._set_label(self.yt_counts_label, text="대기 0건 · 완료 0건 · 실패 0건", fg=c["muted"])
            self._set_label(
                self.yt_info_label,
                text=(
                    "youtube-uploader 폴더가 없습니다 — [폴더 선택]으로 지정하거나 "
                    "git clone https://github.com/aihiyo/youtube-uploader.git 후 새로고침하세요."
                ),
                fg=c["warn"],
            )
        else:
            cdp = self._yt_cdp
            if cdp is True:
                self._set_label(self.yt_cdp_dot, fg=c["success"])
                self._set_label(self.yt_cdp_text, text=f"실행 중 (CDP {self.yt_port})", fg=c["text"])
            elif cdp is False:
                self._set_label(self.yt_cdp_dot, fg=c["muted_dot"])
                self._set_label(self.yt_cdp_text, text=f"미실행 (CDP {self.yt_port})", fg=c["muted"])
            else:
                self._set_label(self.yt_cdp_dot, fg=c["warn"])
                self._set_label(self.yt_cdp_text, text=f"확인 중... (CDP {self.yt_port})", fg=c["muted"])
            pend_n = len(view.pending) if view else 0
            done_n = view.done_count if view else 0
            fail_n = view.failed_count if view else 0
            self._set_label(
                self.yt_counts_label, text=f"대기 {pend_n}건 · 완료 {done_n}건 · 실패 {fail_n}건", fg=c["muted"],
            )
            latest = view.latest if view else None
            if latest:
                detail = latest.url or latest.error or ""
                text = f"최근 결과: {latest.status_label}"
                if latest.channel_name and latest.channel_name != "-":
                    text += f" · {latest.channel_name}"
                if detail:
                    text += f" · {detail[:90]}"
                if latest.time_label:
                    text += f" ({latest.time_label})"
                color_key = {"uploaded": "success", "failed": "danger", "error": "danger"}.get(latest.status, "warn")
                self._set_label(self.yt_info_label, text=text, fg=c[color_key])
            else:
                self._set_label(self.yt_info_label, text="최근 결과: 없음", fg=c["muted"])

        pending_entries = list(view.pending) if (exists and view) else []
        result_entries = list(view.results) if (exists and view) else []
        missing_msg = "youtube-uploader 폴더가 없습니다 — [폴더 선택]으로 지정하세요."

        p_info = self.yt_tabs.get("pending")
        r_info = self.yt_tabs.get("results")
        if p_info:
            self.yt_notebook.tab(p_info["tab"], text=f"  {p_info['label']} ({len(pending_entries)})  ")
            newest = pending_entries[0].time_label if pending_entries else ""
            p_info["count"].configure(text=f"{len(pending_entries)}건" + (f" · 최신 {newest}" if newest else ""))
            tree = p_info["tree"]
            children = tree.get_children()
            if children:
                tree.delete(*children)
            if not pending_entries:
                tree.insert("", "end", values=("", missing_msg if not exists else p_info["empty"], "", "", ""), tags=("empty",))
            else:
                for e in pending_entries:
                    tree.insert(
                        "", "end",
                        values=(e.filename, e.title, e.expected_channel, e.visibility_label, e.time_label),
                        tags=("pending",) if e.ok else ("error",),
                    )
        if r_info:
            self.yt_notebook.tab(r_info["tab"], text=f"  {r_info['label']} ({len(result_entries)})  ")
            newest = result_entries[0].time_label if result_entries else ""
            r_info["count"].configure(text=f"{len(result_entries)}건" + (f" · 최신 {newest}" if newest else ""))
            tree = r_info["tree"]
            children = tree.get_children()
            if children:
                tree.delete(*children)
            if not result_entries:
                tree.insert(
                    "", "end",
                    values=(missing_msg if not exists else r_info["empty"], "", "", "", "", ""),
                    tags=("empty",),
                )
            else:
                for e in result_entries:
                    tree.insert(
                        "", "end",
                        values=(e.status_label, e.channel_name, e.title, e.url, e.error, e.time_label),
                        tags=(e.status,),
                    )
        tab_text = f"  {gui_core.YOUTUBE_TAB_LABEL} ({len(pending_entries)})  " if exists else f"  {gui_core.YOUTUBE_TAB_LABEL}  "
        self.notebook.tab(self.yt_tab, text=tab_text)
        self._update_youtube_buttons()

    def refresh_youtube(self, force: bool = False) -> bool:
        """유튜브 대기/결과 목록을 다시 읽는다. 폴더가 없거나 깨져도 예외를 내지 않는다."""
        exists_now = gui_core.is_youtube_dir(self.yt_dir)
        if exists_now != self._yt_exists:
            self._yt_exists = exists_now
            self.yt_cfg = gui_core.read_youtube_config(self.yt_dir)
            self.yt_port = gui_core.youtube_port(self.yt_dir, self.yt_cfg)
            self._yt_cdp = None
            self._yt_signature = None
            force = True
        sig = gui_core.youtube_signature(self.yt_dir) if self._yt_exists else None
        if not force and sig == self._yt_signature and self.yt_view is not None:
            return False
        self._yt_signature = sig
        try:
            view = gui_core.collect_youtube_jobs(self.yt_dir) if self._yt_exists else gui_core.YoutubeCollection()
        except Exception as exc:
            self._yt_log(f"유튜브 작업 목록을 읽지 못했습니다: {type(exc).__name__}: {exc}", "ERROR")
            return False
        self.yt_view = view
        self._update_youtube_ui()
        return True

    def do_yt_open_chrome(self) -> None:
        if not self._yt_exists:
            self._yt_log("youtube-uploader 폴더가 없습니다 — [폴더 선택]으로 지정하세요.", "WARN")
            return
        threading.Thread(target=self._yt_open_chrome_worker, daemon=True).start()

    def _yt_open_chrome_worker(self) -> bool:
        try:
            ok, msg = gui_core.open_youtube_chrome(self.yt_dir, self.yt_cfg, popen=self._chrome_popen)
        except Exception as exc:
            ok, msg = False, f"유튜브 크롬 실행 오류: {type(exc).__name__}: {exc}"
        self._yt_log(msg, "INFO" if ok else "ERROR")
        if not ok:
            return False
        if gui_core.check_cdp(self.yt_port):
            self._emit("yt_cdp", up=True)
            return True
        self._yt_log(f"유튜브 크롬 연결을 기다리는 중... (CDP {self.yt_port})", "INFO")
        up = gui_core.wait_for_ports({"youtube": self.yt_port}, timeout=self.CHROME_WAIT_SECONDS, interval=0.7)
        if up.get("youtube"):
            self._emit("yt_cdp", up=True)
            self._yt_log(f"유튜브 크롬 연결 확인 (CDP {self.yt_port}).", "INFO")
            return True
        self._emit("yt_cdp", up=False)
        self._yt_log(
            f"유튜브 크롬이 연결되지 않았습니다 (CDP {self.yt_port}) — 크롬 창과 Google 로그인을 확인하세요.", "WARN",
        )
        return False

    def do_yt_check(self) -> None:
        if not self._yt_exists:
            self._yt_log("youtube-uploader 폴더가 없습니다 — [폴더 선택]으로 지정하세요.", "WARN")
            return
        if self._yt_any_busy():
            self._yt_log("유튜브 작업이 이미 진행 중입니다.", "WARN")
            return
        self._yt_stop_requested = False
        threading.Thread(target=self._yt_check_worker, daemon=True).start()

    def _yt_check_worker(self) -> None:
        # 크롬(9226)이 꺼져 있으면 먼저 띄우고 최대 20초 기다린 뒤 --check 를 실행한다.
        try:
            if not gui_core.check_cdp(self.yt_port):
                self._yt_open_chrome_worker()
        except Exception as exc:
            self._yt_log(f"유튜브 크롬 확인 오류: {type(exc).__name__}: {exc}", "WARN")
        cmd = gui_core.build_youtube_check_command(self.mgr.python_exe, self.yt_dir)
        self.mgr.run_oneshot(
            "yt_check", cmd, label="유튜브 로그인/채널 확인", source=gui_core.SOURCE_YOUTUBE, cwd=self.yt_dir,
        )

    def do_yt_upload(self) -> None:
        if not self._yt_exists:
            self._yt_log("youtube-uploader 폴더가 없습니다 — [폴더 선택]으로 지정하세요.", "WARN")
            return
        if self._yt_any_busy():
            self._yt_log("유튜브 작업이 이미 진행 중입니다.", "WARN")
            return
        self._yt_stop_requested = False
        cmd = gui_core.build_youtube_git_pull_command(self.mgr.python_exe)
        started = self.mgr.run_oneshot(
            "yt_pull", cmd, label="유튜브 git pull", source=gui_core.SOURCE_YOUTUBE, cwd=self.yt_dir,
        )
        if not started:
            self._yt_log("유튜브 업로드를 시작하지 못했습니다 — 실시간 로그를 확인하세요.", "ERROR")

    def _start_yt_upload_oneshot(self) -> None:
        if self.mgr.is_oneshot_running("yt_upload"):
            return
        cmd = gui_core.build_youtube_upload_command(self.mgr.python_exe, self.yt_dir)
        self.mgr.run_oneshot(
            "yt_upload", cmd, label="유튜브 업로드", source=gui_core.SOURCE_YOUTUBE, cwd=self.yt_dir,
        )

    def do_yt_stop(self) -> None:
        self._yt_stop_requested = True
        keys = [k for k in ("yt_pull", "yt_upload", "yt_check") if self.mgr.is_oneshot_running(k)]
        if not keys:
            self._yt_log("중지할 유튜브 작업이 없습니다.")
            return
        threading.Thread(target=self._yt_stop_worker, args=(keys,), daemon=True).start()

    def _yt_stop_worker(self, keys) -> None:
        for key in keys:
            try:
                self.mgr.stop_oneshot(key, timeout=5.0)
            except Exception:
                pass

    def do_yt_refresh(self) -> None:
        self.refresh_youtube(force=True)
        if self._yt_exists:
            threading.Thread(target=self._yt_poll_cdp_once, daemon=True).start()

    def _yt_poll_cdp_once(self) -> None:
        try:
            up = gui_core.check_cdp(self.yt_port)
        except Exception:
            up = False
        self._emit("yt_cdp", up=up)

    def do_yt_open_folder(self) -> None:
        ok, msg = gui_core.open_folder(self.yt_dir)
        self._yt_log(msg, "INFO" if ok else "WARN")

    def do_yt_pick_folder(self) -> None:
        initial = str(self.yt_dir) if self._yt_exists else str(self.root_dir.parent)
        try:
            chosen = self._ask_directory(initial)
        except Exception as exc:
            self._yt_log(f"폴더 선택 창을 열지 못했습니다: {type(exc).__name__}: {exc}", "WARN")
            return
        if not chosen:
            return
        self.set_youtube_dir(chosen)

    def _ask_directory(self, initialdir: str = "") -> str:
        from tkinter import filedialog
        kwargs = {"title": "youtube-uploader 폴더 선택"}
        if initialdir:
            kwargs["initialdir"] = initialdir
        return filedialog.askdirectory(**kwargs) or ""

    def set_youtube_dir(self, path) -> bool:
        """선택한 youtube-uploader 폴더를 검증하고 gui_config.json 에 저장한다."""
        try:
            candidate = Path(path).expanduser()
        except Exception:
            candidate = Path(str(path))
        if not gui_core.is_youtube_dir(candidate):
            msg = (
                "youtube-uploader 폴더가 아닙니다 (youtube_runner.py 또는 jobs 폴더가 없음):\n"
                f"{candidate}"
            )
            self._yt_log(msg.replace("\n", " "), "WARN")
            try:
                messagebox.showwarning(APP_TITLE, msg, parent=self.tk_root)
            except Exception:
                pass
            return False
        try:
            self.yt_dir = candidate.resolve()
        except OSError:
            self.yt_dir = candidate
        self.gui_cfg["youtube_dir"] = str(self.yt_dir)
        saved = gui_core.save_gui_config(self.root_dir, {"youtube_dir": str(self.yt_dir)})
        self.yt_cfg = gui_core.read_youtube_config(self.yt_dir)
        self.yt_port = gui_core.youtube_port(self.yt_dir, self.yt_cfg)
        self._yt_exists = True
        self.yt_source = "saved"
        self._yt_cdp = None
        self._yt_signature = None
        self.yt_view = None
        self.refresh_youtube(force=True)
        note = "gui_config.json 저장" if saved else "gui_config.json 저장 실패"
        self._yt_log(f"유튜브 폴더 설정: {self.yt_dir} (CDP {self.yt_port}, {note})", "INFO" if saved else "WARN")
        return True

    def _on_yt_upload_finished(self, rc) -> None:
        self.refresh_youtube(force=True)
        if rc == gui_core.YT_EXIT_OK:
            self._yt_log("유튜브 업로드 작업이 끝났습니다.", "INFO")
        elif rc == gui_core.YT_EXIT_LOGIN_REQUIRED:
            self._yt_log("유튜브 로그인 필요 — 크롬 창에서 Google 로그인 후 다시 실행하세요.", "WARN")
        elif rc == gui_core.YT_EXIT_CHANNEL_ABORT:
            self._yt_log(
                "채널 안전장치로 중단됐습니다 — 유튜브 스튜디오 오른쪽 위에서 올릴 채널로 전환한 뒤 다시 실행하세요.",
                "WARN",
            )
        elif rc == gui_core.YT_EXIT_CDP_UNAVAILABLE:
            self._yt_log(
                f"유튜브 크롬(CDP {self.yt_port}) 연결 실패 — [▶ 유튜브 크롬 열기] 후 다시 실행하세요.", "WARN",
            )
        elif rc == gui_core.YT_EXIT_DUPLICATE:
            self._yt_log("이미 다른 유튜브 러너가 실행 중입니다 (중복 실행 차단).", "WARN")
        elif self._yt_stop_requested:
            self._yt_log("유튜브 업로드를 중지했습니다.")
        else:
            self._yt_log(
                f"유튜브 업로드가 정상 종료되지 않았습니다 (코드 {rc}) — 실시간 로그와 최근 결과를 확인하세요.", "WARN",
            )
        self._yt_stop_requested = False

    def _on_yt_check_finished(self, rc) -> None:
        if rc == gui_core.YT_EXIT_OK:
            self._yt_log("로그인/채널 확인 OK — 위 로그에서 활성 채널을 확인하세요.", "INFO")
        elif rc == gui_core.YT_EXIT_LOGIN_REQUIRED:
            self._yt_log("유튜브 로그인 필요 — 크롬 창에서 Google 로그인 후 다시 확인하세요.", "WARN")
        elif rc == gui_core.YT_EXIT_CDP_UNAVAILABLE:
            self._yt_log(
                f"유튜브 크롬(CDP {self.yt_port}) 연결 실패 — [▶ 유튜브 크롬 열기] 후 다시 확인하세요.", "WARN",
            )
        elif self._yt_stop_requested:
            self._yt_log("로그인/채널 확인을 중지했습니다.")
        else:
            self._yt_log(f"로그인/채널 확인이 정상 종료되지 않았습니다 (코드 {rc}) — 위 로그를 확인하세요.", "WARN")
        self._yt_stop_requested = False

    # ------------------------------------------------------------ 종료

    def _confirm_exit(self) -> bool:
        return bool(messagebox.askokcancel(
            "종료 확인",
            "실행 중인 러너/작업이 있습니다.\n모두 중지하고 프로그램을 종료할까요?\n(크롬 창은 로그인 유지 위해 그대로 둡니다.)",
            parent=self.tk_root,
        ))

    def on_close(self) -> None:
        if self._closing:
            return
        busy = self.mgr.running_accounts() + self.mgr.active_oneshots()
        if busy and not self._confirm_exit():
            return
        self._closing = True
        self._workers_stop.set()
        for after_id in (self._pump_after_id, self._jobs_after_id):
            if after_id is not None:
                try:
                    self.tk_root.after_cancel(after_id)
                except Exception:
                    pass
        try:
            if self.mgr.running_accounts() or self.mgr.active_oneshots() or self._runner_state_in_progress():
                self.mgr.shutdown(timeout=4.0)
        except Exception:
            pass
        try:
            self.tk_root.destroy()
        except Exception:
            pass

    def _runner_state_in_progress(self) -> bool:
        return any(state in ("starting", "running", "stopping") for state in self._runner_state.values())

    def run(self) -> None:
        self.tk_root.mainloop()


def _enable_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main() -> int:
    _enable_dpi_awareness()
    try:
        app = RunnerGuiApp()
    except Exception:
        try:
            logs_dir = gui_core.ROOT / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            (logs_dir / "gui_error.log").write_text(traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        try:
            messagebox.showerror(
                APP_TITLE,
                "GUI 를 시작하지 못했습니다.\n자세한 오류는 logs\\gui_error.log 에 적혀 있습니다.",
            )
        except Exception:
            pass
        return 1
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
