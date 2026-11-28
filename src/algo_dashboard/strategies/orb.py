"""S1 — NIFTY/BANKNIFTY Opening Range Breakout (ORB-15).

Spec: docs/02-strategies.md#strategy-s1--niftybanknifty-opening-range-breakout-orb-15

Operates on intraday bars (1/5/15 min) of a single index symbol.
Vehicle at execution: ATM weekly option or the index future (1 lot).

Documented choices where the spec left room (see docs/02-strategies.md):
* Entry fires as a MARKET order on a confirmed close beyond the OR edge
  (the spec's "stop above OR high, triggered by close" reduces to this on
  close-based bars; a resting stop at the edge is its live equivalent).
* The trailing stop engages only after the 1.5R target has been touched
  (`target_hit`), and trails at `trail_r x OR width` (0.5 x OR width).
* Square-off fires at `square_off` (14:55) so the exit fills on the 15:00 bar
  of the same session instead of the next day's open.
* Volume confirmation compares against the same time-of-day slot across prior
  sessions (time-of-day neutral), falling back to the documented 20-bar
  average when there are fewer than 3 prior same-slot samples.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time

from ..types import OrderIntent, OrderType, ProductType, Side
from .base import (
    Strategy,
    current_session,
    deserialize_state_value,
    order_qty_from_context,
    prev_session,
    serialize_state_value,
)
from .specs import STRATEGY_SPECS


@dataclass
class ORBConfig:
    or_start: time = time(9, 15)
    or_end: time = time(9, 30)
    square_off: time = time(14, 55)  # before the final 15:00 bar (spec says 15:00 exit)
    volume_confirm_mult: float = 1.2
    volume_lookback: int = 20
    min_same_slot_samples: int = 3
    max_or_width_pct: float = 0.0055  # 0.55%
    min_or_width_pct: float = 0.0012  # 0.12%
    max_gap_pct: float = 0.012
    stop_cap_pct: float = 0.0035
    target_r: float = 1.5  # target = 1.5 x OR width from entry
    trail_r: float = 0.5   # after target: trail at 0.5 x OR width
    risk_per_trade_pct: float = 0.012
    lots: int = 1
    lot_size: int | None = None  # optional explicit qty override; None derives from ctx.instrument
    event_days: set = field(default_factory=set)
    ban_symbols: set[str] = field(default_factory=set)


class OpeningRangeBreakout(Strategy):
    name = "s1-orb"
    spec = STRATEGY_SPECS["s1-orb"]

    def __init__(self, symbol: str, config: ORBConfig | None = None) -> None:
        self.symbol = symbol
        self.cfg = config or ORBConfig()
        self._state: dict = {}
        self._slot_vol: dict[time, tuple[float, int]] = {}
        self._vol_cache_len: int = 0
        self._vol_cache_last_ts = None

    def dump_state(self) -> dict:
        return {"state": serialize_state_value(self._state)}

    def load_state(self, data: dict) -> None:
        raw = data.get("state")
        if isinstance(raw, dict):
            self._state = deserialize_state_value(raw)

    def on_bar(self, ctx) -> list[OrderIntent]:
        cfg = self.cfg
        frame = ctx.history_of(self.symbol)
        if len(frame) < cfg.volume_lookback + 5:
            return []
        ts = ctx.now
        day = ts.date()
        state = self._state

        # fresh session: flatten any lingering MIS position if yesterday's 15:00 bar was missing
        if state.get("day") != day:
            pos_prev = ctx.position(self.symbol)
            prev = prev_session(frame, ts)
            gap = None
            session_now = current_session(frame, ts)
            if len(prev) and len(session_now):
                open_px = float(session_now["open"].iloc[0])
                prev_close = float(prev["close"].iloc[-1])
                if prev_close > 0:
                    gap = (open_px - prev_close) / prev_close
            state.clear()
            state.update(day=day, gap=gap, or_high=None, or_low=None,
                         armed=False, armed_at=None, side=None, stop=None,
                         target=None, trail=None, target_hit=False)
            if pos_prev.is_open and not ctx.has_pending(self.symbol):
                return [OrderIntent(
                    self.symbol, Side.SELL if pos_prev.quantity > 0 else Side.BUY, abs(pos_prev.quantity),
                    OrderType.MARKET, product=ProductType.INTRADAY,
                    tag=f"s1-{day}-missed-eod", reason="missed-eod square-off",
                )]

        # --- mark the opening range (ignore pre-market bars before or_start) ---
        if ts.time() < cfg.or_start:
            return []
        if ts.time() < cfg.or_end:
            session = current_session(frame, ts)
            or_bars = session[(session.index.time >= cfg.or_start) & (session.index.time < cfg.or_end)]
            if len(or_bars):
                state["or_high"] = float(or_bars["high"].max())
                state["or_low"] = float(or_bars["low"].min())
            return []

        if state.get("or_high") is None or state.get("or_low") is None:
            return []

        # CR-05 / CRIT-03: the engine's position is the truth, except while a
        # broker order is still pending in flight (preserve armed state until settled).
        pos = ctx.position(self.symbol)
        pending = ctx.has_pending(self.symbol)
        if state.get("armed") and not pos.is_open and not pending and state.get("armed_at") is not None and ts > state["armed_at"]:
            prev_side = state.get("side")
            if prev_side in ("long", "short"):
                state[f"{prev_side}_done"] = False
            state.update(armed=False, side=None, stop=None, target=None, trail=None, target_hit=False)
        if pos.is_open:
            if pending:
                return []
            if state.get("side") is None:
                qty = abs(pos.quantity)
                return [OrderIntent(self.symbol, Side.SELL if pos.quantity > 0 else Side.BUY, qty,
                                    OrderType.MARKET, product=ProductType.INTRADAY,
                                    tag=f"s1-{day}-flatten", reason="flatten unknown position")]
            return self._manage(ctx, state, frame)
        if state.get("armed") or pending:
            return []  # entry order still in flight — never arm a second one

        or_high, or_low = state["or_high"], state["or_low"]
        or_width = or_high - or_low
        or_mid = (or_high + or_low) / 2.0
        ref = float(frame["close"].iloc[-1])
        # width vs the OR midpoint (constant for the session — no intrabar drift)
        width_pct = (or_width / or_mid) if or_mid > 0 else 0.0

        # --- filters ---
        if day in cfg.event_days or self.symbol in cfg.ban_symbols:
            return []
        if not (cfg.min_or_width_pct <= width_pct <= cfg.max_or_width_pct):
            return []
        if state.get("gap") is not None and abs(state["gap"]) > cfg.max_gap_pct:
            return []
        if ts.time() >= cfg.square_off:
            return []

        bar = frame.iloc[-1]
        if not self._volume_ok(frame, ts, cfg):
            return []

        close = float(bar["close"])
        qty = self._order_qty(ctx)
        is_option = (
            self.symbol in ctx.instruments
            and ctx.instrument(self.symbol).instrument_type.upper().startswith("OPT")
        )

        def _risk_ok(stop: float) -> bool:
            # spec: skip the trade if the stop distance implies more than
            # risk_per_trade_pct of capital
            risk_inr = abs(close - stop) * qty
            ok = risk_inr <= cfg.risk_per_trade_pct * ctx.equity
            if not ok and hasattr(ctx, "record_skip"):
                ctx.record_skip("skipped_size")
            return ok

        intents: list[OrderIntent] = []
        if close > or_high and not state.get("long_done"):
            stop = max(or_low, close - cfg.stop_cap_pct * ref)
            if _risk_ok(stop):
                target = close + cfg.target_r * or_width
                intents.append(
                    OrderIntent(self.symbol, Side.BUY, qty, OrderType.MARKET,
                                product=ProductType.INTRADAY,
                                tag=f"s1-{day}-long", reason="OR breakout up")
                )
                state.update(armed=True, armed_at=ts, side="long", stop=stop, target=target,
                             trail=stop, trail_dist=cfg.trail_r * or_width,
                             entry_ref=close, target_hit=False, long_done=True)
        elif close < or_low and not state.get("short_done"):
            if is_option:
                if hasattr(ctx, "record_skip"):
                    ctx.record_skip("skipped_option_short")
                return intents
            stop = min(or_high, close + cfg.stop_cap_pct * ref)
            if _risk_ok(stop):
                target = close - cfg.target_r * or_width
                intents.append(
                    OrderIntent(self.symbol, Side.SELL, qty, OrderType.MARKET,
                                product=ProductType.INTRADAY,
                                tag=f"s1-{day}-short", reason="OR breakout down")
                )
                state.update(armed=True, armed_at=ts, side="short", stop=stop, target=target,
                             trail=stop, trail_dist=cfg.trail_r * or_width,
                             entry_ref=close, target_hit=False, short_done=True)
        return intents

    def _volume_ok(self, frame, ts, cfg: ORBConfig) -> bool:
        bar_vol = float(frame["volume"].iloc[-1])
        if bar_vol <= 0:
            return False
        # Incremental O(1) same-slot volume cache (falls back to full scan if frame rebuilt)
        n = len(frame)
        if (
            self._vol_cache_len > 0
            and n > self._vol_cache_len
            and frame.index[self._vol_cache_len - 1] == self._vol_cache_last_ts
        ):
            # Advance cache incrementally over all newly closed bars [prev_len-1 .. n-2]
            start = self._vol_cache_len - 1
            times = frame.index[start : n - 1].time
            vols = frame["volume"].to_numpy(dtype=float)[start : n - 1]
            for t_val, v_val in zip(times, vols):
                s, cnt = self._slot_vol.get(t_val, (0.0, 0))
                self._slot_vol[t_val] = (s + float(v_val), cnt + 1)
            self._vol_cache_len = n
            self._vol_cache_last_ts = frame.index[-1]
        elif self._vol_cache_len != n or self._vol_cache_last_ts != frame.index[-1]:
            self._slot_vol.clear()
            if n > 1:
                times = frame.index[:-1].time
                vols = frame["volume"].to_numpy(dtype=float)[:-1]
                for t_val, v_val in zip(times, vols):
                    s, cnt = self._slot_vol.get(t_val, (0.0, 0))
                    self._slot_vol[t_val] = (s + float(v_val), cnt + 1)
            self._vol_cache_len = n
            self._vol_cache_last_ts = frame.index[-1]

        slot = ts.time()
        slot_sum, slot_cnt = self._slot_vol.get(slot, (0.0, 0))
        if slot_cnt >= cfg.min_same_slot_samples:
            avg_vol = slot_sum / slot_cnt
        else:
            prev_bars = frame.iloc[-1 - cfg.volume_lookback : -1]
            avg_vol = float(prev_bars["volume"].mean()) if len(prev_bars) else 0.0
        return avg_vol > 0 and bar_vol > cfg.volume_confirm_mult * avg_vol

    def _order_qty(self, ctx) -> int:
        return order_qty_from_context(ctx, self.symbol, self.cfg.lot_size, self.cfg.lots)

    def _manage(self, ctx, state: dict, frame) -> list[OrderIntent]:
        cfg = self.cfg
        ts = ctx.now
        close = float(frame["close"].iloc[-1])
        qty = abs(ctx.position(self.symbol).quantity) or self._order_qty(ctx)
        tag = f"s1-{state['day']}-{state['side']}"
        is_long = state["side"] == "long"

        hit_target = close >= state["target"] if is_long else close <= state["target"]
        if hit_target:
            state["target_hit"] = True

        if state.get("target_hit"):
            # ratchet the trailing stop behind the best price since target
            dist = state.get("trail_dist", cfg.trail_r * abs(state["target"] - state["entry_ref"]))
            if is_long:
                state["trail"] = max(state["trail"], close - dist)
                stop_hit = close <= state["trail"]
            else:
                state["trail"] = min(state["trail"], close + dist)
                stop_hit = close >= state["trail"]
        else:
            stop_hit = close <= state["stop"] if is_long else close >= state["stop"]

        end_of_day = ts.time() >= cfg.square_off
        if stop_hit or end_of_day:
            side = Side.SELL if is_long else Side.BUY
            reason = "time exit" if end_of_day and not stop_hit else "stop/target"
            state.update(armed=False, side=None)
            return [OrderIntent(self.symbol, side, qty, OrderType.MARKET,
                                product=ProductType.INTRADAY, tag=tag, reason=reason)]
        return []
