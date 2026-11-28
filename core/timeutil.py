"""Small date and time helpers shared by every module."""
import datetime as dt
import math
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

import pandas as pd

IST = ZoneInfo("Asia/Kolkata")
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def now_ist() -> dt.datetime:
    """Current time in India, without timezone info (the database stores local time)."""
    return dt.datetime.now(IST).replace(tzinfo=None, microsecond=0)



def round_up(value) -> float:
    """Marks with decimals always go up to the next whole mark (40.1 -> 41, 39.5 -> 40, 40 stays 40)."""
    if value is None or pd.isna(value):
        return float("nan")
    return float(math.ceil(round(float(value), 6)))        # round(…, 6) drops float noise such as 40.0000001


def round_half_up(value, digits: int = 0) -> float:
    """University rounding: .5 always goes up (39.5 -> 40)."""
    if value is None or pd.isna(value):
        return float("nan")
    quantum = Decimal(1).scaleb(-digits)
    return float(Decimal(str(float(value))).quantize(quantum, rounding=ROUND_HALF_UP))


def _missing(value) -> bool:
    """True for None, NaN, pandas' NaT and empty text. (NaT passes isinstance(dt.datetime), so check it first.)"""
    if value is None or value is pd.NaT:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (dt.date, dt.time, dt.timedelta)):
        return False
    return bool(pd.isna(value))


def as_time(value):
    """Normalise a TIME value: MySQL gives timedelta, spreadsheets give time, text gives 'HH:MM'."""
    if _missing(value):
        return None
    if isinstance(value, dt.datetime):
        return value.time()
    if isinstance(value, dt.time):
        return value
    if isinstance(value, dt.timedelta):
        total = int(value.total_seconds())
        return dt.time(total // 3600 % 24, total % 3600 // 60, total % 60)
    parts = [int(p) for p in str(value).split(":")]
    while len(parts) < 3:
        parts.append(0)
    return dt.time(parts[0], parts[1], parts[2])


def as_date(value):
    if _missing(value):
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return pd.to_datetime(value).date()


def as_datetime(value):
    if _missing(value):
        return None
    stamp = pd.to_datetime(value)
    return None if pd.isna(stamp) else stamp.to_pydatetime().replace(microsecond=0)


def minutes(t: dt.time) -> int:
    return t.hour * 60 + t.minute


def week_start(d: dt.date) -> dt.date:
    """Monday of the week containing d."""
    return d - dt.timedelta(days=d.weekday())


def is_third_saturday(d: dt.date) -> bool:
    return d.weekday() == 5 and 15 <= d.day <= 21



def fmt_duration(mins) -> str:
    if mins is None or pd.isna(mins):
        return "—"
    mins = int(round(mins))
    return f"{mins // 60} h {mins % 60:02d} min"
