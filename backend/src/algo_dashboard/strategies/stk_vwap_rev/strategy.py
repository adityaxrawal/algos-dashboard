"""L10 VWAP reversion, NIFTY 50 (plan §6; prereg docs/research/prereg/stk-vwap-rev.md).

HYPOTHESIS: large-cap intraday deviations from VWAP revert (liquidity provision to impatient flow).

Rules on 5-min bars of the run's universe (NIFTY 50 point-in-time; surveillance and ban lists by the platform):
- z = (close - session VWAP) / std (population) of that difference over the last `window` (20) bars, the same as
  `backtest.indicators.vwap_z`, kept incrementally per stock.
- Entry on a bar closing 09:45-14:45: short when z >= `z_entry`, long when z <= -`z_entry`; strongest |z| first; at most
  `max_open` (5) positions open; one trade per stock per day; fill at the next bar's open (MIS).
- Exit on a bar close: at VWAP (long: close >= VWAP; short: close <= VWAP), stop when |z| >= `z_entry` + `z_stop` on the
  same side, or 15:15.
- Size: floor(`risk_pct` % of equity / (z_stop x std at entry)), capped so the margin (the run's MIS rate) is at most
  equity / `max_open`.
"""

from __future__ import annotations

import math
from collections import deque
from datetime import datetime, time
from typing import Any

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from ...backtest.indicators import vwap_session
from ...types import OrderIntent, ProductType, Segment, Side
from .._shared.clock import StepClock
from ..base import Strategy

FIRST_ENTRY = time(9, 45)
LAST_ENTRY = time(14, 45)
EXIT = time(15, 15)


class StkVwapRevParams(BaseModel):
    z_entry: float = Field(2.0, gt=0.0, le=5.0, description="Entry at |z| >= this (grid 1.5/2/2.5)")
    z_stop: float = Field(1.5, gt=0.0, le=5.0, description="Stop this much further in z (grid 1/1.5/2)")
    window: int = Field(20, ge=5, le=100, description="Bars in the rolling std of (close - VWAP) (fixed 20)")
    max_open: int = Field(5, ge=1, le=20, description="Most positions open at once (fixed 5)")
    risk_pct: float = Field(1.0, gt=0.0, le=2.0, description="Loss at the stop per trade, % of equity (fixed 1 %)")


def _at(now: pd.Timestamp, t: time) -> pd.Timestamp:
    x = pd.Timestamp(datetime.combine(now.date(), t))
    return x.tz_localize(now.tzinfo) if now.tzinfo is not None else x


class VwapZ:
    """Incremental `indicators.vwap_z` for one symbol: session VWAP cumsums and the last `window` deviations."""

    def __init__(self, window: int) -> None:
        self.window = window
        self.day: str | None = None
        self.pv = self.v = 0.0
        self.devs: deque[float] = deque(maxlen=window)
        self.last_ts: pd.Timestamp | None = None
        self.vwap = self.sd = self.z = float("nan")

    def seed(self, frame: pd.DataFrame) -> None:
        """Start from history: the previous session and today so far (VWAP is per session, so this is exact)."""
        days = pd.Index(frame.index.date).unique()
        part = frame[frame.index.date >= days[max(len(days) - 2, 0)]]
        vwap, _ = vwap_session(part)
        dev = (part["close"].astype(float) - vwap).to_numpy()
        self.devs.extend(dev[-self.window:].tolist())
        today = part[part.index.date == part.index[-1].date()]
        typical = (today["high"] + today["low"] + today["close"]) / 3.0
        self.day = str(part.index[-1].date())
        self.pv = float((typical * today["volume"].astype(float)).sum())
        self.v = float(today["volume"].astype(float).sum())
        self.last_ts = part.index[-1]
        self._finish(float(part["close"].iloc[-1]), float(vwap.iloc[-1]))

    def update(self, ts: pd.Timestamp, o: float, h: float, low: float, c: float, vol: float) -> None:
        if str(ts.date()) != self.day:
            self.day, self.pv, self.v = str(ts.date()), 0.0, 0.0
        typical = (h + low + c) / 3.0
        self.pv += typical * vol
        self.v += vol
        vwap = self.pv / self.v if self.v > 0 else typical
        self.devs.append(c - vwap)
        self.last_ts = ts
        self._finish(c, vwap)

    def _finish(self, close: float, vwap: float) -> None:
        self.vwap = vwap
        if len(self.devs) == self.window:
            sd = float(np.std(np.fromiter(self.devs, float)))
            self.sd = sd
            self.z = (close - vwap) / sd if sd > 0 else float("nan")
        else:
            self.sd = self.z = float("nan")


class StkVwapRev(Strategy):
    name = "stk-vwap-rev"
    version = "1.0.0"
    summary = "L10: fade 5-min deviations from session VWAP on NIFTY 50 stocks (z-score), MIS, out by 15:15"
    params_model = StkVwapRevParams
    segments = ("NSE_EQ",)
    timeframes = ("5m",)
    allows_overnight = False

    def __init__(self, **params: Any) -> None:
        self.p = StkVwapRevParams(**params)
        self.clock = StepClock()
        self.z: dict[str, VwapZ] = {}
        self.day: dict[str, Any] = {}

    @staticmethod
    def contract_data(seed: int = 1):
        from .._shared.synthetic import stock_bars

        return stock_bars([f"STK{i}" for i in range(8)], days=8, seed=seed, drift=0.0, vol=0.004)

    def _update_z(self, ctx) -> list[str]:
        fresh = []
        for sym, inst in ctx.instruments.items():
            if inst.segment != Segment.NSE_EQ:
                continue
            frame = ctx.history.get(sym)
            if frame is None or frame.empty or frame.index[-1] != ctx.now:
                continue
            zz = self.z.get(sym)
            if zz is None or zz.last_ts is None or (len(frame) > 1 and frame.index[-2] != zz.last_ts):
                zz = self.z[sym] = VwapZ(self.p.window)  # first sight or a gap in what we saw: rebuild from history
                zz.seed(frame)
            else:
                r = frame.iloc[-1]
                zz.update(frame.index[-1], float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]), float(r["volume"]))
            fresh.append(sym)
        return fresh

    def on_bar(self, ctx) -> list:
        self.clock.tick(ctx.now)
        today = ctx.now.date().isoformat()
        if self.day.get("date") != today:
            self.day = {"date": today, "trades": {}}
        fresh = self._update_z(ctx)
        trades = self.day["trades"]
        out: list = []
        closes_at = ctx.now + self.clock.get()
        time_up = closes_at >= _at(ctx.now, EXIT)
        for sym, tr in trades.items():
            out += self._manage(ctx, sym, tr, time_up, sym in fresh)
        if time_up or not (_at(ctx.now, FIRST_ENTRY) <= closes_at <= _at(ctx.now, LAST_ENTRY)):
            return out
        busy = sum(1 for tr in trades.values() if tr["phase"] in ("entering", "open", "closing"))
        cands = sorted(((abs(self.z[s].z), s) for s in fresh
                        if s not in trades and math.isfinite(self.z[s].z) and abs(self.z[s].z) >= self.p.z_entry),
                       key=lambda c: (-c[0], c[1]))
        for _, sym in cands:
            if busy >= self.p.max_open:
                ctx.record_skip("max open positions")
                break
            zz = self.z[sym]
            d = -1 if zz.z > 0 else 1
            close = float(ctx.history[sym]["close"].iloc[-1])
            qty = self._qty(ctx, sym, close, self.p.z_stop * zz.sd)
            if qty < 1:
                ctx.record_skip("size below 1 share")
                continue
            trades[sym] = {"phase": "entering", "dir": d}
            busy += 1
            out.append(OrderIntent(sym, Side.BUY if d > 0 else Side.SELL, qty, product=ProductType.INTRADAY, tag=self.name,
                                   reason=f"z {zz.z:+.2f} vs VWAP {zz.vwap:.2f}"))
        return out

    def _qty(self, ctx, sym: str, price: float, dist: float) -> int:
        if not dist > 0:
            return 0
        inst = ctx.instrument(sym)
        rate = float(ctx.intraday_margin.get(sym) or (inst.margin_pct if inst is not None else 1.0) or 1.0)
        by_risk = self.p.risk_pct / 100.0 * float(ctx.equity) / dist
        by_margin = float(ctx.equity) / self.p.max_open / (price * rate)
        return max(math.floor(min(by_risk, by_margin)), 0)

    def _manage(self, ctx, sym: str, tr: dict, time_up: bool, fresh: bool) -> list:
        if tr["phase"] == "done" or ctx.has_pending(sym):
            return []
        pos = ctx.position(sym)
        if not pos.is_open:
            tr["phase"] = "done"  # filled and closed, or never filled (refused)
            return []
        tr["phase"] = "open" if tr["phase"] == "entering" else tr["phase"]
        why = "time exit 15:15" if time_up else None
        if why is None and fresh:
            zz = self.z[sym]
            close = float(ctx.history[sym]["close"].iloc[-1])
            d = tr["dir"]
            if (d > 0 and close >= zz.vwap) or (d < 0 and close <= zz.vwap):
                why = f"back at VWAP {zz.vwap:.2f}"
            elif math.isfinite(zz.z) and -d * zz.z >= self.p.z_entry + self.p.z_stop:
                why = f"stop: z {zz.z:+.2f}"
        if why is None:
            return []
        tr["phase"] = "closing"
        return [OrderIntent(sym, Side.SELL if pos.quantity > 0 else Side.BUY, abs(pos.quantity), product=ProductType.INTRADAY,
                            tag=self.name, reason=why)]

    def dump_state(self) -> dict:
        return {"day": self.day}  # the z trackers rebuild from history after a restart (VwapZ.seed)

    def load_state(self, data: dict) -> None:
        self.day = dict(data.get("day") or {})
