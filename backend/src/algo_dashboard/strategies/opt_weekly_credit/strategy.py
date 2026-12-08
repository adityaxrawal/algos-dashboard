"""L07 Weekly credit spread / iron condor (plan §6; prereg docs/research/prereg/opt-weekly-credit.md).

HYPOTHESIS: implied volatility exceeds the volatility that follows (variance risk premium), earned mostly overnight.

Rules, per index underlying in the run:
- Entry at 15:00 (the order fills at the 15:00 bar) on the session that is `entry_dte` (3) trading sessions before the
  near weekly expiry (NSE calendar: sessions after today up to and including expiry). `structure` condor: short call and
  short put at |delta| nearest `short_delta`, wings `wing_steps` strikes further out; put_spread: the put side only.
  Sent as one leg group (wings fill first). No entry when an event of `config/events.csv` falls after today and on or
  before expiry.
- Exit (all legs, one group): the cost to close <= 50 % of the credit (half captured), or the loss = cost - credit >= 2 x
  credit, or 15:15 on the session before expiry. Checked on every contract bar close. Held overnight (NRML).
- Size: lots = floor(`risk_pct` % of equity / max loss of one lot at expiry) (wing width - credit; QS-RISK-05 math).
"""

from __future__ import annotations

from datetime import date, datetime, time
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel, Field

from ...data.calendar import NSECalendar
from ...data.fno_reference import parse_contract_symbol
from ...paths import REPO_ROOT
from ...types import ProductType, Segment
from .._shared.structures import (
    Leg,
    close_intents,
    last_price,
    lots_for,
    max_loss_per_lot,
    open_intents,
    strike_step,
    symbol_at,
)
from ..base import Strategy

ENTRY = time(15, 0)
EXIT = time(15, 15)
TAKE_PROFIT = 0.5   # close when half the credit is captured
STOP_MULT = 2.0     # close when the loss reaches 2 x the credit


class OptWeeklyCreditParams(BaseModel):
    structure: Literal["condor", "put_spread"] = Field("condor", description="Iron condor or put credit spread (grid)")
    short_delta: float = Field(0.20, gt=0.0, lt=0.5, description="|delta| of the short strikes (grid 0.15/0.20/0.25)")
    wing_steps: int = Field(3, ge=1, le=10, description="Wings this many strikes beyond the shorts (grid 2/3/4)")
    entry_dte: int = Field(3, ge=1, le=4, description="Enter this many trading sessions before the weekly expiry (fixed 3)")
    risk_pct: float = Field(1.0, gt=0.0, le=5.0, description="Max loss at expiry per structure, % of equity (prereg decides: 1 % or the QS-RISK-05 ₹9,000 = 3.6 % of the F&O sleeve)")
    skip_events: bool = Field(True, description="No entry when an event (config/events.csv) falls before expiry")


def _at(now: pd.Timestamp, t: time) -> pd.Timestamp:
    x = pd.Timestamp(datetime.combine(now.date(), t))
    return x.tz_localize(now.tzinfo) if now.tzinfo is not None else x


def _load_events(path: Path) -> set[date]:
    from ...services.events import load

    return {date.fromisoformat(r["date"]) for r in load(path)}


class OptWeeklyCredit(Strategy):
    name = "opt-weekly-credit"
    version = "1.0.0"
    summary = "L07: iron condor / put credit spread entered 3 sessions before the weekly expiry, held overnight"
    params_model = OptWeeklyCreditParams
    segments = ("IDX_I", "NSE_FNO")
    timeframes = ("5m", "1m")
    allows_overnight = True
    events_path = REPO_ROOT / "config" / "events.csv"

    def __init__(self, **params: Any) -> None:
        self.p = OptWeeklyCreditParams(**params)
        self.cal = NSECalendar()
        self.event_dates: set[date] = _load_events(self.events_path) if self.p.skip_events else set()
        self.state: dict[str, dict[str, Any]] = {}
        self._prev_now: pd.Timestamp | None = None
        self._clock: pd.Timedelta | None = None

    @staticmethod
    def contract_data(seed: int = 1):
        from .._shared.synthetic import index_with_chain

        days = [d.date() for d in pd.bdate_range("2025-03-17", periods=6)]
        return index_with_chain(days, seed=seed, offsets=12)

    def _tick(self, now: pd.Timestamp) -> None:
        prev, self._prev_now = self._prev_now, now
        if prev is not None and prev.date() == now.date() and now > prev:
            gap = now - prev
            self._clock = gap if self._clock is None else min(self._clock, gap)

    def _step(self) -> pd.Timedelta:
        return self._clock or pd.Timedelta(minutes=1)

    def sessions_before(self, day: date, expiry: date) -> int:
        return len(self.cal.trading_days_between(day, expiry)) - 1

    def on_bar(self, ctx) -> list:
        self._tick(ctx.now)
        out: list = []
        if ctx.contracts is None:
            return out
        for u in sorted(s for s, i in ctx.instruments.items() if i.segment == Segment.IDX_I):
            st = self.state.setdefault(u, {"phase": "flat"})
            if st["phase"] == "flat":
                out += self._enter(ctx, u, st)
            else:
                out += self._manage(ctx, u, st)
        return out

    def _legs(self, st) -> list[Leg]:
        return [Leg(s, sign) for s, sign in st["legs"]]

    def _enter(self, ctx, u: str, st: dict) -> list:
        today = ctx.now.date()
        if st.get("tried") == today.isoformat() or ctx.now + self._step() < _at(ctx.now, ENTRY):
            return []
        if ctx.now >= _at(ctx.now, EXIT):
            return []
        book = ctx.contracts
        exp = next((e for e in sorted({c.expiry for c in book.chain(u)}) if self.sessions_before(today, e) == self.p.entry_dte), None)
        if exp is None:
            return []
        st["tried"] = today.isoformat()
        if self.p.skip_events and any(today < e <= exp for e in self.event_dates):
            ctx.record_skip(f"{u}: event before the {exp} expiry - no entry")
            return []
        step = strike_step(book, u, exp)
        sides = ("CE", "PE") if self.p.structure == "condor" else ("PE",)
        legs: list[Leg] = []
        for typ in sides:
            short = book.by_delta(u, typ, self.p.short_delta, exp)
            info = parse_contract_symbol(short) if short else None
            if info is None or step is None:
                ctx.record_skip(f"{u}: no {typ} with a delta near {self.p.short_delta}")
                return []
            k = float(info["strike"]) + (1 if typ == "CE" else -1) * self.p.wing_steps * step
            wing = symbol_at(book, u, exp, typ, k)
            if wing is None:
                ctx.record_skip(f"{u}: {typ} wing {k:g} is outside the chain")
                return []
            legs += [Leg(short, -1), Leg(wing, 1)]
        lot = max(int(ctx.instrument(legs[0].symbol).lot_size or 1), 1)
        lots = lots_for(self.p.risk_pct / 100.0 * float(ctx.equity), max_loss_per_lot(ctx, legs))
        if lots < 1:
            ctx.record_skip("size below 1 lot at the max-loss budget")
            return []
        st.update(phase="entering", legs=[(leg.symbol, leg.sign) for leg in legs], expiry=exp.isoformat(), group=0)
        return open_intents(legs, lots * lot, f"{self.name}:{u}:{today}:open", ProductType.MARGIN, self.name,
                            f"{self.p.structure} |delta| {self.p.short_delta}, wings {self.p.wing_steps}, expiry {exp}")

    def _manage(self, ctx, u: str, st: dict) -> list:
        legs = self._legs(st)
        open_now = [leg for leg in legs if ctx.position(leg.symbol).is_open]
        pending = any(ctx.has_pending(leg.symbol) for leg in legs)
        if st["phase"] == "entering":
            if len(open_now) == len(legs):
                st["phase"] = "open"
                st["credit"] = sum(-leg.sign * float(ctx.position(leg.symbol).avg_price) for leg in legs)
            elif not pending:
                ctx.record_skip("structure did not fill")
                self.state[u] = {"phase": "flat", "tried": st.get("tried")}
            return []
        if not open_now and not pending:
            self.state[u] = {"phase": "flat", "tried": st.get("tried")}
            return []
        if pending:
            return []
        exp = date.fromisoformat(st["expiry"])
        today = ctx.now.date()
        why = None
        if st.get("closing"):
            why = st["closing"]
        elif self.sessions_before(today, exp) <= 1 and ctx.now + self._step() >= _at(ctx.now, EXIT) or today >= exp:
            why = "15:15 on the session before expiry"
        else:
            prices = [last_price(ctx, leg.symbol) for leg in legs]
            if None not in prices:
                cost = sum(-leg.sign * px for leg, px in zip(legs, prices, strict=True))
                credit = float(st["credit"])
                if cost <= TAKE_PROFIT * credit:
                    why = f"half the credit captured (cost {cost:.2f} <= {TAKE_PROFIT * credit:.2f})"
                elif cost - credit >= STOP_MULT * credit:
                    why = f"loss {cost - credit:.2f} >= 2 x credit {credit:.2f}"
        if why is None:
            return []
        st["closing"] = why
        st["group"] += 1
        return close_intents(ctx, open_now, f"{self.name}:{u}:{st['expiry']}:{st['group']}", ProductType.MARGIN, self.name, why)

    def dump_state(self) -> dict:
        return {"state": self.state}

    def load_state(self, data: dict) -> None:
        self.state = dict(data.get("state") or {})
