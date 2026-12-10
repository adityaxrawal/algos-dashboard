"""Counting fake data sources for the run-twice contract and exit-code tests (data-commands fix plan P0)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pandas as pd

IST = timezone(timedelta(hours=5, minutes=30))


class _NoThrottle:
    def throttle(self, category: str, rate: float) -> None:
        pass


class FakeDhan:
    """Daily bars for every weekday and two 5-minute bars per weekday, whatever the range; counts requests."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []
        self.rate_limiter = _NoThrottle()

    @staticmethod
    def _days(from_date: str, to_date: str) -> list[date]:
        cur, end, out = date.fromisoformat(from_date[:10]), date.fromisoformat(to_date[:10]), []
        while cur <= end:
            if cur.weekday() < 5:
                out.append(cur)
            cur += timedelta(days=1)
        return out

    @staticmethod
    def _frame(index: list[datetime]) -> pd.DataFrame:
        idx = pd.DatetimeIndex(index, name="timestamp")
        return pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 10.0}, index=idx)

    def historical_daily(self, *, security_id, exchange_segment, instrument, from_date, to_date, oi=False):
        self.calls.append(("daily", from_date[:10], to_date[:10]))
        return self._frame([datetime(d.year, d.month, d.day, tzinfo=IST) for d in self._days(from_date, to_date)])

    def intraday_minute(self, security_id, exchange_segment, instrument, from_date, to_date, interval=5, oi=False):
        self.calls.append(("intraday", from_date[:10], to_date[:10]))
        return self._frame([datetime(d.year, d.month, d.day, 9, 15 + m, tzinfo=IST)
                            for d in self._days(from_date, to_date) for m in (0, 5)])
