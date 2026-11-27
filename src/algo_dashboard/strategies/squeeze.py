"""S5 — Volatility Squeeze Breakout on stock F&O names (long-only).

Spec: docs/02-strategies.md#strategy-s5--volatility-squeeze-breakout-on-stock-fo-names

Documented choices where the spec/audit left room (see docs/02-strategies.md):
* Keltner midline is EMA(20) (classic TTM Squeeze), not SMA — see
  `backtest/indicators.keltner`.
* Initial stop = max(entry - 2*ATR, squeeze midline) per spec.
* "Squeeze failure" fires when price closes back INSIDE the Bollinger band
  (close < bb.upper after the breakout) — the old code also required the
  squeeze predicate to be true again, which lags by days and missed fast
  reversals.
* Position size comes from `risk_per_trade_pct` (risk budget / stop distance),
  rounded down to instrument-lot multiples; a 1-lot F&O order that would
  breach the risk budget is skipped (with ₹1-5L capital, the cash-equity
  vehicle in the config is the fallback).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..backtest.indicators import atr, bollinger, keltner
from ..types import OrderIntent, OrderType, ProductType, Side
from .base import Strategy


@dataclass
class SqueezeConfig:
    bb_window: int = 20
    bb_std: float = 2.0
    kc_window: int = 20
    kc_mult: float = 1.5
    min_squeeze_sessions: int = 5
    trend_window: int = 20
    atr_period: int = 14
    stop_atr_mult: float = 2.0
    holding_days: int = 5
    max_positions: int = 2
    risk_per_trade_pct: float = 0.01
    max_position_fraction: float = 0.45  # cap single-name margin/cash to <=45% of equity
    lot_size: int = 1  # in instrument units (multiplied by instrument lot size)


class SqueezeBreakout(Strategy):
    name = "s5-squeeze"

    def __init__(self, symbols: list[str], config: SqueezeConfig | None = None) -> None:
        self.symbols = symbols
        self.cfg = config or SqueezeConfig()
        self._held: dict[str, dict] = {}
        self._ind_cache: dict[str, dict] = {}

    def on_bar(self, ctx) -> list[OrderIntent]:
        intents: list[OrderIntent] = []
        # CR-05: drop armed entries whose orders never filled — the engine's
        # position is the source of truth, not our own intents. Only prune once
        # `sym` actually printed a bar on/after the fill attempt (LO-01).
        for sym in list(self._held):
            held = self._held[sym]
            frame_sym = ctx.history.get(sym)
            has_bar = frame_sym is not None and not frame_sym.empty and frame_sym.index[-1] >= ctx.now
            if (
                not ctx.position(sym).is_open
                and held.get("entry_ts") is not None
                and ctx.now > held["entry_ts"]
                and has_bar
            ):
                self._held.pop(sym, None)

        ind = {sym: self._indicators(ctx, sym) for sym in self.symbols}
        intents += self._manage(ctx, ind)

        for sym in self.symbols:
            if sym in self._held or len(self._held) >= self.cfg.max_positions:
                continue
            if sym not in ctx.last_prices:
                continue
            signal = self._entry_signal(ind[sym])
            if signal is None:
                continue

            px = ctx.last_price(sym)
            if px <= 0:
                continue
            inst = ctx.instrument(sym)
            stop_dist = self.cfg.stop_atr_mult * signal["atr"]
            if not np.isfinite(stop_dist) or stop_dist <= 0:
                continue
            # risk-based sizing: risk budget / per-unit stop distance, capped by max_position_fraction
            risk_budget = self.cfg.risk_per_trade_pct * ctx.equity
            qty = int(risk_budget / stop_dist)
            max_notional = (self.cfg.max_position_fraction * ctx.equity) / max(inst.margin_pct, 1e-6)
            qty = min(qty, int(max_notional / px))
            lot_step = max(inst.lot_size * max(self.cfg.lot_size, 1), 1)
            if lot_step > 1:
                lots = qty // lot_step
                if lots < 1:
                    continue  # one lot alone would breach the risk/notional budget
                qty = lots * lot_step
            if qty < 1:
                continue

            stop = px - stop_dist
            midline = float(signal["bb_mid"])
            stop = max(stop, midline)  # spec: initial stop floor at the squeeze midline
            product = ProductType.MARGIN if inst.is_deriv else ProductType.CNC
            self._held[sym] = {
                "entry_price": px,
                "entry_ts": ctx.now,
                "stop": stop,
                "highest_close": px,
                "bars": 0,
                "atr": signal["atr"],
            }
            intents.append(
                OrderIntent(sym, Side.BUY, qty, OrderType.MARKET, product=product,
                            tag=f"s5-{sym}", reason="squeeze breakout")
            )
        return intents

    # ---- indicators (O(1) incremental EWM/ATR updates per symbol per bar) ----

    def _indicators(self, ctx, sym: str) -> dict:
        cfg = self.cfg
        frame = ctx.history_of(sym)
        empty = {"ok": False, "squeeze_len": 0, "atr": float("nan")}
        need = max(cfg.bb_window, cfg.kc_window, cfg.trend_window) + cfg.min_squeeze_sessions + 2
        n = len(frame)
        if n < need:
            self._ind_cache.pop(sym, None)
            return empty

        closes = frame["close"].to_numpy(dtype=float)
        highs = frame["high"].to_numpy(dtype=float)
        lows = frame["low"].to_numpy(dtype=float)
        ts_last = frame.index[-1]
        ts_prev = frame.index[-2]

        cache = self._ind_cache.get(sym)
        if cache is not None and cache["n"] == n - 1 and cache["ts"] == ts_prev:
            # Incremental O(1) exact update of EWM(kc_window), ATR(kc_window), ATR(atr_period)
            c_now = closes[-1]
            c_prev = closes[-2]
            h_now = highs[-1]
            l_now = lows[-1]
            tr_now = max(h_now - l_now, abs(h_now - c_prev), abs(l_now - c_prev))

            a_kc_ema = 2.0 / (cfg.kc_window + 1.0)
            a_kc_atr = 1.0 / cfg.kc_window
            a_stop = 1.0 / cfg.atr_period

            kc_mid = cache["kc_mid"] * (1.0 - a_kc_ema) + c_now * a_kc_ema
            kc_atr = cache["kc_atr"] * (1.0 - a_kc_atr) + tr_now * a_kc_atr
            stop_atr = cache["stop_atr"] * (1.0 - a_stop) + tr_now * a_stop

            win_c = closes[-cfg.bb_window :]
            bb_mid = float(win_c.mean())
            bb_std = float(win_c.std(ddof=1))
            bb_upper = bb_mid + cfg.bb_std * bb_std
            bb_lower = bb_mid - cfg.bb_std * bb_std
            kc_upper = kc_mid + cfg.kc_mult * kc_atr
            kc_lower = kc_mid - cfg.kc_mult * kc_atr

            squeeze_len = cache["streak"]
            is_sq_now = (bb_upper < kc_upper) and (bb_lower > kc_lower)
            next_streak = (squeeze_len + 1) if is_sq_now else 0
            cache.update(
                n=n, ts=ts_last, kc_mid=kc_mid, kc_atr=kc_atr, stop_atr=stop_atr, streak=next_streak
            )
            return {
                "ok": True,
                "close": float(c_now),
                "bb_upper": bb_upper,
                "bb_mid": bb_mid,
                "squeeze_len": squeeze_len,
                "atr": stop_atr,
                "trend_up": float(c_now) > float(closes[-cfg.trend_window - 1]),
            }

        # Cold start / non-sequential history slice: compute exact full prefix once and cache
        bb = bollinger(frame["close"], cfg.bb_window, cfg.bb_std)
        kc = keltner(frame, cfg.kc_window, cfg.kc_mult)
        squeeze = (bb["upper"] < kc["upper"]) & (bb["lower"] > kc["lower"])
        # CR-03: count consecutive squeeze sessions strictly PRIOR to the breakout bar
        # so a strong expansion bar that pushes BB outside KC does not zero the streak.
        squeeze_len = 0
        for flag in squeeze.iloc[-2::-1]:
            if bool(flag):
                squeeze_len += 1
            else:
                break
        next_streak = (squeeze_len + 1) if bool(squeeze.iloc[-1]) else 0
        stop_atr_val = float(atr(frame, cfg.atr_period).iloc[-1])
        kc_atr_val = float(atr(frame, cfg.kc_window).iloc[-1])
        self._ind_cache[sym] = {
            "n": n,
            "ts": ts_last,
            "kc_mid": float(kc["mid"].iloc[-1]),
            "kc_atr": kc_atr_val,
            "stop_atr": stop_atr_val,
            "streak": next_streak,
        }
        return {
            "ok": True,
            "close": float(closes[-1]),
            "bb_upper": float(bb["upper"].iloc[-1]),
            "bb_mid": float(bb["mid"].iloc[-1]),
            "squeeze_len": squeeze_len,
            "atr": stop_atr_val,
            "trend_up": float(closes[-1]) > float(closes[-cfg.trend_window - 1]),
        }

    def _entry_signal(self, ind: dict) -> dict | None:
        if not ind.get("ok"):
            return None
        if ind["squeeze_len"] < self.cfg.min_squeeze_sessions:
            return None
        broke_up = ind["close"] > ind["bb_upper"]
        if not (broke_up and ind["trend_up"]):
            return None
        return {"atr": ind["atr"], "bb_mid": ind["bb_mid"]}

    def _manage(self, ctx, ind: dict) -> list[OrderIntent]:
        cfg = self.cfg
        out: list[OrderIntent] = []
        for sym, held in list(self._held.items()):
            data = ind.get(sym) or {}
            if not data.get("ok"):
                continue
            close = data["close"]
            held["bars"] += 1
            held["highest_close"] = max(held["highest_close"], close)

            trailing = held["highest_close"] - cfg.stop_atr_mult * held["atr"]
            held["stop"] = max(held["stop"], trailing)

            # spec: "Close back inside the squeeze -> exit at next open (squeeze failure)"
            failed_squeeze = close < data["bb_upper"]
            exit_now = close < held["stop"] or held["bars"] >= cfg.holding_days or failed_squeeze
            if exit_now:
                qty = abs(ctx.position(sym).quantity)
                if qty > 0:
                    if held["bars"] >= cfg.holding_days:
                        reason = "time exit"
                    elif failed_squeeze:
                        reason = "squeeze failure"
                    else:
                        reason = "stop"
                    product = ProductType.MARGIN if ctx.instrument(sym).is_deriv else ProductType.CNC
                    out.append(OrderIntent(sym, Side.SELL, qty, OrderType.MARKET,
                                           product=product, tag=f"s5-{sym}", reason=reason))
                self._held.pop(sym, None)
        return out
