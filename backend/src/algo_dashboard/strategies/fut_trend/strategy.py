"""L08 NIFTY futures trend (plan §6; prereg docs/research/prereg/fut-trend.md).

HYPOTHESIS: index returns have time-series momentum: being long above a long moving average and short below it earns
more than it pays in whipsaws, after costs and rolls.

Rules, per index underlying in the run, on daily bars (decided on a bar's close, filled at the next session's open):
- Side = +1 when the index close is above EMA(`ema_n`) of the index closes, -1 below (a close on the EMA keeps the side). The first bar after warm-up takes
  the current side; afterwards a change of side (a cross) reverses the position (one order when the contract stays the same).
- Stop: trailing, `atr_mult` x ATR(`atr_n`) of the index from the best close since entry (highest for a long, lowest
  for a short), checked on the close. After a stop the strategy stays flat until the next cross (a fresh cross).
- Instrument: `lots` lots of the nearest monthly future that is more than `roll_days` sessions from expiry. A held
  contract `roll_days` sessions (or fewer) from expiry is rolled at that session's decision: close it, open the same
  side in the next month (two orders, filled at the next open). Held overnight (NRML); margin per the run's settings.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd
from pydantic import BaseModel, Field

from ...backtest.indicators import atr, ema
from ...data.calendar import NSECalendar
from ...data.fno_reference import parse_contract_symbol
from ...types import OrderIntent, ProductType, Segment, Side
from ..base import Strategy


class FutTrendParams(BaseModel):
    ema_n: int = Field(100, ge=5, le=400, description="EMA length on index closes (grid 50/100/200)")
    atr_mult: float = Field(3.0, gt=0.0, le=10.0, description="Trailing stop, ATR multiples from the best close (grid 2/3/4)")
    atr_n: int = Field(20, ge=2, le=100, description="ATR length (fixed 20)")
    roll_days: int = Field(3, ge=0, le=10, description="Roll this many sessions before expiry (fixed 3)")
    lots: int = Field(1, ge=1, le=10, description="Lots per position (fixed 1)")


class FutTrend(Strategy):
    name = "fut-trend"
    version = "1.0.0"
    summary = "L08: long/short the near NIFTY future on close vs EMA, ATR trailing stop, roll 3 sessions before expiry"
    params_model = FutTrendParams
    segments = ("IDX_I", "NSE_FNO")
    timeframes = ("daily",)
    allows_overnight = True

    def __init__(self, **params: Any) -> None:
        self.p = FutTrendParams(**params)
        # M31.1: paper/live warm-up in daily bars - an EMA is within e^-3 of its long-run value after 3x its length
        self.warmup_bars = 3 * self.p.ema_n + self.p.atr_n
        self.cal = NSECalendar()
        self.state: dict[str, dict[str, Any]] = {}

    @staticmethod
    def contract_data(seed: int = 1):
        from .._shared.synthetic import daily_index, futures_chain, index_instrument

        idx = daily_index(periods=260, seed=seed, vol=0.012)
        insts, frames = futures_chain(idx)
        return {"NIFTY": index_instrument(), **insts}, {"NIFTY": idx, **frames}

    def sessions_before(self, day: date, expiry: date) -> int:
        return len(self.cal.trading_days_between(day, expiry)) - 1

    def _contract(self, ctx, u: str, today: date) -> str | None:
        best = None
        for sym, inst in ctx.instruments.items():
            info = parse_contract_symbol(sym)
            if info is None or info["kind"] != "FUT" or inst.underlying != u or info["expiry"] < today:
                continue
            frame = ctx.history.get(sym)
            if frame is None or frame.empty or frame.index[-1] != ctx.now:
                continue
            if self.sessions_before(today, info["expiry"]) > self.p.roll_days and (best is None or info["expiry"] < best[0]):
                best = (info["expiry"], sym)
        return best[1] if best else None

    @staticmethod
    def _lot(ctx, sym: str) -> int:
        return max(int(ctx.instrument(sym).lot_size or 1), 1)

    def _order(self, ctx, sym: str, side: int, qty: int, reason: str) -> OrderIntent:
        return OrderIntent(sym, Side.BUY if side > 0 else Side.SELL, qty, product=ProductType.MARGIN, tag=self.name, reason=reason)

    def on_bar(self, ctx) -> list:
        out: list = []
        for u in sorted(s for s, i in ctx.instruments.items() if i.segment == Segment.IDX_I):
            frame = ctx.history.get(u)
            if frame is None or len(frame) <= max(self.p.ema_n, self.p.atr_n) or frame.index[-1] != ctx.now:
                continue
            out += self._step(ctx, u, frame)
        return out

    def _step(self, ctx, u: str, frame: pd.DataFrame) -> list:
        today = ctx.now.date()
        close = float(frame["close"].iloc[-1])
        level = float(ema(frame["close"], self.p.ema_n).iloc[-1])
        a = float(atr(frame, self.p.atr_n).iloc[-1])
        st = self.state.setdefault(u, {"held": None, "dir": 0, "best": None, "last_side": None, "blocked": False})
        side = 1 if close > level else -1 if close < level else st["last_side"]  # a close on the EMA changes nothing
        if side is None:
            return []
        cross = st["last_side"] is not None and side != st["last_side"]
        st["last_side"] = side
        held = st["held"]
        if held and ctx.has_pending(held):
            return []
        pos = ctx.position(held) if held else None
        if held and not pos.is_open:  # closed elsewhere (expiry, risk): forget it
            st.update(held=None, dir=0, best=None)
            held = None
        out: list = []
        if held:
            d = st["dir"]
            st["best"] = max(st["best"], close) if d > 0 else min(st["best"], close)
            stop = st["best"] - d * self.p.atr_mult * a
            qty = abs(pos.quantity)
            if cross:
                why = f"cross: close {close:.2f} {'below' if d > 0 else 'above'} EMA{self.p.ema_n}"
                nxt = self._contract(ctx, u, today)
                if nxt == held:  # reverse in one order (the engine flips through zero); two orders would collide
                    out.append(self._order(ctx, held, -d, qty + self.p.lots * self._lot(ctx, held), why))
                    st.update(dir=side, best=close, blocked=False)
                    return out
                out.append(self._order(ctx, held, -d, qty, why))
                st.update(held=None, dir=0, best=None)
            elif (d > 0 and close <= stop) or (d < 0 and close >= stop):
                out.append(self._order(ctx, held, -d, qty, f"trailing stop {stop:.2f} ({self.p.atr_mult} x ATR from {st['best']:.2f})"))
                st.update(held=None, dir=0, best=None, blocked=True)
                return out
            elif self.sessions_before(today, parse_contract_symbol(held)["expiry"]) <= self.p.roll_days:
                nxt = self._contract(ctx, u, today)
                if nxt is None:
                    ctx.record_skip(f"{u}: no next-month future to roll into")
                    return out
                out.append(self._order(ctx, held, -d, qty, "roll: close"))
                out.append(self._order(ctx, nxt, d, qty, "roll: open next month"))
                st["held"] = nxt
                return out
            else:
                return out
        if st["blocked"] and not cross:
            return out
        sym = self._contract(ctx, u, today)
        if sym is None:
            ctx.record_skip(f"{u}: no future more than {self.p.roll_days} sessions from expiry")
            return out
        out.append(self._order(ctx, sym, side, self.p.lots * self._lot(ctx, sym), f"{'long' if side > 0 else 'short'}: close {close:.2f} vs EMA{self.p.ema_n}"))
        st.update(held=sym, dir=side, best=close, blocked=False)
        return out

    def dump_state(self) -> dict:
        return {"state": self.state}

    def load_state(self, data: dict) -> None:
        self.state = dict(data.get("state") or {})
