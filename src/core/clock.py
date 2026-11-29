"""Time and Europe/Kyiv calendar helpers for pure core modules."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

KYIV_TZ = ZoneInfo("Europe/Kyiv")


class Clock(Protocol):
    """Protocol for injectable time providers (never call datetime.now directly in core)."""

    def now(self) -> datetime:
        """Return current timezone-aware datetime."""

    def today(self) -> date:
        """Return current local calendar date."""


@dataclass(frozen=True, slots=True)
class SystemClock:
    """Production clock backed by system time in the configured timezone."""

    tz: ZoneInfo = KYIV_TZ

    def now(self) -> datetime:
        return datetime.now(self.tz)

    def today(self) -> date:
        return self.now().date()


@dataclass(frozen=True, slots=True)
class FixedClock:
    """Deterministic clock for tests and reproducible CLI runs."""

    current: datetime
    tz: ZoneInfo = KYIV_TZ

    def __post_init__(self) -> None:
        if self.current.tzinfo is None:
            raise ValueError("FixedClock requires a timezone-aware datetime")

    def now(self) -> datetime:
        return self.current.astimezone(self.tz)

    def today(self) -> date:
        return self.now().date()


def ensure_aware(dt: datetime, tz: ZoneInfo = KYIV_TZ) -> datetime:
    """Validate that dt is timezone-aware and convert it to tz."""
    if dt.tzinfo is None:
        raise ValueError(f"Expected timezone-aware datetime, got naive: {dt!r}")
    return dt.astimezone(tz)


def format_iso(dt: datetime, tz: ZoneInfo = KYIV_TZ) -> str:
    """Format a timezone-aware datetime as second-precision ISO 8601 string."""
    return ensure_kyiv_aware(dt, tz).isoformat(timespec="seconds")


def ensure_kyiv_aware(dt: datetime, tz: ZoneInfo = KYIV_TZ) -> datetime:
    """Alias for ensure_aware keeping Europe/Kyiv explicit at call sites."""
    return ensure_aware(dt, tz)


def day_bounds(target_date: date, tz: ZoneInfo = KYIV_TZ) -> tuple[datetime, datetime]:
    """Return DST-safe [start_of_day, start_of_next_day) bounds in tz."""
    start = datetime.combine(target_date, time.min, tzinfo=tz)
    end = datetime.combine(target_date + timedelta(days=1), time.min, tzinfo=tz)
    return start, end


def event_intersects_day(
    starts_at: datetime,
    ends_at: datetime | None,
    target_date: date,
    tz: ZoneInfo = KYIV_TZ,
) -> bool:
    """Check whether [starts_at, ends_at) intersects target_date in tz."""
    day_start, day_end = day_bounds(target_date, tz)
    start = ensure_aware(starts_at, tz)
    if ends_at is None:
        return start < day_end
    end = ensure_aware(ends_at, tz)
    if end <= start:
        return day_start <= start < day_end
    return start < day_end and end > day_start
