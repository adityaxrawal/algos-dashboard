"""ORBStrategy — Strategy-interface adapter wiring the pure ORB modules together.

One instance manages up to two independent logical symbols (NIFTY / BANKNIFTY).
Signals (OR, breakouts, filters) run on the UNDERLYING series; orders transact
on the routed tradable symbol — the underlying itself (futures vehicle) or a
modelled ATM option series (options vehicle: long signals -> CE, short -> PE).

The shared engine remains the source of truth for positions/cash; this class
owns ORB semantics only (see `lifecycle.TradeState`). No look-ahead: every
decision uses history up to and including the just-closed `ctx.now` bar.
"""

from __future__ import annotations

import pandas as pd

from ..backtest.indicators import atr as atr_series
from ..strategies.base import (
    Strategy,
    current_session,
    deserialize_state_value,
    prev_session,
    serialize_state_value,
)
from ..types import OrderIntent, OrderType, ProductType, Side
from . import exits as exits_mod
from . import risk as risk_mod
from . import signals as signals_mod
from .config import ORBConfig
from .lifecycle import TradeState
from .opening_range import mark_range
from .sizing import per_unit_risk, scale_out_qty, size_position
from .spec import ORB_SPEC


def _as_time(value, default):
    if isinstance(value, str):
        h, m = value.strip().split(":")[:2]
        from datetime import time

        return time(int(h), int(m))
    return value if value is not None else default


def build_orb_config(params: dict, event_days: set) -> ORBConfig:
    """Build an ORBConfig from scenario params (coercing time strings)."""
    fields = {f for f in ORBConfig.__dataclass_fields__}
    cfg_params = {}
    for k, v in (params or {}).items():
        if k not in fields:
            continue
        if k in ("or_start", "or_end", "square_off", "derisk_time"):
            v = _as_time(v, getattr(ORBConfig, k))
        cfg_params[k] = v
    cfg_params["event_days"] = set(event_days or ())
    cfg = ORBConfig(**cfg_params)
    cfg.validate()
    return cfg


class ORBStrategy(Strategy):
    name = "s1-orb"
    spec = ORB_SPEC

    def __init__(
        self,
        symbols: list[str],
        config: ORBConfig | None = None,
        *,
        routes: dict[str, tuple[str, str]] | None = None,
        roll_dates: dict[str, set] | None = None,
    ) -> None:
        if not symbols:
            raise ValueError("ORBStrategy requires at least one symbol")
        self.symbols = list(symbols)
        self.cfg = config or ORBConfig()
        self.cfg.validate()
        # underlying -> (long_tradable_symbol, short_tradable_symbol)
        self.routes = dict(routes or {s: (s, s) for s in self.symbols})
        self.roll_dates: dict[str, set] = {s: set(v) for s, v in (roll_dates or {}).items()}
        self._states: dict[str, TradeState] = {s: TradeState() for s in self.symbols}
        self._vol = {s: signals_mod.SlotVolumeBaseline(self.cfg) for s in self.symbols}

    # ---- persistence -------------------------------------------------------

    def dump_state(self) -> dict:
        return {
            "states": {s: serialize_state_value(st.to_dict()) for s, st in self._states.items()},
        }

    def load_state(self, data: dict) -> None:
        for s, raw in (data or {}).get("states", {}).items():
            if s in self._states and isinstance(raw, dict):
                self._states[s] = TradeState.from_dict(deserialize_state_value(raw))

    # ---- main loop ----------------------------------------------------------

    def on_bar(self, ctx) -> list[OrderIntent]:
        intents: list[OrderIntent] = []
        for sym in self.symbols:
            intents.extend(self._on_bar_symbol(ctx, sym))
        return intents

    def _tradable(self, sym: str) -> tuple[str, str]:
        return self.routes.get(sym, (sym, sym))

    def _trail_distance(self, ctx, sym: str) -> float | None:
        """B3: absolute ATR-scaled trail distance in underlying points.

        Returns None (= approved OR-width trail) when trail_mode != "atr"
        or during ATR warmup (falls back rather than skipping the trade).
        """
        cfg = self.cfg
        if cfg.trail_mode != "atr":
            return None
        frame = ctx.history_of(sym)
        if len(frame) <= cfg.trail_atr_period:
            return None
        a = float(atr_series(frame, cfg.trail_atr_period).iloc[-1])
        return cfg.trail_atr_k * a if a > 0 else None

    def _open_position(self, ctx, sym: str):
        long_sym, short_sym = self._tradable(sym)
        for route in (long_sym, short_sym):
            pos = ctx.position(route)
            if pos.is_open:
                return route, pos
        return None, None

    def _on_bar_symbol(self, ctx, sym: str) -> list[OrderIntent]:
        cfg = self.cfg
        state = self._states[sym]
        frame = ctx.history_of(sym)
        ts = ctx.now
        day = ts.date()
        long_sym, short_sym = self._tradable(sym)

        # ---- session roll ---------------------------------------------------
        if state.day != day:
            prev = prev_session(frame, ts)
            session_now = current_session(frame, ts)
            gap = None
            if len(prev) and len(session_now):
                open_px = float(session_now["open"].iloc[0])
                prev_close = float(prev["close"].iloc[-1])
                if prev_close > 0:
                    gap = (open_px - prev_close) / prev_close
            if state.side is not None:
                # intraday-only: an open trade across a session roll means the
                # EOD exit was missed (data gap) — the engine force-flattens it;
                # clear local management state so we never manage a stale trade.
                state.close()
            state.roll_session(day, gap, day in self.roll_dates.get(sym, ()))

        # ---- opening range --------------------------------------------------
        if ts.time() < cfg.or_end:
            state.mark_range(mark_range(current_session(frame, ts), cfg.or_start, cfg.or_end))
            return []
        rng = state.rng
        if rng is None:
            state.mark_range(mark_range(current_session(frame, ts), cfg.or_start, cfg.or_end))
            rng = state.rng
        if rng is None:
            return []

        bar = frame.iloc[-1]
        close = float(bar["close"])
        pending = ctx.has_pending(long_sym) or ctx.has_pending(short_sym)

        # ---- open trade: manage --------------------------------------------
        route, pos = self._open_position(ctx, sym)
        if pos is not None:
            if pending:
                return []
            if state.side is None:
                # safety: position exists but local state is gone (e.g. a rejected
                # exit attempt) — flatten rather than manage blind.
                return [OrderIntent(
                    route, Side.SELL if pos.quantity > 0 else Side.BUY, abs(pos.quantity),
                    OrderType.MARKET, product=pos.product,
                    tag=f"orb-{sym}-{day}-flatten", reason="flatten unknown position",
                )]
            return self._manage(ctx, sym, state, frame, route, pos)

        # ---- armed entry in flight -----------------------------------------
        if state.armed or pending:
            settled_unfilled = (
                state.armed
                and not pending
                and state.meta.get("armed_at") is not None
                and ts > pd.Timestamp(state.meta["armed_at"])
            )
            if settled_unfilled:
                if cfg.entry_mode == "stop":
                    # resting stop: an untriggered order expires and is
                    # re-placed immediately below (no bar of downtime, no
                    # re-cross lock)
                    state.disarm()
                else:
                    # order settled without a position (rejected / expired)
                    state.on_entry_rejected()
                    return []
            else:
                return []

        # ---- fresh entry evaluation ----------------------------------------
        if sym in cfg.ban_symbols:
            ctx.record_skip("skipped_ban")
            return []
        state.note_recross(close, rng)

        if cfg.entry_mode == "stop":
            return self._rest_stop_entries(ctx, sym, state, rng)

        baseline = self._vol[sym].baseline(frame, ts.time())
        outcome = signals_mod.evaluate_entry(
            close=close,
            bar_volume=float(bar["volume"]),
            baseline_volume=baseline,
            rng=rng,
            now=ts,
            session_bars=current_session(frame, ts),
            day=day,
            gap=state.gap,
            roll_day=state.roll_day,
            cfg=cfg,
            long_need_recross=state.long_need_recross,
            short_need_recross=state.short_need_recross,
        )
        if outcome is None:
            return []
        if isinstance(outcome, signals_mod.Skip):
            ctx.record_skip(outcome.reason)
            return []

        side = outcome.side
        decision = risk_mod.entry_allowed(
            state, side,
            open_positions_total=sum(1 for p in ctx.positions.values() if p.is_open),
        )
        if not decision.allowed:
            ctx.record_skip(decision.reason)
            return []
        return self._arm(ctx, sym, state, rng, side, close)

    # ---- entry ---------------------------------------------------------------

    def _rest_stop_entries(self, ctx, sym: str, state: TradeState, rng) -> list[OrderIntent]:
        """entry_mode="stop": one resting STOP_MARKET per eligible side at the
        OR edge + tick buffer, re-placed each bar within the entry window until
        triggered (the shared engine fills it at the touch, gap-aware).

        Pre-filters (blackout / window / gap / width) gate placement; the
        volume and VWAP confirmations are close-mode-only — a resting stop
        cannot be vetted by the trigger bar's volume before it fills.
        """
        cfg = self.cfg
        gate = signals_mod.pre_filters(
            now=ctx.now, day=state.day, gap=state.gap, roll_day=state.roll_day,
            rng=rng, cfg=cfg,
        )
        if gate is not None:
            ctx.record_skip(gate.reason)
            return []
        intents: list[OrderIntent] = []
        for side in ("long", "short"):
            if state.armed or state.side is not None:
                break
            decision = risk_mod.entry_allowed(
                state, side,
                open_positions_total=sum(1 for p in ctx.positions.values() if p.is_open),
            )
            if not decision.allowed:
                if decision.reason != "skipped_daily_limit":
                    ctx.record_skip(decision.reason)
                continue
            intent = self._rest_stop_intent(ctx, sym, state, rng, side)
            if intent is not None:
                intents.append(intent)
                break   # one in-flight order at a time per symbol
        return intents

    def _rest_stop_intent(self, ctx, sym: str, state: TradeState, rng, side: str) -> OrderIntent | None:
        cfg = self.cfg
        long_sym, short_sym = self._tradable(sym)
        route = long_sym if side == "long" else short_sym
        tick = max(float(ctx.instrument(route).tick_size or 0.05), 0.01)
        offset = cfg.stop_entry_buffer_ticks * tick
        level = (rng.high + offset) if side == "long" else (rng.low - offset)
        stop = exits_mod.initial_stop(side, rng.high, rng.low)
        risk_inr = risk_mod.risk_budget_inr(ctx.equity, cfg.risk_per_trade_pct)

        price, per_unit = self._entry_risk(ctx, sym, route, side, level, stop)
        if per_unit <= 0:
            ctx.record_skip("skipped_size")
            return None
        sizing = size_position(
            equity=ctx.equity,
            risk_per_trade_pct=cfg.risk_per_trade_pct,
            price=price,
            per_unit_risk_inr=per_unit,
            lot_size=ctx.instrument(route).lot_size,
            cash=ctx.cash,
            margin_rate=ctx.instrument(route).margin_pct,
        )
        if sizing.quantity <= 0:
            ctx.record_skip("skipped_size")
            return None

        state.arm(side, stop=stop, or_width=rng.width, mark_done=False,
                  trail_distance=self._trail_distance(ctx, sym))
        state.meta = {
            "armed_at": ctx.now.isoformat(),
            "or_high": rng.high,
            "or_low": rng.low,
            "or_width": rng.width,
            "entry_signal_close": level,
            "initial_stop": stop,
            "risk_inr": risk_inr,
            "per_unit_risk": per_unit,
            "entry_mode": "stop",
            "trail_mode": cfg.trail_mode,
        }
        is_option_route = route != sym
        side_enum = Side.BUY if (side == "long" or is_option_route) else Side.SELL
        trigger = self._stop_trigger_price(ctx, sym, route, side, level, cfg.option_iv)
        return OrderIntent(
            route, side_enum, sizing.quantity, OrderType.STOP_MARKET,
            stop_price=trigger,
            product=ProductType.INTRADAY,
            tag=f"orb-{sym}-{state.day}-{side}",
            reason=f"OR resting stop {side}",
            meta=self._entry_meta(state),
        )

    @staticmethod
    def _stop_trigger_price(ctx, sym: str, route: str, side: str, level: float, iv: float) -> float:
        """STOP_MARKET trigger in the ROUTE's price units.

        Futures: the underlying level itself. Options: the modelled premium at
        that underlying level (premium rises as the underlying moves toward the
        trigger in both directions since both legs are bought).
        """
        if route == sym:
            return float(level)
        from ..backtest.options_model import (
            atm_strike,
            bs_price,
            next_expiry_date,
            strike_step_for,
        )

        hist = ctx.history_of(route)
        strike = int(hist["strike"].iloc[-1]) if "strike" in hist.columns and len(hist) else atm_strike(level, step=strike_step_for(sym))
        opt_type = "CE" if side == "long" else "PE"
        exp = next_expiry_date(ctx.now.date(), sym)
        dte = max((exp - ctx.now.date()).days, 0) + 0.25
        t_yr = max(dte / 365.25, 1.0 / (365.25 * 24.0))
        prem = bs_price(float(level), float(strike), t_yr, 0.065, iv, opt_type)
        return max(round(prem, 2), 0.05)

    def _arm(self, ctx, sym: str, state: TradeState, rng, side: str, close: float) -> list[OrderIntent]:
        cfg = self.cfg
        long_sym, short_sym = self._tradable(sym)
        route = long_sym if side == "long" else short_sym
        stop = exits_mod.initial_stop(side, rng.high, rng.low)
        risk_inr = risk_mod.risk_budget_inr(ctx.equity, cfg.risk_per_trade_pct)

        price, per_unit = self._entry_risk(ctx, sym, route, side, close, stop)
        if per_unit <= 0:
            ctx.record_skip("skipped_size")
            state.on_entry_rejected()
            return []
        sizing = size_position(
            equity=ctx.equity,
            risk_per_trade_pct=cfg.risk_per_trade_pct,
            price=price,
            per_unit_risk_inr=per_unit,
            lot_size=ctx.instrument(route).lot_size,
            cash=ctx.cash,
            margin_rate=ctx.instrument(route).margin_pct,
        )
        if sizing.quantity <= 0:
            ctx.record_skip("skipped_size")
            state.on_entry_rejected()
            return []

        trail_distance = self._trail_distance(ctx, sym)
        state.arm(side, stop=stop, or_width=rng.width, trail_distance=trail_distance)
        state.meta = {
            "armed_at": ctx.now.isoformat(),
            "or_high": rng.high,
            "or_low": rng.low,
            "or_width": rng.width,
            "entry_signal_close": close,
            "initial_stop": stop,
            "risk_inr": risk_inr,
            "per_unit_risk": per_unit,
            "entry_mode": cfg.entry_mode,
            "trail_mode": cfg.trail_mode,
            "trail_distance": trail_distance,
        }
        # Futures trade both directions on the underlying; the options vehicle
        # BUYS the routed leg (CE for longs, PE for shorts) — never sells options.
        is_option_route = route != sym
        side_enum = Side.BUY if (side == "long" or is_option_route) else Side.SELL
        return [OrderIntent(
            route, side_enum, sizing.quantity, OrderType.MARKET,
            product=ProductType.INTRADAY,
            tag=f"orb-{sym}-{state.day}-{side}",
            reason=f"OR breakout {side}",
            meta=self._entry_meta(state),
        )]

    def _entry_risk(self, ctx, sym: str, route: str, side: str, close: float, stop: float):
        """(fill price basis, per-unit risk incl. buffer) for the routed vehicle.

        Futures: risk = underlying stop distance (+ buffer). Options: risk is in
        premium space — entry premium minus the modelled premium at the stop.
        """
        cfg = self.cfg
        long_sym, short_sym = self._tradable(sym)
        if route == sym:
            return close, per_unit_risk(close, stop, side, cfg.sizing_buffer_bps)
        # options vehicle: premium-space risk
        from ..backtest.options_model import bs_price, next_expiry_date, strike_step_for
        from ..backtest.options_model import atm_strike

        hist = ctx.history_of(route)
        entry_premium = float(hist["close"].iloc[-1]) if len(hist) else 0.0
        if entry_premium <= 0:
            return 0.0, 0.0
        strike = int(hist["strike"].iloc[-1]) if "strike" in hist.columns else atm_strike(close, step=strike_step_for(sym))
        opt_type = "CE" if side == "long" else "PE"
        exp = next_expiry_date(ctx.now.date(), sym)
        dte = max((exp - ctx.now.date()).days, 0) + 0.25
        t_yr = max(dte / 365.25, 1.0 / (365.25 * 24.0))
        stop_premium = bs_price(float(stop), float(strike), t_yr, 0.065, cfg.option_iv, opt_type)
        per_unit = max(entry_premium - stop_premium, 0.05) + 2.0 * cfg.sizing_buffer_bps / 10_000.0 * entry_premium
        return entry_premium, per_unit

    # ---- management -----------------------------------------------------------

    def _manage(self, ctx, sym: str, state: TradeState, frame, route: str, pos) -> list[OrderIntent]:
        cfg = self.cfg
        ts = ctx.now
        bar = frame.iloc[-1]
        high, low = float(bar["high"]), float(bar["low"])
        is_option_route = route != sym

        # Anchor R math to the fill. Futures anchor to the actual fill price;
        # the options vehicle anchors to the underlying's fill-bar OPEN — all
        # management (stops, breakeven, trail) is denominated in UNDERLYING
        # points so the stop model is vehicle-independent.
        fill_bar = state.entry_ref is None
        if state.entry_ref is None:
            if is_option_route:
                state.anchor(float(bar["open"]))
            elif float(pos.avg_price) > 0:
                state.anchor(float(pos.avg_price))
        state.mark_filled()   # daily-limit marking at fill (idempotent)
        if cfg.entry_bar_stop_grace and fill_bar and state.entry_ref is not None:
            # B6: the fill bar does not participate in exit evaluation or
            # ratchets — no same-bar fill->stop churn, no fill-bar BE lock.
            return []

        # Conservative intrabar ordering: the exit check uses the stop from
        # BEFORE this bar's ratchets (a bar that both lifts the trail and gaps
        # through the old stop is a stop hit at the old level, not a trail hit).
        decision = state.evaluate_exit(high, low, ts.time(), cfg)
        if decision is not None:
            qty = abs(pos.quantity)
            side_enum = Side.SELL if pos.quantity > 0 else Side.BUY
            meta = self._entry_meta(state)
            meta.update({
                "final_stop": float(state.stop) if state.stop is not None else 0.0,
                "be_engaged": bool(state.be_engaged),
                "exit_reason": decision.reason,
            })
            intent = OrderIntent(
                route, side_enum, qty, OrderType.MARKET,
                product=ProductType.INTRADAY,
                tag=f"orb-{sym}-{state.day}-{state.side}",
                reason=decision.reason,
                meta=meta,
            )
            state.close()
            return [intent]

        # B5: partial scale-out — bank a lot-floored fraction at
        # +scale_out_trigger_r; the remainder keeps riding the existing
        # stop/trail (the engine books the reduce as its own row under the
        # same round-turn tag). Stop-first ordering above already won any
        # same-bar stop conflict.
        if cfg.scale_out_enabled and not state.scaled_out and state.entry_ref is not None \
                and state.init_risk and state.init_risk > 0:
            if state.side == "long":
                trigger = state.entry_ref + cfg.scale_out_trigger_r * state.init_risk
                reached = high >= trigger
            else:
                trigger = state.entry_ref - cfg.scale_out_trigger_r * state.init_risk
                reached = low <= trigger
            if reached:
                state.scaled_out = True
                qty = scale_out_qty(abs(pos.quantity), ctx.instrument(route).lot_size,
                                    cfg.scale_out_fraction)
                state.update_management(high, low, cfg)
                if qty > 0:
                    meta = self._entry_meta(state)
                    meta["scale_out"] = True
                    return [OrderIntent(
                        route,
                        Side.SELL if pos.quantity > 0 else Side.BUY,
                        qty, OrderType.MARKET,
                        product=ProductType.INTRADAY,
                        tag=f"orb-{sym}-{state.day}-{state.side}",
                        reason="scale-out",
                        meta=meta,
                    )]
                return []

        state.update_management(high, low, cfg)
        return []

    @staticmethod
    def _entry_meta(state: TradeState) -> dict:
        m = dict(state.meta)
        m.pop("armed_at", None)
        return {
            "side": state.side or "",
            "entry_ref": float(state.entry_ref) if state.entry_ref is not None else 0.0,
            "init_risk": float(state.init_risk) if state.init_risk is not None else 0.0,
            "stop": float(state.stop) if state.stop is not None else 0.0,
            **{k: v for k, v in m.items() if isinstance(v, (int, float, bool, str))},
        }
