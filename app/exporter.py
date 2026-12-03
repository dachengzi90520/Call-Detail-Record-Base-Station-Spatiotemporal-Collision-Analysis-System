"""结果导出层：用 xlsxwriter 写科技风格单 sheet Excel。"""
from __future__ import annotations

import os

import xlsxwriter

from .spec import MERGE_COLUMN

SHEET_NAME = "碰撞结果"

HEADER_BG = "#0B1A26"
HEADER_FG = "#00E5FF"
ROW_BG_A = "#0C1E2A"
ROW_BG_B = "#132C3C"
CELL_FG = "#C9DCE8"
ACCENT_FG = "#00E5FF"
GRID = "#17364A"

#: 列宽按列名语义匹配，不按位置硬编码（V2.0 起结果列数可变）。
COL_WIDTHS = {
    "基站地址": 52,
    "同时出现的目标号码数量": 30,
    "开始时间": 20,
    "本方号码": 16,
    MERGE_COLUMN: 18,
}
DEFAULT_COL_WIDTH = 18
#: 需要按整数（右对齐、加粗青色）写的列。
COUNT_KEY = "同时出现的目标号码数量"
MERGE_KEY = MERGE_COLUMN


def column_width(name) -> int:
    """按列名语义取列宽；未识别的列给默认宽度。"""
    text = str(name)
    for key, width in COL_WIDTHS.items():
        if key in text:
            return width
    return DEFAULT_COL_WIDTH


def is_number_column(name) -> bool:
    """数量列与「合并地址写法数」都按整数写，其余按文本写。"""
    text = str(name)
    return COUNT_KEY in text or MERGE_KEY in text


def _as_text(error) -> str:
    text = " ".join(str(error or "").split())
    return text if len(text) <= 200 else text[:199] + "…"


def export_result(df, out_path: str, window_minutes: int, meta: dict | None = None) -> None:
    """把碰撞结果写成单 sheet 的 xlsx。

    写入失败（典型：安全软件文件夹保护拦下写入，Permission denied）统一包装成
    带被拒路径的 OSError，原异常挂在 __cause__ 上，方便上层换目录重试。
    """
    raw = os.fspath(out_path) if hasattr(out_path, "__fspath__") else str(out_path)
    target = os.path.abspath(raw)
    folder = os.path.dirname(target)
    if folder:
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as exc:
            raise OSError("无法创建输出文件夹 %s：%s" % (folder, _as_text(exc))) from exc

    error = None
    workbook = None
    try:
        workbook = xlsxwriter.Workbook(target, {"strings_to_numbers": False})
        _fill_workbook(df, workbook, window_minutes, meta)
    except Exception as exc:  # noqa: BLE001 - 统一转成带上下文的 OSError
        error = exc
    finally:
        if workbook is not None:
            try:
                workbook.close()
            except Exception as exc:  # noqa: BLE001 - 关闭时刷盘也可能被拒
                if error is None:
                    error = exc

    if error is not None:
        raise OSError("无法写入结果文件 %s：%s: %s"
                      % (target, type(error).__name__, _as_text(error))) from error


def _fill_workbook(df, workbook, window_minutes: int, meta: dict | None = None) -> None:
    if meta:
        workbook.set_properties(
            {
                "title": "话单基站时空碰撞分析结果",
                "subject": "话单比对",
                "comments": "; ".join("%s=%s" % (k, v) for k, v in meta.items()),
            }
        )
    sheet = workbook.add_worksheet(SHEET_NAME)
    headers = [str(name) for name in df.columns]

    header_fmt = workbook.add_format(
        {
            "bold": True,
            "bg_color": HEADER_BG,
            "font_color": HEADER_FG,
            "border": 1,
            "border_color": GRID,
            "align": "center",
            "valign": "vcenter",
            "font_size": 11,
        }
    )
    text_fmt = workbook.add_format({"font_color": CELL_FG, "bg_color": ROW_BG_A, "valign": "vcenter", "border": 1, "border_color": GRID})
    text_alt = workbook.add_format({"font_color": CELL_FG, "bg_color": ROW_BG_B, "valign": "vcenter", "border": 1, "border_color": GRID})
    num_fmt = workbook.add_format({"font_color": ACCENT_FG, "bg_color": ROW_BG_A, "bold": True, "align": "right", "num_format": "0", "valign": "vcenter", "border": 1, "border_color": GRID})
    num_alt = workbook.add_format({"font_color": ACCENT_FG, "bg_color": ROW_BG_B, "bold": True, "align": "right", "num_format": "0", "valign": "vcenter", "border": 1, "border_color": GRID})

    for idx, name in enumerate(headers):
        sheet.set_column(idx, idx, column_width(name))
    for idx, name in enumerate(headers):
        sheet.write_string(0, idx, name, header_fmt)
    sheet.set_row(0, 30)
    sheet.freeze_panes(1, 0)

    values = [df[name].to_list() if df.height else [] for name in headers]
    row_count = len(values[0]) if values else 0

    for row_idx in range(row_count):
        excel_row = row_idx + 1
        alt = row_idx % 2 == 1
        sheet.set_row(excel_row, 18)
        for col_idx, name in enumerate(headers):
            cell = values[col_idx][row_idx]
            if is_number_column(name):
                sheet.write_number(excel_row, col_idx, int(cell or 0), num_alt if alt else num_fmt)
            else:
                sheet.write_string(excel_row, col_idx, cell or "", text_alt if alt else text_fmt)

    sheet.autofilter(0, 0, max(row_count, 0), len(headers) - 1)
