"""输出目录探测与自动回退：任何环境下都要把结果落到能写的位置。

安全软件（实测为火绒 HipsDaemon 的文件夹/勒索保护）会拦截未签名陌生程序的
写入：桌面、文档、%LOCALAPPDATA% 会被拒，但程序自身所在目录与 %TEMP% 放行。
本模块负责在开始分析之前就挑出一个真正可写的目录，避免出现
"算了 2.5 分钟，最后一步写入被拒、结果全丢"。
"""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime

PROBE_SUFFIX = ".write_probe"
RESULT_FOLDER = "碰撞结果"
APP_FOLDER = "话单碰撞分析"
RESULT_PREFIX = "话单碰撞分析"
TARGET_SUFFIX = ".xlsx"
NO_DIRECTORY_MESSAGE = "所有候选输出目录都不可写"

_REASON_LIMIT = 160


# --------------------------------------------------------------------- 小工具
def _fs_text(path) -> str:
    if path is None:
        return ""
    if hasattr(path, "__fspath__"):
        return os.fspath(path)
    return str(path)


def _norm(path) -> str:
    """规范化路径用于比较；无法解析时返回空串。"""
    text = _fs_text(path)
    if not text:
        return ""
    try:
        return os.path.normcase(os.path.abspath(text))
    except Exception:
        return ""


def same_path(left, right) -> bool:
    a, b = _norm(left), _norm(right)
    return bool(a) and a == b


_same_path = same_path


def _inside(path, folder) -> bool:
    """path 是否等于 folder 或位于 folder 之内。"""
    a, b = _norm(path), _norm(folder)
    if not a or not b:
        return False
    if a == b:
        return True
    try:
        return os.path.commonpath([a, b]) == b
    except ValueError:
        return False


def _short(text) -> str:
    text = " ".join(str(text or "").split())
    if len(text) > _REASON_LIMIT:
        return text[:_REASON_LIMIT - 1] + "…"
    return text


def _environment_dir(*names) -> str:
    for name in names:
        value = os.environ.get(name) or ""
        if value.strip():
            return value
    return ""


def program_dir() -> str:
    """冻结运行取 exe 所在目录；源码运行取项目根（main.py 所在目录）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def current_dir() -> str:
    try:
        return os.getcwd()
    except Exception:
        return program_dir()


def temp_dir() -> str:
    env = _environment_dir("TEMP", "TMP")
    if env:
        try:
            return os.path.abspath(env)
        except Exception:
            return env
    return os.path.join(program_dir(), "临时")


def profile_dir() -> str:
    env = _environment_dir("USERPROFILE")
    if env:
        try:
            return os.path.abspath(env)
        except Exception:
            return env
    try:
        return os.path.expanduser("~")
    except Exception:
        return program_dir()


def desktop_dir() -> str:
    return os.path.join(profile_dir(), "Desktop")


def documents_dir() -> str:
    return os.path.join(profile_dir(), "Documents")


# ------------------------------------------------------------------ 可写性探测
def _probe_dir(path) -> tuple:
    """返回 (是否可写, 失败原因)。"""
    text = _fs_text(path).strip()
    if not text:
        return False, "路径为空"
    try:
        target = os.path.abspath(text)
    except Exception as exc:
        return False, "路径不合法：%s" % _short(exc)
    if os.path.exists(target) and not os.path.isdir(target):
        return False, "同名路径已存在但不是文件夹"
    try:
        os.makedirs(target, exist_ok=True)
    except Exception as exc:
        return False, "无法创建文件夹：%s" % _short(exc)

    probe = os.path.join(
        target, "%s_%s_%s%s" % (RESULT_PREFIX, os.getpid(), time.time_ns(), PROBE_SUFFIX))
    try:
        with open(probe, "wb") as handle:
            handle.write(b"probe")
    except Exception as exc:
        return False, "写入探测文件被拒绝：%s" % _short(exc)
    try:
        os.remove(probe)
    except Exception as exc:
        return False, "删除探测文件失败：%s" % _short(exc)
    return True, ""


def is_writable_dir(path) -> bool:
    """目录不存在则尝试创建，然后写入并删除一个探测文件；任何异常都算不可写。"""
    try:
        writable, _reason = _probe_dir(path)
        return bool(writable)
    except Exception:
        return False


# ------------------------------------------------------------------ 候选与选址
def candidate_output_dirs(preferred=None) -> list:
    """有序候选目录（已去重、已绝对化）。"""
    folders = []
    preferred = _fs_text(preferred).strip()
    if preferred:
        folders.append(preferred)
    folders.append(os.path.join(program_dir(), RESULT_FOLDER))
    folders.append(os.path.join(current_dir(), RESULT_FOLDER))
    folders.append(os.path.join(temp_dir(), APP_FOLDER))
    folders.append(os.path.join(documents_dir(), APP_FOLDER))
    folders.append(os.path.join(desktop_dir(), APP_FOLDER))

    ordered = []
    seen = set()
    for folder in folders:
        key = _norm(folder)
        if not key or key in seen:
            continue
        seen.add(key)
        ordered.append(os.path.abspath(_fs_text(folder)))
    return ordered


def resolve_output_dir(preferred=None) -> tuple:
    """返回 (第一个可写的候选目录, [(被拒目录, 原因)])；全部不可写时抛 OSError。"""
    rejected = []
    for folder in candidate_output_dirs(preferred):
        writable, reason = _probe_dir(folder)
        if writable:
            return folder, rejected
        rejected.append((folder, reason))
    detail = "；".join("%s（%s）" % (folder, reason) for folder, reason in rejected)
    raise OSError("%s：%s" % (NO_DIRECTORY_MESSAGE, detail) if detail else NO_DIRECTORY_MESSAGE)


def result_filename() -> str:
    return "%s_%s%s" % (RESULT_PREFIX, datetime.now().strftime("%Y%m%d_%H%M%S"), TARGET_SUFFIX)


def default_output_path(preferred=None) -> str:
    """在可写目录下生成 <话单碰撞分析_年月日_时分秒>.xlsx。"""
    folder, _rejected = resolve_output_dir(preferred)
    return os.path.join(folder, result_filename())


def ensure_writable_target(target) -> str:
    """父目录可写就原样返回，否则回退到 default_output_path()。"""
    text = _fs_text(target).strip()
    if not text:
        return default_output_path()
    path = os.path.abspath(text)
    folder = os.path.dirname(path) or "."
    if is_writable_dir(folder):
        return path
    return default_output_path()


# -------------------------------------------------------------------- 人话说明
def describe_dir(path) -> str:
    """把目录说成人话，认不出来时退回路径本身。"""
    text = _fs_text(path).strip()
    if not text:
        return "目标目录"
    if _same_path(text, desktop_dir()):
        return "桌面"
    if _same_path(text, documents_dir()):
        return "文档"
    if _same_path(text, temp_dir()):
        return "临时目录"
    if _same_path(text, program_dir()):
        return "程序所在目录"
    if _same_path(text, current_dir()):
        return "当前工作目录"
    if _inside(text, temp_dir()):
        return "临时目录"
    if _inside(text, program_dir()):
        return "程序所在目录"
    return os.path.abspath(text)


def fallback_note(rejected, reason, chosen) -> str:
    """生成一句界面可直接显示的中文说明。"""
    label = describe_dir(rejected)
    if label == _fs_text(rejected).strip():
        head = "目标文件夹"
    else:
        head = "「%s」" % label
    tail = "已自动改存到 %s" % (_fs_text(chosen).strip() or describe_dir(chosen))
    detail = _short(reason)
    if detail:
        return "%s写入被拒绝（%s），%s" % (head, detail, tail)
    return "%s写入被拒绝，%s" % (head, tail)
