"""碰撞分析算法层：按基站归一化 + 贪婪不重叠时间窗，找出同站同时出现的不同号码。"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass

import polars as pl

from .spec import (
    COLLISION_COLUMN,
    NUMBER_COLUMN,
    STATION_COLUMN,
    TIME_COLUMN,
    TIME_FMT,
    normalize_station,
    window_seconds,
)


@dataclass
class AnalyzeStats:
    dropped_empty_station: int = 0
    station_groups: int = 0
    result_rows: int = 0


def _result_columns(window_minutes) -> list:
    return [STATION_COLUMN, COLLISION_COLUMN(window_minutes), TIME_COLUMN, NUMBER_COLUMN]


def _empty_result(window_minutes) -> pl.DataFrame:
    cols = _result_columns(window_minutes)
    return pl.DataFrame(
        {
            cols[0]: pl.Series(cols[0], [], dtype=pl.Utf8),
            cols[1]: pl.Series(cols[1], [], dtype=pl.Int64),
            cols[2]: pl.Series(cols[2], [], dtype=pl.Utf8),
            cols[3]: pl.Series(cols[3], [], dtype=pl.Utf8),
        }
    )


def analyze_with_stats(df: pl.DataFrame, window_minutes: int, min_numbers: int):
    """返回 (4 列结果 DataFrame, AnalyzeStats)。"""
    if min_numbers < 1:
        raise ValueError("min_numbers 必须 >= 1")
    stats = AnalyzeStats()
    if df is None or df.height == 0:
        return _empty_result(window_minutes), stats

    missing = [name for name in (STATION_COLUMN, TIME_COLUMN, NUMBER_COLUMN) if name not in df.columns]
    if missing:
        raise ValueError("输入缺少列: %s" % ",".join(missing))

    width = window_seconds(window_minutes)
    prep = (
        df.select(
            pl.col(STATION_COLUMN).map_elements(normalize_station, return_dtype=pl.Utf8).alias("station"),
            pl.col(TIME_COLUMN).alias("tstr"),
            pl.col(NUMBER_COLUMN).fill_null("").alias("num"),
        )
        .with_columns(
            pl.col("tstr").str.strptime(pl.Datetime, format=TIME_FMT, strict=False).dt.epoch("s").alias("ts")
        )
    )

    empty_mask = pl.col("station") == ""
    stats.dropped_empty_station = int(prep.filter(empty_mask).height)
    prep = prep.filter(~empty_mask & pl.col("ts").is_not_null())
    if prep.height == 0:
        return _empty_result(window_minutes), stats

    ordered = prep.sort(["station", "ts", "num"])
    stations = ordered["station"].to_list()
    stamps = ordered["ts"].cast(pl.Int64).to_list()
    numbers = ordered["num"].to_list()
    texts = ordered["tstr"].to_list()

    rows = []
    groups = 0
    size = len(stations)
    start = 0
    while start < size:
        station = stations[start]
        end = start + 1
        while end < size and stations[end] == station:
            end += 1
        groups += 1
        cursor = start
        while cursor < end:
            anchor = stamps[cursor]
            limit = bisect_left(stamps, anchor + width, cursor, end)
            first_seen = {}
            for idx in range(cursor, limit):
                number = numbers[idx]
                if number not in first_seen:
                    first_seen[number] = texts[idx]
            if len(first_seen) >= min_numbers:
                count = len(first_seen)
                for number, first_time in first_seen.items():
                    rows.append((station, count, first_time, number))
            cursor = limit
        start = end

    stats.station_groups = groups
    stats.result_rows = len(rows)
    if not rows:
        return _empty_result(window_minutes), stats

    rows.sort(key=lambda item: (-item[1], item[2], item[3], item[0]))
    cols = _result_columns(window_minutes)
    result = pl.DataFrame(
        {
            cols[0]: pl.Series(cols[0], [r[0] for r in rows], dtype=pl.Utf8),
            cols[1]: pl.Series(cols[1], [r[1] for r in rows], dtype=pl.Int64),
            cols[2]: pl.Series(cols[2], [r[2] for r in rows], dtype=pl.Utf8),
            cols[3]: pl.Series(cols[3], [r[3] for r in rows], dtype=pl.Utf8),
        }
    )
    return result, stats


def analyze(df: pl.DataFrame, window_minutes: int, min_numbers: int) -> pl.DataFrame:
    """输入 26 列话单，输出 4 列碰撞结果（数量降序、开始时间升序）。"""
    result, _stats = analyze_with_stats(df, window_minutes, min_numbers)
    return result
