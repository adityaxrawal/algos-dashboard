"""Stop toolkit for strategy-managed exits (stops are the strategy's job; the platform just fills them).

Orders live for `order_ttl_bars` (default 1) in the engine, so a strategy re-issues its protective stop every bar
from its current stop level — `stop_exit_intent` / `bracket_exits` build those intents. A STOP_MARKET fills
gap-aware on the next bar (the engine evaluates stops before limits, so a stop and target on one bar resolve
stop-first, and the surviving sibling is cancelled once the position is flat).

Everything here is pure and deterministic. `TrailingStop` round-trips through JSON so a strategy can keep it in
`dump_state()` / `load_state()` across restarts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from ..types import OrderIntent, OrderType, Position, ProductType, Side

TRAIL_MODES = ("pct", "abs", "atr")


@dataclass
class TrailingStop:
    """Ratcheting stop that follows the best price and never loosens.

    mode "pct": distance is a % of the best price; "abs": price units; "atr": distance x ATR (pass `atr` at
    creation and on `update`).
    """

    side: Side  # side of the POSITION (BUY = long)
    entry: float
    mode: str = "pct"
    distance: float = 1.0
    atr: float | None = None
    extreme: float = field(init=False)
    stop: float = field(init=False)

    def __post_init__(self) -> None:
        if self.mode not in TRAIL_MODES:
            raise ValueError(f"unknown trail mode {self.mode!r}; allowed: {', '.join(TRAIL_MODES)}")
        if not self.distance > 0:
            raise ValueError("distance must be > 0")
        if not self.entry > 0:
            raise ValueError("entry must be > 0")
        if self.mode == "atr" and not (self.atr and self.atr > 0):
            raise ValueError("atr mode needs a positive atr")
        self.extreme = float(self.entry)
        self.stop = self._level(self.extreme)

    def _gap(self, anchor: float) -> float:
        if self.mode == "pct":
            return anchor * self.distance / 100.0
        if self.mode == "abs":
            return self.distance
        return self.distance * float(self.atr or 0.0)

    def _level(self, anchor: float) -> float:
        gap = self._gap(anchor)
        return anchor - gap if self.side == Side.BUY else anchor + gap

    def update(self, high: float, low: float, atr: float | None = None) -> float:
        """Feed a completed bar; returns the (possibly tighter) stop."""
        if atr is not None and atr > 0:
            self.atr = float(atr)
        if self.side == Side.BUY:
            self.extreme = max(self.extreme, float(high))
            self.stop = max(self.stop, self._level(self.extreme))
        else:
            self.extreme = min(self.extreme, float(low))
            self.stop = min(self.stop, self._level(self.extreme))
        return self.stop

    def hit(self, high: float, low: float) -> bool:
        return low <= self.stop if self.side == Side.BUY else high >= self.stop

    def to_dict(self) -> dict[str, Any]:
        return {
            "side": self.side.value, "entry": self.entry, "mode": self.mode, "distance": self.distance,
            "atr": self.atr, "extreme": self.extreme, "stop": self.stop,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> TrailingStop:
        t = cls(side=Side(d["side"]), entry=float(d["entry"]), mode=d["mode"], distance=float(d["distance"]), atr=d.get("atr"))
        t.extreme, t.stop = float(d["extreme"]), float(d["stop"])
        return t


def breakeven_stop(side: Side, entry: float, stop: float, price: float, trigger_r: float = 1.0, buffer: float = 0.0) -> float:
    """Move the stop to entry (+/- `buffer`) once price has run `trigger_r` x the initial risk; never loosens."""
    risk = abs(entry - stop)
    if risk <= 0:
        return stop
    sign = 1 if side == Side.BUY else -1
    if (price - entry) * sign >= trigger_r * risk:
        candidate = entry + sign * buffer
        return max(stop, candidate) if side == Side.BUY else min(stop, candidate)
    return stop


def time_stop_due(
    entry_ts: pd.Timestamp,
    now: pd.Timestamp,
    *,
    bars_held: int | None = None,
    max_bars: int | None = None,
    max_minutes: float | None = None,
) -> bool:
    """True once the position is older than `max_minutes` or has been held `max_bars` bars (no limit -> False)."""
    if max_bars is not None and bars_held is not None and bars_held >= max_bars:
        return True
    return bool(max_minutes is not None and (now - entry_ts) >= pd.Timedelta(minutes=max_minutes))


def _exit_side(pos: Position) -> Side:
    return Side.SELL if pos.quantity > 0 else Side.BUY


def stop_exit_intent(pos: Position, stop_price: float, reason: str = "stop") -> OrderIntent | None:
    """STOP_MARKET that flattens `pos` when `stop_price` trades; None if the position is flat."""
    if not pos.is_open:
        return None
    return OrderIntent(
        pos.symbol, _exit_side(pos), abs(pos.quantity), OrderType.STOP_MARKET,
        stop_price=float(stop_price), product=pos.product, tag=pos.tag, reason=reason,
    )


def bracket_exits(pos: Position, stop: float, target: float) -> tuple[OrderIntent, OrderIntent]:
    """(stop, target) exit pair for an open position, validated against its direction."""
    if not pos.is_open:
        raise ValueError("bracket_exits needs an open position")
    long = pos.quantity > 0
    if (long and not stop < pos.avg_price < target) or (not long and not target < pos.avg_price < stop):
        raise ValueError("stop and target must sit on opposite sides of the entry price, in the position's direction")
    stop_intent = stop_exit_intent(pos, stop, reason="bracket stop")
    assert stop_intent is not None
    target_intent = OrderIntent(
        pos.symbol, _exit_side(pos), abs(pos.quantity), OrderType.LIMIT,
        limit_price=float(target), product=pos.product, tag=pos.tag, reason="bracket target",
    )
    return stop_intent, target_intent


def target_position_intent(
    ctx: Any, symbol: str, target_qty: int, *, product: ProductType = ProductType.INTRADAY, tag: str = "", reason: str = "target position",
) -> OrderIntent | None:
    """One MARKET order that takes the position in `symbol` to `target_qty` (signed; a flip is a single order).

    Returns None — and records why in the run's diagnostics — when it must NOT trade: the book is unknown (a failed broker read is
    never treated as flat, which would buy the whole target on top of a real position), an order is already working for the symbol,
    or the target is not a lot multiple. Already at target is a quiet None.
    """
    if not getattr(ctx, "positions_reliable", True):
        ctx.record_skip("position_unknown")
        return None
    if ctx.has_pending(symbol):
        return None
    lot = max(int(ctx.instrument(symbol).lot_size or 1), 1) if symbol in ctx.instruments else 1
    if target_qty % lot:
        ctx.record_skip("target_not_lot_multiple")
        return None
    delta = int(target_qty) - int(ctx.position(symbol).quantity)
    if delta == 0:
        return None
    return OrderIntent(symbol, Side.BUY if delta > 0 else Side.SELL, abs(delta), OrderType.MARKET, product=product, tag=tag, reason=reason)


def cancel_pending_intent(symbol: str) -> OrderIntent:
    """Ask the platform to drop this strategy's working (unfilled or partly filled) order(s) for `symbol`.

    Whatever has already filled stays; only the remainder is cancelled. A quiet no-op when nothing is working."""
    return OrderIntent(symbol, Side.BUY, 1, OrderType.MARKET, reason="cancel working order", meta={"action": "cancel_pending"})
