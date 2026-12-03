"""碰撞分析算法层：按基站站点归组 + 贪婪不重叠时间窗，找出同站同时出现的不同号码。

V2.0 起，基站地址先经 app.address.StationGrouper 按灵敏度档位归组成站点，
再按站点跑时间窗；第 5 列给出该站点组包含的不同原始写法数。
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass

import polars as pl

from .address import DEFAULT_MATCH_MODE, MATCH_MODES, StationGrouper
from .spec import (
    COLLISION_COLUMN,
    MERGE_COLUMN,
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
    #: 合并前的不同基站写法数（等价 V1.0 的站点数）。
    station_groups: int = 0
    #: 合并后的站点组数。
    station_groups_after: int = 0
    #: 发生过合并的组数 / 涉及的写法数。
    station_merged_groups: int = 0
    station_merged_writings: int = 0
    #: 地址归组本身的耗时（秒）。
    merge_elapsed: float = 0.0
    result_rows: int = 0


def result_columns(window_minutes) -> list:
    """结果列顺序：基站地址 / N分钟号码数量 / 开始时间 / 本方号码 / 合并地址写法数。"""
    return [STATION_COLUMN, COLLISION_COLUMN(window_minutes), TIME_COLUMN,
            NUMBER_COLUMN, MERGE_COLUMN]


def _empty_result(window_minutes) -> pl.DataFrame:
    cols = result_columns(window_minutes)
    return pl.DataFrame(
        {
            cols[0]: pl.Series(cols[0], [], dtype=pl.Utf8),
            cols[1]: pl.Series(cols[1], [], dtype=pl.Int64),
            cols[2]: pl.Series(cols[2], [], dtype=pl.Utf8),
            cols[3]: pl.Series(cols[3], [], dtype=pl.Utf8),
            cols[4]: pl.Series(cols[4], [], dtype=pl.Int64),
        }
    )


def _check_match_mode(match_mode: str) -> str:
    mode = str(match_mode or "").strip()
    if mode not in MATCH_MODES:
        raise ValueError("match_mode 必须是 %s 之一，收到 %r" % ("/".join(MATCH_MODES), match_mode))
    return mode


def analyze_with_stats(df: pl.DataFrame, window_minutes: int, min_numbers: int,
                       match_mode: str = DEFAULT_MATCH_MODE):
    """返回 (5 列结果 DataFrame, AnalyzeStats)。"""
    if min_numbers < 1:
        raise ValueError("min_numbers 必须 >= 1")
    mode = _check_match_mode(match_mode)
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

    stations = prep["station"].unique().to_list()
    grouper = StationGrouper(mode)
    groups = grouper.group(stations)
    display = {raw: groups.canonical(raw) for raw in stations}
    writings = {raw: groups.size(raw) for raw in stations}
    stats.station_groups = len(stations)
    stats.station_groups_after = groups.groups
    stats.station_merged_groups = groups.merged_groups
    stats.station_merged_writings = groups.merged_writings
    stats.merge_elapsed = groups.elapsed

    ordered = (
        prep
        .with_columns(
            pl.col("station").replace_strict(writings, default=None, return_dtype=pl.Int64).alias("writings"))
        .with_columns(
            pl.col("station").replace_strict(display, default=None, return_dtype=pl.Utf8).alias("gstation"))
        .with_columns(pl.col("gstation").fill_null(pl.col("station")))
        .sort(["gstation", "ts", "num"])
    )

    names = ordered["gstation"].to_list()
    stamps = ordered["ts"].cast(pl.Int64).to_list()
    numbers = ordered["num"].to_list()
    texts = ordered["tstr"].to_list()
    counts = ordered["writings"].fill_null(1).cast(pl.Int64).to_list()

    rows = []
    size = len(names)
    start = 0
    while start < size:
        station = names[start]
        end = start + 1
        while end < size and names[end] == station:
            end += 1
        written = counts[start]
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
                total = len(first_seen)
                for number, first_time in first_seen.items():
                    rows.append((station, total, first_time, number, written))
            cursor = limit
        start = end

    stats.result_rows = len(rows)
    if not rows:
        return _empty_result(window_minutes), stats

    rows.sort(key=lambda item: (-item[1], item[2], item[3], item[0]))
    cols = result_columns(window_minutes)
    result = pl.DataFrame(
        {
            cols[0]: pl.Series(cols[0], [r[0] for r in rows], dtype=pl.Utf8),
            cols[1]: pl.Series(cols[1], [r[1] for r in rows], dtype=pl.Int64),
            cols[2]: pl.Series(cols[2], [r[2] for r in rows], dtype=pl.Utf8),
            cols[3]: pl.Series(cols[3], [r[3] for r in rows], dtype=pl.Utf8),
            cols[4]: pl.Series(cols[4], [r[4] for r in rows], dtype=pl.Int64),
        }
    )
    return result, stats


def analyze(df: pl.DataFrame, window_minutes: int, min_numbers: int,
            match_mode: str = DEFAULT_MATCH_MODE) -> pl.DataFrame:
    """输入 26 列话单，输出 5 列碰撞结果（数量降序、开始时间升序）。"""
    result, _stats = analyze_with_stats(df, window_minutes, min_numbers, match_mode)
    return result
