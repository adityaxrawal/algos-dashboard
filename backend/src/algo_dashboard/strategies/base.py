"""Strategy base class, declarative specs, capability matrix, and session helpers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import date, time
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd

from ..types import Instrument, OrderIntent

if TYPE_CHECKING:  # pragma: no cover
    from ..backtest.engine import Context


@dataclass(frozen=True)
class ParamSpec:
    name: str
    type_name: str  # "int" | "float" | "bool" | "str"
    default: Any
    min_val: float | None = None
    max_val: float | None = None
    description: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class StrategySpec:
    strategy_id: str
    name: str
    hypothesis: str
    timeframe: str  # "intraday" | "daily"
    supported_instruments: tuple[str, ...]  # e.g. ("FUTIDX", "OPTIDX", "EQUITY", "FUTSTK")
    warmup_bars: int
    allows_overnight: bool
    min_symbols: int = 1
    max_symbols: int | None = None
    params: tuple[ParamSpec, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "name": self.name,
            "hypothesis": self.hypothesis,
            "timeframe": self.timeframe,
            "supported_instruments": list(self.supported_instruments),
            "warmup_bars": self.warmup_bars,
            "allows_overnight": self.allows_overnight,
            "min_symbols": self.min_symbols,
            "max_symbols": self.max_symbols,
            "params": [p.as_dict() for p in self.params],
        }


@dataclass(frozen=True)
class CapabilityCheck:
    strategy_id: str
    timeframe: str
    eligible: bool
    reasons: list[str] = field(default_factory=list)
    per_symbol: dict[str, dict[str, Any]] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "timeframe": self.timeframe,
            "eligible": self.eligible,
            "reasons": list(self.reasons),
            "per_symbol": self.per_symbol,
        }


def check_capability(
    spec: StrategySpec,
    instruments: dict[str, Instrument],
    timeframe: str,
    *,
    bar_store=None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> CapabilityCheck:
    """Validate `(strategy, instruments, timeframe, date_range)` against spec and stored data."""
    reasons: list[str] = []
    per_symbol: dict[str, dict[str, Any]] = {}

    is_daily_tf = timeframe == "daily"
    if (spec.timeframe == "daily") != is_daily_tf:
        reasons.append(f"{spec.strategy_id} requires {spec.timeframe} bars, got timeframe={timeframe}")

    if not instruments:
        reasons.append("no instruments supplied")
    else:
        if len(instruments) < spec.min_symbols:
            reasons.append(f"{spec.strategy_id} requires at least {spec.min_symbols} symbol(s)")
        if spec.max_symbols is not None and len(instruments) > spec.max_symbols:
            reasons.append(f"{spec.strategy_id} supports at most {spec.max_symbols} symbol(s), got {len(instruments)}")

    for sym, inst in instruments.items():
        itype = inst.instrument_type.upper()
        sym_reasons: list[str] = []
        if itype == "INDEX":
            sym_reasons.append(f"{sym} is spot INDEX (non-tradable; use FUTIDX/OPTIDX)")
        elif itype not in spec.supported_instruments:
            sym_reasons.append(
                f"{sym} ({itype}) unsupported by {spec.strategy_id} (supports {list(spec.supported_instruments)})"
            )

        bars_count = None
        if bar_store is not None:
            df = bar_store.load(sym, timeframe)
            if df is None or df.empty:
                sym_reasons.append(f"no_data: missing {timeframe} bars for {sym}")
                bars_count = 0
            else:
                sliced = df
                if date_from:
                    sliced = sliced.loc[date_from:]
                if date_to:
                    sliced = sliced.loc[:date_to]
                bars_count = len(sliced)
                if bars_count == 0:
                    sym_reasons.append(f"no_data: 0 bars for {sym} in [{date_from}..{date_to}]")
                elif bars_count < spec.warmup_bars:
                    sym_reasons.append(
                        f"insufficient_data: {bars_count} bars < {spec.warmup_bars} warmup bars for {sym}"
                    )

        per_symbol[sym] = {
            "instrument_type": itype,
            "supported": itype in spec.supported_instruments,
            "bars": bars_count,
            "eligible": len(sym_reasons) == 0,
            "reasons": sym_reasons,
        }
        reasons.extend(sym_reasons)

    return CapabilityCheck(
        strategy_id=spec.strategy_id,
        timeframe=timeframe,
        eligible=len(reasons) == 0,
        reasons=reasons,
        per_symbol=per_symbol,
    )


class Strategy(ABC):
    """A strategy turns market state into order intents. It never touches cash
    or positions directly except through the read-only Context."""

    name: str = "strategy"
    #: M31.1: bars of the strategy's timeframe paper/live load before the first decision (None = the loop's default).
    #: A plugin whose indicators need more (e.g. an EMA(200) on daily bars) sets it, from its params if they decide it.
    warmup_bars: int | None = None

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
    """Bars inside ts's session up to and including ts."""
    lo, hi = _day_bounds(frame, ts)
    if lo >= hi:
        return frame.iloc[0:0]
    return frame.iloc[lo:hi]


def session_bars_in(frame: pd.DataFrame, ts: pd.Timestamp, start: time, end: time) -> pd.DataFrame:
    day = current_session(frame, ts)
    if day.empty:
        return day
    t = day.index.time
    return day[(t >= start) & (t < end)]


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


def order_qty_from_context(ctx, symbol: str, lot_size: int | None) -> int:
    """Resolve fallback order quantity: explicit `lot_size` override, else one instrument lot."""
    inst_lot = ctx.instrument(symbol).lot_size if symbol in ctx.instruments else 1
    unit_lot = max(int(inst_lot or 1), 1)
    if lot_size is not None and lot_size > 0 and lot_size >= unit_lot and lot_size % unit_lot == 0:
        return int(lot_size)
    return unit_lot


def risk_sized_qty(
    ctx,
    symbol: str,
    price: float,
    stop: float,
    risk_inr: float,
    fixed_qty: int | None = None,
) -> int:
    """Entry qty risking at most `risk_inr` if stopped at `stop`, floored to whole lots.

    `fixed_qty` pins an explicit quantity (still lot-aligned, margin-capped and
    risk-checked). Otherwise qty comes from the risk budget and is also capped by
    what free cash can margin at `price`. Returns 0 when even one lot breaches a
    cap. `risk_inr <= 0` (risk cap disabled) sizes one lot in the derived path and
    skips the risk check in the fixed path.
    """
    inst = ctx.instrument(symbol) if symbol in ctx.instruments else None
    lot = max(int((inst.lot_size if inst is not None else 1) or 1), 1)
    per_unit_risk = abs(price - stop)
    if per_unit_risk <= 0:
        return 0
    if fixed_qty is not None and fixed_qty > 0:
        qty = int(fixed_qty)
        if risk_inr > 0 and qty * per_unit_risk > risk_inr:
            return 0
    else:
        qty = lot if risk_inr <= 0 else int(risk_inr / per_unit_risk)
    if price > 0:
        cash = getattr(ctx, "cash", None)
        if cash is not None:
            margin_rate = max(float((inst.margin_pct if inst is not None else 1.0) or 1.0), 1e-9)
            # 1% cash headroom so entry costs can't push the fill over free cash
            qty = min(qty, int(float(cash) * 0.99 / (price * margin_rate)))
    return (qty // lot) * lot
