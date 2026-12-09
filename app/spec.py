"""列定义、字段归一化与常量。"""
from __future__ import annotations

import re
from datetime import datetime

#: V2.0.1 放宽表头校验：只有这三列齐全的 sheet 才会被读取，其余列缺失按空值补齐。
REQUIRED_COLUMNS = ("开始时间", "本方号码", "基站地址")

COLUMNS = [
    "备注", "开始时间", "本方号码", "本方归属地", "IMSI", "IMEI", "LAC", "CI", "事件类型",
    "基站经度", "基站纬度", "基站地址", "活动地区", "对方号码", "对方归属地", "运营商代码",
    "振铃时间", "接通时间", "挂断时间", "挂断类型", "通话时长", "原被叫号码", "原始对端号码",
    "收费标记", "本端主号", "用户IPV6",
]

TIME_COLUMN = "开始时间"
STATION_COLUMN = "基站地址"
NUMBER_COLUMN = "本方号码"

#: V2.0 新增：结果第 5 列，该合并组包含的不同原始写法数（1 = 未合并）。
MERGE_COLUMN = "合并地址写法数"

VERSION = "2.0.1"

TIME_FMT = "%Y-%m-%d %H:%M:%S"

_WS = re.compile(r"\s+")


def _to_halfwidth(text: str) -> str:
    out = []
    for ch in text:
        code = ord(ch)
        if code == 0x3000:
            out.append(" ")
        elif 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0))
        else:
            out.append(ch)
    return "".join(out)


def normalize_station(text) -> str:
    """基站地址归一化：全角转半角、去首尾空白、连续空白压成一个半角空格。"""
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    return _WS.sub(" ", _to_halfwidth(text)).strip()


_EXTRA_FORMATS = (
    TIME_FMT,
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d",
)


def parse_time(text):
    """把文本时间解析成 datetime；失败返回 None。"""
    if text is None:
        return None
    if isinstance(text, datetime):
        return text
    if not isinstance(text, str):
        return None
    value = text.strip()
    if not value:
        return None
    for fmt in _EXTRA_FORMATS:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def window_seconds(window_minutes) -> int:
    return int(round(float(window_minutes) * 60))


def window_label(window_minutes) -> str:
    value = float(window_minutes)
    if value == int(value):
        return str(int(value))
    return ("%g" % value)


def COLLISION_COLUMN(window_minutes) -> str:
    return "%s分钟内同时出现的目标号码数量" % window_label(window_minutes)
