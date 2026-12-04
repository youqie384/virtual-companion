from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .ids import now_ms

DAY_WORDS = {"今天": 0, "明天": 1, "后天": 2, "大后天": 3}
PERIOD_RE = re.compile(r"(凌晨|早上|上午|中午|下午|晚上)?\s*(\d{1,2})\s*[点时](半|\d{1,2})?")
CLOCK_RE = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)")
RELATIVE_RE = re.compile(r"(\d{1,3})\s*(分钟|小时)后")


def _period_hour(period: str | None, hour: int) -> int:
    if period in ("下午", "晚上") and hour < 12:
        return hour + 12
    if period == "中午" and hour < 11:
        return hour + 12
    return hour


def parse_due_ms(text: str, tz: str, now: int | None = None) -> int | None:
    """保守解析中文提醒时间；解析不出就返回 None，承诺仍然保留但不定时提醒。"""
    text = (text or "").strip()
    if not text:
        return None
    base = now if now is not None else now_ms()
    zone = ZoneInfo(tz)

    relative = RELATIVE_RE.search(text)
    if relative:
        amount = int(relative.group(1))
        unit = relative.group(2)
        delta = timedelta(minutes=amount) if unit == "分钟" else timedelta(hours=amount)
        return int((datetime.fromtimestamp(base / 1000, zone) + delta).timestamp() * 1000)

    day_offset = None
    for word in sorted(DAY_WORDS, key=len, reverse=True):
        if word in text:
            day_offset = DAY_WORDS[word]
            break

    hour = minute = None
    match = PERIOD_RE.search(text)
    if match:
        hour = _period_hour(match.group(1), int(match.group(2)))
        suffix = match.group(3)
        if suffix == "半":
            minute = 30
        elif suffix:
            minute = int(suffix)
        else:
            minute = 0
    else:
        clock = CLOCK_RE.search(text)
        if clock:
            hour, minute = int(clock.group(1)), int(clock.group(2))
            for period in ("下午", "晚上", "中午"):
                if period in text:
                    hour = _period_hour(period, hour)
                    break

    if hour is None or minute is None or not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None

    now_dt = datetime.fromtimestamp(base / 1000, zone)
    target = now_dt.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if day_offset is not None:
        target += timedelta(days=day_offset)
    elif target.timestamp() * 1000 <= base + 60_000:
        target += timedelta(days=1)
    return int(target.timestamp() * 1000)
