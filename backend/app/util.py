"""与 ORM 无关的小工具，避免 db 与 models 循环导入。"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def new_id() -> str:
    return str(uuid4())


def utcnow() -> datetime:
    """统一存 UTC naive 时间，接口层再补时区标记。"""
    return datetime.now(UTC).replace(tzinfo=None)


def iso(value: datetime | None) -> str | None:
    return value.replace(tzinfo=UTC).isoformat() if value else None


def course_tz(name: str = "Asia/Shanghai"):
    """返回课程本地时区；精简容器或 Windows 缺 tzdata 时回退东八区。"""
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=8))


def local_date(value: datetime, tz_name: str = "Asia/Shanghai") -> date:
    """把库里存的 UTC naive 时间换算为课程本地日期，避免凌晨 0–8 点记到昨天。"""
    aware = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return aware.astimezone(course_tz(tz_name)).date()


def local_today(tz_name: str = "Asia/Shanghai") -> date:
    return datetime.now(UTC).astimezone(course_tz(tz_name)).date()
