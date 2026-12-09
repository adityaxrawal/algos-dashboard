"""Unified Clock abstraction for real-time, replay, and simulated execution.

All timestamps are stored/handled in UTC internally, with Asia/Kolkata helpers
for NSE market-session logic. Strategy and engine code should never call
`datetime.now()` directly.
"""

from __future__ import annotations

import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Protocol, runtime_checkable
from zoneinfo import ZoneInfo

UTC = timezone.utc
IST = ZoneInfo("Asia/Kolkata")


@runtime_checkable
class Clock(Protocol):
    def now_utc(self) -> datetime:
        ...

    def now_ist(self) -> datetime:
        ...

    def today_ist(self) -> date:
        ...

    def sleep(self, seconds: float) -> None:
        ...


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST).astimezone(UTC)
    return dt.astimezone(UTC)


class RealClock:
    """Production wall clock."""

    def now_utc(self) -> datetime:
        return datetime.now(UTC)

    def now_ist(self) -> datetime:
        return datetime.now(UTC).astimezone(IST)

    def today_ist(self) -> date:
        return self.now_ist().date()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


class ReplayClock:
    """Deterministic clock driven externally by bar timestamps during backtests."""

    def __init__(self, initial: datetime | None = None) -> None:
        self._now_utc = _as_utc(initial) if initial is not None else datetime(2024, 1, 1, 3, 45, tzinfo=UTC)

    def set_time(self, dt: datetime) -> None:
        self._now_utc = _as_utc(dt)

    def advance(self, delta: timedelta) -> datetime:
        self._now_utc = self._now_utc + delta
        return self._now_utc

    def now_utc(self) -> datetime:
        return self._now_utc

    def now_ist(self) -> datetime:
        return self._now_utc.astimezone(IST)

    def today_ist(self) -> date:
        return self.now_ist().date()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            self._now_utc = self._now_utc + timedelta(seconds=seconds)


class SimulatedClock:
    """Thread-safe simulated clock for fast deterministic tests and soak runs."""

    def __init__(self, initial: datetime | None = None) -> None:
        self._lock = threading.Lock()
        self._now_utc = _as_utc(initial) if initial is not None else datetime(2026, 1, 5, 3, 45, tzinfo=UTC)

    def set_time(self, dt: datetime) -> None:
        with self._lock:
            self._now_utc = _as_utc(dt)

    def advance(self, delta: timedelta) -> datetime:
        with self._lock:
            self._now_utc = self._now_utc + delta
            return self._now_utc

    def now_utc(self) -> datetime:
        with self._lock:
            return self._now_utc

    def now_ist(self) -> datetime:
        return self.now_utc().astimezone(IST)

    def today_ist(self) -> date:
        return self.now_ist().date()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            self.advance(timedelta(seconds=seconds))


# ---- M32.9: one timestamp format ------------------------------------------------------------------------------------
# Every stored / transported timestamp is `YYYY-MM-DDTHH:MM:SS.ffffffZ` in UTC: fixed width, so text order = time
# order and a SQL range on a TEXT column is right. Code outside this module never calls `datetime.now(` or formats
# `%SZ` itself (tests/test_m32_9_timestamps.py).

UTC_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


def utc_now() -> datetime:
    return datetime.now(UTC)


def ist_now() -> datetime:
    return datetime.now(UTC).astimezone(IST)


def utc_iso(dt: datetime | None = None) -> str:
    """`dt` (aware; default now) as fixed-width UTC text. A naive datetime is refused: its zone would be a guess."""
    if dt is None:
        dt = datetime.now(UTC)
    elif dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        raise ValueError(f"naive datetime {dt!r}: give it a zone before storing it")
    return dt.astimezone(UTC).strftime(UTC_FORMAT)


def parse_utc(text: str) -> datetime:
    """Any stored ISO timestamp (old `%SZ`, `+00:00`, other offsets, milliseconds, a space for `T`) as aware UTC. A value
    without a zone is taken as UTC (stored values are UTC by rule)."""
    dt = datetime.fromisoformat(str(text).strip().replace(" ", "T", 1))
    return (dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt).astimezone(UTC)


def normalise_ts(text: str | None) -> str | None:
    """A stored timestamp in the one format; a value without a zone, or not a timestamp, is returned unchanged."""
    if text is None:
        return None
    try:
        dt = datetime.fromisoformat(str(text).strip().replace(" ", "T", 1))
    except ValueError:
        return text
    if dt.tzinfo is None:
        return text
    return utc_iso(dt)


def file_stamp(dt: datetime | None = None) -> str:
    """Compact UTC stamp for file names: `YYYYMMDDTHHMMSSZ`."""
    return (dt or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%dT%H%M%S") + "Z"


def bar_ts_iso(ts) -> str | None:
    """An engine / bar time (datetime, pandas Timestamp or ISO text; naive = IST, the bar convention of `_as_utc`) as
    fixed-width UTC text; None or '' stays None."""
    if ts is None or (isinstance(ts, str) and not ts.strip()):
        return None
    if isinstance(ts, str):
        dt = datetime.fromisoformat(ts.strip().replace(" ", "T", 1))
    else:
        dt = ts.to_pydatetime() if hasattr(ts, "to_pydatetime") else ts
    return utc_iso(_as_utc(dt))
