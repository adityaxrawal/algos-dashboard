"""S5 — Volatility Squeeze Breakout on stock F&O names (long, optional futures short).

Spec: docs/02-strategies.md#strategy-s5--volatility-squeeze-breakout-on-stock-fo-names
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy as np

from ..backtest.indicators import atr, bollinger, keltner
from ..types import OrderIntent, OrderType, ProductType, Side
from .base import Strategy, deserialize_state_value, serialize_state_value
from .specs import STRATEGY_SPECS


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
    failure_band: str = "bb_mid"  # "bb_mid" (avoids bb_std expansion whipsaw) | "bb_upper"
    allow_short: bool = False
    cooldown_bars: int = 0
    event_days: set[date] = field(default_factory=set)
    ban_symbols: set[str] = field(default_factory=set)


class SqueezeBreakout(Strategy):
    name = "s5-squeeze"
    spec = STRATEGY_SPECS["s5-squeeze"]

    def __init__(self, symbols: list[str], config: SqueezeConfig | None = None) -> None:
        self.symbols = symbols
        self.cfg = config or SqueezeConfig()
        self._held: dict[str, dict] = {}
        self._ind_cache: dict[str, dict] = {}
        self._cooldown: dict[str, int] = {}

    def dump_state(self) -> dict:
        return {
            "held": serialize_state_value(self._held),
            "cooldown": dict(self._cooldown),
        }

    def load_state(self, data: dict) -> None:
        if isinstance(data.get("held"), dict):
            self._held = deserialize_state_value(data["held"])
        if isinstance(data.get("cooldown"), dict):
            self._cooldown = {str(k): int(v) for k, v in data["cooldown"].items()}

    def on_bar(self, ctx) -> list[OrderIntent]:
        intents: list[OrderIntent] = []

        # Decrement active cooldown counters once per bar
        for sym in list(self._cooldown):
            rem = self._cooldown[sym] - 1
            if rem <= 0:
                self._cooldown.pop(sym, None)
            else:
                self._cooldown[sym] = rem

        # Drop armed entries whose orders never filled, and anchor stops to fill price.
        for sym in list(self._held):
            held = self._held[sym]
            frame_sym = ctx.history.get(sym)
            has_bar = frame_sym is not None and not frame_sym.empty and frame_sym.index[-1] >= ctx.now
            if (
                not ctx.position(sym).is_open
                and not ctx.has_pending(sym)
                and held.get("entry_ts") is not None
                and ctx.now > held["entry_ts"]
                and has_bar
            ):
                self._held.pop(sym, None)
            elif ctx.position(sym).is_open and not held.get("anchored"):
                avg_px = float(ctx.position(sym).avg_price)
                if avg_px > 0:
                    held["entry_price"] = avg_px
                    is_long = held.get("side", "BUY") == "BUY"
                    if is_long:
                        held["highest_close"] = max(avg_px, float(ctx.last_prices.get(sym, avg_px)))
                        if "stop_dist" in held and "midline" in held:
                            anchored_stop = max(avg_px - held["stop_dist"], held["midline"])
                            held["stop"] = max(held["stop"], anchored_stop)
                    else:
                        held["lowest_close"] = min(avg_px, float(ctx.last_prices.get(sym, avg_px)))
                        if "stop_dist" in held and "midline" in held:
                            anchored_stop = min(avg_px + held["stop_dist"], held["midline"])
                            held["stop"] = min(held["stop"], anchored_stop)
                    held["anchored"] = True

        for sym in self.symbols:
            pos = ctx.position(sym)
            if pos.is_open and sym not in self._held and not ctx.has_pending(sym):
                intents.append(
                    OrderIntent(
                        sym,
                        Side.SELL if pos.quantity > 0 else Side.BUY,
                        abs(pos.quantity),
                        OrderType.MARKET,
                        product=pos.product,
                        tag=f"s5-{sym}-flatten",
                        reason="flatten unknown position",
                    )
                )

        ind = {sym: self._indicators(ctx, sym) for sym in self.symbols}
        intents += self._manage(ctx, ind)

        if ctx.now.date() in self.cfg.event_days:
            return intents

        for sym in self.symbols:
            if sym in self._held or len(self._held) >= self.cfg.max_positions:
                continue
            if sym in self.cfg.ban_symbols or self._cooldown.get(sym, 0) > 0:
                continue
            if sym not in ctx.last_prices:
                continue
            inst = ctx.instrument(sym)
            signal = self._entry_signal(ind[sym], allow_short=self.cfg.allow_short and inst.is_deriv)
            if signal is None:
                continue

            px = ctx.last_price(sym)
            if px <= 0:
                continue
            stop_dist = self.cfg.stop_atr_mult * signal["atr"]
            if not np.isfinite(stop_dist) or stop_dist <= 0:
                continue

            risk_budget = self.cfg.risk_per_trade_pct * ctx.equity
            qty = int(risk_budget / stop_dist)
            max_notional = (self.cfg.max_position_fraction * ctx.equity) / max(inst.margin_pct, 1e-6)
            qty = min(qty, int(max_notional / px))
            lot_step = max(inst.lot_size * max(self.cfg.lot_size, 1), 1)
            if lot_step > 1:
                lots = qty // lot_step
                if lots < 1:
                    if hasattr(ctx, "record_skip"):
                        ctx.record_skip("skipped_size")
                    continue
                qty = lots * lot_step
            if qty < 1:
                if hasattr(ctx, "record_skip"):
                    ctx.record_skip("skipped_size")
                continue

            side = signal["side"]
            midline = float(signal["bb_mid"])
            if side == Side.BUY:
                stop = max(px - stop_dist, midline)
                reason = "squeeze breakout"
                tag = f"s5-{sym}"
            else:
                stop = min(px + stop_dist, midline)
                reason = "squeeze breakdown short"
                tag = f"s5-{sym}-short"
            product = ProductType.MARGIN if inst.is_deriv else ProductType.CNC
            self._held[sym] = {
                "entry_price": px,
                "entry_ts": ctx.now,
                "side": side.value,
                "stop": stop,
                "stop_dist": stop_dist,
                "midline": midline,
                "highest_close": px,
                "lowest_close": px,
                "bars": 0,
                "atr": signal["atr"],
                "anchored": False,
            }
            intents.append(
                OrderIntent(sym, side, qty, OrderType.MARKET, product=product, tag=tag, reason=reason)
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

        ts_last = frame.index[-1]
        ts_prev = frame.index[-2]
        close_col = frame["close"]

        cache = self._ind_cache.get(sym)
        if cache is not None and cache["n"] == n - 1 and cache["ts"] == ts_prev:
            c_now = float(close_col.iloc[-1])
            c_prev = float(close_col.iloc[-2])
            h_now = float(frame["high"].iloc[-1])
            l_now = float(frame["low"].iloc[-1])
            tr_now = max(h_now - l_now, abs(h_now - c_prev), abs(l_now - c_prev))

            a_kc_ema = 2.0 / (cfg.kc_window + 1.0)
            a_kc_atr = 1.0 / cfg.kc_window
            a_stop = 1.0 / cfg.atr_period

            kc_mid = cache["kc_mid"] * (1.0 - a_kc_ema) + c_now * a_kc_ema
            kc_atr = cache["kc_atr"] * (1.0 - a_kc_atr) + tr_now * a_kc_atr
            stop_atr = cache["stop_atr"] * (1.0 - a_stop) + tr_now * a_stop

            win_c = close_col.iloc[-cfg.bb_window :].to_numpy(dtype=float)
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
            c_trend = float(close_col.iloc[-cfg.trend_window - 1])
            return {
                "ok": True,
                "close": c_now,
                "bb_upper": bb_upper,
                "bb_lower": bb_lower,
                "bb_mid": bb_mid,
                "squeeze_len": squeeze_len,
                "atr": stop_atr,
                "trend_up": c_now > c_trend,
                "trend_down": c_now < c_trend,
            }

        closes = close_col.to_numpy(dtype=float)
        bb = bollinger(frame["close"], cfg.bb_window, cfg.bb_std)
        kc = keltner(frame, cfg.kc_window, cfg.kc_mult)
        squeeze = (bb["upper"] < kc["upper"]) & (bb["lower"] > kc["lower"])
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
        c_now = float(closes[-1])
        c_trend = float(closes[-cfg.trend_window - 1])
        return {
            "ok": True,
            "close": c_now,
            "bb_upper": float(bb["upper"].iloc[-1]),
            "bb_lower": float(bb["lower"].iloc[-1]),
            "bb_mid": float(bb["mid"].iloc[-1]),
            "squeeze_len": squeeze_len,
            "atr": stop_atr_val,
            "trend_up": c_now > c_trend,
            "trend_down": c_now < c_trend,
        }

    def _entry_signal(self, ind: dict, *, allow_short: bool = False) -> dict | None:
        if not ind.get("ok"):
            return None
        if ind["squeeze_len"] < self.cfg.min_squeeze_sessions:
            return None
        if ind["close"] > ind["bb_upper"] and ind["trend_up"]:
            return {"side": Side.BUY, "atr": ind["atr"], "bb_mid": ind["bb_mid"]}
        if allow_short and ind["close"] < ind["bb_lower"] and ind.get("trend_down"):
            return {"side": Side.SELL, "atr": ind["atr"], "bb_mid": ind["bb_mid"]}
        return None

    def _manage(self, ctx, ind: dict) -> list[OrderIntent]:
        cfg = self.cfg
        out: list[OrderIntent] = []
        for sym, held in list(self._held.items()):
            pos = ctx.position(sym)
            if not pos.is_open or ctx.has_pending(sym):
                continue
            data = ind.get(sym) or {}
            if not data.get("ok"):
                continue
            close = data["close"]
            held["bars"] += 1
            is_long = held.get("side", "BUY") == "BUY"

            if is_long:
                held["highest_close"] = max(held.get("highest_close", close), close)
                trailing = held["highest_close"] - cfg.stop_atr_mult * held["atr"]
                held["stop"] = max(held["stop"], trailing)
                fail_lvl = data["bb_upper"] if cfg.failure_band == "bb_upper" else data["bb_mid"]
                failed_squeeze = close < fail_lvl
                stop_hit = close < held["stop"]
            else:
                held["lowest_close"] = min(held.get("lowest_close", close), close)
                trailing = held["lowest_close"] + cfg.stop_atr_mult * held["atr"]
                held["stop"] = min(held["stop"], trailing)
                fail_lvl = data["bb_lower"] if cfg.failure_band == "bb_upper" else data["bb_mid"]
                failed_squeeze = close > fail_lvl
                stop_hit = close > held["stop"]

            exit_now = stop_hit or held["bars"] >= cfg.holding_days or failed_squeeze
            if exit_now:
                qty = abs(pos.quantity)
                if qty > 0:
                    if held["bars"] >= cfg.holding_days:
                        reason = "time exit"
                    elif failed_squeeze:
                        reason = "squeeze failure"
                    else:
                        reason = "stop"
                    exit_side = Side.SELL if pos.quantity > 0 else Side.BUY
                    out.append(
                        OrderIntent(
                            sym,
                            exit_side,
                            qty,
                            OrderType.MARKET,
                            product=pos.product,
                            tag=pos.tag or f"s5-{sym}",
                            reason=reason,
                        )
                    )
                if cfg.cooldown_bars > 0:
                    self._cooldown[sym] = cfg.cooldown_bars
                self._held.pop(sym, None)
        return out
