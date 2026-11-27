"""S2 — VWAP Mean-Reversion Fade on NIFTY/BANKNIFTY.

Spec: docs/02-strategies.md#strategy-s2--vwap-mean-reversion-fade-niftybanknifty

Documented choices where the spec/audit left room (see docs/02-strategies.md):
* Day-type eligibility is evaluated at 10:15 using the true first hour
  (09:15-10:15), not the single 09:15 bar. Entries therefore start at 10:15.
* VWAP, bands, slope and RSI are computed on the CURRENT SESSION only, so
  overnight gaps never distort them.
* ADX(14) is computed gap-free: current session when it has >= 28 bars,
  otherwise the previous session's full day.
* Bands need a minimum width (`min_sigma_pct` of price) before fading — thin
  early-session bands were being eaten by costs.
* Spec's two-step exit: when holding >= 2 lots, 50% (rounded to lot multiples)
  exits at VWAP and the remainder trails to +/-0.5 sigma with a ratcheted stop
  at the near -/+0.5 sigma band; 1-lot positions exit 100% at VWAP, and EOD
  square-off always exits the entire open position.
* Signal timeframe: evaluates VWAP bands and fade close on the configured
  intraday bar (5-min default) rather than mixing 15-min and 5-min bars.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time

import numpy as np
import pandas as pd

from ..backtest.indicators import adx as adx_indicator
from ..backtest.indicators import rsi as rsi_indicator
from ..backtest.indicators import vwap_session
from ..types import OrderIntent, OrderType, ProductType, Side
from .base import Strategy, current_session, prev_session, scale_out_qty


@dataclass
class VWAPReversionConfig:
    day_start: time = time(10, 15)      # eligibility needs the full first hour
    first_hour_start: time = time(9, 15)
    first_hour_end: time = time(10, 15)
    square_off: time = time(15, 0)
    max_gap_pct: float = 0.0035
    max_first_hour_range_pct: float = 0.006
    adx_max: float = 22.0
    adx_period: int = 14
    band_std_mult: float = 2.0
    min_sigma_pct: float = 0.0008       # band width floor vs price (cost-aware)
    rsi_period: int = 7
    rsi_long_max: float = 28.0
    rsi_short_min: float = 72.0
    stop_buffer_sigmas: float = 0.5
    half_target_sigmas: float = 0.5     # remainder's far band after the VWAP half
    max_trades_per_day: int = 2
    kill_vwap_slope_pct_per_hour: float = 0.0015
    lot_size: int = 35


class VWAPReversion(Strategy):
    name = "s2-vwap-reversion"

    def __init__(self, symbol: str, config: VWAPReversionConfig | None = None) -> None:
        self.symbol = symbol
        self.cfg = config or VWAPReversionConfig()
        self._state: dict = {}

    def on_bar(self, ctx) -> list[OrderIntent]:
        cfg = self.cfg
        frame = ctx.history_of(self.symbol)
        if len(frame) < 60:
            return []
        ts = ctx.now
        day = ts.date()
        state = self._state

        if state.get("day") != day:
            state.clear()
            state.update(day=day, eligible=None, gap=None, trades=0,
                         armed=False, armed_at=None, side=None, half_done=False)

        # CR-05: position state comes from the engine, not from our own intents
        pos = ctx.position(self.symbol)
        if state.get("armed") and not pos.is_open and state.get("armed_at") is not None and ts > state["armed_at"]:
            # Unfilled/rejected entry must not consume the daily trade budget
            state["trades"] = max(0, state.get("trades", 0) - 1)
            state.update(armed=False, side=None, stop=None, half_done=False)

        session = current_session(frame, ts)
        if pos.is_open:
            if state.get("side") is None:
                qty = abs(pos.quantity)
                return [OrderIntent(self.symbol, Side.SELL if pos.quantity > 0 else Side.BUY, qty,
                                    OrderType.MARKET, product=ProductType.INTRADAY,
                                    tag=f"s2-{day}-flatten", reason="flatten unknown position")]
            return self._manage(ctx, state, session)
        if state.get("armed"):
            return []  # entry order still in flight — never arm a second one

        # day-type eligibility is only knowable once the first hour has printed
        if state["eligible"] is None:
            if ts.time() < cfg.first_hour_end:
                return []
            state["eligible"], state["gap"] = self._day_eligible(frame, ts, session)
        if not state["eligible"] or state["trades"] >= cfg.max_trades_per_day:
            return []
        if ts.time() >= cfg.square_off:
            return []

        if len(session) < 3:
            return []
        vwap_vals, vwap_idx, sigma = self._session_vwap_state(state, session)
        px = float(frame["close"].iloc[-1])
        if sigma <= 0 or np.isnan(sigma):
            return []
        # cost-aware floor: thin bands cannot carry a fade after fees+slippage
        if sigma < cfg.min_sigma_pct * px:
            return []

        mid = float(vwap_vals[-1])
        upper = mid + cfg.band_std_mult * sigma
        lower = mid - cfg.band_std_mult * sigma

        # slope kill-switch: VWAP drifting hard = trend day, stand aside
        # Measured over a true 60-minute wall-clock window (works on 1m/5m/15m bars).
        cutoff = ts - pd.Timedelta(minutes=60)
        start_i = int(vwap_idx.searchsorted(cutoff, side="left"))
        if len(vwap_idx) - start_i >= 3 and (vwap_idx[-1] - vwap_idx[start_i]) >= pd.Timedelta(minutes=25):
            v0 = float(vwap_vals[start_i])
            if v0 > 0:
                slope_pct = abs(mid - v0) / v0
                if slope_pct > cfg.kill_vwap_slope_pct_per_hour:
                    return []

        rsi_val = self._rsi(session)
        qty = cfg.lot_size
        bar_close = float(frame["close"].iloc[-1])
        bar_high = float(frame["high"].iloc[-1])
        bar_low = float(frame["low"].iloc[-1])

        # fade up-extensions: bar tagged +2σ and closed back inside
        if bar_close < upper and bar_high >= upper and rsi_val is not None and rsi_val > cfg.rsi_short_min:
            stop = upper + cfg.stop_buffer_sigmas * sigma
            self._arm(state, ts, "short", stop, qty)
            return [OrderIntent(self.symbol, Side.SELL, qty, OrderType.MARKET,
                                product=ProductType.INTRADAY, tag=f"s2-{day}-short", reason="+2σ VWAP fade")]
        elif bar_close > lower and bar_low <= lower and rsi_val is not None and rsi_val < cfg.rsi_long_max:
            stop = lower - cfg.stop_buffer_sigmas * sigma
            self._arm(state, ts, "long", stop, qty)
            return [OrderIntent(self.symbol, Side.BUY, qty, OrderType.MARKET,
                                product=ProductType.INTRADAY, tag=f"s2-{day}-long", reason="-2σ VWAP fade")]
        return []

    # ---- helpers ----------------------------------------------------------

    def _arm(self, state, ts, side: str, stop: float, qty: int) -> None:
        state["trades"] = state.get("trades", 0) + 1
        state.update(armed=True, armed_at=ts, side=side, stop=stop,
                     entry_qty=qty, half_done=False)

    def _session_vwap_state(self, state: dict, session) -> tuple[list[float], pd.DatetimeIndex, float]:
        """Incremental O(1) per-bar session VWAP and expanding RMS band (exact parity with vwap_session)."""
        n = len(session)
        if n == 0:
            return [], session.index, 0.0
        vc = state.get("_vwap")
        ts_last = session.index[-1]
        if vc is not None and vc["n"] == n - 1 and n >= 2 and vc["last_ts"] == session.index[-2]:
            h = float(session["high"].iloc[-1])
            l = float(session["low"].iloc[-1])
            c = float(session["close"].iloc[-1])
            v = float(session["volume"].iloc[-1])
            typ = (h + l + c) / 3.0
            pv = vc["pv"] + typ * v
            vv = vc["vv"] + v
            vwap_cur = (pv / vv) if vv > 0 else typ
            dev_sum = vc["dev_sum"] + (c - vwap_cur) ** 2
            sigma = float(np.sqrt(dev_sum / n))
            vc["n"] = n
            vc["last_ts"] = ts_last
            vc["pv"] = pv
            vc["vv"] = vv
            vc["dev_sum"] = dev_sum
            vc["vals"].append(vwap_cur)
            return vc["vals"], session.index, sigma

        vwap_s, band_s = vwap_session(session)
        vals = vwap_s.tolist()
        typ_arr = (session["high"].to_numpy(dtype=float) + session["low"].to_numpy(dtype=float) + session["close"].to_numpy(dtype=float)) / 3.0
        vol_arr = session["volume"].to_numpy(dtype=float)
        pv = float((typ_arr * vol_arr).sum())
        vv = float(vol_arr.sum())
        dev_sum = float(((session["close"].to_numpy(dtype=float) - vwap_s.to_numpy(dtype=float)) ** 2).sum())
        state["_vwap"] = {"n": n, "last_ts": ts_last, "pv": pv, "vv": vv, "dev_sum": dev_sum, "vals": vals}
        sigma = float(band_s.iloc[-1]) if len(band_s) else 0.0
        return vals, session.index, sigma

    def _manage(self, ctx, state: dict, session) -> list[OrderIntent]:
        cfg = self.cfg
        ts = ctx.now
        frame = ctx.history_of(self.symbol)
        px = float(frame["close"].iloc[-1])
        if len(session):
            vwap_vals, _, sigma = self._session_vwap_state(state, session)
            mid = float(vwap_vals[-1])
        else:
            vwap, band_std = vwap_session(frame)
            mid = float(vwap.iloc[-1]) if len(vwap) else px
            sigma = float(band_std.iloc[-1]) if len(band_std) else 0.0

        pos = ctx.position(self.symbol)
        qty_total = abs(pos.quantity) or state.get("entry_qty", cfg.lot_size)
        lot = ctx.instrument(self.symbol).lot_size if self.symbol in ctx.instruments else cfg.lot_size
        is_long = state["side"] == "long"
        tag = f"s2-{state['day']}-{state['side']}"
        exit_side = Side.SELL if is_long else Side.BUY

        hit_stop = px <= state["stop"] if is_long else px >= state["stop"]
        at_vwap = px >= mid if is_long else px <= mid
        end = ts.time() >= cfg.square_off

        # EOD square-off always exits the entire open position (never leave half overnight)
        if end:
            state.update(armed=False, side=None, half_done=False)
            return [OrderIntent(self.symbol, exit_side, qty_total, OrderType.MARKET,
                                product=ProductType.INTRADAY, tag=tag, reason="time exit")]

        # step 1: 50% at VWAP (when >= 2 lots), then park the remainder's stop on the 0.5σ band
        if not state.get("half_done") and at_vwap:
            half = scale_out_qty(qty_total, lot)
            if half >= qty_total:
                state.update(armed=False, side=None, half_done=False)
                return [OrderIntent(self.symbol, exit_side, qty_total, OrderType.MARKET,
                                    product=ProductType.INTRADAY, tag=tag, reason="target vwap")]
            state["half_done"] = True
            near = mid - cfg.half_target_sigmas * sigma if is_long else mid + cfg.half_target_sigmas * sigma
            state["stop"] = max(state["stop"], near) if is_long else min(state["stop"], near)
            return [OrderIntent(self.symbol, exit_side, half, OrderType.MARKET,
                                product=ProductType.INTRADAY, tag=tag, reason="target vwap")]

        # step 2: remainder (directly from live pos.quantity) exits at far 0.5σ band or ratcheted stop
        far = mid + cfg.half_target_sigmas * sigma if is_long else mid - cfg.half_target_sigmas * sigma
        at_far_band = px >= far if is_long else px <= far

        if hit_stop or at_far_band:
            reason = "stop" if hit_stop else "far band"
            state.update(armed=False, side=None, half_done=False)
            return [OrderIntent(self.symbol, exit_side, qty_total, OrderType.MARKET,
                                product=ProductType.INTRADAY, tag=tag, reason=reason)]
        return []

    def _day_eligible(self, frame, ts, session=None) -> tuple[bool, float | None]:
        cfg = self.cfg
        session = session if session is not None else current_session(frame, ts)
        if not len(session):
            return False, None
        open_px = float(session["open"].iloc[0])
        prev = prev_session(frame, ts)
        if not len(prev):
            return False, None
        prev_close = float(prev["close"].iloc[-1])
        if prev_close <= 0:
            return False, None
        gap = (open_px - prev_close) / prev_close

        first_hour = session[(session.index.time >= cfg.first_hour_start) & (session.index.time < cfg.first_hour_end)]
        rng = (float(first_hour["high"].max()) - float(first_hour["low"].min())) / prev_close if len(first_hour) else 1.0

        adx_val = self._adx_gap_free(frame, ts, session, prev)
        ok = abs(gap) <= cfg.max_gap_pct and rng <= cfg.max_first_hour_range_pct and adx_val <= cfg.adx_max
        return ok, gap

    def _adx_gap_free(self, frame, ts, session=None, prev=None) -> float:
        """ADX(14) without overnight-gap distortion: current session if long
        enough, else the most recent prior session with >= 2*adx_period bars."""
        cfg = self.cfg
        need = 2 * cfg.adx_period
        session = session if session is not None else current_session(frame, ts)
        if len(session) >= need:
            series = adx_indicator(session, cfg.adx_period).dropna()
            return float(series.iloc[-1]) if len(series) else 0.0
        prev = prev if prev is not None else prev_session(frame, ts)
        if not len(prev):
            return float("inf")
        for last_day in sorted(set(prev.index.date), reverse=True):
            prior = prev[prev.index.date == last_day]
            if len(prior) >= need:
                series = adx_indicator(prior, cfg.adx_period).dropna()
                return float(series.iloc[-1]) if len(series) else 0.0
        return float("inf")

    def _rsi(self, session) -> float | None:
        series = rsi_indicator(session["close"], self.cfg.rsi_period).dropna()
        return float(series.iloc[-1]) if len(series) else None
