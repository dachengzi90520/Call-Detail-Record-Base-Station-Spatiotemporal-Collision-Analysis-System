"""话单 Excel 读取层：多文件 / 多 sheet 读取、全字段去重、时间格式统一。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import fastexcel
import polars as pl

from .spec import COLUMNS, TIME_COLUMN, TIME_FMT, parse_time


@dataclass
class LoadStats:
    input_rows: int = 0
    dedup_rows: int = 0
    dropped_bad_time: int = 0
    sheets_read: int = 0
    sheets_skipped: list = field(default_factory=list)


def enumerate_sheets(path) -> list:
    """返回工作簿内全部 sheet 名（按工作簿顺序）。"""
    reader = fastexcel.read_excel(path)
    return list(reader.sheet_names)


def _empty_frame() -> pl.DataFrame:
    return pl.DataFrame({name: pl.Series(name, [], dtype=pl.Utf8) for name in COLUMNS})


def _as_utf8(df: pl.DataFrame) -> pl.DataFrame:
    exprs = [pl.col(name).cast(pl.Utf8) for name in COLUMNS]
    return df.with_columns(exprs).select([pl.col(name) for name in COLUMNS])


def _canonical_times(values: list) -> list:
    """把文本时间列统一成 yyyy-MM-dd HH:mm:ss；无法解析的返回 None。"""
    out = []
    for raw in values:
        parsed = None
        if isinstance(raw, str):
            try:
                parsed = parse_time(raw)
            except Exception:
                parsed = None
        elif hasattr(raw, "strftime"):
            parsed = raw
        out.append(parsed.strftime(TIME_FMT) if parsed is not None else None)
    return out


def read_all_with_stats(paths, progress=None):
    """读取全部文件全部 sheet，返回 (26 列 Utf8 的 DataFrame, LoadStats)。"""
    paths = [p for p in paths if p]
    stats = LoadStats()

    plan = []
    for path in paths:
        try:
            names = enumerate_sheets(path)
        except Exception as exc:  # 打不开的文件只跳过
            stats.sheets_skipped.append("%s: 无法打开 (%s)" % (os.path.basename(path), exc))
            continue
        for name in names:
            plan.append((path, name))

    total = len(plan)
    done = 0
    frames = []
    for path, sheet in plan:
        tag = "%s:%s" % (os.path.basename(path), sheet)
        try:
            reader = fastexcel.read_excel(path)
            df = reader.load_sheet_by_name(sheet).to_polars()
        except Exception as exc:
            stats.sheets_skipped.append("%s 读取失败 (%s)" % (tag, exc))
            done += 1
            if progress:
                progress("read", done, total)
            continue

        missing = [name for name in COLUMNS if name not in df.columns]
        if missing:
            stats.sheets_skipped.append("%s 表头缺少列 %s" % (tag, ",".join(missing)))
            done += 1
            if progress:
                progress("read", done, total)
            continue

        df = _as_utf8(df)
        stats.input_rows += df.height
        stats.sheets_read += 1
        if df.height:
            frames.append(df)
        done += 1
        if progress:
            progress("read", done, total)

    if not frames:
        stats.dedup_rows = 0
        return _empty_frame(), stats

    df = pl.concat(frames, how="vertical_relaxed")

    if progress:
        progress("time", 0, 1)
    canon = _canonical_times(df[TIME_COLUMN].to_list())
    df = df.with_columns(pl.Series(TIME_COLUMN, canon, dtype=pl.Utf8))
    bad = int(df[TIME_COLUMN].is_null().sum())
    if bad:
        stats.dropped_bad_time = bad
        df = df.filter(pl.col(TIME_COLUMN).is_not_null())
    if progress:
        progress("time", 1, 1)

    if progress:
        progress("dedup", 0, 1)
    df = df.unique(subset=COLUMNS, keep="first", maintain_order=False)
    if progress:
        progress("dedup", 1, 1)

    stats.dedup_rows = df.height
    return df.select([pl.col(name) for name in COLUMNS]), stats


def read_all(paths, progress=None) -> pl.DataFrame:
    """读取全部文件全部 sheet，返回恰好 26 列（顺序固定、全部 Utf8）的去重结果。"""
    df, _stats = read_all_with_stats(paths, progress=progress)
    return df
