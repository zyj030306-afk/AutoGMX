#!/usr/bin/env python3
"""Zero-third-party-dependency graphical installer for AutoGMX.

The scientific desktop UI uses PySide6 after installation.  This bootstrap UI
uses tkinter so it can inspect the machine and install that private environment
before any third-party Python package exists.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Callable

if sys.version_info < (3, 10):
    version = ".".join(map(str, sys.version_info[:3]))
    raise SystemExit(f"AutoGMX 可视化安装器需要 Python 3.10 或更高版本；当前解释器为 {version}。请运行 Start-AutoGMX-Installer.bat 创建私有 Python 环境。")

from installer.gromacs_acceleration import (
    RECOMMENDED_GROMACS_VERSIONS, gromacs_version_matches, normalize_gromacs_version_request,
)
from installer.common import InstallerError, redact, validate_private_directory
from installer.install_progress import parse_progress_line

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError as exc:  # pragma: no cover - depends on system Python build
    raise SystemExit("当前 Python 不包含 tkinter。请运行 python install.py install，或安装 python3-tk。") from exc


ROOT = Path(os.environ.get("AUTOGMX_APP_ROOT", Path(__file__).resolve().parent)).expanduser().resolve()
DEFAULT_PREFIX = Path(os.environ.get("AUTOGMX_RUNTIME_PREFIX", ROOT / "runtime")).expanduser().resolve()
INSTALLER = ROOT / "install.py"
FROZEN = bool(getattr(sys, "frozen", False))


def _is_windows_administrator() -> bool:
    if os.name != "nt":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


class VisualInstaller(tk.Tk):
    """Responsive installer window backed by the audited install.py CLI."""

    COLORS = {
        "bg": "#EAF0F4",
        "surface": "#FFFFFF",
        "surface_alt": "#F4F7F9",
        "ink": "#17242E",
        "muted": "#607383",
        "border": "#D3DEE6",
        "accent": "#0E8A8F",
        "accent_dark": "#096B70",
        "accent_soft": "#DDF0F0",
        "console": "#0D1D26",
        "console_text": "#C4E5E1",
        "danger": "#B23A2E",
    }

    def __init__(self) -> None:
        super().__init__()
        self.title("AutoGMX 可视化安装器")
        width = max(760, min(1180, self.winfo_screenwidth() - 64))
        height = max(600, min(840, self.winfo_screenheight() - 80))
        self.geometry(f"{width}x{height}")
        self.minsize(min(940, width), min(680, height))
        self.configure(background=self.COLORS["bg"])
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.events: queue.Queue[tuple] = queue.Queue()
        self.process: subprocess.Popen[str] | None = None
        self.current_action = ""
        self.on_success: Callable[[], None] | None = None
        self.action_buttons: list[ttk.Button] = []
        self.candidate_by_item: dict[str, dict] = {}
        self.existing_gmx_path: str | None = None
        self._task_started_monotonic: float | None = None
        self._progress_percent: int | None = None
        self._progress_stage = ""

        privileged_resume = os.environ.get("AUTOGMX_VISUAL_ADMIN_RESUME", "") == "1"
        self.mode = tk.StringVar(
            value=os.environ.get("AUTOGMX_VISUAL_MODE", "auto")
        )
        self.prefix = tk.StringVar(value=str(DEFAULT_PREFIX))
        self.gromacs_prefix = tk.StringVar(
            value=os.environ.get(
                "AUTOGMX_VISUAL_GROMACS_PREFIX",
                str(DEFAULT_PREFIX / ("gromacs-windows" if os.name == "nt" else "gromacs")),
            )
        )
        self.gromacs_version = tk.StringVar(
            value=os.environ.get(
                "AUTOGMX_VISUAL_GROMACS_VERSION",
                "latest" if os.name == "nt" else "auto",
            )
        )
        self.gromacs_acceleration = tk.StringVar(
            value=os.environ.get("AUTOGMX_VISUAL_GROMACS_ACCELERATION", "auto")
        )
        self.proxy = tk.StringVar()
        self.offline = tk.StringVar(
            value=os.environ.get("AUTOGMX_VISUAL_OFFLINE", "")
        )
        self.allow_admin = tk.BooleanVar(
            value=privileged_resume and _is_windows_administrator(),
        )
        self.smoke_test = tk.BooleanVar(value=False)
        self.install_full_scan = tk.BooleanVar(value=False)
        # Keep first install portable: a reusable/native GROMACS plus the
        # AutoGMX desktop does not require WSL or administrator rights.  The
        # Linux-only ligand toolchain is an explicit optional feature and can
        # also be added later from Environment Management.
        self.install_ligand_environment = tk.BooleanVar(value=privileged_resume)
        self.install_build_tools = tk.BooleanVar(
            value=os.environ.get("AUTOGMX_VISUAL_INSTALL_BUILD_TOOLS", "1") != "0"
        )
        self.auto_launch = tk.BooleanVar(value=True)
        self.network_check = tk.BooleanVar(value=True)
        self.summary = tk.StringVar(value="尚未检测。建议先点击“检测系统”。")
        self.selected_gmx = tk.StringVar(value="尚未选择已有 GROMACS。auto 将优先查找并复用合格版本。")
        self.mode_help = tk.StringVar(value="自动：优先复用已有 GROMACS；没有时再选择兼容安装路线。")
        self.install_scope = tk.StringVar(value="推荐核心安装：不启用 WSL，不需要管理员权限或重启。")
        self.validation_message = tk.StringVar(value="")
        self._wsl_distribution_available: bool | None = None
        self.progress_text = tk.StringVar(value="就绪")
        self.rail_labels: list[tk.Label] = []
        self._build_style()
        self._build_ui()
        resumed_gmx = os.environ.get("AUTOGMX_VISUAL_EXISTING_GMX", "").strip()
        if privileged_resume:
            self._wsl_distribution_available = False
        if resumed_gmx:
            self.existing_gmx_path = resumed_gmx
            self.mode.set("existing")
            self.selected_gmx.set(
                f"管理员模式将继续复用已验证的 GROMACS：{resumed_gmx}\n"
                "本次仅为安装缺失的 WSL2 自动配体环境而提权。"
            )
        self._mode_changed()
        self.after(100, self._poll_events)

    def _build_style(self) -> None:
        p = self.COLORS
        style = ttk.Style(self)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        self.option_add("*Font", ("Microsoft YaHei UI", 9))
        self.option_add("*TCombobox*Listbox.font", ("Microsoft YaHei UI", 9))
        style.configure("TFrame", background=p["bg"])
        style.configure("Card.TFrame", background=p["surface"], relief="flat")
        style.configure("Card.TLabel", background=p["surface"], foreground=p["ink"])
        style.configure(
            "CardTitle.TLabel", background=p["surface"], foreground=p["ink"],
            font=("Microsoft YaHei UI", 12, "bold"),
        )
        style.configure(
            "Eyebrow.TLabel", background=p["surface"], foreground=p["accent_dark"],
            font=("Bahnschrift SemiBold", 9),
        )
        style.configure(
            "Hint.TLabel", background=p["surface"], foreground=p["muted"],
            font=("Microsoft YaHei UI", 9),
        )
        style.configure(
            "Readout.TLabel", background=p["surface_alt"], foreground=p["ink"],
            padding=(10, 8), relief="flat",
        )
        style.configure(
            "Scope.TLabel", background=p["accent_soft"], foreground=p["accent_dark"],
            padding=(10, 7), font=("Microsoft YaHei UI", 9, "bold"),
        )
        style.configure(
            "Error.TLabel", background=p["surface"], foreground=p["danger"],
            font=("Microsoft YaHei UI", 9, "bold"),
        )
        style.configure(
            "TButton", background=p["surface"], foreground=p["ink"],
            bordercolor=p["border"], lightcolor=p["surface"], darkcolor=p["border"],
            padding=(11, 7), relief="flat",
        )
        style.map(
            "TButton", background=[("active", p["surface_alt"]), ("pressed", p["accent_soft"])],
            bordercolor=[("focus", p["accent"]), ("active", p["accent"])],
        )
        style.configure(
            "Primary.TButton", background=p["accent"], foreground="#FFFFFF",
            bordercolor=p["accent_dark"], lightcolor=p["accent"], darkcolor=p["accent_dark"],
            font=("Microsoft YaHei UI", 9, "bold"), padding=(15, 8),
        )
        style.map(
            "Primary.TButton",
            background=[("active", p["accent_dark"]), ("pressed", p["accent_dark"]), ("disabled", p["border"])],
            foreground=[("disabled", p["muted"])],
        )
        style.configure(
            "Secondary.TButton", background=p["surface"], foreground=p["accent_dark"],
            bordercolor=p["accent"], font=("Microsoft YaHei UI", 9, "bold"),
        )
        style.configure("TCheckbutton", background=p["surface"], foreground=p["ink"], padding=(0, 2))
        style.map("TCheckbutton", background=[("active", p["surface"])])
        style.configure(
            "TEntry", fieldbackground=p["surface"], foreground=p["ink"],
            bordercolor=p["border"], padding=6,
        )
        style.configure(
            "TCombobox", fieldbackground=p["surface"], background=p["surface"],
            foreground=p["ink"], bordercolor=p["border"], padding=5,
        )
        style.map("TCombobox", bordercolor=[("focus", p["accent"])])
        style.configure(
            "Treeview", background=p["surface"], fieldbackground=p["surface"],
            foreground=p["ink"], bordercolor=p["border"], rowheight=27,
        )
        style.map("Treeview", background=[("selected", p["accent_soft"])], foreground=[("selected", p["ink"])])
        style.configure(
            "Treeview.Heading", background=p["surface_alt"], foreground=p["muted"],
            bordercolor=p["border"], padding=(6, 5), font=("Microsoft YaHei UI", 9, "bold"),
        )
        style.configure("TNotebook", background=p["surface"], borderwidth=0)
        style.configure(
            "TNotebook.Tab", background=p["surface_alt"], foreground=p["muted"],
            padding=(14, 7), borderwidth=0, font=("Microsoft YaHei UI", 9, "bold"),
        )
        style.map(
            "TNotebook.Tab", background=[("selected", p["accent_soft"])],
            foreground=[("selected", p["accent_dark"])],
        )
        style.configure(
            "Signal.Horizontal.TProgressbar", troughcolor="#17303A", background=p["accent"],
            bordercolor="#17303A", lightcolor=p["accent"], darkcolor=p["accent"], thickness=12,
        )

    def _build_ui(self) -> None:
        p = self.COLORS
        viewport = ttk.Frame(self)
        viewport.pack(fill="both", expand=True)
        canvas = tk.Canvas(
            viewport, background=p["bg"], borderwidth=0, highlightthickness=0,
        )
        viewport_scroll = ttk.Scrollbar(viewport, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=viewport_scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        viewport_scroll.pack(side="right", fill="y")
        outer = ttk.Frame(canvas, padding=(18, 16))
        canvas_window = canvas.create_window((0, 0), window=outer, anchor="nw")
        outer.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(canvas_window, width=event.width))
        canvas.bind_all("<MouseWheel>", self._scroll_viewport)
        self._viewport_canvas = canvas

        hero = tk.Frame(outer, background=p["console"], padx=18, pady=10)
        hero.pack(fill="x")
        hero_copy = tk.Frame(hero, background=p["console"]); hero_copy.pack(fill="x")
        tk.Label(
            hero_copy, text="AUTOGMX  /  ENVIRONMENT CALIBRATION", background=p["console"],
            foreground="#71C6C2", font=("Bahnschrift SemiBold", 9),
        ).pack(anchor="w")
        tk.Label(
            hero_copy, text="把这台电脑校准为分子动力学工作站", background=p["console"],
            foreground="#FFFFFF", font=("Microsoft YaHei UI", 17, "bold"),
        ).pack(anchor="w", pady=(2, 2))
        tk.Label(
            hero_copy,
            text="检测已有 GROMACS，选择 CPU/CUDA 与安装位置，然后完成可复用的 AutoGMX 环境。",
            background=p["console"], foreground="#A9BEC8", font=("Microsoft YaHei UI", 9),
        ).pack(anchor="w")
        rail = tk.Frame(hero, background=p["console"]); rail.pack(fill="x", pady=(8, 0))
        for index, title in enumerate(("检测电脑", "选择方案", "安装组件", "运行验证")):
            label = tk.Label(
                rail, text=f"{index + 1:02d}  {title}", anchor="w", padx=10, pady=5,
                background="#17303A", foreground="#91A8B3", font=("Microsoft YaHei UI", 9, "bold"),
            )
            label.pack(side="left", fill="x", expand=True, padx=(0 if index == 0 else 4, 0))
            self.rail_labels.append(label)
        self._set_stage(0)

        content = ttk.Frame(outer); content.pack(fill="both", expand=True, pady=(12, 10))
        content.columnconfigure(0, weight=5)
        content.columnconfigure(1, weight=6)
        content.rowconfigure(0, weight=1)
        detect_frame = ttk.Frame(content, style="Card.TFrame", padding=14)
        config_frame = ttk.Frame(content, style="Card.TFrame", padding=14)
        detect_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        config_frame.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        ttk.Label(detect_frame, text="01 / SYSTEM PROBE", style="Eyebrow.TLabel").pack(anchor="w")
        ttk.Label(detect_frame, text="检测系统与已有环境", style="CardTitle.TLabel").pack(anchor="w", pady=(1, 8))
        ttk.Label(
            detect_frame, textvariable=self.summary, wraplength=470, justify="left", style="Readout.TLabel",
        ).pack(fill="x", pady=(0, 9))
        button_row = ttk.Frame(detect_frame, style="Card.TFrame"); button_row.pack(fill="x", pady=(0, 7))
        self._button(button_row, "检测电脑", self.detect, style="Secondary.TButton").pack(side="left", padx=(0, 6))
        self._button(button_row, "快速查找 GROMACS", lambda: self.scan(False)).pack(side="left", padx=(0, 6))
        self._button(button_row, "完整扫盘…", lambda: self.scan(True)).pack(side="left")
        ttk.Checkbutton(detect_frame, text="检测网络是否可用于下载", variable=self.network_check).pack(anchor="w", pady=(0, 6))

        ttk.Label(detect_frame, text="可复用的科学计算环境", style="Hint.TLabel").pack(anchor="w", pady=(2, 4))
        tree_holder = ttk.Frame(detect_frame, style="Card.TFrame"); tree_holder.pack(fill="both", expand=True)
        self.candidates = ttk.Treeview(tree_holder, columns=("kind", "version", "status", "path"), show="headings", height=7)
        for column, title, width in (("kind", "类型", 78), ("version", "版本", 72), ("status", "状态", 76), ("path", "位置", 245)):
            self.candidates.heading(column, text=title); self.candidates.column(column, width=width, minwidth=70)
        candidate_scroll = ttk.Scrollbar(tree_holder, orient="vertical", command=self.candidates.yview)
        self.candidates.configure(yscrollcommand=candidate_scroll.set)
        self.candidates.bind("<<TreeviewSelect>>", self._candidate_selected)
        self.candidates.pack(side="left", fill="both", expand=True); candidate_scroll.pack(side="right", fill="y")

        ttk.Label(config_frame, text="02 / INSTALL PROFILE", style="Eyebrow.TLabel").pack(anchor="w")
        ttk.Label(config_frame, text="制定安装方案", style="CardTitle.TLabel").pack(anchor="w", pady=(1, 8))
        tabs = ttk.Notebook(config_frame)
        tabs.pack(fill="both", expand=True)
        profile_tab = ttk.Frame(tabs, style="Card.TFrame", padding=(8, 10, 8, 6))
        options_tab = ttk.Frame(tabs, style="Card.TFrame", padding=(8, 10, 8, 6))
        tabs.add(profile_tab, text="安装方案")
        tabs.add(options_tab, text="路径、网络与验证")

        self.mode_combo = ttk.Combobox(
            profile_tab, textvariable=self.mode, values=("auto", "existing", "source", "micromamba", "system", "wsl", "docker"), state="readonly"
        )
        self.mode_combo.bind("<<ComboboxSelected>>", self._mode_changed)
        self._form_row(profile_tab, "安装模式", self.mode_combo)
        ttk.Label(
            profile_tab, textvariable=self.selected_gmx, wraplength=470, justify="left", style="Readout.TLabel",
        ).pack(fill="x", pady=(1, 5))
        self._path_row(profile_tab, "AutoGMX 位置", self.prefix, self._choose_prefix)
        version_combo = ttk.Combobox(
            profile_tab,
            textvariable=self.gromacs_version,
            values=RECOMMENDED_GROMACS_VERSIONS,
            state="normal",
        )
        self._form_row(profile_tab, "GROMACS 版本", version_combo)
        acceleration = ttk.Combobox(
            profile_tab,
            textvariable=self.gromacs_acceleration,
            values=("auto", "cuda", "cpu"),
            state="readonly",
        )
        self._form_row(profile_tab, "计算加速", acceleration)
        ttk.Label(
            profile_tab,
            text="auto 在宿主机本地优先 CUDA，不可用时回退 CPU；支持 GROMACS 2020+。",
            wraplength=470, justify="left", style="Hint.TLabel",
        ).pack(fill="x", padx=(112, 0), pady=(0, 5))
        ttk.Label(
            profile_tab,
            text=(
                "核心分析环境随 AutoGMX 自动下载并验证：NumPy、SciPy、Pandas、"
                "Matplotlib、Seaborn、Plotly、Pillow、MDAnalysis 和 GROMACS 分析命令。"
            ),
            wraplength=470, justify="left", style="Hint.TLabel",
        ).pack(fill="x", pady=(2, 4))
        self.ligand_environment_check = ttk.Checkbutton(
            profile_tab,
            text="可选：安装 WSL2 自动配体环境（AmberTools、ACPYPE、Open Babel）",
            variable=self.install_ligand_environment,
            command=self._install_options_changed,
        )
        self.ligand_environment_check.pack(anchor="w", pady=(3, 2))
        ttk.Label(
            profile_tab, textvariable=self.install_scope, wraplength=470, justify="left", style="Scope.TLabel",
        ).pack(fill="x", pady=(5, 0))

        self._path_row(
            profile_tab,
            "GROMACS 新安装位置",
            self.gromacs_prefix,
            self._choose_gromacs_prefix,
        )
        ttk.Label(
            profile_tab,
            text="点击“浏览…”可指定本机目录；复用已有 GROMACS 时不会移动或覆盖已有安装。",
            wraplength=470, justify="left", style="Hint.TLabel",
        ).pack(fill="x", padx=(112, 0), pady=(0, 5))
        ttk.Checkbutton(
            profile_tab,
            text="缺少时自动安装 VS 2022 C++ Build Tools（无需预装 winget）",
            variable=self.install_build_tools,
            command=self._install_options_changed,
        ).pack(anchor="w", pady=(2, 4))
        self._form_row(options_tab, "HTTPS 代理", ttk.Entry(options_tab, textvariable=self.proxy))
        self._path_row(options_tab, "离线安装包", self.offline, self._choose_offline)
        ttk.Checkbutton(options_tab, text="安装前执行完整扫盘", variable=self.install_full_scan).pack(anchor="w", pady=2)
        ttk.Checkbutton(options_tab, text="安装后运行真实 10 ps 双肽验证", variable=self.smoke_test).pack(anchor="w", pady=2)
        ttk.Checkbutton(options_tab, text="安装通过后直接进入分子文件选择", variable=self.auto_launch).pack(anchor="w", pady=2)
        ttk.Checkbutton(
            options_tab, text="允许执行安装计划中明确列出的管理员操作",
            variable=self.allow_admin, command=self._install_options_changed,
        ).pack(anchor="w", pady=2)
        self.validation_message_label = ttk.Label(
            config_frame, textvariable=self.validation_message, wraplength=500, justify="left", style="Error.TLabel",
        )
        action_row = ttk.Frame(config_frame, style="Card.TFrame"); action_row.pack(fill="x", pady=(8, 4))
        self._validation_anchor = action_row
        self.validation_message.trace_add("write", self._validation_message_changed)
        self._button(action_row, "查看安装计划", self.plan).pack(side="left", padx=(0, 8))
        self.install_button = self._button(action_row, "开始安装", self.install, style="Primary.TButton")
        self.install_button.pack(side="left")
        self.cancel_button = ttk.Button(action_row, text="取消当前任务", command=self.cancel, state="disabled")
        self.cancel_button.pack(side="left", padx=8)
        maintenance_row = ttk.Frame(config_frame, style="Card.TFrame")
        maintenance_row.pack(fill="x", pady=(0, 4))
        ttk.Label(
            maintenance_row, text="环境维护", style="Hint.TLabel",
        ).pack(side="left", padx=(0, 8))
        self.check_existing_button = self._button(
            maintenance_row, "只检查已有环境", self.verify_existing
        )
        self.check_existing_button.pack(side="left", padx=(0, 8))
        self.remove_old_environment_button = self._button(
            maintenance_row, "选择并卸载环境…", self.remove_old_environment
        )
        self.remove_old_environment_button.pack(side="left", padx=(0, 8))
        self.remove_gromacs_button = self._button(
            maintenance_row, "卸载 GROMACS…", self.remove_gromacs
        )
        self.remove_gromacs_button.pack(side="left")

        console = tk.Frame(outer, background=p["console"], padx=12, pady=10)
        console.pack(fill="both", expand=True)
        console_header = tk.Frame(console, background=p["console"]); console_header.pack(fill="x", pady=(0, 7))
        tk.Label(
            console_header, text="INSTALL STREAM  /  实时日志", background=p["console"],
            foreground="#71C6C2", font=("Bahnschrift SemiBold", 9),
        ).pack(side="left")
        tk.Label(
            console_header, textvariable=self.progress_text, background=p["console"],
            foreground="#C4E5E1", font=("Microsoft YaHei UI", 9),
        ).pack(side="right")
        self.progress = ttk.Progressbar(console, mode="indeterminate", maximum=100, style="Signal.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(0, 7))
        log_holder = tk.Frame(console, background=p["console"]); log_holder.pack(fill="both", expand=True)
        self.log = tk.Text(
            log_holder, wrap="word", height=4, font=("Cascadia Mono", 9), state="disabled",
            background=p["console"], foreground=p["console_text"], insertbackground="white",
            selectbackground=p["accent"], relief="flat", borderwidth=0,
        )
        log_scroll = ttk.Scrollbar(log_holder, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=log_scroll.set)
        self.log.pack(side="left", fill="both", expand=True); log_scroll.pack(side="right", fill="y")

        footer = ttk.Frame(outer); footer.pack(fill="x", pady=(8, 0))
        ttk.Button(footer, text="安装报告", command=self.open_report).pack(side="left")
        ttk.Button(footer, text="日志目录", command=self.open_log_directory).pack(side="left", padx=(6, 0))
        ttk.Button(footer, text="操作手册", command=self.open_user_guide).pack(side="left", padx=(6, 0))
        ttk.Button(footer, text="启动 AutoGMX", command=self.launch_app, style="Secondary.TButton").pack(side="right", padx=(0, 8))
        self.next_button = ttk.Button(
            footer, text="下一步：进入模拟设置 →",
            command=lambda: self.launch_app(auto_close=True), state="disabled",
            style="Primary.TButton",
        )
        self.next_button.pack(side="right")

    def _button(self, parent, text: str, command, style: str | None = None) -> ttk.Button:
        button = ttk.Button(parent, text=text, command=command, style=style or "TButton")
        self.action_buttons.append(button)
        return button

    @staticmethod
    def _form_row(parent, label: str, widget) -> None:
        row = ttk.Frame(parent, style="Card.TFrame"); row.pack(fill="x", pady=4)
        ttk.Label(row, text=label, width=15, style="Card.TLabel").pack(side="left")
        # Callers create the input with the card as its Tk master.  Pack it
        # explicitly into this descendant row so fields do not become
        # side-by-side siblings that inflate the whole window width.
        widget.pack(in_=row, side="left", fill="x", expand=True)

    def _path_row(self, parent, label: str, variable: tk.StringVar, chooser) -> None:
        row = ttk.Frame(parent, style="Card.TFrame"); row.pack(fill="x", pady=4)
        ttk.Label(row, text=label, width=15, style="Card.TLabel").pack(side="left")
        ttk.Entry(row, textvariable=variable).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="浏览…", command=chooser).pack(side="left", padx=(6, 0))

    def _choose_prefix(self) -> None:
        path = filedialog.askdirectory(title="选择安装目录", initialdir=self.prefix.get() or str(ROOT))
        if path:
            self.prefix.set(path)
            self.validation_message.set("")

    def _choose_gromacs_prefix(self) -> None:
        initial = self.gromacs_prefix.get().strip() or str(self._prefix_path() / "gromacs")
        path = filedialog.askdirectory(title="选择 GROMACS 安装目录", initialdir=initial)
        if path:
            self.gromacs_prefix.set(path)

    def _choose_offline(self) -> None:
        path = filedialog.askdirectory(title="选择离线包目录", initialdir=self.offline.get() or str(ROOT))
        if path: self.offline.set(path)

    def _prefix_path(self) -> Path:
        path = Path(self.prefix.get().strip() or DEFAULT_PREFIX).expanduser()
        return (path if path.is_absolute() else ROOT / path).resolve()

    def _set_stage(self, active: int) -> None:
        for index, label in enumerate(self.rail_labels):
            if index < active:
                label.configure(background="#143F43", foreground="#8AD3CE")
            elif index == active:
                label.configure(background=self.COLORS["accent"], foreground="#FFFFFF")
            else:
                label.configure(background="#17303A", foreground="#91A8B3")

    def _validation_message_changed(self, *_args) -> None:
        if self.validation_message.get():
            if not self.validation_message_label.winfo_manager():
                self.validation_message_label.pack(
                    fill="x", before=self._validation_anchor, pady=(7, 0),
                )
        else:
            self.validation_message_label.pack_forget()

    def _scroll_viewport(self, event) -> None:
        delta = getattr(event, "delta", 0)
        if delta:
            self._viewport_canvas.yview_scroll(-1 if delta > 0 else 1, "units")

    def _validate_options(self, *, require_gromacs: bool = False) -> bool:
        try:
            validate_private_directory(self._prefix_path(), "AutoGMX 安装位置")
            if self.gromacs_prefix.get().strip():
                validate_private_directory(self.gromacs_prefix.get().strip(), "GROMACS 安装目录")
            if self.offline.get().strip() and not Path(self.offline.get().strip()).expanduser().is_dir():
                raise InstallerError("所选离线包目录不存在或不是文件夹")
            if self.proxy.get().strip():
                parsed = urllib.parse.urlparse(self.proxy.get().strip())
                if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                    raise InstallerError("HTTPS 代理必须是完整的 http:// 或 https:// 地址")
            if require_gromacs and self.mode.get() == "existing" and not self.existing_gmx_path:
                raise InstallerError("existing 模式需要先从扫描结果中选择一个已验证的 GROMACS")
        except (InstallerError, OSError, ValueError) as exc:
            self.validation_message.set(f"请修正：{exc}")
            messagebox.showerror("安装设置需要修正", str(exc))
            return False
        self.validation_message.set("")
        return True

    def _ligand_environment_record_ready(self) -> bool:
        record = self._prefix_path() / "install" / "wsl-ligand-environment.json"
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
            return str(data.get("status") or "").upper() == "PASS"
        except (OSError, ValueError, json.JSONDecodeError):
            return False

    def _install_options_changed(self) -> None:
        mode = self.mode.get()
        ligand = self.install_ligand_environment.get()
        if mode == "existing" and self.existing_gmx_path and not ligand:
            self.install_scope.set(
                "兼容路线：复用已有 GROMACS，只安装 AutoGMX 核心环境；不需要 WSL、管理员权限或重启。"
            )
        elif ligand:
            if self._wsl_distribution_available is True:
                self.install_scope.set(
                    "完整路线：复用现有 WSL2 并检查/安装自动配体工具；通常不需要 Windows 管理员权限。"
                )
            elif self._wsl_distribution_available is False:
                self.install_scope.set(
                    "完整路线：当前未发现可用 WSL2；需要管理员授权，安装后可能重启。"
                )
            else:
                self.install_scope.set(
                    "完整路线：尚未检测 WSL2；若系统缺失，将需要管理员授权和重启。"
                )
        elif mode == "wsl":
            self.install_scope.set(
                "WSL GROMACS 路线：若电脑尚无 WSL2，需要管理员授权和重启。"
            )
        else:
            self.install_scope.set(
                "推荐核心安装：暂不安装 WSL 配体工具；以后可在“环境管理”中添加。"
            )

    def _review_optional_admin_scope(self) -> bool:
        """Resolve optional WSL/admin conflicts before starting a long install."""
        optional_wsl_needs_admin = (
            self.install_ligand_environment.get()
            and self._wsl_distribution_available is not True
        )
        core_wsl_needs_admin = (
            os.name == "nt"
            and self.mode.get() == "wsl"
            and not self.existing_gmx_path
            and self._wsl_distribution_available is not True
        )
        build_tools_needs_admin = False
        if (
            os.name == "nt"
            and self.install_build_tools.get()
            and self.mode.get() in {"auto", "source", "micromamba"}
            and not self.existing_gmx_path
        ):
            from installer.windows_msvc import find_msvc_installation
            build_tools_needs_admin = find_msvc_installation() is None
        if optional_wsl_needs_admin and self.existing_gmx_path and not self.allow_admin.get():
            choice = messagebox.askyesnocancel(
                "选择兼容安装路线",
                "已有 GROMACS 可以直接使用，但这台电脑尚未检测到可用的 WSL2。"
                "可选的 ACPYPE/AmberTools 环境需要管理员权限，并可能要求重启。\n\n"
                "选择“是”：允许管理员操作并继续完整安装。\n"
                "选择“否”：只安装核心程序并复用 GROMACS，以后再添加 WSL。\n"
                "选择“取消”：返回修改设置。",
            )
            if choice is None:
                return False
            if choice:
                self.allow_admin.set(True)
            else:
                self.install_ligand_environment.set(False)
                optional_wsl_needs_admin = False

        needs_admin = optional_wsl_needs_admin or core_wsl_needs_admin or build_tools_needs_admin
        if needs_admin and not self.allow_admin.get():
            if not messagebox.askyesno(
                "安装路线需要管理员权限",
                "当前选择需要安装 WSL2 或 Windows C++ Build Tools。是否允许计划中明确列出的"
                "管理员操作？选择“否”将返回设置页，不会执行任何系统修改。",
            ):
                return False
            self.allow_admin.set(True)

        if needs_admin and os.name == "nt" and not _is_windows_administrator():
            if not messagebox.askyesno(
                "需要 Windows UAC",
                "当前安装窗口没有管理员权限。继续需要重新打开管理员版可视安装器，"
                "Windows 会显示 UAC 确认。\n\n是否现在请求管理员权限并重新打开？",
            ):
                self.allow_admin.set(False)
                self._install_options_changed()
                return False
            self._restart_elevated()
            return False
        self._install_options_changed()
        return True

    def _restart_elevated(self) -> bool:
        """Restart this visual installer through UAC, preserving the route."""
        try:
            import ctypes

            os.environ["AUTOGMX_RUNTIME_PREFIX"] = str(self._prefix_path())
            os.environ["AUTOGMX_VISUAL_ADMIN_RESUME"] = "1"
            os.environ["AUTOGMX_VISUAL_MODE"] = self.mode.get()
            os.environ["AUTOGMX_VISUAL_GROMACS_PREFIX"] = self.gromacs_prefix.get().strip()
            os.environ["AUTOGMX_VISUAL_GROMACS_VERSION"] = self.gromacs_version.get().strip() or "auto"
            os.environ["AUTOGMX_VISUAL_GROMACS_ACCELERATION"] = self.gromacs_acceleration.get()
            os.environ["AUTOGMX_VISUAL_INSTALL_BUILD_TOOLS"] = (
                "1" if self.install_build_tools.get() else "0"
            )
            os.environ["AUTOGMX_VISUAL_OFFLINE"] = self.offline.get().strip()
            if self.existing_gmx_path:
                os.environ["AUTOGMX_VISUAL_EXISTING_GMX"] = self.existing_gmx_path
            parameters = "" if FROZEN else subprocess.list2cmdline([str(Path(__file__).resolve())])
            result = int(ctypes.windll.shell32.ShellExecuteW(
                None, "runas", sys.executable, parameters, str(ROOT), 1,
            ))
            if result <= 32:
                raise OSError(f"ShellExecuteW 返回 {result}")
        except (AttributeError, OSError, ValueError) as exc:
            messagebox.showerror(
                "无法请求管理员权限",
                f"UAC 启动失败：{exc}\n\n可先取消 WSL2 配体环境完成核心安装，"
                "再从环境管理中添加。",
            )
            return False
        self.after(150, self.destroy)
        return True

    def _base_options(self) -> list[str]:
        options = [
            "--prefix", str(self._prefix_path()),
            "--gromacs-acceleration", self.gromacs_acceleration.get(),
            "--gromacs-version", self.gromacs_version.get().strip() or "auto",
        ]
        if self.proxy.get().strip(): options += ["--proxy", self.proxy.get().strip()]
        if self.gromacs_prefix.get().strip():
            options += ["--gromacs-prefix", self.gromacs_prefix.get().strip()]
        return options

    def detect(self) -> None:
        if not self._validate_options():
            return
        args = ["detect", "--prefix", str(self._prefix_path())]
        if self.proxy.get().strip(): args += ["--proxy", self.proxy.get().strip()]
        if not self.network_check.get(): args.append("--no-network")
        self._run("系统检测", args, self._load_system_profile)

    def scan(self, full: bool) -> None:
        if not self._validate_options():
            return
        if full and not messagebox.askyesno(
            "确认全盘扫描", "全盘扫描不修改文件，但可能持续约两分钟。扫描会按时间和目录数量自动停止。继续吗？"
        ):
            return
        args = ["scan", "--prefix", str(self._prefix_path())]
        args += ["--full"] if full else ["--timeout", "15", "--max-directories", "6000", "--max-depth", "5"]
        self._run("全盘扫描" if full else "快速扫描", args, self._load_scan_report)

    def plan(self) -> None:
        if not self._validate_options(require_gromacs=True):
            return
        args = ["plan", "--mode", self.mode.get(), *self._base_options()]
        if self.install_ligand_environment.get(): args.append("--with-ligand-environment")
        if self.install_build_tools.get(): args.append("--install-build-tools")
        if self.existing_gmx_path and self.mode.get() in {"auto", "existing"}:
            args += ["--existing-gmx", self.existing_gmx_path]
        if self.install_full_scan.get(): args.append("--full-scan")
        self._run("生成安装计划", args)

    def install(self) -> None:
        mode = self.mode.get()
        if not self._validate_options(require_gromacs=True):
            return
        if not self._review_optional_admin_scope():
            return
        ligand_scope = (
            "安装/检查 WSL2 自动配体环境"
            if self.install_ligand_environment.get()
            else "不安装 WSL2 配体环境（可稍后添加）"
        )
        warning = (
            f"准备执行 {mode!r} 安装模式。\n\n"
            f"运行环境目录：{self.prefix.get()}\n"
            f"GROMACS 安装目录：{self.gromacs_prefix.get().strip() or '自动选择'}\n"
            f"GROMACS 版本：{self.gromacs_version.get().strip() or 'auto'}\n"
            f"GROMACS 加速版本：{self.gromacs_acceleration.get()}\n"
            f"配体工具：{ligand_scope}\n"
            f"Windows C++ 工具：{'缺少时自动安装' if self.install_build_tools.get() else '仅检查'}\n"
            f"管理员操作：{'已允许' if self.allow_admin.get() else '不允许'}\n"
            "下载会执行 SHA256 校验；系统级操作只有勾选授权后才允许。\n\n继续吗？"
        )
        if not messagebox.askyesno("确认安装", warning):
            return
        self.next_button.configure(state="disabled")
        args = ["install", "--mode", mode, *self._base_options(), "--yes", "--configure-path"]
        if self.install_ligand_environment.get(): args.append("--with-ligand-environment")
        if self.install_build_tools.get(): args.append("--install-build-tools")
        if self.existing_gmx_path and mode in {"auto", "existing"}:
            args += ["--existing-gmx", self.existing_gmx_path]
        if self.offline.get().strip(): args += ["--offline", self.offline.get().strip()]
        if self.allow_admin.get(): args.append("--allow-admin")
        if self.smoke_test.get(): args.append("--run-smoke-test")
        if self.install_full_scan.get(): args.append("--full-scan")
        self._run("安装 AutoGMX", args, self._installation_finished)

    def verify_existing(self) -> None:
        """Validate an existing private environment without installing it."""
        if not self._validate_options():
            return
        record = self._prefix_path() / "install" / "installation.json"
        if not record.is_file():
            messagebox.showerror(
                "没有可检查的环境",
                f"所选运行环境没有 AutoGMX 安装记录：\n{record}\n\n"
                "请改为点击“开始安装”，或选择原来的运行环境目录。",
            )
            return
        self.next_button.configure(state="disabled")
        self._run(
            "检查已有 AutoGMX 环境（不下载、不重装）",
            ["verify", "--prefix", str(self._prefix_path())],
            lambda: self._installation_finished(existing_only=True),
        )

    def remove_old_environment(self) -> None:
        """Scan all candidates, then require an explicit single selection."""
        if not self._validate_options():
            return
        prefix = self._prefix_path()
        self._run(
            "扫描可选择的 Conda 环境",
            ["list-conda-environments", "--prefix", str(prefix)],
            self._show_conda_environment_selector,
        )

    def _show_conda_environment_selector(self) -> None:
        report = self._prefix_path() / "logs" / "conda-environment-candidates.json"
        payload = json.loads(report.read_text(encoding="utf-8"))
        candidates = [
            item for item in payload.get("environments", []) if isinstance(item, dict)
        ]
        if not candidates:
            messagebox.showinfo("没有环境", "没有扫描到可显示的 Conda/Miniforge 环境。")
            return

        dialog = tk.Toplevel(self)
        dialog.title("选择要卸载的环境")
        dialog.geometry("980x460")
        dialog.minsize(760, 360)
        dialog.transient(self)
        dialog.grab_set()
        ttk.Label(
            dialog,
            text=(
                "请选择一项。外部环境也可卸载，但会增加确认；整个 Conda 基座会明确提示"
                "它将删除其中全部环境。没有可用管理器/卸载器的项目仍受保护。"
            ),
            wraplength=920,
        ).pack(fill="x", padx=16, pady=(14, 8))
        tree = ttk.Treeview(
            dialog,
            columns=("state", "backend", "name", "path"),
            show="headings",
            selectmode="browse",
        )
        for column, title, width in (
            ("state", "状态", 90), ("backend", "后端", 130),
            ("name", "环境", 250), ("path", "位置", 470),
        ):
            tree.heading(column, text=title)
            tree.column(column, width=width, stretch=column in {"name", "path"})
        tree.pack(fill="both", expand=True, padx=16, pady=8)
        by_id = {str(item.get("environment_id")): item for item in candidates}
        first = None
        first_removable = None
        for item in candidates:
            identifier = str(item.get("environment_id"))
            removable = bool(item.get("removable"))
            tree.insert("", "end", iid=identifier, values=(
                "可卸载" if removable else "受保护",
                str(item.get("backend") or ""),
                str(item.get("display_name") or ""),
                str(item.get("path") or ""),
            ))
            first = first or identifier
            if removable and first_removable is None:
                first_removable = identifier
        selected = first_removable or first
        if selected:
            tree.selection_set(selected)
            tree.focus(selected)

        detail = tk.StringVar(value="选择一项后显示保护依据。")
        ttk.Label(dialog, textvariable=detail, wraplength=920).pack(
            fill="x", padx=16, pady=(2, 8),
        )

        def selection_changed(_event=None) -> None:
            selection = tree.selection()
            item = by_id.get(selection[0]) if selection else None
            detail.set(str(item.get("reason") or "") if item else "请选择一个环境。")

        tree.bind("<<TreeviewSelect>>", selection_changed)
        selection_changed()

        buttons = ttk.Frame(dialog)
        buttons.pack(fill="x", padx=16, pady=(0, 14))
        ttk.Button(buttons, text="取消", command=dialog.destroy).pack(side="right")

        def remove_selected() -> None:
            selection = tree.selection()
            item = by_id.get(selection[0]) if selection else None
            if item is None:
                messagebox.showinfo("尚未选择", "请先选择一个环境。", parent=dialog)
                return
            if not bool(item.get("removable")):
                messagebox.showinfo(
                    "环境受保护",
                    str(item.get("reason") or "该环境不属于 AutoGMX，不能删除。"),
                    parent=dialog,
                )
                return
            warning = (
                "只会卸载下面选中的一个环境：\n\n"
                f"名称：{item.get('display_name')}\n"
                f"后端：{item.get('backend')}\n"
                f"位置：{item.get('path')}\n\n"
                "其他 Conda 环境、WSL 发行版、GROMACS、源码、模拟项目和轨迹均保留。"
                "请先关闭正在使用该环境的 AutoGMX、Python、Conda 和 ACPYPE 进程。\n\n"
                "确认卸载这一项吗？"
            )
            if not messagebox.askyesno("确认卸载所选环境", warning, parent=dialog):
                return
            extra_flags: list[str] = []
            if str(item.get("ownership")) == "external":
                if not messagebox.askyesno(
                    "再次确认外部环境",
                    "该环境不是 AutoGMX 创建的。删除后其他软件、脚本或研究项目可能无法运行。\n\n"
                    f"确认仍要删除：{item.get('path')}？",
                    parent=dialog,
                ):
                    return
                extra_flags.append("--allow-external")
            if bool(item.get("base_environment")):
                if not messagebox.askyesno(
                    "确认删除整个 Conda 基座",
                    "这是 Miniconda/Miniforge/Conda 的 base 根目录。继续会删除该基座及其中"
                    "所有子环境，而不只是一个环境。\n\n确认删除整个基座吗？",
                    parent=dialog,
                ):
                    return
                extra_flags.append("--allow-base")
            environment_id = str(item.get("environment_id"))
            dialog.destroy()
            self.next_button.configure(state="disabled")
            self._run(
                "卸载所选 Conda 环境",
                [
                    "remove-conda-environment", "--prefix", str(self._prefix_path()),
                    "--environment-id", environment_id, "--yes", *extra_flags,
                ],
                self._old_environment_removed,
            )

        ttk.Button(
            buttons, text="卸载选中项", command=remove_selected,
        ).pack(side="right", padx=(0, 8))

    def _old_environment_removed(self) -> None:
        self.next_button.configure(state="disabled")
        report_path = self._prefix_path() / "logs" / "selected-environment-removal.json"
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            report = {}
        deferred = report.get("deferred_cleanup") if isinstance(report, dict) else []
        deferred = deferred if isinstance(deferred, list) else []
        if str(report.get("status") or "") == "PASS_WITH_DEFERRED_CLEANUP" or deferred:
            paths = "\n".join(
                f"- {item.get('path')}（清理进程 PID：{item.get('cleanup_pid') or '未启动'}）"
                for item in deferred if isinstance(item, dict)
            )
            self.summary.set("原环境已隔离；被占用的残留正在后台重试清理。")
            messagebox.showwarning(
                "环境已隔离，残留等待清理",
                "原环境路径已移走，不能再作为 AutoGMX 环境使用；但下列被占用目录尚未完成磁盘清理：\n\n"
                f"{paths or '- 详见卸载报告'}\n\n"
                "请关闭仍在使用 Python、Conda、Micromamba 或 AutoGMX 的窗口。"
                "稍后再次点击“选择并卸载环境…”可复查并重试。\n\n"
                f"报告：{report_path}",
            )
            return
        self.summary.set("所选环境已卸载；其他环境、项目和诊断日志均已保留。")
        messagebox.showinfo(
            "所选环境已卸载",
            "只删除了刚才明确选择的一个环境。\n"
            "其他 Conda 环境、GROMACS、WSL 发行版、源码和模拟项目未删除。\n\n"
            "可以再次点击“选择并卸载环境…”查看剩余项目。",
        )

    def remove_gromacs(self) -> None:
        """Remove only a GROMACS installation proven to be AutoGMX-owned."""
        if not self._validate_options():
            return
        prefix = self._prefix_path()
        try:
            from installer.gromacs_cleanup import plan_gromacs_removal
            plan = plan_gromacs_removal(prefix)
        except Exception as exc:  # noqa: BLE001 - user-facing maintenance boundary
            messagebox.showerror("无法生成 GROMACS 卸载计划", str(exc))
            return
        if not plan.get("removable"):
            messagebox.showinfo(
                "GROMACS 受保护",
                str(plan.get("reason") or "该 GROMACS 不属于 AutoGMX，不能从这里卸载。")
                + "\n\n如果这是手动安装或系统包，请使用它自己的卸载器/包管理器。",
            )
            return
        warning = (
            "即将卸载安装记录确认由 AutoGMX 创建的 GROMACS。\n\n"
            f"安装模式：{plan.get('mode')}\n"
            f"执行后端：{plan.get('backend')}\n"
            f"删除目录：{plan.get('target')}\n"
            f"GROMACS 命令：{plan.get('gromacs_command')}\n\n"
            f"{plan.get('warning') or ''}\n\n"
            "明确保留：所有 MD 项目、轨迹、分析结果、AutoGMX 源码、日志、"
            "用户自行安装或复用的其他 GROMACS。\n\n"
            "请先停止全部 gmx/mdrun 进程。确认继续吗？"
        )
        if not messagebox.askyesno("确认卸载 AutoGMX GROMACS", warning):
            return
        self.next_button.configure(state="disabled")
        self._run(
            "卸载 AutoGMX 安装的 GROMACS",
            ["remove-gromacs", "--prefix", str(prefix), "--yes"],
            self._gromacs_removed,
        )

    def _gromacs_removed(self) -> None:
        self.next_button.configure(state="disabled")
        self.summary.set("AutoGMX 安装的 GROMACS 已卸载；项目、轨迹和外部 GROMACS 已保留。")
        messagebox.showinfo(
            "GROMACS 已卸载",
            "AutoGMX 创建的 GROMACS 目录和对应 Windows 代理已删除。\n"
            "用户项目、轨迹、分析结果、外部/系统 GROMACS 均未删除。\n\n"
            "如需继续模拟，请点击“开始安装”重新选择 GROMACS 版本和安装位置。",
        )

    def _run(self, action: str, args: list[str], on_success: Callable[[], None] | None = None) -> None:
        if self.process and self.process.poll() is None:
            messagebox.showinfo("任务进行中", "请等待当前任务完成，或先取消。")
            return
        if "检测" in action or "扫描" in action:
            self._set_stage(0)
        elif "计划" in action:
            self._set_stage(1)
        elif "安装" in action:
            self._set_stage(2)
        else:
            self._set_stage(3)
        display_args: list[str] = []
        hide_next = False
        for argument in args:
            if hide_next:
                display_args.append("<redacted>"); hide_next = False
            else:
                display_args.append(argument)
                hide_next = argument == "--proxy"
        self._append_log(redact(f"\n===== {action} =====\n$ {sys.executable} {INSTALLER.name} {' '.join(display_args)}\n"))
        self.current_action = action; self.on_success = on_success
        self.validation_message.set("")
        self._task_started_monotonic = time.monotonic()
        self._progress_percent = None
        self._progress_stage = f"正在{action}"
        self.progress.configure(mode="indeterminate", maximum=100)
        self.progress["value"] = 0
        self.progress_text.set(f"正在{action}…"); self.progress.start(12)
        for button in self.action_buttons: button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        command = ([sys.executable, "--run-installer-cli", *args] if FROZEN else [sys.executable, "-u", str(INSTALLER), *args])
        child_environment = os.environ.copy()
        child_environment["PYTHONUTF8"] = "1"
        child_environment["PYTHONIOENCODING"] = "utf-8"
        if FROZEN:
            # This is a new, independent one-file application instance.  It
            # must own its extraction directory instead of borrowing ours.
            child_environment["PYINSTALLER_RESET_ENVIRONMENT"] = "1"

        def worker() -> None:
            try:
                self.process = subprocess.Popen(
                    command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    env=child_environment,
                    text=True, encoding="utf-8", errors="replace", bufsize=1, shell=False,
                    creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
                )
                assert self.process.stdout is not None
                for line in self.process.stdout:
                    self.events.put(("line", line))
                code = self.process.wait()
                self.events.put(("done", code))
            except OSError as exc:
                self.events.put(("line", f"无法启动任务：{exc}\n")); self.events.put(("done", 127))

        threading.Thread(target=worker, daemon=True).start()

    def _poll_events(self) -> None:
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "line": self._handle_output_line(event[1])
                elif event[0] == "done": self._task_done(int(event[1]))
        except queue.Empty:
            pass
        self._update_elapsed_display()
        self.after(100, self._poll_events)

    @staticmethod
    def _format_elapsed(seconds: float) -> str:
        total = max(0, int(seconds))
        hours, remainder = divmod(total, 3600)
        minutes, secs = divmod(remainder, 60)
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"

    def _handle_output_line(self, line: str) -> None:
        payload = parse_progress_line(line)
        if payload is None:
            self._append_log(line)
            return
        try:
            percent = max(0, min(100, int(payload.get("percent", 0))))
        except (TypeError, ValueError):
            percent = 0
        stage = str(payload.get("stage") or self.current_action or "安装")
        self.progress.stop()
        self.progress.configure(mode="determinate", maximum=100)
        self.progress["value"] = percent
        self._progress_percent = percent
        self._progress_stage = stage
        event = str(payload.get("event") or "progress")
        if event == "check":
            checks = payload.get("checks") or []
            item = checks[-1] if checks and isinstance(checks[-1], dict) else {}
            symbol = "通过" if item.get("ok") else "失败"
            self._append_log(
                f"[检查{symbol}] {item.get('name', '安装检查')}：{item.get('detail', '')}\n"
            )
        elif event == "progress":
            detail = str(payload.get("detail") or "")
            self._append_log(f"[阶段进度 {percent:3d}%] {stage}" + (f"：{detail}" if detail else "") + "\n")
        elif event == "done":
            self._append_log(
                f"[安装状态] {payload.get('status', '')}：{payload.get('detail', '')}\n"
            )
        self._update_elapsed_display()

    def _update_elapsed_display(self) -> None:
        if self._task_started_monotonic is None or not self.current_action:
            return
        elapsed = self._format_elapsed(time.monotonic() - self._task_started_monotonic)
        if self._progress_percent is None:
            self.progress_text.set(f"{self._progress_stage} · 已用 {elapsed}")
        else:
            self.progress_text.set(f"{self._progress_percent}% · {self._progress_stage} · 已用 {elapsed}")

    def _task_done(self, code: int) -> None:
        self.progress.stop(); self.cancel_button.configure(state="disabled")
        for button in self.action_buttons: button.configure(state="normal")
        action = self.current_action; callback = self.on_success
        self.process = None; self.current_action = ""; self.on_success = None
        self._task_started_monotonic = None
        if code == 0:
            if self._progress_percent is not None:
                self.progress.configure(mode="determinate", maximum=100)
                self.progress["value"] = 100
            self.progress_text.set(f"{action}完成")
            self._append_log(f"===== {action}完成 =====\n")
            if callback:
                try: callback()
                except (OSError, ValueError, json.JSONDecodeError) as exc: self._append_log(f"读取结果失败：{exc}\n")
        else:
            self.progress_text.set(f"{action}失败（{code}）")
            self._append_log(f"===== {action}失败，退出码 {code} =====\n")
            log_path = self._prefix_path() / "install" / "install.log"
            self.validation_message.set(f"{action}失败：请查看日志末尾，修正设置后可直接重试。")
            messagebox.showerror(
                "任务失败",
                f"{action}失败（退出码 {code}）。\n\n"
                f"日志：{log_path}\n\n"
                "请查看窗口下方日志末尾；也可点击“打开日志目录”后发送 install.log。"
                "修正设置后无需重装已完成部分，直接重试即可。",
            )

    def cancel(self) -> None:
        if self.process and self.process.poll() is None and messagebox.askyesno("取消任务", "终止当前任务吗？已完成的缓存下载会保留供下次续传。"):
            self.process.terminate(); self.progress_text.set("正在取消…")

    def _append_log(self, text: str) -> None:
        self.log.configure(state="normal"); self.log.insert("end", text); self.log.see("end"); self.log.configure(state="disabled")

    def _load_system_profile(self) -> None:
        path = self._prefix_path() / "install" / "system-profile.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        tools = data.get("tools") if isinstance(data.get("tools"), dict) else {}
        self._wsl_distribution_available = bool(tools.get("wsl_distribution"))
        gpu = data.get("gpu_model") or "未检测到"
        cuda = data.get("cuda_version")
        recommended = "本机 CUDA 候选（安装时检查 CUDA Toolkit）" if data.get("gpu_vendor") == "NVIDIA" and cuda else "本机 CPU"
        gmx = data.get("gromacs_version") or "未找到"
        self.summary.set(
            f"系统：{data.get('os_name')} {data.get('architecture')}\n"
            f"CPU：{data.get('cpu_model')}（{data.get('cpu_cores')} 核）\n"
            f"内存：{data.get('memory_gib')} GiB；磁盘可用：{data.get('disk_free_gib')} GiB\n"
            f"GPU：{gpu}" + (f"；驱动 CUDA：{cuda}" if cuda else "") + f"\n"
            f"自动安装建议：{recommended}；已有 GROMACS：{gmx}"
        )
        self._populate_candidates(data.get("installed_candidates", []))
        self._install_options_changed()

    def _load_scan_report(self) -> None:
        path = self._prefix_path() / "install" / "disk-scan-report.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        candidates = data.get("candidates", [])
        self.summary.set(
            f"扫描 {data.get('scanned_directories')} 个目录，用时 {data.get('elapsed_seconds')} 秒；"
            f"找到 {len(candidates)} 个候选。" + (f" 已提前停止：{data.get('stop_reason')}" if data.get("truncated") else "")
        )
        self._populate_candidates(candidates)

    def _populate_candidates(self, candidates: list[dict]) -> None:
        for item in self.candidates.get_children(): self.candidates.delete(item)
        self.candidate_by_item.clear()
        reusable: dict | None = None
        requested = self.gromacs_version.get()
        try:
            requested = normalize_gromacs_version_request(requested)
        except ValueError:
            requested = None
        for candidate in candidates:
            status = "可复用" if candidate.get("valid") and candidate.get("supported", True) else ("版本过旧" if candidate.get("valid") else "验证失败")
            item = self.candidates.insert("", "end", values=(candidate.get("kind"), candidate.get("version") or "-", status, candidate.get("path")))
            self.candidate_by_item[item] = candidate
            if (
                reusable is None and requested is not None
                and candidate.get("kind") == "gromacs" and candidate.get("valid")
                and candidate.get("supported", True)
                and gromacs_version_matches(candidate.get("version"), requested)
            ):
                reusable = candidate
        if reusable:
            self._select_existing_gromacs(reusable)
        else:
            self.existing_gmx_path = None
            self.selected_gmx.set("没有发现符合所选版本的 GROMACS；自动模式会安装对应版本。")
            self.install_button.configure(text="开始安装")
            self._mode_changed()

    def _candidate_selected(self, _event=None) -> None:
        selection = self.candidates.selection()
        if not selection:
            return
        candidate = self.candidate_by_item.get(selection[0], {})
        if candidate.get("kind") == "gromacs" and candidate.get("valid") and candidate.get("supported", True):
            self.gromacs_version.set("auto")
            self._select_existing_gromacs(candidate)

    def _select_existing_gromacs(self, candidate: dict) -> None:
        self.existing_gmx_path = str(candidate["path"])
        self.mode.set("existing")
        # A prior verified ligand environment can be reused safely. Otherwise
        # keep it optional so existing-GROMACS machines do not unexpectedly
        # require WSL installation, elevation, or reboot.
        self.install_ligand_environment.set(self._ligand_environment_record_ready())
        if not self.install_ligand_environment.get():
            self.allow_admin.set(False)
        self.selected_gmx.set(
            f"将直接复用 GROMACS {candidate.get('version') or '未知版本'}：{self.existing_gmx_path}\n"
            "不会重复下载 GROMACS；默认只创建 AutoGMX 图形界面和分析环境，不强制安装 WSL。"
        )
        self._mode_changed()

    def _mode_changed(self, _event=None) -> None:
        if self.mode.get() == "docker" and self.gromacs_version.get() == "latest":
            self.gromacs_version.set("auto")
        descriptions = {
            "auto": "自动：优先复用符合所选版本的宿主机 GROMACS；否则安装到本地目录。",
            "existing": "复用：使用已验证的 GROMACS，只建立 AutoGMX 图形与分析环境。",
            "source": "本机源码：从校验过的官方源码构建到所选宿主机目录；Windows 需要 Visual Studio C++ Build Tools。",
            "micromamba": "隔离环境：Linux/macOS 在本地环境安装；Windows 自动转为本机源码构建 GROMACS。",
            "wsl": "WSL2（手动兼容模式）：只在明确选择时使用；不会作为 Windows auto 默认路线。",
            "docker": "Docker：提供容器命令行运行环境，不提供本机 AutoGMX 桌面窗口。",
            "system": "系统包管理器：可能需要管理员权限，仅适合受支持的 Linux。",
        }
        self.mode_help.set(descriptions.get(self.mode.get(), "请选择安装模式。"))
        if self.mode.get() == "existing" and self.existing_gmx_path:
            self.install_button.configure(text="下一步：复用已有 GROMACS（核心安装）→")
        else:
            self.install_button.configure(text="开始安装")
        self._install_options_changed()

    def _installation_finished(self, existing_only: bool = False) -> None:
        report = self._prefix_path() / "install" / "installation-report.json"
        if report.is_file():
            data = json.loads(report.read_text(encoding="utf-8"))
            if data.get("success"):
                self._set_stage(3)
                mode = data.get("plan", {}).get("mode")
                if mode == "docker":
                    self.next_button.configure(state="disabled")
                    self.progress_text.set("Docker 安装通过；桌面界面未启动")
                    messagebox.showinfo(
                        "Docker 安装完成",
                        "Docker 模式已通过自检，但它只提供容器命令行，不支持本机桌面窗口。\n\n"
                        "如需安装后自动进入可视化模拟界面，请重新选择 auto、wsl、micromamba 或 existing 模式。",
                    )
                    return
                environment_result = ""
                installation_record = (
                    self._prefix_path() / "install" / "installation.json"
                )
                if not existing_only and installation_record.is_file():
                    try:
                        installation_data = json.loads(
                            installation_record.read_text(encoding="utf-8")
                        )
                        environment_state = (
                            installation_data.get("python_environment") or {}
                        )
                        action = str(environment_state.get("last_action") or "")
                        environment_result = {
                            "reuse": "已复用并重新验证原有 Python/科学环境。",
                            "repair-in-place": "已在原目录补齐缺失包并重新验证，无需整体重装。",
                            "fresh-create": "此前没有完整环境，现已创建并验证。",
                            "recover-non-conda-once": "已隔离不完整残留，并创建、验证新环境。",
                            "recover-package-cache-once": "已修复私有包缓存并重新验证环境。",
                        }.get(action, "")
                    except (OSError, TypeError, ValueError, json.JSONDecodeError):
                        environment_result = ""
                self.next_button.configure(state="normal")
                self.progress_text.set(
                    "已有环境检查通过，准备进入模拟界面…" if existing_only else "安装通过，准备进入模拟界面…"
                )
                self._append_log(
                    "已有环境只读检查和全部必需自检已通过。\n"
                    if existing_only
                    else "安装和必需自检已通过。"
                    + (f"{environment_result}\n" if environment_result else "\n")
                )
                if self.auto_launch.get():
                    self.after(300, lambda: self.launch_app(auto_close=True))
                else:
                    messagebox.showinfo(
                        "已有环境可用" if existing_only else "安装完成",
                        ("现有环境检查已通过，没有重新下载或安装。" if existing_only else "安装和必需自检已通过。")
                        + (f"\n\n{environment_result}" if environment_result else "")
                        + "\n\n可以点击“启动 AutoGMX”。",
                    )
            else:
                self.next_button.configure(state="disabled")
                messagebox.showerror(
                    "已有环境检查未通过" if existing_only else "安装检查未通过",
                    ("现有环境有必需检查未通过；没有执行下载或重装。" if existing_only else "安装结束，但有必需检查未通过；")
                    + "不会自动进入模拟界面，请先查看报告。",
                )
        else:
            self.next_button.configure(state="disabled")
            messagebox.showinfo("安装命令完成", "安装命令已经完成。WSL 首次启用时可能需要重启后再次执行。")

    def open_report(self) -> None:
        path = self._prefix_path() / "install" / "installation-report.html"
        if path.is_file(): webbrowser.open(path.resolve().as_uri())
        else: messagebox.showinfo("尚无报告", "完成安装或运行自检后才会生成 HTML 报告。")

    def open_log_directory(self) -> None:
        if not self._validate_options():
            return
        path = self._prefix_path() / "install"
        path.mkdir(parents=True, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(path)  # type: ignore[attr-defined]
            else:
                webbrowser.open(path.resolve().as_uri())
        except OSError as exc:
            messagebox.showerror("无法打开日志目录", f"{path}\n\n{exc}")

    def open_user_guide(self) -> None:
        path = ROOT / "USER_GUIDE.md"
        if path.is_file():
            webbrowser.open(path.resolve().as_uri())
        else:
            messagebox.showerror("手册缺失", f"未找到详细操作手册：{path}")

    def launch_app(self, auto_close: bool = False) -> None:
        try:
            command = (
                [sys.executable, "--launch-autogmx", "gui", "--new-project"]
                if FROZEN else [sys.executable, str(ROOT / "launcher.py"), "gui", "--new-project"]
            )
            environment = os.environ.copy()
            environment["AUTOGMX_APP_ROOT"] = str(ROOT)
            environment["AUTOGMX_RUNTIME_PREFIX"] = str(self._prefix_path())
            environment["PYTHONUTF8"] = "1"
            environment["PYTHONIOENCODING"] = "utf-8"
            if FROZEN:
                environment["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
            log_path = self._prefix_path() / "install" / "gui-launch.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8", errors="replace") as handle:
                handle.write("\n===== 启动 AutoGMX 主界面 =====\n")
                handle.write("$ " + " ".join(command) + "\n")
                handle.flush()
                process = subprocess.Popen(
                    command, cwd=ROOT, env=environment, shell=False,
                    stdout=handle, stderr=subprocess.STDOUT,
                    creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
                )
            self.progress_text.set("正在打开“选择文件与参数设置”…")
            self.after(1800, lambda: self._finish_transition(process, log_path, auto_close))
        except OSError as exc:
            messagebox.showerror("启动失败", str(exc))

    @staticmethod
    def _launch_log_tail(path: Path, limit: int = 2400) -> str:
        try:
            return path.read_text(encoding="utf-8", errors="replace")[-limit:].strip()
        except OSError as exc:
            return f"无法读取启动日志：{exc}"

    def _finish_transition(self, process: subprocess.Popen, log_path: Path, auto_close: bool) -> None:
        if process.poll() is None:
            self.progress_text.set("AutoGMX 主界面已打开")
            if auto_close:
                self.destroy()
            return
        self.progress_text.set("主界面启动失败")
        self.next_button.configure(state="normal", text="重试：进入模拟设置 →")
        detail = self._launch_log_tail(log_path)
        runtime_gui_log = self._prefix_path() / "logs" / "gui.log"
        runtime_detail = self._launch_log_tail(runtime_gui_log) if runtime_gui_log.is_file() else ""
        combined = (detail + "\n" + runtime_detail).strip()
        self._append_log(f"\n===== 主界面启动失败（退出码 {process.returncode}）=====\n{detail}\n")
        messagebox.showerror(
            "主界面启动失败",
            f"主界面进程过早退出（代码 {process.returncode}）。\n\n"
            f"启动日志：{log_path}\nWSL/Qt 日志：{runtime_gui_log}\n\n{combined[-1600:]}\n\n"
            "修复环境后可点击右下角“重试：进入模拟设置”。",
        )

    def _close(self) -> None:
        if self.process and self.process.poll() is None:
            if "卸载所选" in self.current_action:
                messagebox.showinfo(
                    "正在卸载环境",
                    "请等待所选环境卸载和验证完成后再关闭窗口，避免 Conda 状态中断。",
                )
                return
            if not messagebox.askyesno("任务仍在运行", "关闭窗口会终止当前任务。确定关闭吗？"):
                return
            self.process.terminate()
        self.destroy()


def main() -> int:
    app = VisualInstaller()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
