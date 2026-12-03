"""结果导出层：用 xlsxwriter 写科技风格单 sheet Excel。"""
from __future__ import annotations

import os

import xlsxwriter

from .spec import COLLISION_COLUMN, NUMBER_COLUMN, STATION_COLUMN, TIME_COLUMN

SHEET_NAME = "碰撞结果"

HEADER_BG = "#0B1A26"
HEADER_FG = "#00E5FF"
ROW_BG_A = "#0C1E2A"
ROW_BG_B = "#132C3C"
CELL_FG = "#C9DCE8"
ACCENT_FG = "#00E5FF"
GRID = "#17364A"

COL_WIDTHS = (52, 30, 20, 16)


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
    headers = [STATION_COLUMN, COLLISION_COLUMN(window_minutes), TIME_COLUMN, NUMBER_COLUMN]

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

    for idx, width in enumerate(COL_WIDTHS):
        sheet.set_column(idx, idx, width)
    for idx, name in enumerate(headers):
        sheet.write_string(0, idx, name, header_fmt)
    sheet.set_row(0, 30)
    sheet.freeze_panes(1, 0)

    station_values = df[STATION_COLUMN].to_list() if df.height else []
    count_values = df[headers[1]].to_list() if df.height else []
    time_values = df[TIME_COLUMN].to_list() if df.height else []
    number_values = df[NUMBER_COLUMN].to_list() if df.height else []

    for row_idx in range(len(station_values)):
        excel_row = row_idx + 1
        alt = row_idx % 2 == 1
        sheet.set_row(excel_row, 18)
        sheet.write_string(excel_row, 0, station_values[row_idx] or "", text_alt if alt else text_fmt)
        sheet.write_number(excel_row, 1, int(count_values[row_idx]), num_alt if alt else num_fmt)
        sheet.write_string(excel_row, 2, time_values[row_idx] or "", text_alt if alt else text_fmt)
        sheet.write_string(excel_row, 3, number_values[row_idx] or "", text_alt if alt else text_fmt)

    sheet.autofilter(0, 0, max(len(station_values), 0), len(headers) - 1)
