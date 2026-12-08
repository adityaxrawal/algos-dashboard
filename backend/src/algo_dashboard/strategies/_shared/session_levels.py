"""Session levels for intraday strategies (M27.3): opening range, previous day's high/low/close, gap, first-bar direction
and relative opening volume. Pure functions of the bars a strategy has at `now` (stamped with their OPEN time; the bar
at `now` has closed), so nothing here can look ahead. Each returns None while the level cannot be known yet."""

from __future__ import annotations

from datetime import datetime, time

import numpy as np
import pandas as pd

from ..base import current_session, prev_session

SESSION_OPEN = time(9, 15)


def bar_length(frame: pd.DataFrame) -> pd.Timedelta | None:
    """The most common gap between bars of one day (None with fewer than two bars)."""
    if len(frame) < 2:
        return None
    d = np.diff(pd.DatetimeIndex(frame.index).as_unit("ns").asi8)
    d = d[(d > 0) & (d < 86_400 * 10**9)]
    if not len(d):
        return None
    vals, counts = np.unique(d, return_counts=True)
    return pd.Timedelta(int(vals[np.argmax(counts)]), "ns")


def _open_at(now: pd.Timestamp) -> pd.Timestamp:
    t = pd.Timestamp(datetime.combine(now.date(), SESSION_OPEN))
    return t.tz_localize(now.tzinfo) if now.tzinfo is not None else t


def opening_range(frame: pd.DataFrame, now: pd.Timestamp, minutes: int = 15) -> tuple[float, float] | None:
    """(high, low) of today's first `minutes` minutes, once the last bar in that window has closed; else None."""
    day = current_session(frame, now)
    step = bar_length(frame)
    if day.empty or step is None:
        return None
    end = _open_at(now) + pd.Timedelta(minutes=minutes)
    if now + step < end:  # the bar that completes the window has not closed yet
        return None
    win = day[day.index < end]
    if win.empty:
        return None
    return float(win["high"].max()), float(win["low"].min())


def _last_session(frame: pd.DataFrame, now: pd.Timestamp) -> pd.DataFrame:
    before = prev_session(frame, now)  # every bar before today's session
    if before.empty:
        return before
    last_day = before.index[-1].date()
    return before[before.index.date == last_day]


def prev_day_levels(frame: pd.DataFrame, now: pd.Timestamp) -> tuple[float, float, float] | None:
    """(high, low, close) of the previous session; None on the first session."""
    prev = _last_session(frame, now)
    if prev.empty:
        return None
    return float(prev["high"].max()), float(prev["low"].min()), float(prev["close"].iloc[-1])


def gap_pct(frame: pd.DataFrame, now: pd.Timestamp) -> float | None:
    """Today's first open against the previous session's close, in percent."""
    day = current_session(frame, now)
    prev = prev_day_levels(frame, now)
    if day.empty or prev is None or prev[2] == 0:
        return None
    return (float(day["open"].iloc[0]) / prev[2] - 1.0) * 100.0


def first_bar_direction(frame: pd.DataFrame, now: pd.Timestamp) -> int | None:
    """+1 / -1 / 0: today's first bar closed above / below / at its open."""
    day = current_session(frame, now)
    if day.empty:
        return None
    o, c = float(day["open"].iloc[0]), float(day["close"].iloc[0])
    return int(np.sign(c - o))


def relative_opening_volume(frame: pd.DataFrame, now: pd.Timestamp, days: int = 14) -> float | None:
    """Volume of today's first bar / mean first-bar volume of up to `days` previous sessions."""
    day = current_session(frame, now)
    before = prev_session(frame, now)
    if day.empty or before.empty:
        return None
    firsts = before.groupby(before.index.date)["volume"].first().iloc[-days:]
    base = float(firsts.mean()) if len(firsts) else 0.0
    if base <= 0:
        return None
    return float(day["volume"].iloc[0]) / base
