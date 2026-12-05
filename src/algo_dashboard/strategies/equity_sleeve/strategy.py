"""Equity sleeve: long-only top-N book on a fixed blend of accepted signals (prereg ``eq-sleeve``, QS-STR-01..04).

On the last trading day of each month (or week), after the close:

1. *Regime gate*: if the benchmark (NIFTY) closes at or below its ``regime_sma``-day average, sell everything.
2. *Liquidity gate*: names whose 60-day median traded value is below ``min_traded_value`` are not eligible.
3. Score every eligible member with each signal in ``signals`` (registered in ``strategies/_shared/signals``) and
   blend them with equal weights (a name needs every signal).
4. *Rank buffer*: keep holdings ranked within ``buffer × n_names``; fill free slots from the top.
5. Weights ∝ 1 / volatility, ``name_cap`` per name, ``industry_cap`` per NSE industry, nothing below
   ``min_position``; a holding within ``band`` of its target is left alone.

Orders are MARKET, CNC, sells first, and fill at the next open. Not a recommendation: live use is gated by the M7
promotion rules like any plugin.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field, field_validator

from ...data.calendar import NSECalendar
from ...research import signals as sg
from ...types import OrderIntent, ProductType
from .._shared import portfolio as pf
from .._shared.industries import INDUSTRY
from ..base import Strategy
from ..toolkit import target_position_intent

PANEL_ROWS = 300  # enough for the longest accepted signal (252) plus its skip
FIELDS = ("open", "high", "low", "close", "volume")


class EquitySleeveParams(BaseModel):
    signals: str = Field("momentum-12-1,low-vol-252,high-52w",
                         description="Comma-separated ids of accepted signals, blended with equal weights")
    rebalance: Literal["monthly", "weekly"] = Field("monthly", description="Rebalance on the period's last trading day")
    n_names: int = Field(10, ge=1, le=30, description="Names held (top N by the blended forecast)")
    buffer: float = Field(1.5, ge=1.0, le=3.0, description="A holding is kept while ranked within buffer × N")
    regime_sma: int = Field(200, ge=0, le=400, description="Hold only while the benchmark closes above its SMA (0 = off)")
    benchmark: str = Field("NIFTY", description="Benchmark symbol for the regime gate")
    name_cap: float = Field(0.15, gt=0, le=1.0, description="Max weight per name")
    industry_cap: float = Field(0.30, gt=0, le=1.0, description="Max weight per NSE industry")
    min_position: float = Field(25_000, ge=0, description="No position below this value (₹)")
    min_traded_value: float = Field(5e7, ge=0, description="Min 60-day median daily traded value (₹) to be eligible")
    vol_window: int = Field(60, ge=10, le=250, description="Days of returns for the inverse-volatility weights")
    band: float = Field(0.25, ge=0, le=1.0, description="Leave a holding alone while within this fraction of target")
    cash_buffer: float = Field(0.01, ge=0, le=0.2, description="Share of equity kept back for fills at the next open")

    @field_validator("signals")
    @classmethod
    def _known(cls, v: str) -> str:
        ids = [s.strip() for s in v.split(",") if s.strip()]
        if not ids:
            raise ValueError("at least one signal is required")
        sg.discover()
        unknown = [s for s in ids if sg.get(s) is None]
        if unknown:
            raise ValueError(f"unknown signal(s): {', '.join(unknown)}")
        return ",".join(ids)


def _ist_date(ts: pd.Timestamp) -> date:
    ts = pd.Timestamp(ts)
    return (ts.tz_convert("Asia/Kolkata") if ts.tzinfo is not None else ts).date()


class EquitySleeve(Strategy):
    name = "equity-sleeve"
    version = "1.0.0"
    summary = "Long-only top-N NSE book on an equal-weight blend of accepted signals, with regime and liquidity gates"
    params_model = EquitySleeveParams
    segments = ("NSE_EQ",)
    timeframes = ("daily",)
    allows_overnight = True
    warmup_bars = 260

    def __init__(self, **params: Any) -> None:
        self.cfg = EquitySleeveParams(**params)
        self.signal_ids = self.cfg.signals.split(",")
        self.calendar = NSECalendar()
        self._prev_period: tuple | None = None
        self._done_period: tuple | None = None

    # --- state (restarts) ---------------------------------------------------------------------------------------
    def dump_state(self) -> dict:
        return {"prev_period": list(self._prev_period) if self._prev_period else None,
                "done_period": list(self._done_period) if self._done_period else None}

    def load_state(self, d: dict) -> None:
        self._prev_period = tuple(d["prev_period"]) if d.get("prev_period") else None
        self._done_period = tuple(d["done_period"]) if d.get("done_period") else None

    # --- schedule -----------------------------------------------------------------------------------------------
    def _period(self, d: date) -> tuple:
        return (d.year, d.month) if self.cfg.rebalance == "monthly" else tuple(d.isocalendar()[:2])

    def _due(self, ctx, today: date) -> bool:
        """Last trading day of the period; or the first bar of a new period whose predecessor was never rebalanced
        (the calendar lacks a holiday, so the real last day was never seen) — counted as ``rebalance_late``."""
        period, prev = self._period(today), self._prev_period
        self._prev_period = period
        if pf.is_rebalance_day(today, self.calendar.next_trading_day(today), self.cfg.rebalance):
            if self._done_period == period:
                return False
            self._done_period = period
            return True
        if prev is not None and prev != period and self._done_period != prev and self._done_period is not None:
            self._done_period = prev
            ctx.record_skip("rebalance_late")
            return True
        return False

    # --- decision -----------------------------------------------------------------------------------------------
    def on_bar(self, ctx) -> list[OrderIntent]:
        today = _ist_date(ctx.now)
        if not self._due(ctx, today):
            return []
        held = {s: p.quantity for s, p in ctx.positions.items() if p.quantity > 0}
        regime = self._regime_open(ctx)
        if regime is None:
            ctx.record_skip("regime_unknown")
            return []
        if not regime:
            ctx.record_skip("regime_closed")
            return self._orders(ctx, {s: 0.0 for s in held}, held)

        panel = self._panel(ctx, today)
        if panel is None:
            ctx.record_skip("no_universe")
            return []
        eligible = self._liquid(panel)
        scores = {}
        for sid in self.signal_ids:
            row = sg.get(sid)().compute(panel).iloc[-1]
            scores[sid] = row[row.index.isin(eligible)]
        forecast = pf.combine(scores)
        if forecast.empty:
            ctx.record_skip("no_forecast")
            return []
        chosen = pf.select_with_buffer(forecast, set(held), self.cfg.n_names, self.cfg.buffer)
        rets = np.log(panel["close"][chosen]).diff().iloc[-self.cfg.vol_window:]
        vols = rets.std().where(rets.count() >= self.cfg.vol_window // 2)
        capital = float(ctx.equity) * (1.0 - self.cfg.cash_buffer)
        targets = pf.target_values(vols.dropna(), capital, self.cfg.name_cap, self.cfg.min_position, INDUSTRY,
                                   self.cfg.industry_cap)
        current = {s: q * float(ctx.last_prices.get(s, 0.0)) for s, q in held.items()}
        return self._orders(ctx, pf.apply_band(targets, current, self.cfg.band), held)

    def _regime_open(self, ctx) -> bool | None:
        if self.cfg.regime_sma == 0:
            return True
        bench = ctx.benchmark_history.get(self.cfg.benchmark)
        if bench is None or len(bench) < self.cfg.regime_sma:
            return None
        close = bench["close"].astype(float)
        return bool(close.iloc[-1] > close.iloc[-self.cfg.regime_sma:].mean())

    def _panel(self, ctx, today: date) -> dict[str, pd.DataFrame] | None:
        frames = {s: h[list(FIELDS)].iloc[-PANEL_ROWS:] for s, h in ctx.history.items()
                  if len(h) and _ist_date(h.index[-1]) == today}  # members with today's bar only
        if not frames:
            return None
        wide = pd.concat(frames, axis=1, sort=True)  # one aligned frame, columns (symbol, field)
        return {f: wide.xs(f, axis=1, level=1) for f in FIELDS}

    def _liquid(self, panel: dict[str, pd.DataFrame]) -> set[str]:
        traded = (panel["close"] * panel["volume"]).iloc[-60:].median()
        return set(traded.index[traded >= self.cfg.min_traded_value])

    def _orders(self, ctx, values: dict[str, float], held: dict[str, int]) -> list[OrderIntent]:
        sells, buys = [], []
        for sym in sorted(values):
            price = float(ctx.last_prices.get(sym, 0.0))
            if price <= 0:
                continue
            qty = int(values[sym] // price)
            if values[sym] > 0 and held.get(sym, 0) and abs(values[sym] - held[sym] * price) < price:
                continue  # left at its current value by the no-trade band
            intent = target_position_intent(ctx, sym, qty, product=ProductType.CNC, tag=f"{self.name}:{sym}",
                                            reason="rebalance" if qty else "exit")
            if intent is not None:
                (sells if qty < held.get(sym, 0) else buys).append(intent)
        return sells + buys
