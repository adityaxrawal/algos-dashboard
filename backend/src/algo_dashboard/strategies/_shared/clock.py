"""The run's bar step, learnt from consecutive `ctx.now` within a day: the finest clock of a mixed-timeframe run."""

from __future__ import annotations

import pandas as pd


class StepClock:
    def __init__(self) -> None:
        self.prev: pd.Timestamp | None = None
        self.step: pd.Timedelta | None = None

    def tick(self, now: pd.Timestamp) -> None:
        prev, self.prev = self.prev, now
        if prev is not None and prev.date() == now.date() and now > prev:
            gap = now - prev
            self.step = gap if self.step is None else min(self.step, gap)

    def get(self, fallback: pd.Timedelta | None = None) -> pd.Timedelta:
        return self.step or fallback or pd.Timedelta(minutes=1)

    def closes_by(self, now: pd.Timestamp, t: pd.Timestamp, fallback: pd.Timedelta | None = None) -> bool:
        """True once the bar stamped `now` ends at or after `t`."""
        return now + self.get(fallback) >= t
