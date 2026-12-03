"""科技风自绘控件：发光按钮、面板、霓虹进度条、日志台、数据格、拖拽区、文件列表。"""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from .theme import C, blend, draw_hairline, draw_tech_grid, mono, ui


def parent_bg(widget: tk.Misc) -> str:
    try:
        return widget.cget("background")
    except Exception:
        return C["panel"]


class TechButton(tk.Canvas):
    """自绘描边按钮：常态暗底青边，悬停提亮，按下反色，禁用灰化。"""

    def __init__(self, master, text: str, command=None, width: int = None,
                 height: int = 30, kind: str = "normal", accent: str = None,
                 font: tuple = None):
        super().__init__(master, height=height, width=width or 96, bg=parent_bg(master),
                         highlightthickness=0, bd=0, cursor="hand2", takefocus=0)
        self._text = text
        self._command = command
        self._kind = kind
        self._accent = accent or C["accent"]
        self._font = font or ui(9, "bold")
        self._state = "normal"
        self._hover = False
        self._pressed = False
        if width is None:
            self.configure(width=tkfont.Font(font=self._font).measure(text) + (36 if kind != "primary" else 46))
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._draw()

    # -- 状态 --------------------------------------------------------------
    def set_state(self, state: str) -> None:
        self._state = state
        self.configure(cursor="hand2" if state == "normal" else "arrow")
        if state != "normal":
            self._hover = False
            self._pressed = False
        self._draw()

    def set_text(self, text: str) -> None:
        self._text = text
        self._draw()

    # -- 事件 --------------------------------------------------------------
    def _on_enter(self, _event=None):
        if self._state == "normal":
            self._hover = True
            self._draw()

    def _on_leave(self, _event=None):
        self._hover = False
        self._pressed = False
        self._draw()

    def _on_press(self, _event=None):
        if self._state == "normal":
            self._pressed = True
            self._draw()

    def _on_release(self, event=None):
        if self._state != "normal":
            return
        was = self._pressed
        self._pressed = False
        inside = (event is None or (0 <= event.x <= self.winfo_width()
                                    and 0 <= event.y <= self.winfo_height()))
        self._draw()
        if was and inside and self._command is not None:
            self._command()

    # -- 绘制 --------------------------------------------------------------
    def _draw(self) -> None:
        self.delete("all")
        w = max(self.winfo_width(), int(self["width"]))
        h = max(self.winfo_height(), int(self["height"]))
        accent = self._accent
        if self._state == "normal":
            border = accent if (self._hover or self._pressed) else C["border"]
            fill = blend(C["panel"], accent, 0.22 if self._pressed else (0.12 if self._hover else 0.0))
            fg = C["text"] if self._pressed else (accent if self._hover else C["text"])
        else:
            border = C["border_dim"]
            fill = C["panel"]
            fg = C["text_mute"]
        self.create_rectangle(0, 0, w - 1, h - 1, fill=fill, outline=border, width=1)
        if self._kind == "primary" and self._state == "normal":
            self.create_rectangle(0, 0, 2, h - 1, fill=accent, outline="")
            self.create_line(3, 1, w - 2, 1, fill=blend(fill, accent, 0.55), width=1)
        self.create_text(w // 2 + (2 if self._kind == "primary" else 0), h // 2,
                         text=self._text, fill=fg, font=self._font)
        if self._state == "normal" and (self._hover or self._pressed):
            for i in range(3):
                x0 = 6 + i * 3
                self.create_line(x0, h - 5, x0, h - 3, fill=accent, width=1)


class TechPanel(tk.Frame):
    """带 1px 荧光描边、标题条与渐隐分隔线的面板容器。"""

    def __init__(self, master, title: str, subtitle: str = "", pad: int = 10,
                 accent: str = None, body_bg: str = None):
        super().__init__(master, bg=C["border"], bd=0, highlightthickness=0)
        self._accent = accent or C["accent"]
        self._inner = tk.Frame(self, bg=C["panel"], bd=0, highlightthickness=0)
        self._inner.pack(fill="both", expand=True, padx=1, pady=1)

        head = tk.Frame(self._inner, bg=C["panel_head"], height=30)
        head.pack(side="top", fill="x")
        head.pack_propagate(False)

        marker = tk.Canvas(head, width=6, height=16, bg=C["panel_head"], highlightthickness=0, bd=0)
        marker.pack(side="left", padx=(10, 6))
        marker.create_rectangle(0, 0, 3, 15, fill=self._accent, outline="")
        marker.create_rectangle(0, 0, 6, 15, fill=blend(C["panel_head"], self._accent, 0.30), outline="")

        tk.Label(head, text=title, bg=C["panel_head"], fg=C["text"], font=ui(10, "bold")
                 ).pack(side="left")
        if subtitle:
            tk.Label(head, text=subtitle, bg=C["panel_head"], fg=C["text_mute"], font=mono(8)
                     ).pack(side="left", padx=(8, 0), pady=(2, 0))

        self.header_slot = tk.Frame(head, bg=C["panel_head"])
        self.header_slot.pack(side="right", padx=(0, 8))

        hair = tk.Canvas(self._inner, height=2, bg=C["panel_head"], highlightthickness=0, bd=0)
        hair.pack(side="top", fill="x")
        hair.bind("<Configure>", lambda e: (
            hair.delete("all"),
            draw_hairline(hair, e.width, self._accent, C["panel_head"], y=0)))

        self.body = tk.Frame(self._inner, bg=body_bg or C["panel"], bd=0, highlightthickness=0)
        self.body.pack(side="top", fill="both", expand=True, padx=pad, pady=(8, pad))


class NeonProgress(tk.Canvas):
    """分段霓虹进度条，带前缘辉光与刻度。"""

    def __init__(self, master, height: int = 20, accent: str = None):
        super().__init__(master, height=height, bg=parent_bg(master),
                         highlightthickness=0, bd=0)
        self._value = 0.0
        self._accent = accent or C["accent"]
        self._segments = 72
        self.bind("<Configure>", lambda e: self._draw())
        self._draw()

    def set_value(self, value: float) -> None:
        self._value = max(0.0, min(1.0, float(value)))
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 8 or h < 6:
            return
        self.create_rectangle(0, 0, w - 1, h - 1, fill=C["panel_head"], outline=C["border_dim"], width=1)
        self.create_line(0, 0, w, 0, fill=C["border"], width=1)
        inner_x0, inner_y0 = 3, 3
        inner_x1, inner_y1 = w - 4, h - 4
        span = max(1, inner_x1 - inner_x0)
        seg_w = span / self._segments
        lit = int(self._value * self._segments)
        for i in range(self._segments):
            x0 = inner_x0 + i * seg_w
            x1 = x0 + seg_w - 1.2
            if x1 < x0:
                x1 = x0
            if i < lit:
                color = blend(C["accent_deep"], self._accent, i / max(1, self._segments - 1))
            else:
                color = C["grid"]
            self.create_rectangle(x0, inner_y0, x1, inner_y1, fill=color, outline="")
        if 0 < lit < self._segments:
            tip = inner_x0 + lit * seg_w
            self.create_rectangle(tip - 1, inner_y0 - 1, tip + 1, inner_y1 + 1, fill=C["text"], outline="")
            self.create_rectangle(inner_x0, inner_y0, max(inner_x0, tip), inner_y0 + 1,
                                  fill=blend(C["accent"], "#FFFFFF", 0.5), outline="")
        elif lit >= self._segments:
            self.create_rectangle(inner_x0, inner_y0, inner_x1, inner_y0 + 1, fill=C["text"], outline="")


class LogConsole(tk.Frame):
    """等宽字体滚动日志台，带时间戳与分级着色。"""

    LEVEL_COLORS = {
        "INFO": "#8FB6C4",
        "OK": None,
        "WARN": None,
        "ERR": None,
        "STAGE": None,
        "SYS": "#5E8A9B",
    }

    def __init__(self, master, height: int = 8):
        super().__init__(master, bg=C["panel"], bd=0, highlightthickness=0)
        self.text = tk.Text(
            self, bg=C["black"], fg=C["text_dim"], relief="flat", bd=0,
            insertbackground=C["accent"], highlightthickness=1,
            highlightbackground=C["border_dim"], highlightcolor=C["border_dim"],
            font=mono(9), wrap="none", padx=10, pady=8, spacing1=1, spacing3=1,
            selectbackground=C["sel"], selectforeground=C["accent"], state="disabled",
            height=height,
        )
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.text.yview,
                               style="Tech.Vertical.TScrollbar")
        self.text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        self.text.tag_configure("ts", foreground=C["text_mute"])
        self.text.tag_configure("INFO", foreground="#8FB6C4")
        self.text.tag_configure("SYS", foreground="#5E8A9B")
        self.text.tag_configure("OK", foreground=C["ok"])
        self.text.tag_configure("WARN", foreground=C["warn"])
        self.text.tag_configure("ERR", foreground=C["err"])
        self.text.tag_configure("STAGE", foreground=C["accent"])
        self.text.tag_configure("TRACE", foreground="#3E6577")

    def append(self, level: str, message: str) -> None:
        level = (level or "INFO").upper()
        if level not in ("INFO", "OK", "WARN", "ERR", "STAGE", "SYS"):
            level = "INFO"
        at_bottom = self.text.yview()[1] > 0.999
        self.text.configure(state="normal")
        self.text.insert("end", time.strftime("[%H:%M:%S] "), ("ts",))
        first = True
        for line in str(message).split("\n"):
            if not first:
                self.text.insert("end", "\n" + " " * 11)
            tag = "TRACE" if line.startswith("  ") else level
            self.text.insert("end", line + ("\n" if True else ""), (tag,))
            first = False
        self._trim()
        self.text.configure(state="disabled")
        if at_bottom:
            self.text.see("end")

    def clear(self) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")

    def _trim(self, keep: int = 1200) -> None:
        try:
            lines = int(self.text.index("end-1c").split(".")[0])
        except Exception:
            return
        if lines > keep:
            self.text.delete("1.0", "%d.0" % (lines - keep))


class StatTile(tk.Frame):
    """结果摘要数据格：上方等宽数值，下方中文说明。"""

    def __init__(self, master, caption: str, accent: str = None):
        super().__init__(master, bg=C["border_dim"], bd=0, highlightthickness=0)
        self._inner = tk.Frame(self, bg=C["panel_alt"], bd=0, highlightthickness=0)
        self._inner.pack(fill="both", expand=True, padx=1, pady=1)
        bar = tk.Canvas(self._inner, height=2, bg=C["panel_alt"], highlightthickness=0, bd=0)
        bar.pack(side="top", fill="x")
        bar.bind("<Configure>", lambda e: (
            bar.delete("all"),
            bar.create_line(0, 0, max(6, e.width * 0.45), 0,
                            fill=accent or C["accent"], width=2)))
        self._value = tk.Label(self._inner, text="—", bg=C["panel_alt"],
                               fg=accent or C["accent"], font=mono(14, "bold"))
        self._value.pack(anchor="w", padx=10, pady=(6, 0))
        tk.Label(self._inner, text=caption, bg=C["panel_alt"], fg=C["text_mute"],
                 font=ui(8)).pack(anchor="w", padx=10, pady=(0, 7))

    def set_value(self, value, accent: str = None) -> None:
        self._value.configure(text=str(value))
        if accent:
            self._value.configure(fg=accent)


class DropZone(tk.Canvas):
    """虚线荧光接收框，点击等价于选取文件。"""

    def __init__(self, master, on_click=None, height: int = 78):
        super().__init__(master, height=height, bg=C["panel"], highlightthickness=0, bd=0,
                         cursor="hand2")
        self._on_click = on_click
        self._hover = False
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<Button-1>", self._click)

    def _enter(self, _e=None):
        self._hover = True
        self._draw()

    def _leave(self, _e=None):
        self._hover = False
        self._draw()

    def _click(self, _e=None):
        if self._on_click:
            self._on_click()

    def _draw(self) -> None:
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 20 or h < 20:
            return
        accent = C["accent"] if self._hover else C["accent_dim"]
        fill = blend(C["panel"], C["accent"], 0.10 if self._hover else 0.04)
        draw_tech_grid(self, w, h, step=20, bg=C["panel"], cross=False)
        self.create_rectangle(2, 2, w - 3, h - 3, fill=fill, outline="")
        self.create_rectangle(2, 2, w - 3, h - 3, outline=accent, width=1, dash=(6, 4))
        for (x, y, dx, dy) in ((2, 2, 1, 1), (w - 3, 2, -1, 1), (2, h - 3, 1, -1), (w - 3, h - 3, -1, -1)):
            self.create_line(x, y, x + 14 * dx, y, fill=accent, width=2)
            self.create_line(x, y, x, y + 14 * dy, fill=accent, width=2)
        cy = h // 2 - 4
        self.create_line(26, cy - 13, 26, cy + 5, fill=accent, width=2)
        self.create_line(19, cy - 1, 26, cy + 6, fill=accent, width=2)
        self.create_line(33, cy - 1, 26, cy + 6, fill=accent, width=2)
        self.create_line(19, cy + 10, 33, cy + 10, fill=accent, width=2)
        self.create_text(52, h // 2 - 10, anchor="w", text="拖拽话单 Excel 到此处，或点击选择文件",
                         fill=C["text"] if self._hover else C["text_dim"], font=ui(10, "bold"))
        self.create_text(52, h // 2 + 12, anchor="w",
                         text="支持 .xlsx / .xlsm　·　自动忽略 ~$ 锁定文件　·　自动遍历全部工作表",
                         fill=C["text_mute"], font=ui(8))


class FileListView(tk.Frame):
    """深色文件列表。"""

    def __init__(self, master, height: int = 8):
        super().__init__(master, bg=C["panel"], bd=0, highlightthickness=0)
        self.listbox = tk.Listbox(
            self, bg=C["black"], fg="#BFE3F0", selectbackground=C["sel"],
            selectforeground=C["accent"], relief="flat", bd=0, highlightthickness=1,
            highlightbackground=C["border_dim"], highlightcolor=C["border"],
            font=ui(9), activestyle="none", selectmode="extended", height=height,
        )
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.listbox.yview,
                               style="Tech.Vertical.TScrollbar")
        self.listbox.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.listbox.pack(side="left", fill="both", expand=True)

    def set_items(self, labels) -> None:
        self.listbox.delete(0, "end")
        for i, label in enumerate(labels):
            self.listbox.insert("end", label)
            self.listbox.itemconfig(i, foreground="#BFE3F0" if i % 2 == 0 else C["text_dim"])

    def selected_indices(self):
        return list(self.listbox.curselection())

    def bind_double(self, handler) -> None:
        self.listbox.bind("<Double-Button-1>", handler)


class TechDropdown(tk.Canvas):
    """科技风自绘下拉：深底 + 青色描边，展开后的候选层同样是自绘的。

    不使用 ttk.Combobox：系统灰皮肤与整体风格冲突，且高 DPI 下字体会被裁。
    """

    ROW_H = 26

    def __init__(self, master, options, value=None, width: int = 136,
                 height: int = 28, on_change=None, font: tuple = None):
        super().__init__(master, height=height, width=width, bg=parent_bg(master),
                         highlightthickness=0, bd=0, cursor="hand2", takefocus=0)
        self._items = [(str(key), str(label)) for key, label in (options or [])]
        keys = [key for key, _label in self._items]
        self._value = value if value in keys else (keys[0] if keys else "")
        self._on_change = on_change
        self._font = font or ui(9, "bold")
        self._state = "normal"
        self._hover = False
        self._popup = None
        self._popup_canvas = None
        self._popup_index = -1
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
        self.bind("<Escape>", lambda _e: self._close_popup())
        self._draw()

    # -- 取值 --------------------------------------------------------------
    def get_value(self):
        return self._value

    def get_label(self) -> str:
        for key, label in self._items:
            if key == self._value:
                return label
        return self._value or "—"

    def set_value(self, value, notify: bool = False) -> None:
        keys = [key for key, _label in self._items]
        if value not in keys:
            return
        changed = value != self._value
        self._value = value
        self._draw()
        if changed and notify and self._on_change is not None:
            try:
                self._on_change(value)
            except Exception:
                pass

    def set_state(self, state: str) -> None:
        self._state = state
        if state != "normal":
            self._close_popup()
            self._hover = False
        self.configure(cursor="hand2" if state == "normal" else "arrow")
        self._draw()

    # -- 交互 --------------------------------------------------------------
    def _on_enter(self, _event=None):
        if self._state == "normal":
            self._hover = True
            self._draw()

    def _on_leave(self, _event=None):
        self._hover = False
        self._draw()

    def _on_click(self, _event=None):
        if self._state != "normal":
            return
        if self._popup is not None:
            self._close_popup()
        else:
            self._open_popup()

    # -- 绘制 --------------------------------------------------------------
    def _draw(self) -> None:
        try:
            self.delete("all")
            w = max(self.winfo_width(), int(self["width"]))
            h = max(self.winfo_height(), int(self["height"]))
            opened = self._popup is not None
            if self._state != "normal":
                border, fill, fg, chev = C["border_dim"], C["panel"], C["text_mute"], C["text_mute"]
            elif opened or self._hover:
                border = C["accent"]
                fill = blend(C["panel"], C["accent"], 0.14)
                fg, chev = C["text"], C["accent"]
            else:
                border, fill, fg, chev = C["border"], C["panel_alt"], C["text"], C["accent_dim"]
            self.create_rectangle(0, 0, w - 1, h - 1, fill=fill, outline=border, width=1)
            self.create_rectangle(0, 0, 2, h - 1, fill=border, outline="")
            self.create_text(11, h // 2, anchor="w", text=self.get_label(),
                             fill=fg, font=self._font)
            cx, cy = w - 13, h // 2
            if opened:
                self.create_line(cx - 5, cy + 2, cx, cy - 2, fill=chev, width=2)
                self.create_line(cx, cy - 2, cx + 5, cy + 2, fill=chev, width=2)
            else:
                self.create_line(cx - 5, cy - 2, cx, cy + 2, fill=chev, width=2)
                self.create_line(cx, cy + 2, cx + 5, cy - 2, fill=chev, width=2)
        except Exception:
            pass

    # -- 候选层 ------------------------------------------------------------
    def _open_popup(self) -> None:
        if not self._items:
            return
        try:
            width = max(self.winfo_width(), int(self["width"]))
            rows_h = self.ROW_H * len(self._items)
            top = tk.Toplevel(self)
            top.overrideredirect(True)
            top.configure(bg=C["border"])
            try:
                top.attributes("-topmost", True)
            except Exception:
                pass
            canvas = tk.Canvas(top, width=width - 2, height=rows_h, bg=C["panel"],
                               highlightthickness=0, bd=0, cursor="hand2")
            canvas.pack(padx=1, pady=1)
            x = self.winfo_rootx()
            y = self.winfo_rooty() + self.winfo_height() + 2
            try:
                if y + rows_h + 2 > self.winfo_screenheight():
                    y = max(0, self.winfo_rooty() - rows_h - 2)
            except Exception:
                pass
            top.geometry("%dx%d+%d+%d" % (width, rows_h + 2, x, y))
            self._popup, self._popup_canvas = top, canvas
            keys = [key for key, _label in self._items]
            self._popup_index = keys.index(self._value) if self._value in keys else -1
            canvas.bind("<Motion>", self._popup_motion)
            canvas.bind("<Leave>", lambda _e: self._popup_highlight(-1))
            canvas.bind("<Button-1>", self._popup_click)
            canvas.bind("<Escape>", lambda _e: self._close_popup())
            top.bind("<Escape>", lambda _e: self._close_popup())
            try:
                top.grab_set()
            except Exception:
                pass
            self._popup_draw()
        except Exception:
            self._popup, self._popup_canvas, self._popup_index = None, None, -1
        self._draw()

    def _popup_draw(self) -> None:
        canvas = self._popup_canvas
        if canvas is None:
            return
        canvas.delete("all")
        width = int(canvas["width"])
        for index, (key, label) in enumerate(self._items):
            y0 = index * self.ROW_H
            if index == self._popup_index:
                fill = blend(C["panel"], C["accent"], 0.20)
            elif key == self._value:
                fill = blend(C["panel"], C["accent"], 0.10)
            else:
                fill = C["panel"]
            canvas.create_rectangle(0, y0, width, y0 + self.ROW_H - 1, fill=fill, outline="")
            canvas.create_line(0, y0 + self.ROW_H - 1, width, y0 + self.ROW_H - 1,
                               fill=C["border_dim"], width=1)
            if key == self._value:
                fg = C["accent"]
            elif index == self._popup_index:
                fg = C["text"]
            else:
                fg = C["text_dim"]
            canvas.create_text(11, y0 + self.ROW_H // 2, anchor="w", text=label,
                               fill=fg, font=self._font)
            if key == self._value:
                canvas.create_text(width - 11, y0 + self.ROW_H // 2, anchor="e", text="✓",
                                   fill=C["accent"], font=self._font)

    def _popup_index_at(self, y: int) -> int:
        if y < 0:
            return -1
        index = int(y // self.ROW_H)
        return index if 0 <= index < len(self._items) else -1

    def _popup_motion(self, event) -> None:
        self._popup_highlight(self._popup_index_at(event.y))

    def _popup_highlight(self, index: int) -> None:
        if index != self._popup_index:
            self._popup_index = index
            self._popup_draw()

    def _popup_click(self, event) -> None:
        index = self._popup_index_at(event.y)
        if 0 <= index < len(self._items):
            self._apply(self._items[index][0])
        else:
            self._close_popup()

    def _apply(self, value) -> None:
        self._close_popup()
        if value == self._value:
            return
        self._value = value
        self._draw()
        if self._on_change is not None:
            try:
                self._on_change(value)
            except Exception:
                pass

    def _close_popup(self) -> None:
        popup = self._popup
        self._popup, self._popup_canvas, self._popup_index = None, None, -1
        if popup is not None:
            try:
                popup.grab_release()
            except Exception:
                pass
            try:
                popup.destroy()
            except Exception:
                pass
        self._draw()
