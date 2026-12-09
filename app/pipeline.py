"""主流程：读取 -> 去重 -> 碰撞分析 -> 导出，以及无界面命令行入口。"""
from __future__ import annotations

import argparse
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime

from . import engine, exporter, loader, paths
from .address import DEFAULT_MATCH_MODE, MATCH_MODES
from .spec import (COLLISION_COLUMN, COLUMNS, MERGE_COLUMN, NUMBER_COLUMN, REQUIRED_COLUMNS,
                   STATION_COLUMN, TIME_COLUMN)

LOCK_PREFIX = "~$"
OUTPUT_FALLBACK_STAGE = "output_fallback"


@dataclass
class JobRequest:
    paths: list = field(default_factory=list)
    window_minutes: int = 5
    min_numbers: int = 2
    out_path: str = ""
    allow_output_fallback: bool = True
    #: 地址归组灵敏度：strict / standard / loose（默认 standard）。
    match_mode: str = DEFAULT_MATCH_MODE


@dataclass
class JobResult:
    input_rows: int = 0
    dedup_rows: int = 0
    dropped_bad_time: int = 0
    dropped_empty_station: int = 0
    sheets_read: int = 0
    sheets_skipped: list = field(default_factory=list)
    #: 本次数据里缺失的可选列名（去重，按 COLUMNS 顺序）；已按空值处理。
    optional_missing_columns: list = field(default_factory=list)
    #: 面向用户的中文告警（按文件聚合）。
    warnings: list = field(default_factory=list)
    #: 合并后的站点组数。
    station_groups: int = 0
    #: 合并前的不同基站写法数。
    station_groups_raw: int = 0
    #: 发生过合并的组数与涉及写法数。
    station_merged_groups: int = 0
    station_merged_writings: int = 0
    #: 地址归组自身耗时（秒）。
    merge_elapsed: float = 0.0
    #: 实际使用的灵敏度档位。
    match_mode: str = DEFAULT_MATCH_MODE
    result_rows: int = 0
    elapsed: float = 0.0
    out_path: str = ""
    output_fallback: bool = False
    output_notes: list = field(default_factory=list)


def collect_inputs(paths_in) -> list:
    """展开输入参数：文件原样保留，目录递归收集 *.xlsx 并忽略 ~$ 锁文件。"""
    files = []
    seen = set()
    for item in paths_in:
        item = os.fspath(item) if hasattr(item, "__fspath__") else str(item)
        if not item:
            continue
        if os.path.isdir(item):
            found = []
            for current, _dirs, names in os.walk(item):
                for name in names:
                    if name.startswith(LOCK_PREFIX):
                        continue
                    if name.lower().endswith(".xlsx"):
                        found.append(os.path.join(current, name))
            for path in sorted(found):
                key = os.path.normcase(os.path.abspath(path))
                if key not in seen:
                    seen.add(key)
                    files.append(path)
        else:
            name = os.path.basename(item)
            if name.startswith(LOCK_PREFIX):
                continue
            key = os.path.normcase(os.path.abspath(item))
            if key not in seen:
                seen.add(key)
                files.append(item)
    return files


def _emit(progress, stage, done, total, **payload) -> None:
    """把进度事件发给界面；界面若只接受三个参数就退回三参数形式。"""
    if not progress:
        return
    if payload:
        try:
            progress(stage, done, total, **payload)
            return
        except TypeError:
            pass
    progress(stage, done, total)


def _plan_output(req: JobRequest, progress=None):
    """分析开始之前先定位输出目标，目标不可写就当场换目录。

    返回 (输出文件路径, 人话说明列表, 是否发生过回退)。
    """
    requested = (req.out_path or "").strip()
    if not requested:
        return paths.default_output_path(), [], False

    target = os.path.abspath(requested)
    folder = os.path.dirname(target) or "."
    if paths.is_writable_dir(folder):
        return target, [], False
    if not getattr(req, "allow_output_fallback", True):
        return target, [], False

    chosen_dir, rejected = paths.resolve_output_dir(preferred=folder)
    reason = ""
    for rejected_dir, rejected_reason in rejected:
        if paths.same_path(rejected_dir, folder):
            reason = rejected_reason
            break
    if not reason and rejected:
        reason = rejected[0][1]
    name = os.path.basename(target) or paths.result_filename()
    fallback_target = os.path.join(chosen_dir, name)
    _emit(progress, OUTPUT_FALLBACK_STAGE, 0, 1,
          rejected=folder, reason=reason, target=chosen_dir)
    return fallback_target, [paths.fallback_note(folder, reason, chosen_dir)], True


def _export_attempts(primary: str, allow_fallback: bool) -> list:
    """导出尝试顺序：先试目标路径，再按候选目录顺序逐个换。"""
    attempts = [primary]
    if not allow_fallback:
        return attempts
    folder = os.path.dirname(primary)
    name = os.path.basename(primary) or paths.result_filename()
    for candidate in paths.candidate_output_dirs(preferred=folder):
        if paths.same_path(candidate, folder):
            continue
        attempts.append(os.path.join(candidate, name))
    return attempts


def _export_result(result, primary: str, req: JobRequest, meta: dict, progress=None):
    """导出结果；失败就换候选目录重试，全部失败才抛异常。

    返回 (最终文件路径, 人话说明列表, 是否发生过回退)。
    """
    attempts = _export_attempts(primary, getattr(req, "allow_output_fallback", True))
    primary_folder = os.path.dirname(primary) or "."
    notes = []
    last_error = None
    for index, target in enumerate(attempts):
        _emit(progress, "export", 0, 1)
        try:
            exporter.export_result(result, target, req.window_minutes, meta=meta)
        except OSError as exc:
            last_error = exc
            continue
        _emit(progress, "export", 1, 1)
        if index > 0:
            folder = os.path.dirname(target)
            notes.append(paths.fallback_note(primary_folder,
                                             _error_text(last_error), folder))
        return target, notes, index > 0
    raise last_error if last_error is not None else OSError("导出结果失败：%s" % primary)


def _error_text(error) -> str:
    if error is None:
        return ""
    cause = getattr(error, "__cause__", None)
    text = str(error)
    if cause is not None and str(cause) not in text:
        text = "%s（原因：%s）" % (text, cause)
    return text


def _no_sheet_message(paths_in, load_stats) -> str:
    """sheets_read == 0 时的中文失败原因：说明必需列要求，并附前 3 条跳过原因。"""
    reasons = list(load_stats.sheets_skipped)
    head = "；".join(reasons[:3]) if reasons else "未发现任何 sheet"
    return ("没有任何 sheet 被读取：本次共 %d 个文件、%d 个 sheet 被跳过。"
            "原因：各 sheet 表头缺少必需列（%s）或文件无法打开。前 3 条跳过原因：%s"
            % (len(paths_in), len(reasons), "、".join(REQUIRED_COLUMNS), head))


def _execute(req: JobRequest, progress=None):
    started = time.perf_counter()
    paths_in = collect_inputs(req.paths)
    if not paths_in:
        raise SystemExit("没有可读取的 xlsx 文件")

    out_path, notes, fallback = _plan_output(req, progress)

    match_mode = getattr(req, "match_mode", DEFAULT_MATCH_MODE) or DEFAULT_MATCH_MODE

    df, load_stats = loader.read_all_with_stats(paths_in, progress=progress)
    if load_stats.sheets_read == 0:
        raise OSError(_no_sheet_message(paths_in, load_stats))
    result, analyze_stats = engine.analyze_with_stats(
        df, req.window_minutes, req.min_numbers, match_mode=match_mode)

    meta = {
        "files": len(paths_in),
        "window_minutes": req.window_minutes,
        "min_numbers": req.min_numbers,
        "match_mode": match_mode,
        "station_groups_raw": analyze_stats.station_groups,
        "station_groups": analyze_stats.station_groups_after,
        "result_rows": result.height,
    }
    final_path, export_notes, export_fallback = _export_result(
        result, out_path, req, meta, progress)

    optional_missing = [name for name in COLUMNS
                        if any(name in columns for columns in load_stats.optional_missing.values())]

    job = JobResult(
        input_rows=load_stats.input_rows,
        dedup_rows=load_stats.dedup_rows,
        dropped_bad_time=load_stats.dropped_bad_time,
        dropped_empty_station=analyze_stats.dropped_empty_station,
        sheets_read=load_stats.sheets_read,
        sheets_skipped=list(load_stats.sheets_skipped),
        optional_missing_columns=optional_missing,
        warnings=list(load_stats.warnings),
        station_groups=analyze_stats.station_groups_after,
        station_groups_raw=analyze_stats.station_groups,
        station_merged_groups=analyze_stats.station_merged_groups,
        station_merged_writings=analyze_stats.station_merged_writings,
        merge_elapsed=analyze_stats.merge_elapsed,
        match_mode=match_mode,
        result_rows=result.height,
        elapsed=time.perf_counter() - started,
        out_path=final_path,
        output_fallback=bool(fallback or export_fallback),
        output_notes=list(notes) + list(export_notes),
    )
    return job, result


def run_job(req: JobRequest, progress=None) -> JobResult:
    """串联读取 -> 分析 -> 导出，返回作业统计。"""
    job, _result = _execute(req, progress=progress)
    return job


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="app.pipeline", description="话单基站时空碰撞分析")
    parser.add_argument("--inputs", nargs="+", required=True, help="xlsx 文件或目录（可多个）")
    parser.add_argument("--window", type=int, default=5, help="时间窗口（分钟，默认 5）")
    parser.add_argument("--min", dest="min_numbers", type=int, default=2, help="同站同时出现的号码数量阈值（默认 2）")
    parser.add_argument("--out", default="", help="输出 xlsx 路径")
    parser.add_argument("--match", dest="match_mode", choices=list(MATCH_MODES),
                        default=DEFAULT_MATCH_MODE,
                        help="地址归组灵敏度（默认 %s）" % DEFAULT_MATCH_MODE)
    parser.add_argument("--progress", action="store_true", help="打印进度")
    parser.add_argument("--no-output-fallback", dest="allow_output_fallback", action="store_false",
                        help="输出目录不可写时不要自动换目录")
    return parser


def cli_main(argv=None) -> int:
    """无界面自测入口；argv 为参数列表（不含程序名）。"""
    args = _build_parser().parse_args(list(argv) if argv is not None else sys.argv[1:])

    def progress(stage, done, total, **payload):
        print("[progress] %-16s %s/%s%s" % (stage, done, total,
                                            (" " + str(payload)) if payload else ""), flush=True)

    req = JobRequest(
        paths=list(args.inputs),
        window_minutes=args.window,
        min_numbers=args.min_numbers,
        out_path=args.out,
        allow_output_fallback=args.allow_output_fallback,
        match_mode=args.match_mode,
    )
    job, result = _execute(req, progress=progress if args.progress else None)

    print("input_rows=%d" % job.input_rows)
    print("dedup_rows=%d" % job.dedup_rows)
    print("dropped_bad_time=%d" % job.dropped_bad_time)
    print("dropped_empty_station=%d" % job.dropped_empty_station)
    print("sheets_read=%d" % job.sheets_read)
    print("sheets_skipped=%s" % (job.sheets_skipped or "无"))
    print("optional_missing_columns=%s" % (",".join(job.optional_missing_columns) or "无"))
    print("warnings=%s" % (job.warnings or "无"))
    print("match_mode=%s" % job.match_mode)
    print("station_groups_raw=%d" % job.station_groups_raw)
    print("station_groups=%d" % job.station_groups)
    print("station_merged_groups=%d" % job.station_merged_groups)
    print("station_merged_writings=%d" % job.station_merged_writings)
    print("merge_elapsed=%.3fs" % job.merge_elapsed)
    print("result_rows=%d" % job.result_rows)
    print("elapsed=%.3fs" % job.elapsed)
    print("out_path=%s" % job.out_path)
    print("output_fallback=%s" % ("是" if job.output_fallback else "否"))
    for note in job.output_notes:
        print("output_note=%s" % note)

    head = result.head(5)
    print("column_names=%s" % head.columns)
    for row in head.iter_rows():
        print(" | ".join("" if cell is None else str(cell) for cell in row))
    return 0


if __name__ == "__main__":
    raise SystemExit(cli_main(sys.argv[1:]))
