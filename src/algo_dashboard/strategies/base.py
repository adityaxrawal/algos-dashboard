"""Strategy base class and session helpers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date, time
from typing import TYPE_CHECKING

import pandas as pd

from ..types import OrderIntent

if TYPE_CHECKING:  # pragma: no cover
    from ..backtest.engine import Context


class Strategy(ABC):
    """A strategy turns market state into order intents. It never touches cash
    or positions directly except through the read-only Context."""

    name: str = "strategy"

    def on_start(self, ctx: Context) -> None:
        pass

    @abstractmethod
    def on_bar(self, ctx: Context) -> list[OrderIntent]:
        ...

    def on_end(self, ctx: Context) -> None:
        pass


# ---- session helpers (index must be sorted — ingestion enforces this) ------

MARKET_OPEN = time(9, 15)
OR_END = time(9, 30)
MARKET_CLOSE = time(15, 0)
SQUARE_OFF = time(15, 0)


def session_date(ts: pd.Timestamp) -> date:
    return ts.date()


def in_window(ts: pd.Timestamp, start: time, end: time) -> bool:
    return start <= ts.time() < end


def after(ts: pd.Timestamp, at: time) -> bool:
    return ts.time() >= at


def _day_bounds(frame: pd.DataFrame, ts: pd.Timestamp) -> tuple[int, int]:
    """[lo, hi) iloc bounds of ts's calendar session (vectorized, no copy)."""
    idx = frame.index
    day_start = pd.Timestamp(ts.normalize())
    if idx.tz is not None:
        day_start = day_start.tz_localize(idx.tz) if day_start.tzinfo is None else day_start
    next_day = day_start + pd.Timedelta(days=1)
    lo = int(idx.searchsorted(day_start, side="left"))
    hi = int(idx.searchsorted(next_day, side="left"))
    return lo, hi


def prev_session(frame: pd.DataFrame, ts: pd.Timestamp) -> pd.DataFrame:
    """Bars strictly before ts's session (zero-copy prefix slice)."""
    lo, _ = _day_bounds(frame, ts)
    return frame.iloc[:lo]


def current_session(frame: pd.DataFrame, ts: pd.Timestamp) -> pd.DataFrame:
    """Bars of ts's session (zero-copy slice)."""
    lo, hi = _day_bounds(frame, ts)
    return frame.iloc[lo:hi]


def scale_out_qty(qty_total: int, lot_size: int) -> int:
    """Compute a valid half-exit quantity rounded to `lot_size` multiples.

    If fewer than 2 lots are held (`qty_total < 2 * lot`), partial exit is not
    possible without emitting odd-lot orders, so returns `qty_total` (full exit).
    """
    lot = max(int(lot_size or 1), 1)
    if qty_total < 2 * lot:
        return qty_total
    lots = qty_total // lot
    return (lots // 2) * lot
