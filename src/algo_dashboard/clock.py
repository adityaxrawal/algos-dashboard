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
