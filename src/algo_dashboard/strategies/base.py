"""Strategy base class and session helpers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date, time
from typing import TYPE_CHECKING

import numpy as np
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

    def dump_state(self) -> dict:
        """Return a JSON-serializable snapshot of strategy state for crash recovery."""
        return {}

    def load_state(self, data: dict) -> None:
        """Restore strategy state from a snapshot produced by `dump_state()`."""
        return


def serialize_state_value(val):
    """Convert dates/timestamps/dicts recursively into JSON-safe primitives."""
    if isinstance(val, pd.Timestamp):
        return {"__ts__": val.isoformat()}
    if isinstance(val, date):
        return {"__date__": val.isoformat()}
    if isinstance(val, dict):
        return {str(k): serialize_state_value(v) for k, v in val.items()}
    if isinstance(val, list):
        return [serialize_state_value(v) for v in val]
    return val


def deserialize_state_value(val):
    """Inverse of `serialize_state_value`."""
    if isinstance(val, dict):
        if set(val.keys()) == {"__ts__"}:
            return pd.Timestamp(val["__ts__"])
        if set(val.keys()) == {"__date__"}:
            return date.fromisoformat(val["__date__"])
        return {k: deserialize_state_value(v) for k, v in val.items()}
    if isinstance(val, list):
        return [deserialize_state_value(v) for v in val]
    return val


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


_UNIT_DIVISOR = {"ns": 1, "us": 1_000, "ms": 1_000_000, "s": 1_000_000_000}


def _day_bounds(frame: pd.DataFrame, ts: pd.Timestamp) -> tuple[int, int]:
    """[lo, hi) iloc bounds of ts's calendar session (vectorized, no copy)."""
    idx = frame.index
    n = len(idx)
    if n == 0:
        return 0, 0
    unit = getattr(idx, "unit", "ns")
    div = _UNIT_DIVISOR.get(unit)
    if isinstance(idx, pd.DatetimeIndex) and div is not None:
        base = ts
        if idx.tz is not None and base.tzinfo is None:
            base = base.tz_localize(idx.tz)
        elif idx.tz is None and base.tzinfo is not None:
            base = base.tz_localize(None)
        elif idx.tz is not None and base.tzinfo is not None and str(idx.tz) != str(base.tzinfo):
            base = base.tz_convert(idx.tz)
        day_start = base.normalize()
        next_day = day_start + pd.Timedelta(days=1)
        idx_i8 = idx.asi8
        start_i8 = int(day_start.value) // div
        next_i8 = int(next_day.value) // div
        last_i8 = int(idx_i8[-1])
        if last_i8 < start_i8:
            return n, n
        if last_i8 < next_i8:
            lo = n - 1
            limit = max(0, n - 128)
            while lo > limit and int(idx_i8[lo - 1]) >= start_i8:
                lo -= 1
            if lo == limit and lo > 0 and int(idx_i8[lo - 1]) >= start_i8:
                lo = int(np.searchsorted(idx_i8[:lo], start_i8, side="left"))
            return lo, n
        lo = int(np.searchsorted(idx_i8, start_i8, side="left"))
        hi = int(np.searchsorted(idx_i8, next_i8, side="left"))
        return lo, hi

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


def order_qty_from_context(ctx, symbol: str, lot_size: int | None, lots: int = 1) -> int:
    """Resolve order quantity from `ctx.instrument(symbol).lot_size` and `lots` multiplier."""
    inst_lot = ctx.instrument(symbol).lot_size if symbol in ctx.instruments else 1
    unit_lot = max(int(inst_lot or 1), 1)
    mult = max(int(lots or 1), 1)
    if lot_size is not None and lot_size > 0 and lot_size >= unit_lot and lot_size % unit_lot == 0:
        return int(lot_size) * mult if mult > 1 else int(lot_size)
    return unit_lot * mult
