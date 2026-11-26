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
    lot_size: int = 1  # in instrument units (multiplied by instrument lot size)


class SqueezeBreakout(Strategy):
    name = "s5-squeeze"

    def __init__(self, symbols: list[str], config: SqueezeConfig | None = None) -> None:
        self.symbols = symbols
        self.cfg = config or SqueezeConfig()
        self._held: dict[str, dict] = {}

    def on_bar(self, ctx) -> list[OrderIntent]:
        intents: list[OrderIntent] = []
        # CR-05: drop armed entries whose orders never filled — the engine's
        # position is the source of truth, not our own intents.
        for sym in list(self._held):
            held = self._held[sym]
            if not ctx.position(sym).is_open and held.get("entry_ts") is not None and ctx.now > held["entry_ts"]:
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
            inst = ctx.instrument(sym)
            stop_dist = self.cfg.stop_atr_mult * signal["atr"]
            if not np.isfinite(stop_dist) or stop_dist <= 0:
                continue
            # risk-based sizing: risk budget / per-unit stop distance
            risk_budget = self.cfg.risk_per_trade_pct * ctx.equity
            qty = int(risk_budget / stop_dist)
            if inst.lot_size > 1:
                lots = qty // inst.lot_size
                if lots < 1:
                    continue  # one lot alone would breach the risk budget
                qty = lots * inst.lot_size
            if qty < 1:
                continue

            stop = px - stop_dist
            midline = float(signal["bb_mid"])
            stop = max(stop, midline)  # spec: initial stop floor at the squeeze midline
            self._held[sym] = {
                "entry_price": px,
                "entry_ts": ctx.now,
                "stop": stop,
                "highest_close": px,
                "bars": 0,
                "atr": signal["atr"],
            }
            intents.append(
                OrderIntent(sym, Side.BUY, qty, OrderType.MARKET, product=ProductType.CNC,
                            tag=f"s5-{sym}", reason="squeeze breakout")
            )
        return intents

    # ---- indicators (computed once per symbol per bar) --------------------

    def _indicators(self, ctx, sym: str) -> dict:
        cfg = self.cfg
        frame = ctx.history_of(sym)
        empty = {"ok": False, "squeeze_len": 0, "atr": float("nan")}
        need = max(cfg.bb_window, cfg.kc_window, cfg.trend_window) + cfg.min_squeeze_sessions + 2
        if len(frame) < need:
            return empty
        bb = bollinger(frame["close"], cfg.bb_window, cfg.bb_std)
        kc = keltner(frame, cfg.kc_window, cfg.kc_mult)
        squeeze = (bb["upper"] < kc["upper"]) & (bb["lower"] > kc["lower"])
        squeeze_len = 0
        for flag in squeeze.iloc[::-1]:
            if bool(flag):
                squeeze_len += 1
            else:
                break
        return {
            "ok": True,
            "close": float(frame["close"].iloc[-1]),
            "bb_upper": float(bb["upper"].iloc[-1]),
            "bb_mid": float(bb["mid"].iloc[-1]),
            "squeeze_len": squeeze_len,
            "atr": float(atr(frame, cfg.atr_period).iloc[-1]),
            "trend_up": float(frame["close"].iloc[-1]) > float(frame["close"].iloc[-cfg.trend_window - 1]),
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
                    out.append(OrderIntent(sym, Side.SELL, qty, OrderType.MARKET,
                                           product=ProductType.CNC, tag=f"s5-{sym}", reason=reason))
                self._held.pop(sym, None)
        return out
