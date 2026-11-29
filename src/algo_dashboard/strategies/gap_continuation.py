"""S4 — BANKNIFTY Gap Continuation / Gap Fade.

Spec: docs/02-strategies.md#strategy-s4--banknifty-gap-continuation--gap-fade

Documented choices where the spec/audit left room (see docs/02-strategies.md):
* Trend is EMA(5) vs EMA(20) on DAILY closes of PRIOR sessions only (the spec
  says "5-day trend"; the old code measured 25m vs 100m of 5-minute noise and
  leaked today's open into the trend).
* Fade direction follows the HYPOTHESIS ("fade a gap that is *against* the
  5-day trend"): fade-long fires on a down-gap in an up-trend. The spec table
  row said "gap < -0.45% AND trend down", contradicting its own hypothesis;
  the doc has been corrected to match.
* After the target, 50% (rounded to lot multiples when >= 2 lots) exits and
  the remainder trails with a breakeven stop; 1-lot positions exit 100% at
  target.
* `gap_extreme` (fade stop reference) is the true post-gap swing extreme before
  the confirm time — capped at `stop_cap_pct` (0.6%) of close.
* `hold_overnight=True` carries ONLY profitable continuation trades (never fade
  or losing trades) for at most `max_overnight_sessions` (2) sessions using
  product MARGIN (NRML), with stop locked at breakeven.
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
    risk_sized_qty,
    scale_out_qty,
    serialize_state_value,
)
from .specs import STRATEGY_SPECS


@dataclass
class GapConfig:
    or_end: time = time(9, 30)
    fade_confirm: time = time(9, 45)
    square_off: time = time(15, 0)
    min_gap_pct: float = 0.0035
    min_fade_gap_pct: float = 0.0045
    stop_cap_pct: float = 0.006
    target_gap_mult: float = 1.5
    trend_fast: int = 5
    trend_slow: int = 20
    risk_per_trade_pct: float = 0.03
    lot_size: int | None = None  # optional explicit qty override; None derives from ctx.instrument
    hold_overnight: bool = False
    max_overnight_sessions: int = 2
    event_days: set = field(default_factory=set)  # dates to skip (budget, RBI, FOMC...)
    ban_symbols: set[str] = field(default_factory=set)


class GapContinuationFade(Strategy):
    name = "s4-gap"
    spec = STRATEGY_SPECS["s4-gap"]
    needs_daily_history = True

    def __init__(self, symbol: str, config: GapConfig | None = None) -> None:
        self.symbol = symbol
        self.cfg = config or GapConfig()
        self._state: dict = {}

    def dump_state(self) -> dict:
        return {"state": serialize_state_value(self._state)}

    def load_state(self, data: dict) -> None:
        raw = data.get("state")
        if isinstance(raw, dict):
            self._state = deserialize_state_value(raw)

    @property
    def _product(self) -> ProductType:
        # MIS positions cannot be held overnight — overnight trades need NRML
        return ProductType.MARGIN if self.cfg.hold_overnight else ProductType.INTRADAY

    def on_bar(self, ctx) -> list[OrderIntent]:
        cfg = self.cfg
        frame = ctx.history_of(self.symbol)
        daily_frame = ctx.daily_history.get(self.symbol) if hasattr(ctx, "daily_history") else None
        has_daily = daily_frame is not None and len(daily_frame) >= cfg.trend_slow + 1
        if frame.empty or (not has_daily and len(frame) < cfg.trend_slow + 5):
            return []
        ts = ctx.now
        day = ts.date()
        state = self._state

        if state.get("day") != day:
            # keep trade state alive across sessions ONLY for valid overnight continuation holds
            kept = {}
            pos = ctx.position(self.symbol)
            can_carry = (
                pos.is_open
                and state.get("side")
                and cfg.hold_overnight
                and state.get("is_continuation", False)
            )
            if can_carry:
                kept = {
                    k: state[k]
                    for k in ("side", "stop", "target", "entry", "half_done", "is_continuation", "entry_day")
                    if k in state
                }
                kept["sessions_held"] = state.get("sessions_held", 1) + 1
            plan = self._classify(frame, ts, daily_frame=daily_frame)
            state.clear()
            state.update(day=day, **plan)
            if kept:
                state.update(kept)
                state["fired"] = True  # no new entries while an overnight trade is open
            elif pos.is_open and not ctx.has_pending(self.symbol):
                return [OrderIntent(
                    self.symbol, Side.SELL if pos.quantity > 0 else Side.BUY, abs(pos.quantity),
                    OrderType.MARKET, product=self._product,
                    tag=f"s4-{day}-missed-eod", reason="missed-eod square-off",
                )]

        # CR-05 / CRIT-03: the engine's position is the truth, while pending
        # broker orders preserve armed state until fill/rejection reconciles.
        # `fired` remains True so a rejected entry does not re-arm on subsequent bars.
        pos = ctx.position(self.symbol)
        pending = ctx.has_pending(self.symbol)
        if state.get("armed") and not pos.is_open and not pending and state.get("armed_at") is not None and ts > state["armed_at"]:
            state.update(armed=False, side=None, stop=None, target=None, entry=None)
        if pos.is_open:
            if pending:
                return []
            if state.get("side") is None:
                qty = abs(pos.quantity)
                return [OrderIntent(self.symbol, Side.SELL if pos.quantity > 0 else Side.BUY, qty,
                                    OrderType.MARKET, product=self._product,
                                    tag=f"s4-{day}-flatten", reason="flatten unknown position")]
            return self._manage(ctx, state)
        if state.get("armed") or pending:
            return []  # entry order still in flight — never arm a second one

        if day in cfg.event_days or self.symbol in cfg.ban_symbols or state["plan"] is None:
            return []
        if ts.time() < cfg.or_end:
            session = current_session(frame, ts)
            if len(session):
                state["or_high"] = float(session["high"].max())
                state["or_low"] = float(session["low"].min())
                state["swing_high"] = float(session["high"].max())
                state["swing_low"] = float(session["low"].min())
            return []

        # keep tracking the post-gap swing for fade stop placement
        session = current_session(frame, ts)
        if len(session):
            state["swing_high"] = float(session["high"].max())
            state["swing_low"] = float(session["low"].min())

        if state.get("or_high") is None or state.get("or_low") is None or ts.time() >= cfg.square_off:
            return []

        bar = frame.iloc[-1]
        close = float(bar["close"])
        intents: list[OrderIntent] = []

        def _entry_qty(stop: float) -> int:
            # cap the stop risk at risk_per_trade_pct of equity; skip when not
            # even one lot fits the risk/margin budget
            sized = risk_sized_qty(ctx, self.symbol, close, stop, cfg.risk_per_trade_pct * ctx.equity,
                                   fixed_qty=cfg.lot_size)
            if sized <= 0 and hasattr(ctx, "record_skip"):
                ctx.record_skip("skipped_size")
            return sized

        is_option = (
            self.symbol in ctx.instruments
            and ctx.instrument(self.symbol).instrument_type.upper().startswith("OPT")
        )

        if state["plan"] == "continuation-long" and close > state["or_high"] and not state.get("fired"):
            stop = max(state["or_low"], close - cfg.stop_cap_pct * close)
            qty = _entry_qty(stop)
            if qty > 0:
                target = close + cfg.target_gap_mult * state["gap_size"]
                intents.append(OrderIntent(self.symbol, Side.BUY, qty, OrderType.MARKET,
                                           product=self._product, tag=f"s4-{day}-cont-long",
                                           reason="gap continuation long"))
                state.update(armed=True, armed_at=ts, side="long", stop=stop, target=target,
                             entry=close, entry_day=day, half_done=False, fired=True, is_continuation=True, sessions_held=1)

        elif state["plan"] == "continuation-short" and close < state["or_low"] and not state.get("fired"):
            if is_option:
                if hasattr(ctx, "record_skip"):
                    ctx.record_skip("skipped_option_short")
                return intents
            stop = min(state["or_high"], close + cfg.stop_cap_pct * close)
            qty = _entry_qty(stop)
            if qty > 0:
                target = close - cfg.target_gap_mult * state["gap_size"]
                intents.append(OrderIntent(self.symbol, Side.SELL, qty, OrderType.MARKET,
                                           product=self._product, tag=f"s4-{day}-cont-short",
                                           reason="gap continuation short"))
                state.update(armed=True, armed_at=ts, side="short", stop=stop, target=target,
                             entry=close, entry_day=day, half_done=False, fired=True, is_continuation=True, sessions_held=1)

        elif state["plan"] == "fade-long" and ts.time() >= cfg.fade_confirm and close > state["mid"] and not state.get("fired"):
            # Stop just beyond the post-gap swing low, capped at stop_cap_pct below close.
            stop = max(state["swing_low"] - 0.05, close * (1.0 - cfg.stop_cap_pct))
            qty = _entry_qty(stop)
            if qty > 0:
                intents.append(OrderIntent(self.symbol, Side.BUY, qty, OrderType.MARKET,
                                           product=self._product, tag=f"s4-{day}-fade-long",
                                           reason="gap fade long"))
                state.update(armed=True, armed_at=ts, side="long", stop=stop,
                             target=state["prev_close"], entry=close, entry_day=day, half_done=False,
                             fired=True, is_continuation=False, sessions_held=1)

        elif state["plan"] == "fade-short" and ts.time() >= cfg.fade_confirm and close < state["mid"] and not state.get("fired"):
            if is_option:
                if hasattr(ctx, "record_skip"):
                    ctx.record_skip("skipped_option_short")
                return intents
            stop = min(state["swing_high"] + 0.05, close * (1.0 + cfg.stop_cap_pct))
            qty = _entry_qty(stop)
            if qty > 0:
                intents.append(OrderIntent(self.symbol, Side.SELL, qty, OrderType.MARKET,
                                           product=self._product, tag=f"s4-{day}-fade-short",
                                           reason="gap fade short"))
                state.update(armed=True, armed_at=ts, side="short", stop=stop,
                             target=state["prev_close"], entry=close, entry_day=day, half_done=False,
                             fired=True, is_continuation=False, sessions_held=1)

        return intents

    def _order_qty(self, ctx) -> int:
        return order_qty_from_context(ctx, self.symbol, self.cfg.lot_size)

    def _manage(self, ctx, state: dict) -> list[OrderIntent]:
        cfg = self.cfg
        ts = ctx.now
        px = float(ctx.history_of(self.symbol)["close"].iloc[-1])
        pos = ctx.position(self.symbol)
        qty_total = abs(pos.quantity) or self._order_qty(ctx)
        lot = ctx.instrument(self.symbol).lot_size if self.symbol in ctx.instruments else (cfg.lot_size or 1)
        is_long = state["side"] == "long"
        exit_side = Side.SELL if is_long else Side.BUY
        tag = f"s4-{state.get('entry_day', state['day'])}-{state['side']}"

        hit_stop = px <= state["stop"] if is_long else px >= state["stop"]
        hit_target = px >= state["target"] if is_long else px <= state["target"]
        end = ts.time() >= cfg.square_off

        if end and not hit_stop:
            entry_px = pos.avg_price if pos.is_open and pos.avg_price > 0 else state.get("entry")
            pnl_positive = (
                entry_px is not None and ((px > entry_px) if is_long else (px < entry_px))
            )
            can_hold = (
                cfg.hold_overnight
                and state.get("is_continuation", False)
                and not hit_target
                and pnl_positive
                and state.get("sessions_held", 1) < cfg.max_overnight_sessions
            )
            if can_hold:
                state["stop"] = (
                    max(state["stop"], entry_px) if is_long else min(state["stop"], entry_px)
                )
                return []
            state.update(armed=False, side=None, half_done=False)
            return [OrderIntent(self.symbol, exit_side, qty_total, OrderType.MARKET,
                                product=self._product, tag=tag, reason="time exit")]

        # spec: "Then trail half" — half exits at target (when >= 2 lots), the rest trails to breakeven
        if hit_target and not state.get("half_done"):
            half = scale_out_qty(qty_total, lot)
            if half >= qty_total:
                state.update(armed=False, side=None, half_done=False)
                return [OrderIntent(self.symbol, exit_side, qty_total, OrderType.MARKET,
                                    product=self._product, tag=tag, reason="target")]
            state["half_done"] = True
            state["stop"] = state.get("entry", state["stop"])
            return [OrderIntent(self.symbol, exit_side, half, OrderType.MARKET,
                                product=self._product, tag=tag, reason="target")]

        if hit_stop:
            state.update(armed=False, side=None, half_done=False)
            return [OrderIntent(self.symbol, exit_side, qty_total, OrderType.MARKET,
                                product=self._product, tag=tag, reason="stop")]
        return []

    def _classify(self, frame, ts, daily_frame=None) -> dict:
        cfg = self.cfg
        session = current_session(frame, ts)
        base = {"plan": None, "or_high": None, "or_low": None,
                "swing_high": None, "swing_low": None,
                "armed": False, "armed_at": None, "fired": False}
        if not len(session):
            return base
        open_px = float(session["open"].iloc[0])
        prev = prev_session(frame, ts)
        prior_daily = None
        if daily_frame is not None and not daily_frame.empty:
            prior_daily = daily_frame[daily_frame.index.date < ts.date()]["close"].dropna()

        if len(prev):
            prev_close = float(prev["close"].iloc[-1])
        elif prior_daily is not None and len(prior_daily):
            prev_close = float(prior_daily.iloc[-1])
        else:
            return base
        if prev_close <= 0:
            return base
        gap_pct = (open_px - prev_close) / prev_close

        if prior_daily is not None and len(prior_daily) >= cfg.trend_slow + 1:
            trend_up = self._trend_up_from_daily(prior_daily, cfg)
        elif len(prev):
            trend_up = self._trend_up(prev, cfg)
        else:
            trend_up = None
        if trend_up is None:
            return base
        mid = (open_px + prev_close) / 2.0

        # fade direction follows the HYPOTHESIS: fade a gap against the trend
        plan = None
        if gap_pct >= cfg.min_gap_pct and trend_up:
            plan = "continuation-long"
        elif gap_pct <= -cfg.min_gap_pct and not trend_up:
            plan = "continuation-short"
        elif gap_pct <= -cfg.min_fade_gap_pct and trend_up:
            plan = "fade-long"
        elif gap_pct >= cfg.min_fade_gap_pct and not trend_up:
            plan = "fade-short"

        return {
            **base,
            "plan": plan,
            "gap_size": abs(open_px - prev_close),
            "gap_pct": gap_pct,
            "mid": mid,
            "prev_close": prev_close,
            "swing_high": open_px,
            "swing_low": open_px,
        }

    @staticmethod
    def _trend_up(prev_frame, cfg: GapConfig) -> bool | None:
        """EMA(5) > EMA(20) on daily closes of prior sessions only (None during warmup)."""
        daily = prev_frame["close"].resample("1D").last().dropna()
        return GapContinuationFade._trend_up_from_daily(daily, cfg)

    @staticmethod
    def _trend_up_from_daily(daily, cfg: GapConfig) -> bool | None:
        if len(daily) < cfg.trend_slow + 1:
            return None
        ema_fast = daily.ewm(span=cfg.trend_fast, adjust=False).mean()
        ema_slow = daily.ewm(span=cfg.trend_slow, adjust=False).mean()
        return float(ema_fast.iloc[-1]) > float(ema_slow.iloc[-1])
