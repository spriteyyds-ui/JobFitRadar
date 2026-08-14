"""项目内统一使用的北京时间工具。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone


BEIJING_TIMEZONE = timezone(timedelta(hours=8), name="UTC+08:00")


def as_beijing(value: datetime) -> datetime:
    """将时间转换为北京时间；无时区值按北京时间解释。"""

    if value.tzinfo is None:
        return value.replace(tzinfo=BEIJING_TIMEZONE)
    return value.astimezone(BEIJING_TIMEZONE)


def beijing_now() -> datetime:
    """返回带 UTC+8 时区信息的当前北京时间。"""

    return datetime.now(BEIJING_TIMEZONE)


def beijing_iso(value: datetime | None = None) -> str:
    """输出可排序、可跨程序解析的北京时间 ISO 字符串。"""

    return as_beijing(value or beijing_now()).isoformat(timespec="seconds")


def beijing_stamp(
    value: datetime | None = None,
    *,
    timespec: str = "%Y%m%d_%H%M%S",
) -> str:
    """输出用于本地文件名的北京时间戳。"""

    return as_beijing(value or beijing_now()).strftime(timespec)


def format_beijing(value: str | datetime | None) -> str:
    """将 ISO 时间转换为面向用户的北京时间文本。"""

    if value is None or value == "":
        return "时间未知"
    try:
        parsed = (
            value
            if isinstance(value, datetime)
            else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        )
    except ValueError:
        return "时间未知"
    return f"{as_beijing(parsed):%Y-%m-%d %H:%M:%S} 北京时间"
