"""话单基站时空碰撞分析系统 · 科技风主界面。

线程模型：工作线程只往 queue.Queue 塞事件，主线程每 80ms 轮询刷新控件，
任何控件操作都不发生在工作线程里。
"""

from __future__ import annotations

import os
import queue
import sys
import threading
import time
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox

from . import dnd
from .theme import (APP_SIGNATURE, APP_TITLE, APP_VERSION, C, apply_theme, blend,
                    draw_corner_brackets, draw_hairline, draw_tech_grid,
                    draw_vertical_gradient, mono, style_entry, ui)
from .widgets import (DropZone, FileListView, LogConsole, NeonProgress, StatTile,
                      TechButton, TechDropdown, TechPanel)

POLL_MS = 80
MIN_MINUTES, MAX_MINUTES = 1, 1440
MIN_NUMBERS, MAX_NUMBERS = 2, 50
GRID_STEP = 40

# 引擎进度阶段 -> 中文说明 + 在总进度条中的区间权重
STAGE_LABELS = {
    "output_fallback": "定位可写输出目录",
    "read": "读取话单数据",
    "time": "解析开始时间",
    "dedup": "全字段去重",
    "normalize": "清洗基站地址（删除括号内容）",
    "address": "清洗基站地址（删除括号内容）",
    "station": "合并同一站点写法",
    "merge": "合并同一站点写法",
    "analyze": "时间窗碰撞分析",
    "collision": "时间窗碰撞分析",
    "export": "导出结果 Excel",
}
STAGE_SPANS = {
    "output_fallback": (0.0, 0.02),
    "read": (0.02, 0.62),
    "time": (0.62, 0.72),
    "dedup": (0.72, 0.80),
    "normalize": (0.72, 0.78),
    "address": (0.72, 0.78),
    "station": (0.78, 0.84),
    "merge": (0.78, 0.84),
    "analyze": (0.84, 0.90),
    "collision": (0.84, 0.90),
    "export": (0.90, 1.0),
}

# 灵敏度档位：优先读 app.address 的定义，模块缺失时用下面这份内置兜底，界面照常可用。
FALLBACK_MATCH_MODES = ("strict", "standard", "loose")
FALLBACK_MATCH_LABELS = {"strict": "严格", "standard": "标准", "loose": "宽松"}
FALLBACK_MATCH_MODE = "standard"
MATCH_MODE_HINTS = {
    "strict": "只删掉括号内容后精确比对：最保守，不做模糊匹配。",
    "standard": "实体包含 + 相似度 ≥ 0.86：能认出省略省市、括号详情的同一站（推荐）。",
    "loose": "实体包含 + 相似度 ≥ 0.78：宁多勿漏，可能把相邻楼栋并到一起，需人工复核。",
}
MERGE_COLUMN_FALLBACK = "合并地址写法数"


class _Cancelled(Exception):
    """工作线程内用于中止分析的哨兵异常。"""


def _work_area(widget) -> tuple:
    """取桌面工作区（不含任务栏）的屏幕坐标。"""
    try:
        import ctypes
        from ctypes import wintypes
        rect = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            if rect.right > rect.left and rect.bottom > rect.top:
                return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        pass
    return 0, 0, widget.winfo_screenwidth(), widget.winfo_screenheight()


RESULT_DIR_NAME = "碰撞结果"


def _paths_api():
    """惰性加载 app.paths；开发期或裁剪版缺失时返回 None，绝不影响界面启动。"""
    try:
        import importlib
        return importlib.import_module("app.paths")
    except Exception:
        return None


def program_dir() -> str:
    """程序所在目录：冻结后为 exe 所在目录，源码运行时为项目根。"""
    try:
        if getattr(sys, "frozen", False):
            base = os.path.dirname(os.path.abspath(sys.executable))
        else:
            base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        if base and os.path.isdir(base):
            return base
    except Exception:
        pass
    return os.getcwd()


def default_result_dir() -> str:
    """默认结果目录：程序所在目录下的「碰撞结果」子目录。"""
    return os.path.join(program_dir(), RESULT_DIR_NAME)


def write_probe(folder: str) -> bool:
    """真写一个临时文件来判定目录可写：安全软件拦截时 os.access 会误报可写。"""
    if not folder:
        return False
    try:
        os.makedirs(folder, exist_ok=True)
    except Exception:
        return False
    probe = os.path.join(folder, ".writecheck_%d_%d.tmp"
                         % (os.getpid(), int((time.time() * 1000) % 1000000)))
    try:
        with open(probe, "wb") as handle:
            handle.write(b"probe")
    except Exception:
        return False
    try:
        os.remove(probe)
    except Exception:
        pass
    return True


def candidate_out_dirs() -> list:
    """兜底可写目录候选，按优先级排序：程序目录 → 当前目录 → 临时目录。"""
    dirs = [default_result_dir(), program_dir(),
            os.path.join(os.getcwd(), RESULT_DIR_NAME), os.getcwd()]
    for key in ("TEMP", "TMP"):
        value = os.environ.get(key)
        if value:
            dirs.append(value)
    ordered, seen = [], set()
    for item in dirs:
        try:
            key = os.path.normcase(os.path.abspath(item))
        except Exception:
            continue
        if key in seen:
            continue
        seen.add(key)
        ordered.append(item)
    return ordered


def _same_dir(left, right) -> bool:
    try:
        return (os.path.normcase(os.path.abspath(left))
                == os.path.normcase(os.path.abspath(right)))
    except Exception:
        return False


DENY_ERRNOS = (5, 13, 32, 33)  # 拒绝访问 / 共享冲突


def is_write_denied(exc) -> bool:
    """判断异常链是否属于"写盘被拒"：OSError 13、权限错误或 xlsxwriter 的 FileCreateError。"""
    node, hops = exc, 0
    while node is not None and hops < 6:
        name = type(node).__name__
        text = str(node)
        if isinstance(node, PermissionError):
            return True
        if getattr(node, "errno", None) in DENY_ERRNOS:
            return True
        if "FileCreateError" in name or "PermissionError" in name:
            return True
        if "Permission denied" in text or "拒绝访问" in text or "另一个程序" in text:
            return True
        node = node.__cause__ or node.__context__
        hops += 1
    return False


def _address_api():
    """惰性加载 app.address；开发期或裁剪版缺失时返回 None，绝不影响界面启动。"""
    try:
        import importlib
        return importlib.import_module("app.address")
    except Exception:
        return None


def match_mode_table():
    """返回 ([(档位, 中文标签), ...], 默认档位, 来源说明)。

    app.address 缺失或残缺时退化为内置三档（严格/标准/宽松），默认标准。
    """
    api = _address_api()
    modes, default, source = None, "", ""
    if api is not None:
        source = "app.address"
        try:
            modes = [str(item) for item in (getattr(api, "MATCH_MODES", ()) or ())]
        except Exception:
            modes = None
        try:
            default = str(getattr(api, "DEFAULT_MATCH_MODE", "") or "")
        except Exception:
            default = ""
    modes = [item for item in (modes or []) if item]
    if not modes:
        modes = list(FALLBACK_MATCH_MODES)
    if default not in modes:
        default = FALLBACK_MATCH_MODE if FALLBACK_MATCH_MODE in modes else modes[0]
    return [(mode, FALLBACK_MATCH_LABELS.get(mode, mode)) for mode in modes], default, source


def merge_column_name() -> str:
    """结果第 5 列的列名：优先取 app.address.MERGE_COLUMN，缺失时用内置常量。"""
    api = _address_api()
    if api is not None:
        try:
            name = str(getattr(api, "MERGE_COLUMN", "") or "").strip()
            if name:
                return name
        except Exception:
            pass
    return MERGE_COLUMN_FALLBACK


def result_column_names(minutes) -> list:
    """结果列顺序：基站地址 / N分钟号码数量 / 开始时间 / 本方号码 / 合并地址写法数。"""
    try:
        from app.spec import COLLISION_COLUMN, NUMBER_COLUMN, STATION_COLUMN, TIME_COLUMN
        names = [STATION_COLUMN, COLLISION_COLUMN(minutes), TIME_COLUMN, NUMBER_COLUMN]
    except Exception:
        names = ["基站地址", "%d分钟内同时出现的目标号码数量" % minutes,
                 "开始时间", "本方号码"]
    names.append(merge_column_name())
    return names


def job_request_field_names(job_request_cls) -> set:
    try:
        import dataclasses
        return {item.name for item in dataclasses.fields(job_request_cls)}
    except Exception:
        return set()


def build_request_fields(job_request_cls, paths, minutes, numbers, out_path,
                         match_mode: str = "") -> dict:
    """按引擎实际支持的字段构造 JobRequest，兼容尚未加入 V2 字段的版本。"""
    fields = {
        "paths": list(paths),
        "window_minutes": minutes,
        "min_numbers": numbers,
        "out_path": out_path,
    }
    names = job_request_field_names(job_request_cls) or set(fields)
    if "allow_output_fallback" in names:
        fields["allow_output_fallback"] = True
    if "match_mode" in names and match_mode:
        fields["match_mode"] = match_mode
    return fields


class GridBackdrop(tk.Frame):
    """把网格画在自己底层 Canvas 上，供 pack/grid 上层的面板之间露出网格。"""

    def __init__(self, master, base=None, bg: str = None, step: int = GRID_STEP):
        bg = bg or C["bg"]
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self._base = base
        self._step = step
        self._bg = bg
        self._fx = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self._fx.place(x=0, y=0, relwidth=1, relheight=1)
        self._fx.bind("<Configure>", self._paint)

    def _paint(self, event) -> None:
        offset = (0, 0)
        if self._base is not None:
            try:
                offset = (self.winfo_rootx() - self._base.winfo_rootx(),
                          self.winfo_rooty() - self._base.winfo_rooty())
            except Exception:
                offset = (0, 0)
        draw_tech_grid(self._fx, event.width, event.height, step=self._step,
                       bg=self._bg, cross=False, offset=offset)


class ChoiceDialog(tk.Toplevel):
    """科技风两选一面板：用于"输出目录被安全软件拦截，是否改用可写路径"。"""

    def __init__(self, master, title: str, message: str,
                 accept_text: str, cancel_text: str = "取消"):
        super().__init__(master)
        self.result = False
        self.title(title)
        self.configure(bg=C["panel"])
        self.resizable(False, False)
        self.transient(master)
        try:
            self.attributes("-topmost", True)
        except Exception:
            pass

        frame = tk.Frame(self, bg=C["panel"])
        frame.pack(fill="both", expand=True, padx=20, pady=18)
        tk.Label(frame, text=title, bg=C["panel"], fg=C["accent"],
                 font=ui(11, "bold"), anchor="w", justify="left").pack(fill="x")
        tk.Frame(frame, bg=C["accent_dim"], height=1).pack(fill="x", pady=(6, 10))
        tk.Label(frame, text=message, bg=C["panel"], fg=C["text"], font=ui(9),
                 anchor="w", justify="left", wraplength=620).pack(fill="x")

        bar = tk.Frame(frame, bg=C["panel"])
        bar.pack(fill="x", pady=(16, 0))
        self.btn_accept = TechButton(bar, accept_text, command=self._accept,
                                     kind="primary", height=30)
        self.btn_accept.pack(side="right")
        self.btn_cancel = TechButton(bar, cancel_text, command=self._cancel,
                                     width=92, height=30)
        self.btn_cancel.pack(side="right", padx=(0, 8))

        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _e: self._cancel())
        self.update_idletasks()
        try:
            x = master.winfo_rootx() + (master.winfo_width() - self.winfo_width()) // 2
            y = master.winfo_rooty() + (master.winfo_height() - self.winfo_height()) // 3
            self.geometry("+%d+%d" % (max(0, x), max(0, y)))
        except Exception:
            pass
        try:
            self.grab_set()
            self.btn_accept.focus_set()
            self.focus_force()
        except Exception:
            pass

    def _accept(self) -> None:
        self.result = True
        self.destroy()

    def _cancel(self) -> None:
        self.result = False
        self.destroy()

    def show(self) -> bool:
        try:
            self.wait_window(self)
        except Exception:
            pass
        return self.result


class MainWindow(tk.Tk):
    def __init__(self):
        super().__init__()
        self._events = queue.Queue()
        self._cancel = threading.Event()
        self._worker = None
        self._running = False
        self._closing = False
        self._paths = []
        self._sheet_info = {}
        self._out_auto = True
        self._last_out = ""
        self._last_stage = ""
        self._dnd = None
        self._out_notes = []
        self._requested_out = ""
        self._fallback_notice = ""
        self._mode_options, self._default_mode, self._mode_source = match_mode_table()
        self._requested_mode = self._default_mode
        self._last_minutes = 5
        self._mode_notes_shown = False
        self._last_overall = 0.0

        apply_theme(self)
        self._init_window()
        self._build_ui()
        self._refresh_file_list()
        self._log("SYS", "%s %s 启动完成" % (APP_TITLE, APP_VERSION))
        self._log("SYS", "运行模式：单机离线分析 · 全程不发起任何网络连接")
        self._log_match_ready()
        self._log_merge_column_state()
        self._log_output_ready()
        self.after(POLL_MS, self._pump)
        self.after(300, self._install_dnd)
        self.after(1500, self._drop_topmost)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------ 窗口
    def _init_window(self) -> None:
        self.title("%s %s" % (APP_TITLE, APP_VERSION))
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        # 按工作区（扣除任务栏）计算尺寸，避免底部状态条被任务栏遮住
        work_l, work_t, work_r, work_b = _work_area(self)
        avail_w, avail_h = max(320, work_r - work_l), max(240, work_b - work_t)
        deco_w, deco_h = 16, 34
        width = min(max(1100, min(1280, avail_w - deco_w - 16)), avail_w)
        height = max(640, min(800, avail_h - deco_h - 10))
        self.geometry("%dx%d+%d+%d" % (
            width, height,
            work_l + max(0, (avail_w - width - deco_w) // 2),
            work_t + max(0, (avail_h - height - deco_h) // 2)))
        self.minsize(1100, 700 if height >= 700 else height)
        self.configure(bg=C["bg"])
        try:
            self.attributes("-topmost", True)
        except Exception:
            pass

    def _drop_topmost(self) -> None:
        try:
            self.attributes("-topmost", False)
            self.lift()
        except Exception:
            pass

    # ------------------------------------------------------------------ 布局
    def _build_ui(self) -> None:
        self._bg = tk.Canvas(self, bg=C["bg"], highlightthickness=0, bd=0)
        self._bg.place(x=0, y=0, relwidth=1, relheight=1)
        self._bg.bind("<Configure>", self._paint_backdrop)

        self._header = tk.Canvas(self, height=64, bg=C["bg_top"], highlightthickness=0, bd=0)
        self._header.pack(side="top", fill="x", padx=10, pady=(10, 8))
        self._header.bind("<Configure>", self._paint_header)

        self._build_statusbar()

        content = GridBackdrop(self, base=self._bg)
        content.pack(side="top", fill="both", expand=True, padx=10, pady=(0, 8))
        content.grid_columnconfigure(0, minsize=452, weight=0)
        content.grid_columnconfigure(1, weight=1)
        content.grid_rowconfigure(0, weight=1)

        left = GridBackdrop(content, base=self._bg)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(0, weight=1)

        right = GridBackdrop(content, base=self._bg)
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)

        self._build_file_panel(left)
        self._build_param_panel(left)
        self._build_monitor_panel(right)
        self._build_log_panel(right)
        self._build_summary_panel(right)

    def _build_file_panel(self, parent) -> None:
        panel = TechPanel(parent, "话单文件", "SOURCE · XLSX / XLSM")
        panel.grid(row=0, column=0, sticky="nsew")
        body = panel.body
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(1, weight=1)

        self.drop_zone = DropZone(body, on_click=self._pick_files, height=78)
        self.drop_zone.grid(row=0, column=0, sticky="ew", pady=(0, 8))

        self.file_list = FileListView(body, height=7)
        self.file_list.grid(row=1, column=0, sticky="nsew")
        self.file_list.bind_double(lambda _e: None)

        toolbar = tk.Frame(body, bg=C["panel"])
        toolbar.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.btn_add = TechButton(toolbar, "＋ 添加文件", command=self._pick_files, width=106, height=28)
        self.btn_remove = TechButton(toolbar, "移除选中", command=self._remove_selected, width=88, height=28)
        self.btn_clear = TechButton(toolbar, "清空列表", command=self._clear_files, width=88, height=28)
        self.btn_add.pack(side="left")
        self.btn_remove.pack(side="left", padx=(6, 0))
        self.btn_clear.pack(side="left", padx=(6, 0))
        self.count_label = tk.Label(toolbar, text="0 个文件", bg=C["panel"],
                                    fg=C["text_mute"], font=mono(9))
        self.count_label.pack(side="right")

    def _build_param_panel(self, parent) -> None:
        panel = TechPanel(parent, "分析参数", "PARAMETER")
        panel.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        body = panel.body
        body.grid_columnconfigure(1, weight=1)

        def label(text, row, col=0, span=1, fg=None):
            tk.Label(body, text=text, bg=C["panel"], fg=fg or C["text_dim"],
                     font=ui(9), anchor="w").grid(row=row, column=col, columnspan=span,
                                                  sticky="w", pady=6)

        self.var_minutes = tk.StringVar(value="5")
        self.var_numbers = tk.StringVar(value="2")
        self.var_out = tk.StringVar(value=self._default_out_path())

        label("时间区间", 0)
        self.entry_minutes = tk.Entry(body, textvariable=self.var_minutes, width=8)
        style_entry(self.entry_minutes)
        self.entry_minutes.grid(row=0, column=1, sticky="w", padx=(8, 6), pady=6)
        tk.Label(body, text="分钟（1 ~ 1440）", bg=C["panel"], fg=C["text_mute"],
                 font=ui(8)).grid(row=0, column=2, sticky="w")

        label("同时出现号码数", 1)
        self.entry_numbers = tk.Entry(body, textvariable=self.var_numbers, width=8)
        style_entry(self.entry_numbers)
        self.entry_numbers.grid(row=1, column=1, sticky="w", padx=(8, 6), pady=6)
        tk.Label(body, text="个（2 ~ 50）", bg=C["panel"], fg=C["text_mute"],
                 font=ui(8)).grid(row=1, column=2, sticky="w")

        label("灵敏度", 2)
        self.dropdown_mode = TechDropdown(
            body, self._mode_options, value=self._default_mode, width=112, height=26,
            on_change=self._on_mode_changed)
        self.dropdown_mode.grid(row=2, column=1, sticky="w", padx=(8, 6), pady=6)
        tk.Label(body, text="档（默认%s）" % self._mode_label(self._default_mode),
                 bg=C["panel"], fg=C["text_mute"],
                 font=ui(8)).grid(row=2, column=2, sticky="w")
        self.mode_hint = tk.Label(
            body, text=self._mode_hint(self._default_mode), bg=C["panel"],
            fg=C["accent_dim"], font=ui(8), anchor="w", justify="left", wraplength=400)
        self.mode_hint.grid(row=3, column=0, columnspan=3, sticky="w", pady=(0, 2))

        label("输出路径", 4)
        out_wrap = tk.Frame(body, bg=C["panel"])
        out_wrap.grid(row=4, column=1, columnspan=2, sticky="ew", padx=(8, 0), pady=6)
        out_wrap.grid_columnconfigure(0, weight=1)
        self.entry_out = tk.Entry(out_wrap, textvariable=self.var_out)
        style_entry(self.entry_out)
        self.entry_out.configure(font=mono(9))
        self.entry_out.grid(row=0, column=0, sticky="ew")
        self.entry_out.bind("<KeyRelease>", self._mark_out_manual)
        self.btn_browse = TechButton(out_wrap, "浏览…", command=self._choose_out, width=66, height=26)
        self.btn_browse.grid(row=0, column=1, padx=(6, 0))

        tk.Label(body, text="提示：默认保存在程序所在目录的「碰撞结果」子目录；若被安全软件（火绒/360）拦截会自动改存到可写目录并在日志提示。"
                            "结果为同一站点、同一时间窗内出现的多个不同本方号码，按号码数量降序、开始时间升序排列；"
                            "结果第 5 列为「" + merge_column_name() + "」（1 = 该地址未与其他写法合并）。",
                 bg=C["panel"], fg=C["text_mute"], font=ui(8), anchor="w", justify="left",
                 wraplength=400).grid(row=5, column=0, columnspan=3, sticky="w", pady=(4, 0))

    def _build_monitor_panel(self, parent) -> None:
        panel = TechPanel(parent, "执行监控", "PROCESS MONITOR")
        panel.grid(row=0, column=0, sticky="ew")
        body = panel.body
        body.grid_columnconfigure(0, weight=1)

        top = tk.Frame(body, bg=C["panel"])
        top.grid(row=0, column=0, sticky="ew")
        self.lamp = tk.Canvas(top, width=14, height=14, bg=C["panel"], highlightthickness=0, bd=0)
        self.lamp.pack(side="left", padx=(0, 6))
        self._lamp_id = self.lamp.create_oval(3, 3, 11, 11, fill=C["ok"], outline=blend(C["ok"], "#FFFFFF", 0.4))
        self.stage_label = tk.Label(top, text="空闲 · 等待开始", bg=C["panel"],
                                    fg=C["text_dim"], font=ui(9))
        self.stage_label.pack(side="left")
        self.pct_label = tk.Label(top, text="0 %", bg=C["panel"], fg=C["accent"], font=mono(10, "bold"))
        self.pct_label.pack(side="right")

        self.progress = NeonProgress(body, height=20)
        self.progress.grid(row=1, column=0, sticky="ew", pady=(8, 10))

        bar = tk.Frame(body, bg=C["panel"])
        bar.grid(row=2, column=0, sticky="ew")
        self.btn_start = TechButton(bar, "▶  开始分析", command=self._on_start,
                                    kind="primary", width=134, height=32)
        self.btn_start.pack(side="left")
        self.btn_cancel = TechButton(bar, "■  取消", command=self._on_cancel,
                                     width=92, height=32, accent=C["err"])
        self.btn_cancel.pack(side="left", padx=(8, 0))
        self.btn_cancel.set_state("disabled")
        self.engine_label = tk.Label(bar, text="引擎：待调用", bg=C["panel"],
                                     fg=C["text_mute"], font=mono(8))
        self.engine_label.pack(side="right")

    def _build_log_panel(self, parent) -> None:
        panel = TechPanel(parent, "运行日志", "LOG · REALTIME")
        panel.grid(row=1, column=0, sticky="nsew", pady=(10, 0))
        self.btn_clear_log = TechButton(panel.header_slot, "清空日志", command=self._clear_log,
                                        width=74, height=20, font=mono(8))
        self.btn_clear_log.pack()
        self.log = LogConsole(panel.body)
        self.log.pack(fill="both", expand=True)

    def _build_summary_panel(self, parent) -> None:
        panel = TechPanel(parent, "结果摘要", "RESULT SUMMARY")
        panel.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        body = panel.body
        body.grid_columnconfigure(0, weight=1)

        tiles = tk.Frame(body, bg=C["panel"])
        tiles.grid(row=0, column=0, sticky="ew")
        specs = [
            ("input_rows", "输入行数", C["accent"]),
            ("dedup_rows", "去重后行数", C["accent2"]),
            ("dropped_bad", "异常时间丢弃", C["warn"]),
            ("station_groups", "基站分组", C["accent"]),
            ("merged_stations", "合并后站点数", C["accent2"]),
            ("result_rows", "结果行数", C["ok"]),
            ("elapsed", "耗时", C["accent2"]),
        ]
        self.tiles = {}
        columns = 4
        for i, (key, caption, accent) in enumerate(specs):
            row, col = divmod(i, columns)
            tiles.grid_columnconfigure(col, weight=1, uniform="tile")
            tile = StatTile(tiles, caption, accent=accent)
            tile.grid(row=row, column=col, sticky="nsew",
                      padx=(0 if col == 0 else 6, 0), pady=(0 if row == 0 else 6, 0))
            self.tiles[key] = tile

        bottom = tk.Frame(body, bg=C["panel"])
        bottom.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        bottom.grid_columnconfigure(0, weight=1)
        self.out_label = tk.Label(bottom, text="输出文件：尚未生成", bg=C["panel"],
                                  fg=C["text_mute"], font=mono(8), anchor="w")
        self.out_label.grid(row=0, column=0, sticky="ew")
        self.btn_open_dir = TechButton(bottom, "打开输出文件夹", command=self._open_output_dir,
                                       accent=C["accent2"], width=128, height=26)
        self.btn_open_dir.grid(row=0, column=1, padx=(8, 0))
        self.btn_open_dir.set_state("disabled")

    def _build_statusbar(self) -> None:
        bar = tk.Frame(self, bg=C["panel_head"])
        bar.pack(side="bottom", fill="x")
        edge = tk.Canvas(bar, height=2, bg=C["panel_head"], highlightthickness=0, bd=0)
        edge.pack(side="top", fill="x")
        edge.bind("<Configure>", lambda e: (edge.delete("all"),
                                          draw_hairline(edge, e.width, C["accent"], C["panel_head"], y=0)))
        inner = tk.Frame(bar, bg=C["panel_head"], height=30)
        inner.pack(side="top", fill="x")
        inner.pack_propagate(False)

        tk.Label(inner, text=APP_SIGNATURE, bg=C["panel_head"], fg=C["text_dim"],
                 font=ui(9)).pack(side="right", padx=12)
        tk.Label(inner, text="本地离线 · 无网络请求", bg=C["panel_head"],
                 fg=C["text_mute"], font=mono(8)).pack(side="right", padx=(0, 18))
        self._status_lamp = tk.Canvas(inner, width=14, height=14, bg=C["panel_head"],
                                      highlightthickness=0, bd=0)
        self._status_lamp.pack(side="left", padx=(12, 6))
        self._status_dot = self._status_lamp.create_oval(
            3, 3, 11, 11, fill=C["ok"], outline=blend(C["ok"], "#FFFFFF", 0.4))
        self.status_label = tk.Label(inner, text="系统就绪", bg=C["panel_head"],
                                     fg=C["text_dim"], font=ui(9))
        self.status_label.pack(side="left")

    # ------------------------------------------------------------- 背景绘制
    def _paint_backdrop(self, event) -> None:
        canvas = self._bg
        draw_vertical_gradient(canvas, event.width, event.height,
                              C["bg_top"], C["bg_bottom"], bands=56)
        draw_tech_grid(canvas, event.width, event.height, step=GRID_STEP, bg=None)
        draw_corner_brackets(canvas, event.width, event.height, inset=5, length=26)

    def _paint_header(self, event) -> None:
        canvas = self._header
        width, height = event.width, event.height
        canvas.delete("all")
        draw_vertical_gradient(canvas, width, height, "#0B1D2A", "#060C15", bands=36)
        draw_tech_grid(canvas, width, height, step=32, bg=None, cross=False)
        canvas.create_rectangle(0, 0, 4, height, fill=C["accent"], outline="")
        canvas.create_rectangle(4, 0, 7, height, fill=blend(C["bg_top"], C["accent"], 0.45), outline="")
        canvas.create_text(22, height // 2 - 10, anchor="w", text=APP_TITLE,
                           fill=C["text"], font=ui(17, "bold"))
        canvas.create_text(23, height // 2 + 12, anchor="w",
                           text="CALL RECORD ANALYSIS · BASE STATION · SPACE-TIME COLLISION",
                           fill=C["accent_dim"], font=mono(8))
        chip_w, chip_h = 58, 22
        x1 = width - 16
        x0 = x1 - chip_w
        y0 = height // 2 - chip_h // 2
        canvas.create_rectangle(x0, y0, x1, y0 + chip_h, fill=blend(C["bg_top"], C["accent"], 0.10),
                                outline=C["accent_dim"], width=1)
        canvas.create_text((x0 + x1) // 2, y0 + chip_h // 2, text=APP_VERSION,
                           fill=C["accent"], font=mono(9, "bold"))
        canvas.create_text(x0 - 14, height // 2, anchor="e", text="离线本地分析引擎",
                           fill=C["text_mute"], font=ui(8))
        draw_hairline(canvas, width, C["accent"], "#060C15", y=height - 1)

    # --------------------------------------------------------------- 拖拽支持
    def _install_dnd(self) -> None:
        if not dnd.DND_AVAILABLE:
            self._log("WARN", "系统拖拽不可用（%s），请使用「添加文件」按钮选文件。" % dnd.LAST_ERROR)
            return
        try:
            self._dnd = dnd.DropTarget(self)
            self._dnd.install()
            self._log("OK", "拖拽接收已启用：把话单 Excel 拖入窗口即可加入列表。")
        except Exception as exc:
            self._dnd = None
            self._log("WARN", "拖拽初始化失败（%s），请使用「添加文件」按钮选文件。"
                      % _short_error(exc))

    def _on_drop(self, raw_paths) -> None:
        self._add_paths(raw_paths, source="拖拽")

    # --------------------------------------------------------------- 文件列表
    def _pick_files(self) -> None:
        if self._running:
            return
        try:
            chosen = filedialog.askopenfilenames(
                parent=self, title="选择话单 Excel 文件",
                filetypes=[("话单 Excel 文件", "*.xlsx *.xlsm"),
                           ("Excel 工作簿", "*.xlsx"), ("全部文件", "*.*")])
        except Exception as exc:
            self._alert("打开文件选择框失败：%s" % _short_error(exc))
            return
        if chosen:
            self._add_paths(list(chosen), source="选择")

    def _add_paths(self, raw_paths, source: str = "添加") -> None:
        candidates = dnd.filter_paths(raw_paths)
        added, duplicated, ignored = [], 0, 0
        total_raw = len([p for p in raw_paths if str(p).strip()])
        for path in candidates:
            if path in self._paths:
                duplicated += 1
                continue
            if not os.path.isfile(path):
                ignored += 1
                continue
            self._paths.append(path)
            added.append(path)
        ignored += max(0, total_raw - len(candidates))
        if added:
            self._refresh_file_list()
            self._log("OK", "已%s %d 个文件：%s" % (source, len(added),
                                                 "、".join(os.path.basename(p) for p in added)))
            self._probe_sheets(added)
        if duplicated:
            self._log("WARN", "有 %d 个文件已在列表中，已自动跳过。" % duplicated)
        if ignored:
            self._log("WARN", "有 %d 个条目被忽略（仅支持 .xlsx/.xlsm，且自动忽略 ~$ 锁文件）。" % ignored)
        if not added and not duplicated and not ignored:
            self._log("WARN", "没有可加入的文件。")

    def _probe_sheets(self, paths) -> None:
        """可选增强：引擎就绪时显示每个文件的工作表数量。"""
        if not paths:
            return

        def run():
            try:
                from app.loader import enumerate_sheets
            except Exception:
                return
            for path in paths:
                count = None
                try:
                    info = enumerate_sheets(path)
                    count = len(info) if hasattr(info, "__len__") else None
                except Exception:
                    count = None
                self._events.put(("sheets", path, count))

        threading.Thread(target=run, daemon=True).start()

    def _refresh_file_list(self) -> None:
        labels = []
        for index, path in enumerate(self._paths):
            count = self._sheet_info.get(path)
            extra = ("  ·  %d sheet" % count) if count else ""
            labels.append("%02d   %s%s" % (index + 1, os.path.basename(path), extra))
        self.file_list.set_items(labels)
        self.count_label.configure(text="%d 个文件" % len(self._paths))
        self.status_label.configure(
            text="已载入 %d 个文件" % len(self._paths) if self._paths else "系统就绪")

    def _remove_selected(self) -> None:
        if self._running:
            return
        sel = self.file_list.selected_indices()
        if not sel:
            self._alert("请先在文件列表中选中要移除的条目。", kind="warn")
            return
        removed = [self._paths[i] for i in sel if 0 <= i < len(self._paths)]
        self._paths = [p for i, p in enumerate(self._paths) if i not in sel]
        self._refresh_file_list()
        self._log("WARN", "已移除 %d 个文件：%s" % (len(removed),
                                                  "、".join(os.path.basename(p) for p in removed)))

    def _clear_files(self) -> None:
        if self._running:
            return
        if not self._paths:
            return
        count = len(self._paths)
        self._paths = []
        self._sheet_info.clear()
        self._refresh_file_list()
        self._log("WARN", "已清空文件列表（%d 个）。" % count)

    # --------------------------------------------------------------- 输出路径
    def _new_out_name(self) -> str:
        return "话单碰撞分析_%s.xlsx" % time.strftime("%Y%m%d_%H%M%S")

    def _default_out_path(self) -> str:
        """默认输出路径：优先取 app.paths 的探测结果，缺失时用本地探测兜底。"""
        api = _paths_api()
        if api is not None:
            try:
                path = api.default_output_path()
                if path:
                    return path
            except Exception as exc:
                self._out_notes.append(
                    "默认输出路径探测失败（%s），已改用内置兜底目录。" % _short_error(exc))
        name = self._new_out_name()
        for folder in candidate_out_dirs():
            if write_probe(folder):
                return os.path.join(folder, name)
        return os.path.join(default_result_dir(), name)

    def _log_output_ready(self) -> None:
        """启动时说明默认输出目录，以及路径探测模块缺失/被拒的情况。"""
        out_path = self.var_out.get().strip()
        folder = os.path.dirname(out_path) or default_result_dir()
        self._log("INFO", "默认输出目录：%s（可在「输出路径」中修改或点「浏览…」另选）" % folder)
        if _paths_api() is None:
            self._log("WARN", "路径探测模块 app.paths 尚未就绪：输出路径改用内置兜底探测"
                              "（程序目录／临时目录），界面与导出功能不受影响。")
        for note in self._out_notes:
            self._log("WARN", note)
        writable = self._writable(folder)
        try:
            self.out_label.configure(text="默认输出目录：%s" % folder, fg=C["text_mute"])
        except Exception:
            pass
        if not writable:
            self._log("WARN", "当前输出目录不可写，开始分析前会自动改存到可写目录。")
        self._show_out_tail()

    def _show_out_tail(self) -> None:
        """长路径默认显示尾部（目录名 + 文件名），避免只看到桌面字样而误以为存到桌面。"""
        try:
            self.update_idletasks()
            self.entry_out.xview_moveto(1.0)
        except Exception:
            pass

    def _mark_out_manual(self, _event=None) -> None:
        self._out_auto = False

    def _choose_out(self) -> None:
        if self._running:
            return
        current = self.var_out.get().strip()
        start_dir = os.path.dirname(current)
        if not os.path.isdir(start_dir):
            start_dir = default_result_dir()
        try:
            chosen = filedialog.asksaveasfilename(
                parent=self, title="选择输出 Excel 路径", defaultextension=".xlsx",
                initialdir=start_dir,
                initialfile=os.path.basename(current) or "话单碰撞分析.xlsx",
                filetypes=[("Excel 工作簿", "*.xlsx")])
        except Exception as exc:
            self._alert("打开保存对话框失败：%s" % _short_error(exc))
            return
        if chosen:
            self.var_out.set(chosen)
            self._out_auto = False
            self._show_out_tail()
            self._log("INFO", "输出路径已设置为：%s" % chosen)
            folder = os.path.dirname(os.path.abspath(chosen))
            if folder and not self._writable(folder):
                self._log("WARN", "该目录当前不可写（常见原因：安全软件文件夹保护），"
                                  "开始分析前会自动改存到可写目录。")

    # --------------------------------------------------------- 写盘能力前置探测
    @staticmethod
    def _deny_reason_text() -> str:
        return ("常见原因：火绒、360 等安全软件的「文件夹保护」会拦截未签名程序\n"
                "写入桌面、文档等位置。本软件不联网、不改动系统设置，\n"
                "只是被安全软件当成了陌生程序。")

    def _writable(self, folder: str) -> bool:
        """目录可写判定：优先 app.paths.is_writable_dir，缺失时用本地真写探测。"""
        if not folder:
            return False
        api = _paths_api()
        if api is not None:
            try:
                return bool(api.is_writable_dir(folder))
            except Exception as exc:
                self._log("WARN", "目录可写性检测失败（%s），改用内置探测。" % _short_error(exc))
        return write_probe(folder)

    def _fallback_target(self, filename: str, reject: str = "") -> str:
        """挑一个真正可写的目录，返回与原路径同名的 xlsx 路径；找不到返回空串。

        reject 是已被拒绝的目录：绝不再"改存"回同一个位置。
        """
        name = filename or self._new_out_name()
        candidates = []
        api = _paths_api()
        if api is not None:
            try:
                folder, _rejected = api.resolve_output_dir(None)
                if folder:
                    candidates.append(folder)
            except Exception:
                pass
        candidates.extend(candidate_out_dirs())
        for folder in candidates:
            if not folder:
                continue
            if reject and _same_dir(folder, reject):
                continue
            try:
                os.makedirs(folder, exist_ok=True)
            except Exception:
                continue
            if self._writable(folder):
                return os.path.join(folder, name)
        return ""

    def _ask_choice(self, title: str, message: str, accept_text: str,
                    cancel_text: str = "取消") -> bool:
        """两选一面板；自定义对话框失败时退化为系统确认框，绝不静默。"""
        try:
            dialog = ChoiceDialog(self, title, message, accept_text, cancel_text)
        except Exception as exc:
            self._log("WARN", "自定义提示框不可用（%s），改用系统确认框。" % _short_error(exc))
            try:
                return bool(messagebox.askyesno(APP_TITLE, message, parent=self))
            except Exception:
                return False
        try:
            dialog.lift()
        except Exception:
            pass
        return dialog.show()

    def _copy_to_clipboard(self, text: str) -> None:
        if not text:
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update_idletasks()
        except Exception:
            pass

    def _confirm_output_target(self, out_path: str) -> str:
        """开跑前的前置校验：目录不可写就当场改存并征得用户同意，绝不等跑完再失败。"""
        parent = os.path.dirname(os.path.abspath(out_path)) or os.getcwd()
        self._fallback_notice = ""
        if self._writable(parent):
            return out_path
        self._log("WARN", "目标目录被拒绝写入：%s" % parent)
        alt = self._fallback_target(os.path.basename(out_path), parent)
        if not alt:
            self._log("ERR", "程序目录与临时目录同样不可写，找不到可写位置。")
            self._alert("无法保存结果：目标目录被拒绝写入，且程序目录、临时目录也不可写。\n\n"
                        "被拒绝的目录：\n%s\n\n%s\n\n"
                        "建议：把本程序加入安全软件的信任区（白名单），"
                        "或在「输出路径」里手动改到 D 盘等不受保护的目录后重试。"
                        % (parent, self._deny_reason_text()))
            return ""
        message = ("目标目录被拒绝写入：\n%s\n\n%s\n\n"
                   "软件已自动改存到：\n%s\n\n"
                   "是否改用该路径继续分析？\n\n"
                   "提示：把本程序加入火绒或 360 的信任区（白名单），\n"
                   "或在「输出路径」里手动换个目录，下次即可直接保存到你想要的位置。"
                   % (parent, self._deny_reason_text(), alt))
        if not self._ask_choice("输出目录被安全软件拦截", message, "改用该路径继续"):
            self._log("WARN", "已取消：未改用可写路径，本次分析没有开始。")
            return ""
        self.var_out.set(alt)
        self._out_auto = False
        self._show_out_tail()
        self._fallback_notice = alt
        self._copy_to_clipboard(alt)
        self._log("OK", "已自动改存：%s" % alt)
        self._log("INFO", "新路径已复制到剪贴板，可直接粘贴使用。")
        return alt

    # --------------------------------------------------------------- 灵敏度档位
    def _mode_label(self, mode) -> str:
        for key, label in self._mode_options:
            if key == mode:
                return label
        return FALLBACK_MATCH_LABELS.get(str(mode), str(mode) or "标准")

    def _mode_hint(self, mode) -> str:
        return MATCH_MODE_HINTS.get(str(mode), "该档位由引擎 app.address 定义，含义见引擎说明。")

    def _on_mode_changed(self, value) -> None:
        mode = str(value or "")
        valid = [key for key, _label in self._mode_options]
        if mode not in valid:
            mode = self._default_mode
        try:
            self.mode_hint.configure(text=self._mode_hint(mode))
        except Exception:
            pass
        self._log("INFO", "灵敏度已切换为「%s」：%s" % (self._mode_label(mode), self._mode_hint(mode)))

    def _current_match_mode(self) -> str:
        """取当前档位，非法值一律回退为标准并记日志。"""
        try:
            raw = str(self.dropdown_mode.get_value() or "").strip()
        except Exception:
            raw = ""
        valid = [key for key, _label in self._mode_options]
        if raw in valid:
            return raw
        fallback = self._default_mode if self._default_mode in valid else FALLBACK_MATCH_MODE
        if fallback not in valid:
            fallback = valid[0] if valid else FALLBACK_MATCH_MODE
        self._log("WARN", "灵敏度档位取值非法（当前为「%s」），已回退为「%s」。"
                  % (raw or "空", self._mode_label(fallback)))
        try:
            self.dropdown_mode.set_value(fallback)
        except Exception:
            pass
        return fallback

    def _log_match_ready(self) -> None:
        modes = [key for key, _label in self._mode_options]
        if self._mode_source:
            self._log("INFO", "灵敏度三档：%s（默认「%s」）—— %s"
                      % (" / ".join(self._mode_label(m) for m in modes),
                         self._mode_label(self._default_mode),
                         self._mode_hint(self._default_mode)))
            return
        self._log("WARN", "灵敏度模块 app.address 尚未就绪：下拉框先使用内置三档"
                          "（严格 / 标准 / 宽松），默认标准，界面与其余功能不受影响。")
        self._log("INFO", "说明：若当前引擎不接受 match_mode 参数，三档结果会与严格档一致。")

    def _log_merge_stats(self, result, minutes: int = 5, v2_engine: bool = True) -> None:
        """打印引擎回传的地址合并统计；引擎未提供时只提示，不报错。"""
        raw_groups = getattr(result, "station_groups_raw", None)
        merged_groups = getattr(result, "station_groups", None)
        engine_mode = getattr(result, "match_mode", None)
        if raw_groups is None and not v2_engine:
            self._log("WARN", "当前引擎仍为 V1：不做地址合并、也没有合并统计；"
                              "升级到 V2 后此处会打印「N 种写法 → M 个站点，合并 K 组」。")
            return
        if raw_groups is None and merged_groups is None:
            self._log("WARN", "引擎未回传地址合并统计（JobResult 缺少 station_groups_raw / station_groups），"
                              "摘要卡片按引擎现有返回值显示。")
            return
        if raw_groups is None:
            raw_groups = merged_groups
        try:
            raw_i, merged_i = int(raw_groups), int(merged_groups)
        except Exception:
            self._log("WARN", "地址合并统计格式异常（%r → %r），已跳过显示。" % (raw_groups, merged_groups))
            return
        groups = max(0, raw_i - merged_i)
        self._log("OK", "地址合并：%d 种写法 → %d 个站点，合并 %d 组" % (raw_i, merged_i, groups))
        if not groups and v2_engine:
            self._log("INFO", "本次没有可合并的地址写法（灵敏度「%s」）。" % self._mode_label(self._requested_mode))
        if engine_mode:
            engine_text = str(engine_mode)
            if self._requested_mode and engine_text != self._requested_mode:
                self._log("WARN", "引擎回传档位「%s」与界面所选「%s」不一致，请确认引擎版本。"
                          % (self._mode_label(engine_text), self._mode_label(self._requested_mode)))
            else:
                self._log("INFO", "合并口径：%s（%s）" % (self._mode_label(engine_text), engine_text))

    def _log_result_columns(self, minutes: int = 5, v2_engine: bool = True) -> None:
        merge_name = merge_column_name()
        if not v2_engine:
            self._log("WARN", "当前引擎仍为 V1 输出（4 列，尚无「%s」）；"
                              "引擎升级到 V2 后第 5 列自动出现，界面无需再改。" % merge_name)
            return
        names = result_column_names(minutes)
        self._log("INFO", "结果列（共 %d 列）：%s"
                  % (len(names), " / ".join(str(name) for name in names)))
        index = names.index(merge_name) + 1 if merge_name in names else 5
        self._log("INFO", "第 %d 列为「%s」：该合并组包含的不同原始写法数量，1 表示未合并。"
                  % (index, merge_name))

    def _log_merge_column_state(self) -> None:
        """启动时说明第 5 列的来源：spec/app.address 已定义常量，引擎按常量输出。"""
        merge_name = merge_column_name()
        try:
            from app.spec import MERGE_COLUMN as _SPEC_MERGE
            defined = str(_SPEC_MERGE) == merge_name
        except Exception:
            defined = False
        if defined:
            self._log("INFO", "结果第 5 列为「%s」：由 app.spec.MERGE_COLUMN 定义，合并后自动填充。"
                      % merge_name)
        else:
            self._log("WARN", "结果第 5 列「%s」的列名常量尚未在 app.spec / app.address 中定义，"
                              "界面暂用内置名称；引擎就绪后自动对齐。" % merge_name)

    # ------------------------------------------------------------------ 校验
    def _validate(self):
        if self._running:
            return None
        if not self._paths:
            return self._invalid("请先添加至少一个话单 Excel 文件：可直接把文件拖入窗口，或点击「添加文件」。")
        missing = [p for p in self._paths if not os.path.isfile(p)]
        if missing:
            return self._invalid("以下文件已不存在，请移除后重试：\n" +
                                 "\n".join(os.path.basename(p) for p in missing))
        raw_minutes = self.var_minutes.get().strip()
        try:
            minutes = int(raw_minutes)
        except Exception:
            minutes = None
        if minutes is None or not (MIN_MINUTES <= minutes <= MAX_MINUTES):
            return self._invalid("时间区间必须是 %d ~ %d 之间的整数（单位：分钟），当前输入「%s」不合法。"
                                 % (MIN_MINUTES, MAX_MINUTES, raw_minutes))
        raw_numbers = self.var_numbers.get().strip()
        try:
            numbers = int(raw_numbers)
        except Exception:
            numbers = None
        if numbers is None or not (MIN_NUMBERS <= numbers <= MAX_NUMBERS):
            return self._invalid("同时出现的号码数量必须是 %d ~ %d 之间的整数，当前输入「%s」不合法。"
                                 % (MIN_NUMBERS, MAX_NUMBERS, raw_numbers))
        out_path = self.var_out.get().strip().strip('"')
        if not out_path:
            return self._invalid("请填写输出 Excel 的完整保存路径。")
        if not out_path.lower().endswith(".xlsx"):
            return self._invalid("输出文件必须以 .xlsx 结尾，当前为「%s」。" % os.path.basename(out_path))
        if os.path.isdir(out_path):
            return self._invalid("输出路径指向了一个文件夹，请指定 .xlsx 文件：\n%s" % out_path)
        # 目录是否可写不在校验里硬判死：交给 _confirm_output_target 当场改存。
        return list(self._paths), minutes, numbers, os.path.abspath(out_path)

    def _invalid(self, message: str):
        self._alert(message)
        return None

    # ------------------------------------------------------------------ 执行
    def _on_start(self) -> None:
        if self._running:
            return
        if self._out_auto:
            self.var_out.set(self._default_out_path())
        params = self._validate()
        if not params:
            return
        paths, minutes, numbers, out_path = params
        out_path = self._confirm_output_target(out_path)
        if not out_path:
            return
        mode = self._current_match_mode()
        self._requested_mode = mode
        self._last_minutes = minutes
        self._requested_out = out_path
        self._last_out = out_path
        self._cancel.clear()
        self._last_stage = ""
        self._last_overall = 0.0
        self._set_running(True)
        self.stage_label.configure(text="正在启动分析引擎…")
        self._log("STAGE", "任务开始：%d 个文件 · 时间区间 %d 分钟 · 同基站号码阈值 %d 个"
                  % (len(paths), minutes, numbers))
        self._log("INFO", "灵敏度档位：%s（%s）—— %s"
                  % (self._mode_label(mode), mode, self._mode_hint(mode)))
        self._log("INFO", "输出目标：%s" % out_path)
        self._worker = threading.Thread(
            target=self._work, args=(paths, minutes, numbers, out_path, mode),
            name="analysis-worker", daemon=True)
        self._worker.start()

    def _work(self, paths, minutes, numbers, out_path, match_mode="") -> None:
        """工作线程主体：只做计算与入队，绝不触碰任何控件。"""
        put = self._events.put
        try:
            try:
                from app.pipeline import JobRequest, run_job
            except ImportError as exc:
                put(("fatal", "分析引擎尚未就绪：缺少模块 app.pipeline。\n"
                              "界面本身可正常使用，请等待核心引擎部署后再运行分析。\n"
                              "技术细节：%s" % exc))
                return
            except Exception as exc:
                put(("fatal", "加载分析引擎失败：%s" % _short_error(exc)))
                put(("log", "ERR", traceback.format_exc()))
                return

            put(("log", "OK", "分析引擎加载成功：%s.%s" % (run_job.__module__, run_job.__name__)))
            names = job_request_field_names(JobRequest)
            if names and "match_mode" not in names:
                put(("log", "WARN",
                     "当前引擎版本不接受灵敏度参数（JobRequest 无 match_mode 字段），"
                     "本次按引擎自身口径分析；参数升级后三档才会真正生效。"))

            def on_progress(stage, done, total, **extra):
                if self._cancel.is_set():
                    raise _Cancelled()
                put(("progress", str(stage or ""), int(done or 0), int(total or 0), extra))

            request = JobRequest(**build_request_fields(
                JobRequest, paths, minutes, numbers, out_path, match_mode))
            result = run_job(request, progress=on_progress)
            if self._cancel.is_set():
                put(("cancelled",))
                return
            put(("done", result))
        except _Cancelled:
            put(("cancelled",))
        except BaseException as exc:  # 任何异常都必须落到日志与中文提示
            if is_write_denied(exc):
                put(("export_denied", out_path, _short_error(exc)))
                put(("log", "ERR", traceback.format_exc()))
            else:
                put(("fatal", "分析过程出错：%s" % _short_error(exc)))
                put(("log", "ERR", traceback.format_exc()))

    def _on_cancel(self) -> None:
        if not self._running:
            return
        self._cancel.set()
        self.btn_cancel.set_state("disabled")
        self.stage_label.configure(text="正在中止…")
        self._log("WARN", "已发出取消请求，等待工作线程安全退出…")

    # ------------------------------------------------------------- 事件轮询
    def _pump(self) -> None:
        if self._closing:
            return
        if self._dnd is not None:
            try:
                for batch in self._dnd.take_pending():
                    self._on_drop(batch)
            except Exception:
                pass
        try:
            while True:
                event = self._events.get_nowait()
                try:
                    self._handle(event)
                except Exception:
                    self._log("ERR", "界面更新异常：%s" % traceback.format_exc())
        except queue.Empty:
            pass
        if not self._closing:
            self.after(POLL_MS, self._pump)

    def _handle(self, event) -> None:
        kind = event[0]
        if kind == "log":
            self._log(event[1], event[2])
        elif kind == "sheets":
            _, path, count = event
            if count:
                self._sheet_info[path] = count
                self._refresh_file_list()
        elif kind == "progress":
            _, stage, done, total, extra = event
            if stage == "output_fallback":
                rejected = (extra or {}).get("rejected") or ""
                reason = (extra or {}).get("reason") or ""
                target = (extra or {}).get("target") or ""
                if rejected:
                    self._log("WARN", "目标目录写入被拒绝：%s（%s）" % (rejected, reason or "未知原因"))
                if target:
                    self._log("OK", "已自动改存：%s" % target)
            ratio = (done / total) if total else 0.0
            span = STAGE_SPANS.get(stage)
            if span is None:
                span = STAGE_SPANS.get(self._last_stage, (0.0, 1.0))
            low, high = span
            overall = max(self._last_overall, low + (high - low) * ratio)
            self._last_overall = overall
            self.progress.set_value(overall)
            self.pct_label.configure(text="%d %%" % int(round(overall * 100)))
            label = STAGE_LABELS.get(stage, stage) or "分析中…"
            if total > 1:
                label = "%s（%d / %d）" % (label, done, total)
            self.stage_label.configure(text=label)
            if stage != self._last_stage:
                self._last_stage = stage
                self._log("STAGE", label)
        elif kind == "done":
            self._finish(event[1])
        elif kind == "cancelled":
            self._finish_cancelled()
        elif kind == "fatal":
            self._finish_fatal(event[1])
        elif kind == "export_denied":
            _, out_path, reason = event
            self._finish_export_denied(out_path, reason)

    def _finish(self, result) -> None:
        self._set_running(False)
        self.progress.set_value(1.0)
        self.pct_label.configure(text="100 %")
        self.stage_label.configure(text="分析完成 · 结果已导出")

        def value(name, default="—"):
            raw = getattr(result, name, None)
            return default if raw is None else raw

        v2_engine = (getattr(result, "station_groups_raw", None) is not None
                     or getattr(result, "match_mode", None) is not None)
        raw_groups = getattr(result, "station_groups_raw", None)
        merged_groups = getattr(result, "station_groups", None)
        self.tiles["input_rows"].set_value(_fmt_int(value("input_rows")))
        self.tiles["dedup_rows"].set_value(_fmt_int(value("dedup_rows")))
        self.tiles["dropped_bad"].set_value(_fmt_int(value("dropped_bad_time")))
        self.tiles["station_groups"].set_value(
            _fmt_int(raw_groups if raw_groups is not None else merged_groups))
        self.tiles["merged_stations"].set_value(
            _fmt_int(merged_groups if merged_groups is not None else raw_groups))
        self.tiles["result_rows"].set_value(_fmt_int(value("result_rows")))
        elapsed = getattr(result, "elapsed", None)
        self.tiles["elapsed"].set_value("%.1f s" % elapsed if isinstance(elapsed, (int, float)) else "—")

        out_path = getattr(result, "out_path", None) or self._last_out
        self._last_out = out_path or ""
        moved = bool(getattr(result, "output_fallback", False)) or self._path_changed(out_path)
        if moved and out_path:
            self.stage_label.configure(text="分析完成 · 结果已自动改存")
            self.out_label.configure(text="已自动改存：%s" % self._elapsed_path_text(out_path),
                                     fg=C["warn"])
            self._log("OK", "已自动改存：%s" % out_path)
            self._copy_to_clipboard(out_path)
        else:
            self.out_label.configure(text="输出文件：%s" % self._elapsed_path_text(out_path),
                                     fg=C["text_dim"])
        if out_path and os.path.isfile(out_path):
            self.btn_open_dir.set_state("normal")

        self._log("OK", "分析完成：输入 %s 行 → 去重 %s 行 → 结果 %s 行 · 耗时 %s"
                  % (_fmt_int(value("input_rows")), _fmt_int(value("dedup_rows")),
                     _fmt_int(value("result_rows")),
                     ("%.2f 秒" % elapsed) if isinstance(elapsed, (int, float)) else "未知"))
        self._log_merge_stats(result, minutes=self._last_minutes, v2_engine=v2_engine)
        self._log_result_columns(self._last_minutes, v2_engine=v2_engine)
        skipped = getattr(result, "sheets_skipped", None) or []
        if skipped:
            self._log("WARN", "跳过 %d 个工作表：%s" % (len(skipped), "、".join(str(s) for s in skipped[:10])))
        if out_path:
            self._log("OK", "结果文件：%s" % out_path)
        for note in (getattr(result, "output_notes", None) or []):
            self._log("WARN", "引擎提示：%s" % note)
        for warning in (getattr(result, "warnings", None) or []):
            self._log("WARN", "读取提示：%s" % warning)
        missing_optional = list(getattr(result, "optional_missing_columns", None) or [])
        if missing_optional:
            self._log("WARN", "本次缺少可选列：%s（已按空值处理）" % ",".join(missing_optional))
        self.status_label.configure(text="分析完成（已自动改存）" if moved else "分析完成")
        self._announce_done(out_path, value("result_rows"), moved, v2_engine)

    def _elapsed_path_text(self, out_path) -> str:
        if not out_path:
            return "尚未生成"
        if len(out_path) > 78:
            return "…" + out_path[-76:]
        return out_path

    def _path_changed(self, out_path) -> bool:
        if self._fallback_notice:
            return True
        asked = self._requested_out or ""
        if not asked or not out_path:
            return False
        try:
            return (os.path.normcase(os.path.abspath(out_path))
                    != os.path.normcase(os.path.abspath(asked)))
        except Exception:
            return out_path != asked

    def _announce_done(self, out_path, result_rows, moved: bool = False,
                       v2_engine: bool = True) -> None:
        note = ("提示：原目录被安全软件拦截，结果已自动改存到可写位置。\n\n" if moved else "")
        if v2_engine:
            columns_note = ("结果列共 %d 列，第 5 列为「%s」（1 = 该地址未与其他写法合并）\n"
                            % (len(result_column_names(self._last_minutes)), merge_column_name()))
        else:
            columns_note = ("当前引擎仍为 V1 输出（4 列），第 5 列「%s」将在引擎升级后自动出现\n"
                            % merge_column_name())
        text = ("分析完成，结果已导出。\n\n%s结果行数：%s\n灵敏度：%s\n%s文件：%s\n\n"
                "是否现在打开输出文件夹？"
                % (note, _fmt_int(result_rows), self._mode_label(self._requested_mode),
                   columns_note, out_path or "（引擎未返回路径）"))
        try:
            if messagebox.askyesno(APP_TITLE, text, parent=self):
                self._open_output_dir()
        except Exception:
            pass

    def _finish_cancelled(self) -> None:
        self._set_running(False)
        self.progress.set_value(0.0)
        self.pct_label.configure(text="0 %")
        self.stage_label.configure(text="已取消")
        self._log("WARN", "任务已取消，未生成结果文件。")
        self.status_label.configure(text="已取消")
        self._alert("分析已取消。", kind="info")

    def _finish_fatal(self, message: str) -> None:
        self._set_running(False)
        self.progress.set_value(0.0)
        self.pct_label.configure(text="0 %")
        self.stage_label.configure(text="任务失败")
        self.status_label.configure(text="任务失败")
        self._alert(message)

    def _finish_export_denied(self, out_path: str, reason: str) -> None:
        """引擎仍抛写盘异常时：中文说明 + 可操作对话框，不把 traceback 丢给用户。"""
        self._set_running(False)
        self.progress.set_value(0.8)
        self.pct_label.configure(text="80 %")
        self.stage_label.configure(text="导出失败 · 保存被拒绝")
        self.status_label.configure(text="保存失败")
        self._log("ERR", "保存结果失败：%s" % reason)
        self._log("WARN", "被拒绝的路径：%s" % out_path)
        self._log("WARN", "分析已算完但文件没能落盘。%s"
                          % self._deny_reason_text().replace("\n", ""))
        alt = self._fallback_target(os.path.basename(out_path),
                                    os.path.dirname(os.path.abspath(out_path)))
        if not alt:
            self._alert("结果没能保存：目标目录被拒绝写入，且程序目录、临时目录也不可写。\n\n"
                        "被拒绝的路径：\n%s\n\n%s\n\n"
                        "建议：把本程序加入火绒 / 360 的信任区（白名单），"
                        "或在「输出路径」里手动改到 D 盘等不受保护的目录后再点「开始分析」。"
                        % (out_path, self._deny_reason_text()))
            return
        message = ("分析已经算完，但结果文件没能保存。\n\n"
                   "被拒绝的路径：\n%s\n\n%s\n\n"
                   "可以把结果改存到可写目录：\n%s\n\n"
                   "点「重新分析并改存」会从头再算一遍（文件多时需要几分钟），\n"
                   "之后自动保存到上面这个可写路径。"
                   % (out_path, self._deny_reason_text(), alt))
        if not self._ask_choice("结果保存被安全软件拦截", message, "重新分析并改存"):
            self._log("WARN", "用户取消：结果仍未保存。可先把下方路径改为可写目录再点「开始分析」。")
            return
        self.var_out.set(alt)
        self._out_auto = False
        self._show_out_tail()
        self._copy_to_clipboard(alt)
        self._log("OK", "输出路径已改为：%s，即将重新开始分析。" % alt)
        self.after(10, self._on_start)

    def _set_running(self, running: bool) -> None:
        self._running = running
        self.btn_start.set_state("disabled" if running else "normal")
        self.btn_cancel.set_state("normal" if running else "disabled")
        for button in (self.btn_add, self.btn_remove, self.btn_clear, self.btn_browse):
            button.set_state("disabled" if running else "normal")
        try:
            self.dropdown_mode.set_state("disabled" if running else "normal")
        except Exception:
            pass
        lamp_color = C["warn"] if running else C["ok"]
        self.lamp.itemconfig(self._lamp_id, fill=lamp_color,
                             outline=blend(lamp_color, "#FFFFFF", 0.4))
        self._status_lamp.itemconfig(self._status_dot, fill=lamp_color,
                                     outline=blend(lamp_color, "#FFFFFF", 0.4))
        self.engine_label.configure(text="引擎：运行中" if running else "引擎：待调用",
                                    fg=C["warn"] if running else C["text_mute"])
        if running:
            self.progress.set_value(0.0)
            self.pct_label.configure(text="0 %")
            self.status_label.configure(text="正在分析…")

    # ------------------------------------------------------------------ 输出
    def _open_output_dir(self) -> None:
        target = os.path.dirname(self._last_out) if self._last_out else ""
        if not target or not os.path.isdir(target):
            target = self._fallback_target(self._new_out_name())
            target = os.path.dirname(target) if target else default_result_dir()
        if not os.path.isdir(target):
            self._alert("输出文件夹不存在：\n%s" % target)
            return
        try:
            os.startfile(target)  # noqa: S606 - 仅在本机打开资源管理器
        except Exception as exc:
            self._alert("无法打开输出文件夹：%s" % _short_error(exc))
            return
        self._log("INFO", "已请求系统打开输出文件夹：%s" % target)

    def _clear_log(self) -> None:
        self.log.clear()
        self._log("SYS", "日志已清空")

    def _log(self, level: str, message: str) -> None:
        try:
            self.log.append(level, message)
        except Exception:
            pass

    def _alert(self, message: str, kind: str = "error") -> None:
        self._log("WARN" if kind == "warn" else ("INFO" if kind == "info" else "ERR"), message)
        try:
            if kind == "warn":
                messagebox.showwarning(APP_TITLE, message, parent=self)
            elif kind == "info":
                messagebox.showinfo(APP_TITLE, message, parent=self)
            else:
                messagebox.showerror(APP_TITLE, message, parent=self)
        except Exception:
            pass

    # ------------------------------------------------------------------ 关闭
    def _on_close(self) -> None:
        if self._running:
            try:
                if not messagebox.askyesno(APP_TITLE, "分析仍在进行，确定要退出吗？\n（退出会中止当前任务）",
                                           parent=self):
                    return
            except Exception:
                pass
        self._cancel.set()
        self._closing = True
        if self._dnd is not None:
            try:
                self._dnd.uninstall()
            except Exception:
                pass
        try:
            self.destroy()
        except Exception:
            pass


def _fmt_int(value) -> str:
    if isinstance(value, bool):
        return "—"
    if isinstance(value, int):
        return "{:,}".format(value)
    if isinstance(value, float):
        return "{:,.0f}".format(value)
    if value is None:
        return "—"
    return str(value)


def _short_error(exc) -> str:
    text = str(exc).strip() or exc.__class__.__name__
    text = " ".join(text.split())
    return text if len(text) <= 300 else text[:297] + "…"


def launch() -> None:
    window = MainWindow()
    window.mainloop()
