"""S3 — Cross-Sectional Short-Horizon Momentum Basket (equities / futures).

Spec: docs/02-strategies.md#strategy-s3--cross-sectional-short-horizon-momentum-basket-cash-equities

Documented choices where the spec/audit left room:
* Non-redundant factor triplet: `rank(ret_20d)`, `rank(ret_20d/vol)`, and volume ratio.
* Rebalance triggers on the first bar of a new ISO week (holiday-proof).
* `capital_fraction` is enforced against existing holdings + new orders.
* `allow_short=True` only opens short legs on derivatives (`FUTSTK`, `FUTIDX` with
  `MARGIN`), never cash `CNC` delivery.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from ..backtest.indicators import atr
from ..types import OrderIntent, OrderType, ProductType, Side
from .base import Strategy, deserialize_state_value, serialize_state_value
from .specs import STRATEGY_SPECS


@dataclass
class MomentumConfig:
    momentum_window: int = 20
    vol_window: int = 20
    volume_short: int = 5
    volume_long: int = 20
    top_n: int = 5
    holding_days: int = 5
    stop_atr_mult: float = 2.0
    stop_pct_cap: float = 0.06
    atr_period: int = 14
    max_positions: int = 5
    capital_fraction: float = 0.80      # deploy at most 80% of capital (incl. held)
    per_name_fraction: float = 0.18     # target per-name allocation (budget-capped)
    risk_off_ma: int = 50               # if benchmark < MA, halve size
    benchmark: str = ""                 # e.g. "NIFTY"; empty disables
    min_price: float = 50.0
    exit_rank_floor: int = 40           # spec: exit when out of the top-40 score
    risk_per_trade_pct: float = 0.03    # cap single-trade stop risk to 3% of equity (0 disables)
    allow_short: bool = False
    event_days: set[date] = field(default_factory=set)
    ban_symbols: set[str] = field(default_factory=set)


class MomentumBasket(Strategy):
    name = "s3-momentum"
    spec = STRATEGY_SPECS["s3-momentum"]

    def __init__(self, symbols: list[str], config: MomentumConfig | None = None) -> None:
        self.symbols = symbols
        self.cfg = config or MomentumConfig()
        self._held: dict[str, dict] = {}
        self._last_rebalance: pd.Timestamp | None = None
        self._last_scores: dict[str, float] = {}

    def dump_state(self) -> dict:
        return {
            "held": serialize_state_value(self._held),
            "last_rebalance": serialize_state_value(self._last_rebalance),
            "last_scores": dict(self._last_scores),
        }

    def load_state(self, data: dict) -> None:
        if isinstance(data.get("held"), dict):
            self._held = deserialize_state_value(data["held"])
        if data.get("last_rebalance") is not None:
            self._last_rebalance = deserialize_state_value(data["last_rebalance"])
        if isinstance(data.get("last_scores"), dict):
            self._last_scores = dict(data["last_scores"])

    @staticmethod
    def _product_for(ctx, sym: str) -> ProductType:
        inst = ctx.instrument(sym)
        return ProductType.MARGIN if inst.is_deriv else ProductType.CNC

    def on_bar(self, ctx) -> list[OrderIntent]:
        cfg = self.cfg
        ts = ctx.now
        intents: list[OrderIntent] = []

        # Drop armed entries whose orders never filled, and anchor stops to fill price.
        for sym in list(self._held):
            held = self._held[sym]
            frame_sym = ctx.history.get(sym)
            has_bar = frame_sym is not None and not frame_sym.empty and frame_sym.index[-1] >= ts
            if (
                not ctx.position(sym).is_open
                and not ctx.has_pending(sym)
                and held.get("entry_ts") is not None
                and ts > held["entry_ts"]
                and has_bar
            ):
                self._held.pop(sym, None)
            elif ctx.position(sym).is_open and not held.get("anchored"):
                avg_px = float(ctx.position(sym).avg_price)
                if avg_px > 0 and "stop_pct" in held:
                    held["entry_price"] = avg_px
                    if held.get("side", "BUY") == "BUY":
                        held["stop"] = max(held["stop"], avg_px * (1.0 - held["stop_pct"]))
                    else:
                        held["stop"] = min(held["stop"], avg_px * (1.0 + held["stop_pct"]))
                    held["anchored"] = True

        # Flatten unmanaged orphan positions.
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
                        tag=f"s3-{sym}-flatten",
                        reason="flatten unknown position",
                    )
                )

        intents += self._stop_exits(ctx)

        iso_week = (ts.isocalendar()[0], ts.isocalendar()[1])
        last_week = None
        if self._last_rebalance is not None:
            last_week = (self._last_rebalance.isocalendar()[0], self._last_rebalance.isocalendar()[1])

        if iso_week == last_week:
            need_keep = any(
                ctx.position(sym).is_open
                and not ctx.has_pending(sym)
                and held.get("bars", 0) + 1 >= cfg.holding_days
                for sym, held in self._held.items()
            )
            keep_set: set[str] | None = None
            if need_keep:
                scores_now = self._score_universe(ctx)
                keep_long = [
                    s for s, _ in scores_now if s in ctx.last_prices and ctx.last_price(s) >= cfg.min_price
                ][: cfg.top_n]
                keep_short: list[str] = []
                if cfg.allow_short:
                    keep_short = [
                        s
                        for s, _ in reversed(scores_now)
                        if s not in keep_long
                        and s in ctx.last_prices
                        and ctx.last_price(s) >= cfg.min_price
                        and ctx.instrument(s).is_deriv
                    ][: cfg.top_n]
                keep_set = set(keep_long + keep_short)
            intents += self._time_exits(ctx, keep_symbols=keep_set)
            return intents

        scores = self._score_universe(ctx)
        if not scores:
            intents += self._time_exits(ctx)
            return intents
        self._last_rebalance = ts
        self._last_scores = dict(scores)

        intents += self._rank_exits(ctx, scores)

        eligible_top = [
            s for s, _ in scores
            if s in ctx.last_prices and ctx.last_price(s) >= cfg.min_price
        ][: cfg.top_n]

        eligible_bottom: list[str] = []
        if cfg.allow_short:
            top_set = set(eligible_top)
            eligible_bottom = [
                s
                for s, _ in reversed(scores)
                if s not in top_set
                and s in ctx.last_prices
                and ctx.last_price(s) >= cfg.min_price
                and ctx.instrument(s).is_deriv
            ][: cfg.top_n]

        intents += self._time_exits(ctx, keep_symbols=set(eligible_top + eligible_bottom))

        if ts.date() in cfg.event_days:
            return intents

        benchmark_soft = False
        if cfg.benchmark:
            bench = None
            if hasattr(ctx, "benchmark_history") and cfg.benchmark in ctx.benchmark_history:
                bench = ctx.benchmark_history[cfg.benchmark].iloc[-(cfg.risk_off_ma + 1) :]
            elif cfg.benchmark in ctx.history:
                bench = ctx.history_of(cfg.benchmark, cfg.risk_off_ma + 1)
            if bench is not None and len(bench) >= cfg.risk_off_ma:
                benchmark_soft = float(bench["close"].iloc[-1]) < float(
                    bench["close"].rolling(cfg.risk_off_ma).mean().iloc[-1]
                )

        slots = max(0, cfg.max_positions - len(self._held))
        candidates: list[tuple[str, Side]] = [
            (s, Side.BUY) for s in eligible_top if s not in self._held and s not in cfg.ban_symbols
        ]
        if cfg.allow_short:
            candidates += [
                (s, Side.SELL) for s in eligible_bottom if s not in self._held and s not in cfg.ban_symbols
            ]
        picks = candidates[:slots]
        if not picks:
            return intents

        equity = ctx.equity
        size_frac = cfg.per_name_fraction * (0.5 if benchmark_soft else 1.0)
        held_notional = sum(
            abs(ctx.position(s).quantity) * ctx.last_price(s) * ctx.instrument(s).margin_pct
            for s in self._held
            if s in ctx.last_prices
        )
        remaining_budget = max(0.0, equity * cfg.capital_fraction - held_notional)

        for sym, side in picks:
            inst = ctx.instrument(sym)
            if side == Side.SELL and not inst.is_deriv:
                continue  # never short cash CNC equity in swing strategy
            px = ctx.last_price(sym)
            if px <= 0:
                continue
            atr_val = self._atr(ctx, sym)
            if not np.isfinite(atr_val) or atr_val <= 0:
                continue
            stop_pct = min(cfg.stop_atr_mult * atr_val / px, cfg.stop_pct_cap)
            per_unit_cash = px * max(inst.margin_pct, 1e-6)
            notional_cash = min(equity * size_frac, remaining_budget)
            raw_qty = int(notional_cash / per_unit_cash)
            if cfg.risk_per_trade_pct > 0 and stop_pct > 0:
                risk_qty = int((cfg.risk_per_trade_pct * equity) / (px * stop_pct))
                raw_qty = min(raw_qty, risk_qty)
            step = max(inst.lot_size, 1)
            qty = (raw_qty // step) * step if step > 1 else raw_qty
            if qty <= 0:
                if hasattr(ctx, "record_skip"):
                    ctx.record_skip("skipped_size")
                continue
            remaining_budget -= qty * per_unit_cash
            stop_px = px * (1 - stop_pct) if side == Side.BUY else px * (1 + stop_pct)
            product = self._product_for(ctx, sym)
            tag_suffix = "-short" if side == Side.SELL else ""
            self._held[sym] = {
                "entry_ts": ts,
                "entry_price": px,
                "stop_pct": stop_pct,
                "stop": stop_px,
                "bars": 0,
                "anchored": False,
                "side": side.value,
            }
            intents.append(
                OrderIntent(
                    sym,
                    side,
                    qty,
                    OrderType.MARKET,
                    product=product,
                    tag=f"s3-{sym}{tag_suffix}",
                    reason="momentum short entry" if side == Side.SELL else "momentum entry",
                )
            )
        return intents

    # ---- exits ------------------------------------------------------------

    def _time_exits(self, ctx, keep_symbols: set[str] | None = None) -> list[OrderIntent]:
        out: list[OrderIntent] = []
        keep = keep_symbols or set()
        for sym, held in list(self._held.items()):
            pos = ctx.position(sym)
            if not pos.is_open or ctx.has_pending(sym):
                continue
            held["bars"] = held.get("bars", 0) + 1
            if held["bars"] >= self.cfg.holding_days:
                if sym in keep:
                    held["bars"] = 0
                    px = ctx.last_price(sym) if sym in ctx.last_prices else held.get("entry_price", 0.0)
                    atr_val = self._atr(ctx, sym)
                    if px > 0 and np.isfinite(atr_val) and atr_val > 0:
                        stop_pct = min(self.cfg.stop_atr_mult * atr_val / px, self.cfg.stop_pct_cap)
                        if held.get("side", "BUY") == "BUY":
                            held["stop"] = max(held["stop"], px * (1 - stop_pct))
                        else:
                            held["stop"] = min(held["stop"], px * (1 + stop_pct))
                    continue
                qty = abs(pos.quantity)
                if qty > 0:
                    exit_side = Side.SELL if pos.quantity > 0 else Side.BUY
                    out.append(
                        OrderIntent(
                            sym,
                            exit_side,
                            qty,
                            OrderType.MARKET,
                            product=pos.product,
                            tag=pos.tag or f"s3-{sym}",
                            reason="time exit",
                        )
                    )
                self._held.pop(sym, None)
        return out

    def _stop_exits(self, ctx) -> list[OrderIntent]:
        out: list[OrderIntent] = []
        for sym, held in list(self._held.items()):
            pos = ctx.position(sym)
            if not pos.is_open or ctx.has_pending(sym) or sym not in ctx.last_prices:
                continue
            px = ctx.last_price(sym)
            stop = held["stop"]
            is_long = held.get("side", "BUY") == "BUY"
            hit = (px <= stop) if is_long else (px >= stop)
            if np.isfinite(stop) and hit:
                qty = abs(pos.quantity)
                if qty > 0:
                    exit_side = Side.SELL if pos.quantity > 0 else Side.BUY
                    out.append(
                        OrderIntent(
                            sym,
                            exit_side,
                            qty,
                            OrderType.MARKET,
                            product=pos.product,
                            tag=pos.tag or f"s3-{sym}",
                            reason="stop",
                        )
                    )
                self._held.pop(sym, None)
        return out

    def _rank_exits(self, ctx, scores: list[tuple[str, float]]) -> list[OrderIntent]:
        """Spec: exit when a long falls out of top-`exit_rank_floor` (or short out of bottom)."""
        out: list[OrderIntent] = []
        n = len(scores)
        rank_pos = {sym: i + 1 for i, (sym, _) in enumerate(scores)}
        rev_pos = {sym: n - i for i, (sym, _) in enumerate(scores)}
        for sym in list(self._held):
            pos = ctx.position(sym)
            if not pos.is_open or ctx.has_pending(sym):
                continue
            side = self._held[sym].get("side", "BUY")
            pos_rank = rank_pos.get(sym, 10**9) if side == "BUY" else rev_pos.get(sym, 10**9)
            if pos_rank > self.cfg.exit_rank_floor:
                qty = abs(pos.quantity)
                if qty > 0:
                    exit_side = Side.SELL if pos.quantity > 0 else Side.BUY
                    out.append(
                        OrderIntent(
                            sym,
                            exit_side,
                            qty,
                            OrderType.MARKET,
                            product=pos.product,
                            tag=pos.tag or f"s3-{sym}",
                            reason="rank exit",
                        )
                    )
                self._held.pop(sym, None)
        return out

    # ---- scoring ----------------------------------------------------------

    def _score_universe(self, ctx) -> list[tuple[str, float]]:
        cfg = self.cfg
        rets: dict[str, float] = {}
        volnorm: dict[str, float] = {}
        volrat: dict[str, float] = {}
        for sym in self.symbols:
            if cfg.benchmark and sym == cfg.benchmark:
                continue
            frame = ctx.history_of(sym)
            if len(frame) < cfg.momentum_window + 5:
                continue
            tail_len = max(cfg.momentum_window + 1, cfg.vol_window + 1)
            c_arr = frame["close"].iloc[-tail_len:].to_numpy(dtype=float)
            base = float(c_arr[-cfg.momentum_window - 1])
            if base <= 0:
                continue
            ret20 = float(c_arr[-1] / base - 1.0)
            ret_tail = c_arr[-(cfg.vol_window + 1) :]
            if len(ret_tail) >= 2 and np.all(np.isfinite(ret_tail)) and np.all(ret_tail[:-1] != 0.0):
                rets_arr = (ret_tail[1:] - ret_tail[:-1]) / ret_tail[:-1]
                vol = float(np.std(rets_arr[-cfg.vol_window :], ddof=1)) if len(rets_arr) > 1 else float("nan")
            else:
                ret_series = frame["close"].pct_change().dropna().iloc[-cfg.vol_window :]
                vol = float(ret_series.std()) if len(ret_series) > 1 else float("nan")
            if not np.isfinite(vol) or vol <= 0:
                continue
            v_arr = frame["volume"].iloc[-cfg.volume_long :].to_numpy(dtype=float)
            vr = float(v_arr[-cfg.volume_short :].mean() / max(float(v_arr.mean()), 1.0))
            rets[sym] = ret20
            volnorm[sym] = ret20 / vol
            volrat[sym] = vr

        ranked_ret = _rank_pct(rets)
        ranked_vol = _rank_pct(volnorm)
        ranked_vr = _rank_pct(volrat)
        scored = [
            (sym, 0.5 * ranked_ret[sym] + 0.2 * ranked_vol[sym] + 0.3 * ranked_vr[sym])
            for sym in rets
        ]
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored

    def _atr(self, ctx, sym: str) -> float:
        frame = ctx.history_of(sym, self.cfg.atr_period + 2)
        if len(frame) < 3:
            return float("nan")
        return float(atr(frame, self.cfg.atr_period).iloc[-1])


def _rank_pct(values: dict[str, float]) -> dict[str, float]:
    """Consistent percentile ranks in [0, 1] using average rank for ties."""
    n = len(values)
    if n == 0:
        return {}
    if n == 1:
        return {k: 1.0 for k in values}
    ordered = sorted(values.items(), key=lambda kv: kv[1])
    out: dict[str, float] = {}
    i = 0
    while i < n:
        j = i + 1
        while j < n and ordered[j][1] == ordered[i][1]:
            j += 1
        avg_rank = (i + j - 1) / 2.0 / (n - 1)
        for k in range(i, j):
            out[ordered[k][0]] = avg_rank
        i = j
    return out
