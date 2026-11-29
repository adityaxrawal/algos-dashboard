"""Opening-range calculation.

The OR is the EXACT high/low of the [or_start, or_end) window computed from the
finest available bars (1-minute bars when present, 5-minute aggregates otherwise
— a 5-minute bar's high IS the max of its constituent 1-minute highs, so the
levels are identical). Pure functions only; no look-ahead: only bars strictly
before `or_end` are consulted, and the caller passes history up to `now`.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class OpeningRange:
    high: float
    low: float

    @property
    def width(self) -> float:
        return self.high - self.low

    @property
    def midpoint(self) -> float:
        return (self.high + self.low) / 2.0

    @property
    def width_pct(self) -> float:
        """Width as a fraction of the OR midpoint (constant for the session)."""
        mid = self.midpoint
        return (self.width / mid) if mid > 0 else 0.0


def mark_range(
    session_bars: pd.DataFrame,
    or_start,
    or_end,
    *,
    now: pd.Timestamp | None = None,
) -> OpeningRange | None:
    """OR = window extremes over bars with or_start <= bar_time < or_end.

    `session_bars` must contain only bars of the current session up to `now`
    (the engine's prefix view guarantees this). Returns None when the window has
    no bars yet (e.g. before or_start on a sparse day).
    """
    if session_bars is None or session_bars.empty:
        return None
    t = session_bars.index.time
    window = session_bars[(t >= or_start) & (t < or_end)]
    if window.empty:
        return None
    return OpeningRange(
        high=float(window["high"].max()),
        low=float(window["low"].min()),
    )
