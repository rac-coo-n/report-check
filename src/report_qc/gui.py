from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from . import __version__
from .ai_checker import SemanticCheckResult, SemanticChecker
from .ai_client import DEFAULT_QWEN_BASE_URL, QwenClient
from .batch_runner import BatchRunner
from .config import AppConfig, load_config
from .excel_io import INPUT_EXTENSIONS, export_results, list_sheets, read_reports
from .models import Issue, Report
from .rule_engine import RuleEngine
from .text_processor import extract_measurements, normalize_gender, split_clauses


COLORS = {
    "canvas": "#F3F6FA",
    "card": "#FFFFFF",
    "primary": "#2457D6",
    "primary_hover": "#1D4BC0",
    "primary_soft": "#EAF0FF",
    "header": "#153B6B",
    "header_soft": "#CFE0FF",
    "text": "#172033",
    "muted": "#667085",
    "border": "#DCE3ED",
    "green": "#16865A",
    "green_soft": "#E9F7F0",
    "amber": "#B76E00",
    "amber_soft": "#FFF4DF",
    "red": "#C83B47",
    "red_soft": "#FDECEE",
    "slate": "#64748B",
    "slate_soft": "#EEF2F6",
    "console": "#101827",
    "console_text": "#D8E2F0",
}


def _font_family() -> str:
    if sys.platform == "darwin":
        return "PingFang SC"
    if os.name == "nt":
        return "Microsoft YaHei UI"
    return "Noto Sans CJK SC"


class ReportQCApp(tk.Tk):
    def __init__(self, config_data: AppConfig | None = None) -> None:
        super().__init__()
        self.title("超声体检报告质检工具")
        self.geometry("1080x820")
        self.minsize(820, 600)
        self.configure(background=COLORS["canvas"])
        self._font = _font_family()
        self._configure_styles()

        self.config_data = config_data or load_config()
        self.engine = RuleEngine(self.config_data)
        self.runner = BatchRunner(self.engine)
        self.input_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.sheet_var = tk.StringVar(value="全部工作表")
        self.mode_var = tk.StringVar(value="仅本地规则")
        self.api_key_var = tk.StringVar(value=os.getenv("DASHSCOPE_API_KEY", ""))
        self.show_key_var = tk.BooleanVar(value=False)
        self.model_var = tk.StringVar(value="qwen3.7-plus")
        self.base_url_var = tk.StringVar(value=DEFAULT_QWEN_BASE_URL)
        self.ai_workers_var = tk.StringVar(value="2")
        self.mode_hint_var = tk.StringVar()
        self.status_var = tk.StringVar(value="请选择输入 Excel")
        self.progress_var = tk.DoubleVar(value=0)
        self.progress_percent_var = tk.StringVar(value="0%")
        self.count_vars = {
            key: tk.StringVar(value="0")
            for key in ("processed", "PASS", "REVIEW", "FAIL", "errors")
        }

        self._last_output: Path | None = None
        self._running = False
        self._closing = False
        self._task_sequence = 0
        self._active_task_id: int | None = None
        self._stop_requested = False
        self._worker_events: queue.Queue[tuple[int, str, tuple[Any, ...]]] = queue.Queue()
        self._sheet_scan_sequence = 0
        self._active_sheet_scan_id: int | None = None
        self._sheet_events: queue.Queue[tuple[int, str, tuple[Any, ...]]] = queue.Queue()
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll_worker_events)
        self.after_idle(self._center_window)

    def _configure_styles(self) -> None:
        self.option_add("*Font", (self._font, 11))
        style = ttk.Style(self)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        style.configure(".", font=(self._font, 11))
        style.configure("App.TFrame", background=COLORS["canvas"])
        style.configure("Card.TFrame", background=COLORS["card"])
        style.configure("Card.TLabel", background=COLORS["card"], foreground=COLORS["text"])
        style.configure(
            "Section.TLabel",
            background=COLORS["card"],
            foreground=COLORS["text"],
            font=(self._font, 13, "bold"),
        )
        style.configure(
            "Muted.TLabel",
            background=COLORS["card"],
            foreground=COLORS["muted"],
            font=(self._font, 10),
        )
        style.configure(
            "CanvasMuted.TLabel",
            background=COLORS["canvas"],
            foreground=COLORS["muted"],
            font=(self._font, 10),
        )
        style.configure(
            "Accent.TButton",
            background=COLORS["primary"],
            foreground="white",
            bordercolor=COLORS["primary"],
            focusthickness=0,
            padding=(18, 9),
            font=(self._font, 11, "bold"),
        )
        style.map(
            "Accent.TButton",
            background=[("active", COLORS["primary_hover"]), ("disabled", "#AFC0E5")],
            foreground=[("disabled", "#F4F6FA")],
        )
        style.configure(
            "Secondary.TButton",
            background=COLORS["card"],
            foreground=COLORS["text"],
            bordercolor=COLORS["border"],
            padding=(14, 8),
        )
        style.map("Secondary.TButton", background=[("active", "#F4F7FB")])
        style.configure(
            "Danger.TButton",
            background=COLORS["red_soft"],
            foreground=COLORS["red"],
            bordercolor="#F5C9CE",
            padding=(14, 8),
            font=(self._font, 11, "bold"),
        )
        style.map("Danger.TButton", background=[("active", "#F9DDE1")])
        style.configure("TEntry", padding=7, fieldbackground="white", bordercolor=COLORS["border"])
        style.configure("TCombobox", padding=6, fieldbackground="white", bordercolor=COLORS["border"])
        style.configure("TSpinbox", padding=6, fieldbackground="white", bordercolor=COLORS["border"])
        style.configure(
            "Primary.Horizontal.TProgressbar",
            troughcolor="#E4EAF3",
            background=COLORS["primary"],
            bordercolor="#E4EAF3",
            lightcolor=COLORS["primary"],
            darkcolor=COLORS["primary"],
            thickness=10,
        )
        style.configure("TNotebook", background=COLORS["card"], borderwidth=0)
        style.configure(
            "TNotebook.Tab",
            padding=(16, 8),
            background="#EDF1F7",
            foreground=COLORS["muted"],
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", COLORS["primary_soft"])],
            foreground=[("selected", COLORS["primary"])],
        )
        style.configure(
            "Treeview",
            rowheight=28,
            fieldbackground="white",
            background="white",
            foreground=COLORS["text"],
            bordercolor=COLORS["border"],
        )
        style.configure(
            "Treeview.Heading",
            background="#EDF1F7",
            foreground=COLORS["text"],
            font=(self._font, 10, "bold"),
            padding=(6, 7),
        )

    def _build(self) -> None:
        self._build_header()
        viewport = ttk.Frame(self, style="App.TFrame")
        viewport.pack(fill="both", expand=True)
        viewport.columnconfigure(0, weight=1)
        viewport.rowconfigure(0, weight=1)
        self.main_canvas = tk.Canvas(
            viewport,
            background=COLORS["canvas"],
            borderwidth=0,
            highlightthickness=0,
            yscrollincrement=24,
        )
        self.main_canvas.grid(row=0, column=0, sticky="nsew")
        self.main_scrollbar = ttk.Scrollbar(
            viewport,
            orient="vertical",
            command=self.main_canvas.yview,
        )
        self.main_scrollbar.grid(row=0, column=1, sticky="ns")
        self.main_canvas.configure(yscrollcommand=self.main_scrollbar.set)

        body = ttk.Frame(self.main_canvas, style="App.TFrame", padding=(20, 16, 20, 12))
        self._body_window = self.main_canvas.create_window((0, 0), window=body, anchor="nw")
        body.columnconfigure(0, weight=1)

        self._build_file_card(body)
        self._build_mode_card(body)
        self._build_run_card(body)
        self._build_stats(body)
        self._build_log_card(body)

        footer = ttk.Label(
            body,
            text="本地规则不会上传数据；启用 AI 时仅发送性别、检查所见和诊断印象。",
            style="CanvasMuted.TLabel",
        )
        footer.grid(row=5, column=0, sticky="w", pady=(8, 0))
        body.bind("<Configure>", self._sync_scroll_region)
        self.main_canvas.bind("<Configure>", self._resize_scroll_body)
        self.bind("<MouseWheel>", self._on_main_mousewheel, add="+")
        self.bind("<Button-4>", self._on_main_mousewheel, add="+")
        self.bind("<Button-5>", self._on_main_mousewheel, add="+")
        self._mode_changed()
        self._append_log("应用已就绪，运行日志不会记录患者报告正文。")

    def _sync_scroll_region(self, _event=None) -> None:
        self.main_canvas.configure(scrollregion=self.main_canvas.bbox("all"))

    def _resize_scroll_body(self, event) -> None:
        self.main_canvas.itemconfigure(self._body_window, width=event.width)

    def _on_main_mousewheel(self, event):
        widget = self.winfo_containing(event.x_root, event.y_root)
        if not widget or not self._is_main_scroll_child(widget):
            return None
        # 日志保留自己的滚动行为，避免一次滚轮同时滚动两层。
        if isinstance(widget, (tk.Text, ttk.Treeview)):
            return None
        if getattr(event, "num", None) == 4:
            units = -1
        elif getattr(event, "num", None) == 5:
            units = 1
        elif sys.platform == "darwin":
            units = -int(event.delta)
        else:
            units = -int(event.delta / 120)
        if units:
            self.main_canvas.yview_scroll(units, "units")
            return "break"
        return None

    def _is_main_scroll_child(self, widget: tk.Misc) -> bool:
        current: tk.Misc | None = widget
        while current is not None:
            if current is self.main_canvas:
                return True
            if current is self:
                return False
            current = current.master
        return False

    def _build_header(self) -> None:
        header = tk.Frame(self, background=COLORS["header"], height=88)
        header.pack(fill="x")
        header.pack_propagate(False)
        inner = tk.Frame(header, background=COLORS["header"])
        inner.pack(fill="both", expand=True, padx=24, pady=15)
        tk.Label(
            inner,
            text="超声体检报告质检",
            background=COLORS["header"],
            foreground="white",
            font=(self._font, 21, "bold"),
        ).pack(anchor="w")
        tk.Label(
            inner,
            text="本地规则优先 · 可选 Qwen 语义复核 · Excel 批量导出",
            background=COLORS["header"],
            foreground=COLORS["header_soft"],
            font=(self._font, 10),
        ).pack(anchor="w", pady=(3, 0))
        tk.Label(
            inner,
            text=f"v{__version__}",
            background="#244F80",
            foreground="#E6F0FF",
            padx=10,
            pady=4,
            font=(self._font, 9, "bold"),
        ).place(relx=1.0, rely=0.5, anchor="e")

    def _build_file_card(self, parent: ttk.Frame) -> None:
        card = ttk.Frame(parent, style="Card.TFrame", padding=16)
        card.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        card.columnconfigure(1, weight=1)
        self._section_heading(card, "1", "选择文件与检查范围", "支持新版 Excel，包含部分 .xls 后缀的日报")

        ttk.Label(card, text="输入 Excel", style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=(13, 5))
        self.input_entry = ttk.Entry(card, textvariable=self.input_var)
        self.input_entry.grid(row=1, column=1, sticky="ew", padx=10, pady=(13, 5))
        self.input_button = ttk.Button(card, text="选择文件…", style="Secondary.TButton", command=self._choose_input)
        self.input_button.grid(row=1, column=2, pady=(13, 5))

        ttk.Label(card, text="输出 Excel", style="Card.TLabel").grid(row=2, column=0, sticky="w", pady=5)
        self.output_entry = ttk.Entry(card, textvariable=self.output_var)
        self.output_entry.grid(row=2, column=1, sticky="ew", padx=10, pady=5)
        self.output_button = ttk.Button(card, text="选择位置…", style="Secondary.TButton", command=self._choose_output)
        self.output_button.grid(row=2, column=2, pady=5)

        ttk.Label(card, text="工作表", style="Card.TLabel").grid(row=3, column=0, sticky="w", pady=(5, 0))
        self.sheet_box = ttk.Combobox(
            card,
            textvariable=self.sheet_var,
            state="readonly",
            values=["全部工作表"],
        )
        self.sheet_box.grid(row=3, column=1, sticky="ew", padx=10, pady=(5, 0))
        ttk.Label(card, text="空白工作表会自动跳过", style="Muted.TLabel").grid(
            row=3,
            column=2,
            sticky="w",
            pady=(5, 0),
        )

    def _build_mode_card(self, parent: ttk.Frame) -> None:
        card = ttk.Frame(parent, style="Card.TFrame", padding=16)
        card.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        card.columnconfigure(1, weight=1)
        self._section_heading(card, "2", "选择检查模式", "AI 只复核本地规则筛出的语义候选")

        mode_row = ttk.Frame(card, style="Card.TFrame")
        mode_row.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(12, 6))
        self.local_mode_radio = ttk.Radiobutton(
            mode_row,
            text="仅本地规则",
            value="仅本地规则",
            variable=self.mode_var,
            command=self._mode_changed,
        )
        self.local_mode_radio.pack(side="left")
        self.ai_mode_radio = ttk.Radiobutton(
            mode_row,
            text="本地 + Qwen AI",
            value="本地 + Qwen AI",
            variable=self.mode_var,
            command=self._mode_changed,
        )
        self.ai_mode_radio.pack(side="left", padx=(22, 0))
        ttk.Label(mode_row, textvariable=self.mode_hint_var, style="Muted.TLabel").pack(side="right")

        self.ai_frame = ttk.Frame(card, style="Card.TFrame")
        self.ai_frame.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(5, 0))
        self.ai_frame.columnconfigure(1, weight=1)
        self.ai_frame.columnconfigure(3, weight=1)
        ttk.Label(self.ai_frame, text="API Key", style="Card.TLabel").grid(row=0, column=0, sticky="w", pady=4)
        key_box = ttk.Frame(self.ai_frame, style="Card.TFrame")
        key_box.grid(row=0, column=1, sticky="ew", padx=(8, 18), pady=4)
        key_box.columnconfigure(0, weight=1)
        self.api_key_entry = ttk.Entry(key_box, textvariable=self.api_key_var, show="●")
        self.api_key_entry.grid(row=0, column=0, sticky="ew")
        self.key_toggle_button = ttk.Button(
            key_box,
            text="显示",
            width=5,
            style="Secondary.TButton",
            command=self._toggle_api_key,
        )
        self.key_toggle_button.grid(row=0, column=1, padx=(6, 0))

        ttk.Label(self.ai_frame, text="模型", style="Card.TLabel").grid(row=0, column=2, sticky="w", pady=4)
        self.model_entry = ttk.Combobox(
            self.ai_frame,
            textvariable=self.model_var,
            values=["qwen3.7-plus", "qwen3.7-plus-2026-05-26", "qwen-plus", "qwen-flash"],
        )
        self.model_entry.grid(row=0, column=3, sticky="ew", padx=(8, 0), pady=4)

        ttk.Label(self.ai_frame, text="API 地址（北京）", style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=4)
        self.base_url_entry = ttk.Entry(self.ai_frame, textvariable=self.base_url_var)
        self.base_url_entry.grid(row=1, column=1, columnspan=2, sticky="ew", padx=(8, 18), pady=4)
        ttk.Label(self.ai_frame, text="并发数", style="Card.TLabel").grid(row=1, column=3, sticky="e", pady=4)
        self.workers_spin = ttk.Spinbox(
            self.ai_frame,
            from_=1,
            to=8,
            width=5,
            textvariable=self.ai_workers_var,
        )
        self.workers_spin.grid(row=1, column=4, sticky="e", padx=(8, 0), pady=4)
        ttk.Label(
            self.ai_frame,
            text="API Key 仅保存在本次程序内存中，不写入日志和结果文件。",
            style="Muted.TLabel",
        ).grid(row=2, column=0, columnspan=5, sticky="w", pady=(3, 0))

    def _build_run_card(self, parent: ttk.Frame) -> None:
        card = ttk.Frame(parent, style="Card.TFrame", padding=16)
        card.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        card.columnconfigure(0, weight=1)
        actions = ttk.Frame(card, style="Card.TFrame")
        actions.grid(row=0, column=0, sticky="ew")
        self.start_button = ttk.Button(actions, text="开始检查", style="Accent.TButton", command=self._start)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(
            actions,
            text="停止",
            style="Danger.TButton",
            command=self._stop,
            state="disabled",
        )
        self.stop_button.pack(side="left", padx=8)
        self.debug_button = ttk.Button(actions, text="单条调试", style="Secondary.TButton", command=self._open_debug)
        self.debug_button.pack(side="left")
        self.open_result_button = ttk.Button(
            actions,
            text="打开结果",
            style="Secondary.TButton",
            command=self._open_result,
            state="disabled",
        )
        self.open_result_button.pack(side="right")

        status_row = ttk.Frame(card, style="Card.TFrame")
        status_row.grid(row=1, column=0, sticky="ew", pady=(13, 6))
        status_row.columnconfigure(1, weight=1)
        self.status_dot = tk.Label(status_row, text="●", background=COLORS["card"], foreground=COLORS["slate"])
        self.status_dot.grid(row=0, column=0, sticky="w", padx=(0, 7))
        ttk.Label(status_row, textvariable=self.status_var, style="Card.TLabel").grid(row=0, column=1, sticky="w")
        ttk.Label(
            status_row,
            textvariable=self.progress_percent_var,
            style="Card.TLabel",
            font=(self._font, 10, "bold"),
        ).grid(row=0, column=2, sticky="e")
        ttk.Progressbar(
            card,
            variable=self.progress_var,
            maximum=100,
            style="Primary.Horizontal.TProgressbar",
        ).grid(row=2, column=0, sticky="ew")

    def _build_stats(self, parent: ttk.Frame) -> None:
        stats = ttk.Frame(parent, style="App.TFrame")
        stats.grid(row=3, column=0, sticky="ew", pady=(0, 10))
        definitions = (
            ("已处理", "processed", COLORS["primary"], COLORS["primary_soft"]),
            ("PASS", "PASS", COLORS["green"], COLORS["green_soft"]),
            ("REVIEW", "REVIEW", COLORS["amber"], COLORS["amber_soft"]),
            ("FAIL", "FAIL", COLORS["red"], COLORS["red_soft"]),
            ("运行异常", "errors", COLORS["slate"], COLORS["slate_soft"]),
        )
        for column, (label, key, color, soft) in enumerate(definitions):
            stats.columnconfigure(column, weight=1, uniform="stat")
            card = tk.Frame(
                stats,
                background=COLORS["card"],
                highlightbackground=COLORS["border"],
                highlightthickness=1,
                bd=0,
            )
            card.grid(row=0, column=column, sticky="ew", padx=(0 if column == 0 else 5, 0 if column == 4 else 5))
            tk.Frame(card, background=color, height=4).pack(fill="x")
            content = tk.Frame(card, background=soft)
            content.pack(fill="both", expand=True)
            tk.Label(
                content,
                textvariable=self.count_vars[key],
                background=soft,
                foreground=color,
                font=(self._font, 17, "bold"),
            ).pack(pady=(7, 0))
            tk.Label(
                content,
                text=label,
                background=soft,
                foreground=COLORS["muted"],
                font=(self._font, 9),
            ).pack(pady=(0, 7))

    def _build_log_card(self, parent: ttk.Frame) -> None:
        card = ttk.Frame(parent, style="Card.TFrame", padding=14)
        card.grid(row=4, column=0, sticky="nsew")
        card.columnconfigure(0, weight=1)
        card.rowconfigure(1, weight=1)
        toolbar = ttk.Frame(card, style="Card.TFrame")
        toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        ttk.Label(toolbar, text="运行日志", style="Section.TLabel").pack(side="left")
        ttk.Label(toolbar, text="（不记录患者正文）", style="Muted.TLabel").pack(side="left", padx=(5, 0))
        self.copy_log_button = ttk.Button(
            toolbar,
            text="复制",
            width=6,
            style="Secondary.TButton",
            command=self._copy_log,
        )
        self.copy_log_button.pack(side="right")
        ttk.Button(
            toolbar,
            text="清空",
            width=6,
            style="Secondary.TButton",
            command=self._clear_log,
        ).pack(side="right", padx=(0, 6))

        log_box = tk.Frame(card, background=COLORS["console"])
        log_box.grid(row=1, column=0, sticky="nsew")
        log_box.columnconfigure(0, weight=1)
        log_box.rowconfigure(0, weight=1)
        self.log = tk.Text(
            log_box,
            height=7,
            wrap="none",
            state="disabled",
            borderwidth=0,
            background=COLORS["console"],
            foreground=COLORS["console_text"],
            insertbackground="white",
            padx=10,
            pady=8,
            font=("Menlo" if sys.platform == "darwin" else "Consolas", 10),
        )
        self.log.grid(row=0, column=0, sticky="nsew")
        y_scroll = ttk.Scrollbar(log_box, orient="vertical", command=self.log.yview)
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll = ttk.Scrollbar(log_box, orient="horizontal", command=self.log.xview)
        x_scroll.grid(row=1, column=0, sticky="ew")
        self.log.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)

    def _section_heading(self, parent: ttk.Frame, number: str, title: str, subtitle: str) -> None:
        step = tk.Label(
            parent,
            text=number,
            width=2,
            background=COLORS["primary"],
            foreground="white",
            font=(self._font, 10, "bold"),
            padx=2,
            pady=2,
        )
        step.grid(row=0, column=0, sticky="w")
        ttk.Label(parent, text=title, style="Section.TLabel").grid(row=0, column=1, sticky="w", padx=(8, 0))
        ttk.Label(parent, text=subtitle, style="Muted.TLabel").grid(row=0, column=2, sticky="e")

    def _center_window(self) -> None:
        self.update_idletasks()
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        available_width = max(820, screen_width - 40)
        available_height = max(600, screen_height - 80)
        width = min(max(self.winfo_width(), 820), available_width)
        height = min(max(self.winfo_height(), 600), available_height)
        x = max(0, (screen_width - width) // 2)
        y = max(0, (screen_height - height) // 2)
        self.geometry(f"{width}x{height}+{x}+{y}")

    def _choose_input(self) -> None:
        path = filedialog.askopenfilename(filetypes=[("Excel 文件", tuple(f"*{ext}" for ext in INPUT_EXTENSIONS))])
        if not path:
            return
        self.input_var.set(path)
        source = Path(path)
        self.output_var.set(str(source.with_name(f"{source.stem}_质检结果.xlsx")))
        self.sheet_var.set("全部工作表")
        self.sheet_box["values"] = ["全部工作表"]
        self.sheet_box.configure(state="disabled")
        self.start_button.configure(state="disabled")
        self._sheet_scan_sequence += 1
        scan_id = self._sheet_scan_sequence
        self._active_sheet_scan_id = scan_id
        self._set_status("正在读取工作表列表…", "running")
        try:
            threading.Thread(
                target=self._scan_input_sheets,
                args=(scan_id, source),
                daemon=True,
            ).start()
        except Exception as exc:
            self._sheet_events.put(
                (scan_id, "failed", (source, str(exc) or type(exc).__name__))
            )

    def _scan_input_sheets(self, scan_id: int, source: Path) -> None:
        try:
            sheets = list_sheets(source)
            self._sheet_events.put((scan_id, "loaded", (source, sheets)))
        except Exception as exc:
            self._sheet_events.put((scan_id, "failed", (source, str(exc) or type(exc).__name__)))

    def _handle_sheet_event(self, scan_id: int, event: str, args: tuple[Any, ...]) -> None:
        if scan_id != self._active_sheet_scan_id:
            return
        self._active_sheet_scan_id = None
        self.sheet_box.configure(state="disabled" if self._running else "readonly")
        if not self._running:
            self.start_button.configure(state="normal")
        source = args[0]
        if self.input_var.get() != str(source):
            # 用户在后台扫描期间手动改了路径，旧文件的工作表列表不可再使用。
            return
        if event == "loaded":
            sheets = args[1]
            self.sheet_box["values"] = ["全部工作表", *sheets]
            self.sheet_var.set("全部工作表")
            if not self._running:
                self._set_status(f"已识别 {len(sheets)} 个工作表，可以开始检查", "ready")
            self._append_log(f"已载入文件：{source.name}（{len(sheets)} 个工作表）")
            return
        if not self._running:
            self._set_status("无法读取所选 Excel", "error")
        messagebox.showerror("无法读取 Excel", args[1])

    def _choose_output(self) -> None:
        path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel 文件", "*.xlsx")],
        )
        if path:
            self.output_var.set(path)

    def _mode_changed(self, _event=None) -> None:
        enabled = self.mode_var.get() != "仅本地规则"
        self.mode_hint_var.set(
            "报告文本仅在本机处理" if not enabled else "本地初筛后调用 Qwen 复核候选"
        )
        state = "normal" if enabled and not self._running else "disabled"
        for widget in (
            self.api_key_entry,
            self.model_entry,
            self.base_url_entry,
            self.workers_spin,
            self.key_toggle_button,
        ):
            widget.configure(state=state)

    def _toggle_api_key(self) -> None:
        visible = not self.show_key_var.get()
        self.show_key_var.set(visible)
        self.api_key_entry.configure(show="" if visible else "●")
        self.key_toggle_button.configure(text="隐藏" if visible else "显示")

    def _start(self) -> None:
        if self._running:
            return
        source_text = self.input_var.get().strip()
        output_text = self.output_var.get().strip()
        source = Path(source_text).expanduser() if source_text else Path()
        if not source_text or not source.is_file() or source.suffix.lower() not in INPUT_EXTENSIONS:
            messagebox.showwarning("缺少输入", "请选择 .xlsx 文件或使用 .xls 后缀的新版 Excel 日报")
            return
        if not output_text or Path(output_text).suffix.lower() != ".xlsx":
            messagebox.showwarning("输出路径无效", "请选择有效的 .xlsx 输出文件")
            return
        output = Path(output_text).expanduser()
        if source.resolve() == output.resolve():
            messagebox.showwarning("输出路径无效", "输出文件不能覆盖输入文件")
            return

        selected = None if self.sheet_var.get() == "全部工作表" else [self.sheet_var.get()]
        ai_mode = self.mode_var.get() != "仅本地规则"
        if ai_mode:
            try:
                checker = self._create_semantic_checker()
                workers = int(self.ai_workers_var.get())
                if not 1 <= workers <= 8:
                    raise ValueError("AI 并发数必须在 1～8 之间")
            except Exception as exc:
                self._set_status("AI 设置无效", "error")
                messagebox.showerror("AI 设置无效", str(exc))
                return
            if not messagebox.askyesno(
                "确认发送脱敏报告文本",
                "Qwen AI 模式会把性别、检查所见和诊断印象发送到所填 API 地址。\n\n"
                "不会发送姓名、患者 ID、录入员或医生姓名。是否继续？",
            ):
                self._set_status("已取消 AI 检查", "warning")
                return
            runner = BatchRunner(self.engine, checker, workers)
        else:
            runner = BatchRunner(self.engine)

        # 必须在启动后台线程前重置；worker 入口绝不能 clear，否则会吞掉
        # 用户在线程尚未调度时发出的停止请求。
        runner.reset_stop()
        self.runner = runner
        self._task_sequence += 1
        task_id = self._task_sequence
        self._active_task_id = task_id
        self._stop_requested = False

        for value in self.count_vars.values():
            value.set("0")
        self.progress_var.set(0)
        self.progress_percent_var.set("0%")
        self._set_running(True)
        self._set_status("正在后台读取并校验 Excel…", "running")
        self._append_log(
            f"准备检查：模式={self.mode_var.get()}，工作表={self.sheet_var.get()}"
        )
        try:
            threading.Thread(
                target=self._worker,
                args=(task_id, runner, source, selected, output),
                daemon=True,
            ).start()
        except Exception as exc:
            self._failed("启动任务", str(exc) or type(exc).__name__)

    def _worker(
        self,
        task_id: int,
        runner: BatchRunner,
        source: Path,
        selected: list[str] | None,
        output: Path,
    ) -> None:
        stage = "读取 Excel"
        try:
            reports = read_reports(source, self.config_data, selected)
            if runner.stop_requested:
                self._post_task_event(task_id, "cancelled")
                return
            if not reports:
                self._post_task_event(task_id, "no_reports")
                return
            self._post_task_event(task_id, "loaded", len(reports))

            stage = "执行质检"
            counts = {"PASS": 0, "REVIEW": 0, "FAIL": 0, "errors": 0}

            def progress(done, total, result):
                if result:
                    counts[result.status.value] += 1
                else:
                    counts["errors"] += 1
                self._post_task_event(task_id, "progress", done, total, counts.copy())

            def log(message):
                self._post_task_event(task_id, "log", message)

            results, errors, stopped = runner.run(reports, progress, log)
            stopped = stopped or runner.stop_requested
            if stopped and not results and not errors:
                self._post_task_event(task_id, "cancelled")
                return

            final_output = output
            if stopped:
                final_output = output.with_name(f"{output.stem}_部分结果{output.suffix}")
            stage = "导出结果"
            self._post_task_event(task_id, "exporting")
            export_results(final_output, results, errors)
            self._post_task_event(
                task_id,
                "finished",
                final_output,
                stopped,
                len(results),
                len(errors),
            )
        except Exception as exc:
            self._post_task_event(task_id, "failed", stage, str(exc) or type(exc).__name__)

    def _post_task_event(self, task_id: int, event: str, *args: Any) -> None:
        self._worker_events.put((task_id, event, args))

    def _poll_worker_events(self) -> None:
        # 每轮限制处理数量，避免大批量日志让 Tk 事件循环长期得不到控制权。
        for _ in range(10):
            try:
                scan_id, event, args = self._sheet_events.get_nowait()
            except queue.Empty:
                break
            self._handle_sheet_event(scan_id, event, args)

        for _ in range(100):
            try:
                task_id, event, args = self._worker_events.get_nowait()
            except queue.Empty:
                break
            if task_id != self._active_task_id:
                continue
            if event == "loaded":
                self._reports_loaded(*args)
            elif event == "progress":
                self._update_progress(*args)
            elif event == "log":
                self._append_log(*args)
            elif event == "exporting":
                self._exporting()
            elif event == "finished":
                self._finished(*args)
            elif event == "no_reports":
                self._no_reports()
            elif event == "cancelled":
                self._cancelled()
            elif event == "failed":
                self._failed(*args)
        if not self._closing:
            self.after(50, self._poll_worker_events)

    def _reports_loaded(self, total: int) -> None:
        self._append_log(f"Excel 读取完成：共 {total} 条报告。")
        if not self._stop_requested:
            self._set_status(f"开始处理 {total} 条报告", "running")

    def _exporting(self) -> None:
        self.stop_button.configure(state="disabled")
        if not self._stop_requested:
            self._set_status("质检完成，正在后台导出 Excel…", "running")

    def _no_reports(self) -> None:
        self._set_running(False)
        self._active_task_id = None
        self._set_status("没有可处理的报告", "warning")
        self._append_log("所选范围内没有可处理的报告。")
        messagebox.showwarning("没有数据", "所选范围内没有可处理的报告")

    def _cancelled(self) -> None:
        self._set_running(False)
        self._active_task_id = None
        self._set_status("任务已停止，尚无可导出的完成结果", "warning")
        self._append_log("任务已停止；尚无完成结果，因此未生成部分结果文件。")

    def _create_semantic_checker(self) -> SemanticChecker:
        client = QwenClient(
            api_key=self.api_key_var.get(),
            model=self.model_var.get(),
            base_url=self.base_url_var.get(),
        )
        return SemanticChecker(self.config_data, client)

    def _stop(self) -> None:
        if not self._running or self._active_task_id is None:
            return
        self.stop_button.configure(state="disabled")
        self._stop_requested = True
        self.runner.stop()
        self._set_status("正在停止；当前 Excel 读取或已发出的 AI 请求结束后生效…", "warning")
        self._append_log("收到停止请求，正在整理已完成的结果。")

    def _update_progress(self, done, total, counts) -> None:
        percent = done / total * 100 if total else 100
        self.progress_var.set(percent)
        self.progress_percent_var.set(f"{percent:.0f}%")
        self.count_vars["processed"].set(str(done))
        for key, value in counts.items():
            self.count_vars[key].set(str(value))
        if not self._stop_requested:
            self._set_status(f"正在处理：{done}/{total}", "running")

    def _finished(self, output: Path, stopped: bool, completed: int, errors: int) -> None:
        self._last_output = output
        self._set_running(False)
        self._active_task_id = None
        state = "已停止并导出部分结果" if stopped else "检查完成"
        tone = "warning" if stopped or errors else "success"
        self._set_status(f"{state}：{completed} 条，运行异常 {errors} 条", tone)
        self._append_log(f"{state}：结果已保存到 {output}")
        messagebox.showinfo(state, f"结果已保存到：\n{output}")

    def _failed(self, stage: str, message: str) -> None:
        self._set_running(False)
        self._active_task_id = None
        title = f"{stage}失败"
        self._set_status(title, "error")
        self._append_log(f"{title}：{message}")
        messagebox.showerror(title, message)

    def _set_running(self, running: bool) -> None:
        self._running = running
        self.start_button.configure(
            state="disabled" if running or self._active_sheet_scan_id is not None else "normal"
        )
        self.stop_button.configure(state="normal" if running else "disabled")
        common_state = "disabled" if running else "normal"
        for widget in (
            self.input_entry,
            self.output_entry,
            self.input_button,
            self.output_button,
            self.local_mode_radio,
            self.ai_mode_radio,
            self.debug_button,
        ):
            widget.configure(state=common_state)
        self.sheet_box.configure(
            state="disabled" if running or self._active_sheet_scan_id is not None else "readonly"
        )
        self.open_result_button.configure(
            state="normal" if not running and self._last_output and self._last_output.exists() else "disabled"
        )
        self._mode_changed()

    def _set_status(self, text: str, tone: str = "idle") -> None:
        colors = {
            "idle": COLORS["slate"],
            "ready": COLORS["primary"],
            "running": COLORS["primary"],
            "success": COLORS["green"],
            "warning": COLORS["amber"],
            "error": COLORS["red"],
        }
        self.status_var.set(text)
        self.status_dot.configure(foreground=colors.get(tone, COLORS["slate"]))

    def _append_log(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log.configure(state="normal")
        self.log.insert("end", f"[{stamp}] {message}\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def _copy_log(self) -> None:
        content = self.log.get("1.0", "end-1c")
        if not content:
            return
        self.clipboard_clear()
        self.clipboard_append(content)
        self.copy_log_button.configure(text="已复制")
        self.after(1200, lambda: self.copy_log_button.configure(text="复制"))

    def _open_result(self) -> None:
        if not self._last_output or not self._last_output.exists():
            messagebox.showinfo("暂无结果", "请先完成一次检查")
            return
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", str(self._last_output)])
            elif os.name == "nt":
                os.startfile(self._last_output)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", str(self._last_output)])
        except OSError as exc:
            messagebox.showerror("无法打开结果", str(exc))

    def _open_debug(self) -> None:
        DebugWindow(self, self.engine, self._create_semantic_checker)

    def _on_close(self) -> None:
        if self._running and not messagebox.askyesno(
            "检查尚未结束",
            "关闭窗口会停止当前任务，已完成但尚未导出的结果可能丢失。仍要关闭吗？",
        ):
            return
        if self._running:
            self.runner.stop()
        self._closing = True
        self.destroy()


class DebugWindow(tk.Toplevel):
    def __init__(self, parent: ReportQCApp, engine: RuleEngine, checker_factory) -> None:
        super().__init__(parent)
        self.engine = engine
        self.checker_factory = checker_factory
        self._font = parent._font
        self._events: queue.Queue[tuple[str, tuple[Any, ...]]] = queue.Queue()
        self._ai_running = False
        self._privacy_confirmed = False
        self._issue_lookup: dict[str, Issue] = {}
        self.title("单条报告调试")
        self.geometry("960x740")
        self.minsize(800, 620)
        self.configure(background=COLORS["canvas"])
        self.transient(parent)
        self._build()
        self.after(100, self._poll_events)
        self.after_idle(lambda: self._center_over_parent(parent))

    def _build(self) -> None:
        root = ttk.Frame(self, style="App.TFrame", padding=16)
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(2, weight=1)

        title_row = ttk.Frame(root, style="App.TFrame")
        title_row.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ttk.Label(
            title_row,
            text="单条报告调试",
            foreground=COLORS["text"],
            background=COLORS["canvas"],
            font=(self._font, 17, "bold"),
        ).pack(side="left")
        ttk.Label(
            title_row,
            text="查看分句、测量值、规则命中和 AI 原始响应",
            style="CanvasMuted.TLabel",
        ).pack(side="left", padx=(12, 0))

        input_card = ttk.Frame(root, style="Card.TFrame", padding=14)
        input_card.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        input_card.columnconfigure(1, weight=1)
        input_card.columnconfigure(3, weight=1)
        ttk.Label(input_card, text="性别", style="Card.TLabel").grid(row=0, column=0, sticky="w")
        self.gender = ttk.Combobox(input_card, values=["男", "女", "未知"], state="readonly", width=10)
        self.gender.set("未知")
        self.gender.grid(row=0, column=1, sticky="w", padx=(8, 18))
        self.debug_status = tk.Label(
            input_card,
            text="等待输入",
            background=COLORS["slate_soft"],
            foreground=COLORS["slate"],
            padx=10,
            pady=4,
            font=(self._font, 9, "bold"),
        )
        self.debug_status.grid(row=0, column=3, sticky="e")

        ttk.Label(input_card, text="检查所见", style="Card.TLabel").grid(row=1, column=0, sticky="nw", pady=(10, 0))
        self.findings = tk.Text(
            input_card,
            height=5,
            wrap="word",
            relief="solid",
            borderwidth=1,
            padx=8,
            pady=6,
            highlightthickness=0,
            font=(self._font, 11),
        )
        self.findings.grid(row=1, column=1, columnspan=3, sticky="ew", padx=(8, 0), pady=(10, 0))
        ttk.Label(input_card, text="诊断印象", style="Card.TLabel").grid(row=2, column=0, sticky="nw", pady=(8, 0))
        self.diagnosis = tk.Text(
            input_card,
            height=3,
            wrap="word",
            relief="solid",
            borderwidth=1,
            padx=8,
            pady=6,
            highlightthickness=0,
            font=(self._font, 11),
        )
        self.diagnosis.grid(row=2, column=1, columnspan=3, sticky="ew", padx=(8, 0), pady=(8, 0))
        actions = ttk.Frame(input_card, style="Card.TFrame")
        actions.grid(row=3, column=1, columnspan=3, sticky="w", padx=(8, 0), pady=(10, 0))
        self.local_button = ttk.Button(
            actions,
            text="运行本地检查",
            style="Accent.TButton",
            command=self._run,
        )
        self.local_button.pack(side="left")
        self.ai_button = ttk.Button(
            actions,
            text="运行本地 + Qwen",
            style="Secondary.TButton",
            command=self._run_ai,
        )
        self.ai_button.pack(side="left", padx=8)

        notebook_card = ttk.Frame(root, style="Card.TFrame", padding=10)
        notebook_card.grid(row=2, column=0, sticky="nsew")
        notebook_card.columnconfigure(0, weight=1)
        notebook_card.rowconfigure(0, weight=1)
        self.notebook = ttk.Notebook(notebook_card)
        self.notebook.grid(row=0, column=0, sticky="nsew")
        self._build_parse_tab()
        self._build_issue_tab()
        self._build_ai_tab()

    def _build_parse_tab(self) -> None:
        tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=8)
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=1)
        self.notebook.add(tab, text="解析详情")
        self.output = tk.Text(
            tab,
            wrap="word",
            state="disabled",
            borderwidth=0,
            background="white",
            foreground=COLORS["text"],
            padx=10,
            pady=8,
            font=(self._font, 10),
        )
        self.output.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(tab, orient="vertical", command=self.output.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.output.configure(yscrollcommand=scroll.set)

    def _build_issue_tab(self) -> None:
        tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=8)
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=1)
        self.notebook.add(tab, text="问题列表")
        columns = ("level", "source", "rule", "section", "message")
        self.issue_tree = ttk.Treeview(tab, columns=columns, show="headings", selectmode="browse")
        headings = {
            "level": "级别",
            "source": "来源",
            "rule": "规则",
            "section": "位置",
            "message": "问题说明",
        }
        widths = {"level": 75, "source": 75, "rule": 85, "section": 90, "message": 480}
        for column in columns:
            self.issue_tree.heading(column, text=headings[column])
            self.issue_tree.column(column, width=widths[column], minwidth=60, stretch=column == "message")
        self.issue_tree.grid(row=0, column=0, sticky="nsew")
        tree_scroll = ttk.Scrollbar(tab, orient="vertical", command=self.issue_tree.yview)
        tree_scroll.grid(row=0, column=1, sticky="ns")
        self.issue_tree.configure(yscrollcommand=tree_scroll.set)
        self.issue_tree.tag_configure("ERROR", foreground=COLORS["red"])
        self.issue_tree.tag_configure("WARNING", foreground=COLORS["amber"])
        self.issue_tree.tag_configure("REVIEW", foreground=COLORS["primary"])
        self.issue_tree.bind("<<TreeviewSelect>>", self._show_issue_detail)

        ttk.Label(tab, text="证据与详情", style="Section.TLabel").grid(row=1, column=0, sticky="w", pady=(9, 4))
        self.issue_detail = tk.Text(
            tab,
            height=4,
            wrap="word",
            state="disabled",
            borderwidth=1,
            relief="solid",
            padx=8,
            pady=6,
            font=(self._font, 10),
        )
        self.issue_detail.grid(row=2, column=0, columnspan=2, sticky="ew")

    def _build_ai_tab(self) -> None:
        tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=8)
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=1)
        self.notebook.add(tab, text="AI 原始响应")
        self.ai_output = tk.Text(
            tab,
            wrap="word",
            state="disabled",
            borderwidth=0,
            background=COLORS["console"],
            foreground=COLORS["console_text"],
            padx=10,
            pady=8,
            font=("Menlo" if sys.platform == "darwin" else "Consolas", 10),
        )
        self.ai_output.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(tab, orient="vertical", command=self.ai_output.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.ai_output.configure(yscrollcommand=scroll.set)
        self._set_text(self.ai_output, "AI 尚未运行。")

    def _center_over_parent(self, parent: tk.Tk) -> None:
        self.update_idletasks()
        width = self.winfo_width()
        height = self.winfo_height()
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - width) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - height) // 2)
        self.geometry(f"{width}x{height}+{x}+{y}")

    def _run(self) -> None:
        report = self._report()
        issues = self.engine.check(report)
        self._render(report, issues)
        self._set_debug_status(f"本地检查完成：{len(issues)} 个问题", "success" if not issues else "warning")

    def _run_ai(self) -> None:
        if self._ai_running:
            return
        report = self._report()
        local_issues = self.engine.check(report)
        try:
            checker = self.checker_factory()
        except ValueError as exc:
            messagebox.showerror("AI 设置无效", str(exc), parent=self)
            return
        if not self._privacy_confirmed:
            confirmed = messagebox.askyesno(
                "确认发送脱敏报告文本",
                "单条调试会把性别、检查所见和诊断印象发送到所填 API 地址。\n\n"
                "不会发送姓名、患者 ID、录入员或医生姓名。是否继续？",
                parent=self,
            )
            if not confirmed:
                self._set_debug_status("已取消 AI 检查", "warning")
                return
            self._privacy_confirmed = True
        self._render(report, local_issues)
        self._set_ai_running(True)
        self._set_debug_status("正在调用 Qwen…", "running")
        self._set_text(self.ai_output, "正在调用 Qwen，请稍候…")

        def work() -> None:
            try:
                result = checker.check(report, local_issues)
                self._events.put(("ai_done", (report, local_issues, result)))
            except Exception as exc:
                self._events.put(("ai_error", (str(exc),)))

        threading.Thread(target=work, daemon=True).start()

    def _poll_events(self) -> None:
        try:
            while True:
                event, args = self._events.get_nowait()
                if event == "ai_done":
                    self._finish_ai(*args)
                elif event == "ai_error":
                    self._fail_ai(*args)
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(100, self._poll_events)

    def _finish_ai(
        self,
        report: Report,
        local_issues: list[Issue],
        result: SemanticCheckResult,
    ) -> None:
        self._set_ai_running(False)
        self._render(report, local_issues, result)
        if result.status.value == "FAILED":
            self._set_debug_status("AI 调用失败", "error")
        else:
            self._set_debug_status(f"AI 检查完成：{len(result.issues)} 个结果", "success")

    def _fail_ai(self, message: str) -> None:
        self._set_ai_running(False)
        self._set_debug_status("AI 调用失败", "error")
        self._set_text(self.ai_output, message)
        messagebox.showerror("AI 调用失败", message, parent=self)

    def _set_ai_running(self, running: bool) -> None:
        self._ai_running = running
        state = "disabled" if running else "normal"
        self.local_button.configure(state=state)
        self.ai_button.configure(state=state)
        self.gender.configure(state="disabled" if running else "readonly")
        self.findings.configure(state="disabled" if running else "normal")
        self.diagnosis.configure(state="disabled" if running else "normal")

    def _set_debug_status(self, text: str, tone: str) -> None:
        palette = {
            "running": (COLORS["primary_soft"], COLORS["primary"]),
            "success": (COLORS["green_soft"], COLORS["green"]),
            "warning": (COLORS["amber_soft"], COLORS["amber"]),
            "error": (COLORS["red_soft"], COLORS["red"]),
        }
        background, foreground = palette.get(tone, (COLORS["slate_soft"], COLORS["slate"]))
        self.debug_status.configure(text=text, background=background, foreground=foreground)

    def _report(self) -> Report:
        return Report(
            sheet_name="调试",
            excel_row=1,
            report_id="DEBUG!1",
            gender=self.gender.get(),
            findings=self.findings.get("1.0", "end").strip(),
            diagnosis=self.diagnosis.get("1.0", "end").strip(),
            supervisor_name="调试",
        )

    def _base_lines(self, report: Report, issues: list[Issue]) -> list[str]:
        finding_clauses = split_clauses(report.findings, "FINDINGS")
        diagnosis_clauses = split_clauses(report.diagnosis, "DIAGNOSIS")
        lines = [f"标准化性别：{normalize_gender(report.gender)}", "", "分句结果："]
        clauses = finding_clauses + diagnosis_clauses
        lines.extend(f"  {clause.id}: {clause.text}" for clause in clauses)
        if not clauses:
            lines.append("  （无）")
        lines.append("\n测量值：")
        measurements_found = False
        for clause in clauses:
            measurements = extract_measurements(clause.text)
            if measurements:
                measurements_found = True
            lines.extend(
                f"  {clause.id}: {measurement.text} -> {measurement.values} {measurement.unit}"
                for measurement in measurements
            )
        if not measurements_found:
            lines.append("  （无）")
        lines.append("\n规则结果概览：")
        lines.extend(f"  [{issue.level}] {issue.rule_id} {issue.message}" for issue in issues)
        if not issues:
            lines.append("  无问题")
        return lines

    def _render(
        self,
        report: Report,
        local_issues: list[Issue],
        ai_result: SemanticCheckResult | None = None,
    ) -> None:
        all_issues = [*local_issues, *(ai_result.issues if ai_result else [])]
        self._display(self._base_lines(report, all_issues))
        for item in self.issue_tree.get_children():
            self.issue_tree.delete(item)
        self._issue_lookup.clear()
        for issue in all_issues:
            iid = self.issue_tree.insert(
                "",
                "end",
                values=(issue.level.value, issue.source, issue.rule_id, issue.section, issue.message),
                tags=(issue.level.value,),
            )
            self._issue_lookup[iid] = issue
        self._set_text(
            self.issue_detail,
            "请选择一条问题查看证据。" if all_issues else "本次检查未发现问题。",
        )
        if all_issues:
            first = self.issue_tree.get_children()[0]
            self.issue_tree.selection_set(first)
            self.issue_tree.focus(first)
            self._show_issue_detail()

        if ai_result is None:
            self._set_text(self.ai_output, "AI 尚未运行。")
            return
        ai_lines = [
            f"AI 状态：{ai_result.status.value}",
            f"Token：输入 {ai_result.input_tokens} / 输出 {ai_result.output_tokens}",
        ]
        if ai_result.system_message:
            ai_lines.append(f"系统消息：{ai_result.system_message}")
        ai_lines.extend(["", "原始 JSON：", ai_result.raw_json or "（无）"])
        self._set_text(self.ai_output, "\n".join(ai_lines))

    def _show_issue_detail(self, _event=None) -> None:
        selected = self.issue_tree.selection()
        if not selected:
            return
        issue = self._issue_lookup.get(selected[0])
        if not issue:
            return
        lines = [f"规则：{issue.rule_id} {issue.rule_name}", f"说明：{issue.message}"]
        if issue.finding_evidence:
            lines.append(f"所见证据：{issue.finding_evidence}")
        if issue.diagnosis_evidence:
            lines.append(f"诊断证据：{issue.diagnosis_evidence}")
        if issue.organ:
            lines.append(f"器官：{issue.organ}")
        if issue.side:
            lines.append(f"侧别：{issue.side}")
        if issue.confidence is not None:
            lines.append(f"AI 置信度：{issue.confidence:.2f}")
        self._set_text(self.issue_detail, "\n".join(lines))

    def _display(self, lines: list[str]) -> None:
        self._set_text(self.output, "\n".join(lines))

    @staticmethod
    def _set_text(widget: tk.Text, text: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")


def main() -> None:
    try:
        config_data = load_config()
    except (OSError, ValueError) as exc:
        dialog_root = tk.Tk()
        dialog_root.withdraw()
        messagebox.showerror("配置文件错误", str(exc), parent=dialog_root)
        dialog_root.destroy()
        return
    app = ReportQCApp(config_data)
    app.mainloop()


if __name__ == "__main__":
    main()
