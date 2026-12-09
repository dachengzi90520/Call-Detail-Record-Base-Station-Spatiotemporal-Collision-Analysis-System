"""科技风主题：配色、字体、ttk 样式与网格背景绘制。纯 Tkinter 实现，无第三方 GUI 依赖。"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

APP_TITLE = "话单基站时空碰撞分析系统"
APP_VERSION = "V2.0.1"
APP_SIGNATURE = "话单基站时空碰撞分析系统 V2.0.1　© 2026 济宁经侦 田成"

C = {
    "bg": "#05080F",
    "bg_top": "#071019",
    "bg_bottom": "#03060B",
    "grid": "#0B1B26",
    "grid_major": "#123543",
    "grid_cross": "#17414F",
    "panel": "#0A1622",
    "panel_alt": "#0D1E2B",
    "panel_head": "#08131F",
    "border": "#15414F",
    "border_dim": "#0E2733",
    "accent": "#2BE9E0",
    "accent_dim": "#1A8E92",
    "accent_deep": "#0F5E66",
    "accent2": "#41A6F5",
    "ok": "#3CE68C",
    "warn": "#FFC24B",
    "err": "#FF5F7E",
    "text": "#D8F3FB",
    "text_dim": "#86AEBF",
    "text_mute": "#54707F",
    "sel": "#0F4650",
    "black": "#020508",
}

FONT_UI = "Microsoft YaHei"
FONT_MONO = "Consolas"


def ui(size: int = 10, weight: str = "normal") -> tuple:
    return (FONT_UI, size, weight)


def mono(size: int = 9, weight: str = "normal") -> tuple:
    return (FONT_MONO, size, weight)


def _rgb(color: str) -> tuple:
    color = color.lstrip("#")
    return (int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16))


def blend(color_a: str, color_b: str, ratio: float) -> str:
    ratio = max(0.0, min(1.0, ratio))
    a, b = _rgb(color_a), _rgb(color_b)
    return "#%02X%02X%02X" % tuple(int(round(a[i] + (b[i] - a[i]) * ratio)) for i in range(3))


def draw_vertical_gradient(canvas: tk.Canvas, width: int, height: int,
                           top: str, bottom: str, bands: int = 48) -> None:
    bands = max(1, min(bands, height or 1))
    band_h = height / bands
    for i in range(bands):
        canvas.create_rectangle(
            0, int(i * band_h), width, int((i + 1) * band_h) + 1,
            fill=blend(top, bottom, i / max(1, bands - 1)), outline="",
        )


def draw_tech_grid(canvas: tk.Canvas, width: int, height: int,
                   step: int = 40, bg: str = None, cross: bool = True,
                   offset: tuple = (0, 0)) -> None:
    """整幅铺网格：细线 step 像素，每 4 格加亮，交点星芒。

    offset 用于让嵌套容器共享同一套网格相位，避免线条错位。
    """
    canvas.delete("all")
    base = bg or C["bg"]
    canvas.create_rectangle(0, 0, width, height, fill=base, outline="")
    if width < 4 or height < 4:
        return
    ox, oy = int(offset[0]) % step, int(offset[1]) % step
    for k in range(-1, int((ox + width) / step) + 2):
        x = k * step - ox
        if x < -1 or x > width + 1:
            continue
        major = k % 4 == 0
        canvas.create_line(x, 0, x, height, fill=C["grid_major"] if major else C["grid"], width=1)
    for j in range(-1, int((oy + height) / step) + 2):
        y = j * step - oy
        if y < -1 or y > height + 1:
            continue
        major = j % 4 == 0
        canvas.create_line(0, y, width, y, fill=C["grid_major"] if major else C["grid"], width=1)
    if cross:
        for k in range(-1, int((ox + width) / step) + 2):
            if k % 4:
                continue
            x = k * step - ox
            if x < 4 or x > width - 4:
                continue
            for j in range(-1, int((oy + height) / step) + 2):
                if j % 4:
                    continue
                y = j * step - oy
                if y < 4 or y > height - 4:
                    continue
                canvas.create_line(x - 4, y, x + 4, y, fill=C["grid_cross"], width=1)
                canvas.create_line(x, y - 4, x, y + 4, fill=C["grid_cross"], width=1)


def draw_corner_brackets(canvas: tk.Canvas, width: int, height: int,
                         inset: int = 6, length: int = 22) -> None:
    """窗口四角的科技风直角描边。"""
    color = C["accent_dim"]
    points = [
        (inset, inset + length, inset, inset, inset + length, inset),
        (width - inset - length, inset, width - inset, inset, width - inset, inset + length),
        (inset, height - inset - length, inset, height - inset, inset + length, height - inset),
        (width - inset - length, height - inset, width - inset, height - inset,
         width - inset, height - inset - length),
    ]
    for pts in points:
        canvas.create_line(*pts, fill=color, width=1)


def draw_hairline(canvas: tk.Canvas, width: int, color_from: str, color_to: str,
                  y: int = 0, segments: int = 40) -> None:
    """左侧发光、向右淡出的分隔线。"""
    if width < 2:
        return
    seg_w = width / segments
    for i in range(segments):
        canvas.create_line(
            int(i * seg_w), y, int((i + 1) * seg_w) + 1, y,
            fill=blend(color_from, color_to, i / (segments - 1)), width=1,
        )


def _resolve_ui_font(root: tk.Misc) -> None:
    global FONT_UI, FONT_MONO
    try:
        families = set(tkfont.families(root))
    except Exception:
        return
    for name in ("Microsoft YaHei UI", "Microsoft YaHei", "微软雅黑", "SimHei", "SimSun"):
        if name in families:
            FONT_UI = name
            break
    for name in ("Consolas", "Cascadia Mono", "Courier New"):
        if name in families:
            FONT_MONO = name
            break


def apply_theme(root: tk.Misc) -> None:
    _resolve_ui_font(root)
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass

    style.configure(
        "Tech.Vertical.TScrollbar",
        gripcount=0, background=C["border"], darkcolor=C["border"],
        lightcolor=C["border"], troughcolor=C["panel_head"],
        bordercolor=C["panel_head"], arrowcolor=C["text_dim"],
        relief="flat", arrowsize=12, width=10,
    )
    style.map(
        "Tech.Vertical.TScrollbar",
        background=[("active", C["accent_dim"]), ("pressed", C["accent"])],
        arrowcolor=[("active", C["accent"])],
    )
    style.configure(
        "Tech.Horizontal.TScrollbar",
        gripcount=0, background=C["border"], darkcolor=C["border"],
        lightcolor=C["border"], troughcolor=C["panel_head"],
        bordercolor=C["panel_head"], arrowcolor=C["text_dim"],
        relief="flat", arrowsize=12,
    )
    style.configure("Tech.TSeparator", background=C["border_dim"])


def style_entry(entry: tk.Entry) -> None:
    entry.configure(
        bg=C["panel_alt"], fg=C["accent"], insertbackground=C["accent"],
        relief="flat", bd=0, highlightthickness=1,
        highlightbackground=C["border"], highlightcolor=C["accent"],
        font=mono(10), justify="left", disabledbackground=C["panel"],
        disabledforeground=C["text_mute"],
    )
