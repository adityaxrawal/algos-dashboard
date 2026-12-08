"""Base for the library's index-signal option-buying strategies (L01-L05, plan §6). A subclass only says when to enter
(direction + index stop/target) and, optionally, when to leave early; the execution is fixed here:

- The signal reads the index's own bars (every IDX_I instrument in the run), acting once per newly completed index bar.
  With 5-min index bars and 1-min contracts the engine shows an index bar only after it has closed (M27.1).
- Entry: buy `moneyness` strikes ITM of the near expiry (`index_option.pick_leg`): CE on "up", PE on "down"; no new entry
  on expiry day; one position per underlying; entries only while the signal bar CLOSES within [first_entry, last_entry]
  (a 5-min bar stamped 09:25 closes at 09:30).
- Size: risk `risk_pct` % of equity at entry. Risk per unit = min(premium, |delta| x |index entry - index stop|), delta
  from the chain (0.5 if the chain has none); lots = floor(budget / (risk per unit x lot size)); < 1 lot -> skipped.
- Exit: when a completed index bar closes through the stop or target (levels on the INDEX), when `exit_signal` says so,
  or at `exit_time` (15:15): the order is sent one contract bar earlier so that it fills at 15:15.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any

import pandas as pd

from ...types import OrderIntent, ProductType, Segment, Side
from ..base import Strategy
from .index_option import exit_on_index_level, pick_leg
from .session_levels import bar_length

DEFAULT_DELTA = 0.5


@dataclass
class Signal:
    direction: str  # "up" | "down"
    stop: float     # index level
    target: float | None = None
    reason: str = ""


@dataclass
class _Open:
    symbol: str
    direction: str
    stop: float
    target: float | None
    qty: int
    filled: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


def _hhmm(v: str) -> time:
    return time.fromisoformat(v)


class IndexSignalOption(Strategy):
    segments = ("IDX_I", "NSE_FNO")
    timeframes = ("5m",)
    allows_overnight = False
    first_entry = time(9, 15)
    last_entry = time(15, 0)
    exit_time = time(15, 15)

    def __init__(self, **params: Any) -> None:
        self.p = self.params_model(**params)
        self._seen: dict[str, pd.Timestamp] = {}
        self._open: dict[str, _Open] = {}
        self._day: dict[str, date] = {}
        self.day_state: dict[str, dict[str, Any]] = {}

    # ---- hooks -----------------------------------------------------------------------------------------------------

    def entry_signal(self, ctx, underlying: str, idx: pd.DataFrame, day: dict[str, Any]) -> Signal | None:
        raise NotImplementedError

    def exit_signal(self, ctx, underlying: str, idx: pd.DataFrame, pos: _Open) -> str | None:
        return None

    # ---- engine ----------------------------------------------------------------------------------------------------

    @staticmethod
    def _underlyings(ctx) -> list[str]:
        return sorted(s for s, i in ctx.instruments.items()
                      if i.segment == Segment.IDX_I and s in ctx.history and len(ctx.history[s]))

    def _exit_due(self, ctx, symbol: str) -> bool:
        frame = ctx.history.get(symbol)
        step = bar_length(frame) if frame is not None else None
        step = step or pd.Timedelta(minutes=1)
        at = pd.Timestamp(datetime.combine(ctx.now.date(), self.exit_time))
        if ctx.now.tzinfo is not None:
            at = at.tz_localize(ctx.now.tzinfo)
        return ctx.now + step >= at

    def _qty(self, ctx, symbol: str, entry_index: float, stop: float) -> int:
        inst = ctx.instrument(symbol)
        lot = max(int(inst.lot_size or 1), 1)
        frame = ctx.history.get(symbol)
        if frame is None or not len(frame):
            return 0
        premium = float(frame["close"].iloc[-1])
        delta = next((abs(c.delta) for c in ctx.contracts.chain(inst.underlying) if c.symbol == symbol and c.delta is not None),
                     DEFAULT_DELTA) if ctx.contracts is not None else DEFAULT_DELTA
        per_unit = min(premium, delta * abs(entry_index - stop))
        if per_unit <= 0:
            return 0
        lots = math.floor(self.p.risk_pct / 100.0 * float(ctx.equity) / (per_unit * lot))
        return lots * lot

    def _exit(self, ctx, u: str, st: _Open, why: str) -> list[OrderIntent]:
        pos = ctx.position(st.symbol)
        if not pos.is_open or ctx.has_pending(st.symbol):
            return []
        return [OrderIntent(st.symbol, Side.SELL, abs(pos.quantity), product=ProductType.INTRADAY, tag=self.name, reason=why,
                            meta={"underlying": u})]

    def on_bar(self, ctx) -> list[OrderIntent]:
        out: list[OrderIntent] = []
        for u in self._underlyings(ctx):
            idx = ctx.history[u]
            last = idx.index[-1]
            new_bar = self._seen.get(u) != last
            self._seen[u] = last
            if self._day.get(u) != last.date():
                self._day[u] = last.date()
                self.day_state[u] = {}
            st = self._open.get(u)
            if st is not None:
                pos = ctx.position(st.symbol)
                if pos.is_open:
                    st.filled = True
                elif not ctx.has_pending(st.symbol):
                    if not st.filled:
                        ctx.record_skip("entry order not filled")
                    del self._open[u]
                    st = None
            if st is not None:
                if not st.filled:
                    continue
                if self._exit_due(ctx, st.symbol):
                    out += self._exit(ctx, u, st, "time exit 15:15")
                elif new_bar:
                    if exit_on_index_level(ctx, u, st.direction, st.stop, st.target):
                        out += self._exit(ctx, u, st, "index stop/target")
                    elif (why := self.exit_signal(ctx, u, idx, st)) is not None:
                        out += self._exit(ctx, u, st, why)
                continue
            if not new_bar:
                continue
            step = bar_length(idx) or pd.Timedelta(minutes=5)
            closes_at = (last + step).time()
            if closes_at < self.first_entry or closes_at > self.last_entry:
                continue
            sig = self.entry_signal(ctx, u, idx, self.day_state[u])
            if sig is None:
                continue
            leg = pick_leg(ctx, u, sig.direction, moneyness=self.p.moneyness, skip_expiry_day=True)
            if leg.symbol is None:
                continue
            qty = self._qty(ctx, leg.symbol, float(idx["close"].iloc[-1]), sig.stop)
            if qty <= 0:
                ctx.record_skip("size below 1 lot at 1 % risk")
                continue
            self._open[u] = _Open(leg.symbol, sig.direction, sig.stop, sig.target, qty)
            out.append(OrderIntent(leg.symbol, Side.BUY, qty, product=ProductType.INTRADAY, tag=self.name,
                                   reason=sig.reason or f"{sig.direction} signal",
                                   meta={"underlying": u, "index_stop": round(sig.stop, 2),
                                         "index_target": None if sig.target is None else round(sig.target, 2)}))
        return out

    def dump_state(self) -> dict:
        return {"open": {u: vars(o) for u, o in self._open.items()},
                "seen": {u: str(t) for u, t in self._seen.items()},
                "day": {u: d.isoformat() for u, d in self._day.items()}, "day_state": self.day_state}

    def load_state(self, data: dict) -> None:
        self._open = {u: _Open(**o) for u, o in (data.get("open") or {}).items()}
        self._seen = {u: pd.Timestamp(t) for u, t in (data.get("seen") or {}).items()}
        self._day = {u: date.fromisoformat(d) for u, d in (data.get("day") or {}).items()}
        self.day_state = dict(data.get("day_state") or {})


def contract_data(seed: int = 1, days: int = 6, underlying: str = "NIFTY"):
    """Synthetic index + chain for the plugin contract test (tests only): 6 sessions with ~0.6 % overnight gaps."""
    from .synthetic import index_with_chain

    sessions = [d.date() for d in pd.bdate_range("2025-03-17", periods=days)]
    return index_with_chain(sessions, underlying=underlying, seed=seed, offsets=6, overnight_gap=0.006)
