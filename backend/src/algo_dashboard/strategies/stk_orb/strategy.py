"""L09 Opening-range breakout on stocks in play (plan §6; prereg docs/research/prereg/stk-orb.md).

HYPOTHESIS: stocks trading unusual volume at the open keep trending for the day (Zarattini-Aziz "stocks in play").

Rules on 5-min bars of the run's universe (NIFTY 500 point-in-time; surveillance-listed and F&O-ban stocks are removed
by the platform: universe builder and risk gate):
- At 09:15 + `or_min` (once the bar that completes the opening range has closed) rank the stocks by relative opening
  volume = volume of today's opening range / mean opening-range volume of the previous 14 sessions (all 14 needed);
  candidates = the top `top_n` with relative volume >= 1 whose opening-range candle (open of the first bar, close of the
  last) is not flat. Up candle -> long only, down candle -> short only.
- Entry: the first bar that closes above the OR high (long) / below the OR low (short), last entry 13:30; fill at the
  next bar's open (MIS). One trade per stock per day.
- Stop = 10 % of ATR(14) of the daily bars before today, from the fill price, checked on bar closes; exit at 15:15.
- Size: floor(`risk_pct` % of equity / stop distance), capped so the position's margin (intraday leverage = the run's
  MIS rate for the stock, else the instrument's) is at most equity / `top_n`.
"""

from __future__ import annotations

import math
from datetime import date, datetime, time
from typing import Any

import pandas as pd
from pydantic import BaseModel, Field

from ...backtest.indicators import atr
from ...types import OrderIntent, ProductType, Segment, Side
from .._shared.clock import StepClock
from ..base import Strategy

OPEN = time(9, 15)
LAST_ENTRY = time(13, 30)
EXIT = time(15, 15)
LOOKBACK = 14
STOP_ATR = 0.10


class StkOrbParams(BaseModel):
    or_min: int = Field(5, ge=5, le=60, description="Opening-range length, minutes (grid 5/15/30)")
    top_n: int = Field(10, ge=1, le=50, description="Stocks in play traded per day (grid 5/10/20)")
    risk_pct: float = Field(1.0, gt=0.0, le=2.0, description="Loss at the stop per trade, % of equity (fixed 1 %)")


def _at(now: pd.Timestamp, t: time) -> pd.Timestamp:
    x = pd.Timestamp(datetime.combine(now.date(), t))
    return x.tz_localize(now.tzinfo) if now.tzinfo is not None else x


class StkOrb(Strategy):
    name = "stk-orb"
    version = "1.0.0"
    summary = "L09: opening-range breakout on the day's stocks in play (relative opening volume), MIS, out by 15:15"
    params_model = StkOrbParams
    segments = ("NSE_EQ",)
    timeframes = ("5m",)
    allows_overnight = False

    def __init__(self, **params: Any) -> None:
        self.p = StkOrbParams(**params)
        self.clock = StepClock()
        self.day: dict[str, Any] = {}

    @staticmethod
    def contract_data(seed: int = 1):
        from .._shared.synthetic import stock_bars

        return stock_bars([f"STK{i}" for i in range(8)], days=22, seed=seed)

    # ---- selection ---------------------------------------------------------------------------------------------------

    def _or_volume_by_day(self, frame: pd.DataFrame, today: date) -> tuple[float, pd.Series]:
        hhmm = frame.index.hour * 60 + frame.index.minute
        win = frame[(hhmm >= 9 * 60 + 15) & (hhmm < 9 * 60 + 15 + self.p.or_min)]
        by_day = win.groupby(win.index.date)["volume"].sum()
        today_v = float(by_day.get(today, 0.0))
        return today_v, by_day[by_day.index < today].iloc[-LOOKBACK:]

    def _select(self, ctx, today: date) -> dict[str, dict]:
        ranked = []
        end = _at(ctx.now, OPEN) + pd.Timedelta(minutes=self.p.or_min)
        for sym, inst in ctx.instruments.items():
            if inst.segment != Segment.NSE_EQ:
                continue
            frame = ctx.history.get(sym)
            if frame is None or frame.empty or frame.index[-1] != ctx.now:
                continue
            frame = frame.iloc[-(LOOKBACK + 2) * 80:]
            today_v, past = self._or_volume_by_day(frame, today)
            if len(past) < LOOKBACK or past.mean() <= 0:
                continue
            rel = today_v / float(past.mean())
            day = frame[frame.index.date == today]
            win = day[day.index < end]
            if win.empty or rel < 1.0:
                continue
            o, c = float(win["open"].iloc[0]), float(win["close"].iloc[-1])
            if o == c:
                continue
            daily = ctx.daily_history.get(sym)
            if daily is None or len(daily) < LOOKBACK:
                continue
            a = float(atr(daily.iloc[-(LOOKBACK * 5):], LOOKBACK).iloc[-1])
            if not a > 0:
                continue
            ranked.append((rel, sym, {"dir": 1 if c > o else -1, "or_high": float(win["high"].max()),
                                      "or_low": float(win["low"].min()), "dist": STOP_ATR * a, "rel": rel}))
        ranked.sort(key=lambda r: (-r[0], r[1]))
        return {sym: info for _, sym, info in ranked[: self.p.top_n]}

    # ---- loop --------------------------------------------------------------------------------------------------------

    def on_bar(self, ctx) -> list:
        self.clock.tick(ctx.now)
        today = ctx.now.date()
        if self.day.get("date") != today.isoformat():
            self.day = {"date": today.isoformat(), "cands": None, "trades": {}}
        out: list = []
        if self.day["cands"] is None:
            if not self.clock.closes_by(ctx.now, _at(ctx.now, OPEN) + pd.Timedelta(minutes=self.p.or_min)):
                return out
            self.day["cands"] = self._select(ctx, today)
            if not self.day["cands"]:
                ctx.record_skip("no stock in play (relative opening volume >= 1)")
        time_up = self.clock.closes_by(ctx.now, _at(ctx.now, EXIT))
        for sym, tr in self.day["trades"].items():
            out += self._manage(ctx, sym, tr, time_up)
        if time_up or ctx.now >= _at(ctx.now, LAST_ENTRY):
            return out
        for sym, c in self.day["cands"].items():
            if sym in self.day["trades"]:
                continue
            frame = ctx.history.get(sym)
            if frame is None or frame.empty or frame.index[-1] != ctx.now:
                continue
            close = float(frame["close"].iloc[-1])
            if (c["dir"] > 0 and close > c["or_high"]) or (c["dir"] < 0 and close < c["or_low"]):
                qty = self._qty(ctx, sym, close, c["dist"])
                if qty < 1:
                    ctx.record_skip("size below 1 share")
                    self.day["trades"][sym] = {"phase": "done"}
                    continue
                self.day["trades"][sym] = {"phase": "entering", "dir": c["dir"], "dist": c["dist"]}
                side = Side.BUY if c["dir"] > 0 else Side.SELL
                out.append(OrderIntent(sym, side, qty, product=ProductType.INTRADAY, tag=self.name,
                                       reason=f"OR {'high' if c['dir'] > 0 else 'low'} break, relative volume {c['rel']:.2f}"))
        return out

    def _qty(self, ctx, sym: str, price: float, dist: float) -> int:
        inst = ctx.instrument(sym)
        rate = float(ctx.intraday_margin.get(sym) or (inst.margin_pct if inst is not None else 1.0) or 1.0)
        by_risk = self.p.risk_pct / 100.0 * float(ctx.equity) / dist
        by_margin = float(ctx.equity) / self.p.top_n / (price * rate)
        return max(math.floor(min(by_risk, by_margin)), 0)

    def _manage(self, ctx, sym: str, tr: dict, time_up: bool) -> list:
        if tr["phase"] == "done" or ctx.has_pending(sym):
            return []
        pos = ctx.position(sym)
        if tr["phase"] == "entering":
            if not pos.is_open:
                tr["phase"] = "done"  # refused (risk gate, margin) or not filled
                return []
            tr["phase"] = "open"
            tr["stop"] = float(pos.avg_price) - tr["dir"] * tr["dist"]
        if not pos.is_open:
            tr["phase"] = "done"
            return []
        frame = ctx.history.get(sym)
        close = float(frame["close"].iloc[-1]) if frame is not None and len(frame) else None
        why = "time exit 15:15" if time_up else None
        fresh = why is None and close is not None and frame.index[-1] == ctx.now
        if fresh and ((tr["dir"] > 0 and close <= tr["stop"]) or (tr["dir"] < 0 and close >= tr["stop"])):
            why = f"stop {tr['stop']:.2f} (10 % of daily ATR)"
        if why is None:
            return []
        tr["phase"] = "closing"
        return [OrderIntent(sym, Side.SELL if pos.quantity > 0 else Side.BUY, abs(pos.quantity), product=ProductType.INTRADAY,
                            tag=self.name, reason=why)]

    def dump_state(self) -> dict:
        return {"day": self.day}

    def load_state(self, data: dict) -> None:
        self.day = dict(data.get("day") or {})
