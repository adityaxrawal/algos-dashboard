"""L06 09:20 hedged straddle (plan §6; prereg docs/research/prereg/opt-straddle.md).

HYPOTHESIS: intraday option premium decays faster than the realised move (popular retail trade; the evidence for it
intraday is weak, plan R3).

Rules, per index underlying in the run: at 09:20 (the order fills at the 09:20 bar) sell the ATM call and put of the
near expiry and buy wings `wing_steps` strikes further out on each side: an iron fly, sent as ONE leg group. Each short
leg has a stop at +`sl_pct` of its own entry premium (fill price), checked on every contract bar close: the side is
closed (short leg and its wing) as a group. Everything left is closed at 15:15. On expiry day: no entry when the near
expiry is a monthly one and `skip_monthly_expiry_day` (BANKNIFTY); NIFTY weekly 0-DTE is traded (owner, Q5).
Size: lots = floor(`risk_pct` % of equity / max loss of one lot at expiry) (wing width - credit; QS-RISK-05 math).
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

import pandas as pd
from pydantic import BaseModel, Field

from ...types import ProductType, Segment
from .._shared.session_levels import bar_length
from .._shared.structures import (
    Leg,
    close_intents,
    is_last_expiry_of_month,
    last_price,
    lots_for,
    max_loss_per_lot,
    open_intents,
)
from ..base import Strategy

ENTRY = time(9, 20)
EXIT = time(15, 15)
LATEST_ENTRY = time(9, 30)  # a missed 09:20 (no bars) is not chased later in the day


class OptStraddleParams(BaseModel):
    sl_pct: float = Field(0.40, gt=0.0, le=2.0, description="Stop per short leg: + this fraction of its entry premium (grid 0.25/0.40/0.50)")
    wing_steps: int = Field(6, ge=1, le=10, description="Wings this many strikes beyond ATM (grid 4/6/8)")
    risk_pct: float = Field(1.0, gt=0.0, le=5.0, description="Max loss at expiry per trade, % of equity (prereg decides: 1 % or the QS-RISK-05 ₹9,000 = 3.6 % of the F&O sleeve)")
    skip_monthly_expiry_day: bool = Field(True, description="No entry on a monthly expiry day (BANKNIFTY); False trades NIFTY 0-DTE")


def _at(now: pd.Timestamp, t: time) -> pd.Timestamp:
    x = pd.Timestamp(datetime.combine(now.date(), t))
    return x.tz_localize(now.tzinfo) if now.tzinfo is not None else x


class OptStraddle(Strategy):
    name = "opt-straddle"
    version = "1.0.0"
    summary = "L06: 09:20 short ATM straddle with wings (iron fly), per-leg stops, out by 15:15"
    params_model = OptStraddleParams
    segments = ("IDX_I", "NSE_FNO")
    timeframes = ("5m", "1m")
    allows_overnight = False

    def __init__(self, **params: Any) -> None:
        self.p = OptStraddleParams(**params)
        self.state: dict[str, dict[str, Any]] = {}
        self._prev_now: pd.Timestamp | None = None
        self._clock: pd.Timedelta | None = None

    @staticmethod
    def contract_data(seed: int = 1):
        import pandas as pd

        from .._shared.synthetic import index_with_chain

        days = [d.date() for d in pd.bdate_range("2025-03-17", periods=6)]
        return index_with_chain(days, seed=seed, offsets=12)

    def _step(self, ctx, symbol: str | None = None) -> pd.Timedelta:
        """The run's clock step (finest bar), learnt from consecutive `ctx.now` within a day; else the contract's bars."""
        if self._clock is not None:
            return self._clock
        frame = ctx.history.get(symbol) if symbol else None
        return (bar_length(frame) if frame is not None else None) or pd.Timedelta(minutes=1)

    def _tick(self, now: pd.Timestamp) -> None:
        prev, self._prev_now = self._prev_now, now
        if prev is not None and prev.date() == now.date() and now > prev:
            gap = now - prev
            self._clock = gap if self._clock is None else min(self._clock, gap)

    def _sides(self, st) -> dict[str, list[Leg]]:
        return {side: [Leg(v["short"], -1), Leg(v["wing"], 1)] for side, v in st["sides"].items()}

    def on_bar(self, ctx) -> list:
        out: list = []
        self._tick(ctx.now)
        if ctx.contracts is None:
            return out
        for u in sorted(s for s, i in ctx.instruments.items() if i.segment == Segment.IDX_I):
            today = ctx.now.date()
            st = self.state.get(u)
            if st is not None and st["day"] != today.isoformat() and st["phase"] in ("entering", "open"):
                st["overdue"] = True  # a leg could not be closed yesterday (no price): keep closing, never forget it
            elif st is None or st["day"] != today.isoformat():
                st = self.state[u] = {"day": today.isoformat(), "phase": "flat", "sides": {}, "group": 0}
            if st["phase"] == "flat":
                out += self._enter(ctx, u, st, today)
            elif st["phase"] in ("entering", "open"):
                out += self._manage(ctx, u, st)
        return out

    def _enter(self, ctx, u: str, st: dict, today: date) -> list:
        book = ctx.contracts
        exp = book.nearest_expiry(u)
        atm_ce = book.atm(u, "CE", exp) if exp else None
        step = self._step(ctx, atm_ce)
        if ctx.now + step < _at(ctx.now, ENTRY):
            return []
        if ctx.now >= _at(ctx.now, LATEST_ENTRY) or exp is None or atm_ce is None:
            st["phase"] = "done"
            ctx.record_skip(f"{u}: no ATM call at 09:20")
            return []
        if exp == today and self.p.skip_monthly_expiry_day and is_last_expiry_of_month(exp):
            st["phase"] = "done"
            ctx.record_skip(f"{u}: monthly expiry day - no entry")
            return []
        atm_pe = book.atm(u, "PE", exp)
        wing_ce = book.atm(u, "CE", exp, offset=self.p.wing_steps)
        wing_pe = book.atm(u, "PE", exp, offset=-self.p.wing_steps)
        if None in (atm_pe, wing_ce, wing_pe):
            st["phase"] = "done"
            ctx.record_skip(f"{u}: a wing {self.p.wing_steps} strikes out is not in the chain")
            return []
        legs = [Leg(atm_ce, -1), Leg(atm_pe, -1), Leg(wing_ce, 1), Leg(wing_pe, 1)]
        lot = max(int(ctx.instrument(atm_ce).lot_size or 1), 1)
        lots = lots_for(self.p.risk_pct / 100.0 * float(ctx.equity), max_loss_per_lot(ctx, legs))
        if lots < 1:
            st["phase"] = "done"
            ctx.record_skip("size below 1 lot at the max-loss budget")
            return []
        st.update(phase="entering", qty=lots * lot,
                  sides={"CE": {"short": atm_ce, "wing": wing_ce, "entry": None, "closed": False},
                         "PE": {"short": atm_pe, "wing": wing_pe, "entry": None, "closed": False}})
        return open_intents(legs, lots * lot, f"{self.name}:{u}:{today}:open", ProductType.INTRADAY, self.name,
                            f"09:20 iron fly, wings {self.p.wing_steps}")

    def _manage(self, ctx, u: str, st: dict) -> list:
        legs_by_side = self._sides(st)
        all_legs = [leg for legs in legs_by_side.values() for leg in legs]
        if st["phase"] == "entering":
            if all(ctx.position(leg.symbol).is_open for leg in all_legs):
                st["phase"] = "open"
                for side, v in st["sides"].items():
                    v["entry"] = float(ctx.position(v["short"]).avg_price)
            elif not any(ctx.has_pending(leg.symbol) for leg in all_legs):
                st["phase"] = "done"
                ctx.record_skip("iron fly did not fill")
            return []
        out: list = []
        st["group"] += 1
        tag = f"{self.name}:{u}:{st['day']}:{st['group']}"
        if st.get("overdue") or ctx.now + self._step(ctx, st["sides"]["CE"]["short"]) >= _at(ctx.now, EXIT):
            out += close_intents(ctx, all_legs, f"{tag}:time", ProductType.INTRADAY, self.name, "time exit 15:15")
        else:
            for side, v in st["sides"].items():
                legs = legs_by_side[side]
                if not any(ctx.position(leg.symbol).is_open for leg in legs):
                    v["closed"] = True
                    continue
                px = last_price(ctx, v["short"])
                hit = v.get("stopped") or (px is not None and v["entry"] and px >= v["entry"] * (1 + self.p.sl_pct))
                if hit:
                    v["stopped"] = True
                    out += close_intents(ctx, legs, f"{tag}:{side}", ProductType.INTRADAY, self.name,
                                         f"{side} stop +{self.p.sl_pct:.0%} of {v['entry']:.2f}")
        if not any(ctx.position(leg.symbol).is_open for leg in all_legs) and not any(ctx.has_pending(leg.symbol) for leg in all_legs):
            st["phase"] = "done"
        return out

    def dump_state(self) -> dict:
        return {"state": self.state}

    def load_state(self, data: dict) -> None:
        self.state = dict(data.get("state") or {})
