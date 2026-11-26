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
* After the target, half the position exits and the remainder trails with a
  breakeven stop (spec: "Then trail half").
* `gap_extreme` (fade stop reference) is the true post-gap swing extreme before
  the confirm time — not just the opening print.
* `hold_overnight=True` keeps the trade state across sessions and trades with
  product MARGIN (NRML), since intraday (MIS) positions cannot be held
  overnight. RiskManager still gates overnight entries on `allow_overnight`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time

from ..types import OrderIntent, OrderType, ProductType, Side
from .base import Strategy, current_session, prev_session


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
    risk_per_trade_pct: float = 0.012
    lot_size: int = 35
    hold_overnight: bool = False
    event_days: set = field(default_factory=set)  # dates to skip (budget, RBI, FOMC...)


class GapContinuationFade(Strategy):
    name = "s4-gap"

    def __init__(self, symbol: str, config: GapConfig | None = None) -> None:
        self.symbol = symbol
        self.cfg = config or GapConfig()
        self._state: dict = {}

    @property
    def _product(self) -> ProductType:
        # MIS positions cannot be held overnight — overnight trades need NRML
        return ProductType.MARGIN if self.cfg.hold_overnight else ProductType.INTRADAY

    def on_bar(self, ctx) -> list[OrderIntent]:
        cfg = self.cfg
        frame = ctx.history_of(self.symbol)
        if len(frame) < cfg.trend_slow + 5:
            return []
        ts = ctx.now
        day = ts.date()
        state = self._state

        if state.get("day") != day:
            # keep trade state alive across sessions when holding overnight
            kept = {}
            pos = ctx.position(self.symbol)
            if pos.is_open and state.get("side"):
                kept = {k: state[k] for k in ("side", "stop", "target", "entry", "half_done", "half_qty")
                        if k in state}
            plan = self._classify(frame, ts)
            state.clear()
            state.update(day=day, **plan)
            if kept:
                state.update(kept)
                state["fired"] = True  # no new entries while an overnight trade is open

        # CR-05: the engine's position is the truth — never route an exit from
        # our own (possibly unfilled) entry intent.
        pos = ctx.position(self.symbol)
        if state.get("armed") and not pos.is_open and state.get("armed_at") is not None and ts > state["armed_at"]:
            state.update(armed=False, side=None, stop=None, target=None, entry=None)
        if pos.is_open:
            if state.get("side") is None:
                qty = abs(pos.quantity)
                return [OrderIntent(self.symbol, Side.SELL if pos.quantity > 0 else Side.BUY, qty,
                                    OrderType.MARKET, product=self._product,
                                    tag=f"s4-{day}-flatten", reason="flatten unknown position")]
            return self._manage(ctx, state)
        if state.get("armed"):
            return []  # entry order still in flight — never arm a second one

        if day in cfg.event_days or state["plan"] is None:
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
        qty = cfg.lot_size
        intents: list[OrderIntent] = []

        def _risk_ok(stop: float) -> bool:
            risk_inr = abs(close - stop) * qty
            return risk_inr <= cfg.risk_per_trade_pct * ctx.equity

        if state["plan"] == "continuation-long" and close > state["or_high"] and not state.get("fired"):
            stop = max(state["or_low"], close - cfg.stop_cap_pct * close)
            if _risk_ok(stop):
                target = close + cfg.target_gap_mult * state["gap_size"]
                intents.append(OrderIntent(self.symbol, Side.BUY, qty, OrderType.STOP_MARKET, stop_price=close,
                                           product=self._product, tag=f"s4-{day}-cont-long",
                                           reason="gap continuation long"))
                state.update(armed=True, armed_at=ts, side="long", stop=stop, target=target,
                             entry=close, half_done=False, fired=True)

        elif state["plan"] == "continuation-short" and close < state["or_low"] and not state.get("fired"):
            stop = min(state["or_high"], close + cfg.stop_cap_pct * close)
            if _risk_ok(stop):
                target = close - cfg.target_gap_mult * state["gap_size"]
                intents.append(OrderIntent(self.symbol, Side.SELL, qty, OrderType.STOP_MARKET, stop_price=close,
                                           product=self._product, tag=f"s4-{day}-cont-short",
                                           reason="gap continuation short"))
                state.update(armed=True, armed_at=ts, side="short", stop=stop, target=target,
                             entry=close, half_done=False, fired=True)

        elif state["plan"] == "fade-long" and ts.time() >= cfg.fade_confirm and close > state["mid"] and not state.get("fired"):
            stop = state["swing_low"] - cfg.stop_cap_pct * close  # true post-gap extreme
            if _risk_ok(stop):
                intents.append(OrderIntent(self.symbol, Side.BUY, qty, OrderType.MARKET,
                                           product=self._product, tag=f"s4-{day}-fade-long",
                                           reason="gap fade long"))
                state.update(armed=True, armed_at=ts, side="long", stop=stop,
                             target=state["prev_close"], entry=close, half_done=False, fired=True)

        elif state["plan"] == "fade-short" and ts.time() >= cfg.fade_confirm and close < state["mid"] and not state.get("fired"):
            stop = state["swing_high"] + cfg.stop_cap_pct * close
            if _risk_ok(stop):
                intents.append(OrderIntent(self.symbol, Side.SELL, qty, OrderType.MARKET,
                                           product=self._product, tag=f"s4-{day}-fade-short",
                                           reason="gap fade short"))
                state.update(armed=True, armed_at=ts, side="short", stop=stop,
                             target=state["prev_close"], entry=close, half_done=False, fired=True)

        return intents

    def _manage(self, ctx, state: dict) -> list[OrderIntent]:
        cfg = self.cfg
        ts = ctx.now
        px = float(ctx.history_of(self.symbol)["close"].iloc[-1])
        pos = ctx.position(self.symbol)
        qty_total = abs(pos.quantity) or cfg.lot_size
        is_long = state["side"] == "long"
        tag = f"s4-{state['day']}-{state['side']}"
        intents: list[OrderIntent] = []

        hit_stop = px <= state["stop"] if is_long else px >= state["stop"]
        hit_target = px >= state["target"] if is_long else px <= state["target"]
        end = ts.time() >= cfg.square_off

        # spec: "Then trail half" — half exits at target, the rest trails to breakeven
        if hit_target and not state.get("half_done"):
            half = max(qty_total // 2, 1)
            intents.append(OrderIntent(self.symbol, Side.SELL if is_long else Side.BUY, half,
                                       OrderType.MARKET, product=self._product, tag=tag, reason="target"))
            state["half_done"] = True
            state["half_qty"] = half
            # trail the remainder with a breakeven stop
            state["stop"] = state.get("entry", state["stop"])
            return intents

        remaining = qty_total - state.get("half_qty", 0) if state.get("half_done") else qty_total
        if remaining <= 0:
            remaining = qty_total

        if hit_stop or end:
            if end and not hit_stop and not hit_target and cfg.hold_overnight:
                # keep the trade across sessions; lock the stop at breakeven
                if state.get("entry") is not None:
                    state["stop"] = state["entry"] if not state.get("half_done") else state["stop"]
                return []
            side = Side.SELL if is_long else Side.BUY
            reason = "stop" if hit_stop else "time exit"
            state.update(armed=False, side=None)
            intents.append(OrderIntent(self.symbol, side, remaining, OrderType.MARKET,
                                       product=self._product, tag=tag, reason=reason))
        return intents

    def _classify(self, frame, ts) -> dict:
        cfg = self.cfg
        session = current_session(frame, ts)
        base = {"plan": None, "or_high": None, "or_low": None,
                "swing_high": None, "swing_low": None,
                "armed": False, "armed_at": None, "fired": False}
        if not len(session):
            return base
        open_px = float(session["open"].iloc[0])
        prev = prev_session(frame, ts)
        if not len(prev):
            return base
        prev_close = float(prev["close"].iloc[-1])
        if prev_close <= 0:
            return base
        gap_pct = (open_px - prev_close) / prev_close

        trend_up = self._trend_up(prev, cfg)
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
    def _trend_up(prev_frame, cfg: GapConfig) -> bool:
        """EMA(5) > EMA(20) on daily closes of prior sessions only."""
        daily = prev_frame["close"].resample("1D").last().dropna()
        if len(daily) < cfg.trend_slow + 1:
            return False
        ema_fast = daily.ewm(span=cfg.trend_fast, adjust=False).mean()
        ema_slow = daily.ewm(span=cfg.trend_slow, adjust=False).mean()
        return float(ema_fast.iloc[-1]) > float(ema_slow.iloc[-1])
