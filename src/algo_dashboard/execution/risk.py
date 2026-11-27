"""Risk gates that run before any order reaches a broker.

The RiskManager is the last line of defence: max loss per day, max concurrent
positions, max notional, entry window, and a kill switch that must be flipped
manually. Keep it dumb and strict — strategies should never talk their way past it.

Order classification is structural, not textual: an order is *risk-reducing*
when its side moves an existing position toward zero (or flips it). Risk-reducing
orders always pass — daily loss halts, the kill switch, entry windows, and
notional caps must never trap an open position.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time

import pandas as pd

from ..types import OrderIntent

logger = logging.getLogger(__name__)

Clock = Callable[[], object]


@dataclass
class RiskLimits:
    max_loss_per_day_inr: float = 6_000.0        # hard stop for the day
    max_positions: int = 3
    max_notional_per_trade: float = 250_000.0
    max_order_qty: int = 2_000
    entry_start: time = time(9, 20)
    entry_end: time = time(14, 45)               # no new intraday entries after this
    square_off: time = time(15, 0)
    allow_overnight: bool = False                # CNC/MARGIN only when True


@dataclass
class RiskManager:
    limits: RiskLimits = field(default_factory=RiskLimits)
    daily_pnl: float = 0.0
    daily_pnl_date: date = field(default_factory=date.today)
    kill_switch: bool = False
    clock: Clock | None = None  # injectable for tests; defaults to wall clock

    def approve(
        self,
        intent: OrderIntent,
        cash: float,
        equity: float,
        positions: dict,
        ref_price: float = 0.0,
        lot_size: int = 1,
        now: datetime | pd.Timestamp | None = None,
    ) -> str | None:
        """Return None to approve, or a reason string to reject.

        `ref_price` is the best known market price for the symbol; MARKET orders
        need it for the notional cap (limit/stop prices are used when present).
        `now` overrides the wall clock (used by BacktestEngine with simulated bar time).
        """
        self._roll_day(now)

        if intent.quantity <= 0:
            return "non-positive quantity"

        pos = positions.get(intent.symbol) if positions else None
        held = int(getattr(pos, "quantity", 0) or 0) if pos is not None else 0
        signed = intent.quantity * intent.side.sign
        reduces = held != 0 and (held * signed < 0)

        # Pure risk-reducing orders (stops, targets, square-offs where qty <= |held|)
        # must always pass: halting them traps open positions in the market.
        if reduces and intent.quantity <= abs(held):
            if lot_size > 1 and intent.quantity % lot_size != 0 and intent.quantity != abs(held):
                return f"quantity {intent.quantity} not a multiple of lot_size {lot_size}"
            return None

        # For reversals (reduces and qty > |held|), entry gates govern the new
        # opposite-side exposure `open_qty`; for fresh entries/scale-ins, all qty.
        open_qty = (intent.quantity - abs(held)) if reduces else intent.quantity

        # --- entry / risk-increasing orders ---------------------------------
        if self.kill_switch:
            return "kill switch engaged"
        if self.daily_pnl <= -abs(self.limits.max_loss_per_day_inr):
            return f"daily loss limit hit ({self.daily_pnl:.0f})"
        if lot_size > 1 and open_qty % lot_size != 0:
            return f"quantity {open_qty} not a multiple of lot_size {lot_size}"
        if open_qty > self.limits.max_order_qty:
            return f"quantity {open_qty} > max {self.limits.max_order_qty}"

        open_count = sum(1 for p in positions.values() if getattr(p, "is_open", False))
        opening_new = intent.symbol not in positions or not getattr(positions.get(intent.symbol), "is_open", False)
        if opening_new and open_count >= self.limits.max_positions:
            return f"max positions {self.limits.max_positions} reached"

        # MARKET orders carry no price: use ref_price, reject if unknown so the
        # notional cap can never be silently bypassed.
        price = intent.limit_price or intent.stop_price or ref_price or 0.0
        if price <= 0:
            return "cannot verify notional: no reference price for order"
        est_notional = open_qty * price
        if est_notional > self.limits.max_notional_per_trade:
            return f"notional {est_notional:.0f} > cap {self.limits.max_notional_per_trade:.0f}"

        now_window_ok = self.limits.entry_start <= self._now(now) < self.limits.entry_end
        if intent.product.value == "INTRADAY" and not now_window_ok:
            return "outside entry window"

        if intent.product.value != "INTRADAY" and not self.limits.allow_overnight:
            return "overnight positions disabled"

        return None

    @staticmethod
    def _is_risk_reducing(intent: OrderIntent, positions: dict) -> bool:
        """True only when the order strictly reduces or flattens an existing position."""
        pos = positions.get(intent.symbol) if positions else None
        held = int(getattr(pos, "quantity", 0) or 0) if pos is not None else 0
        if held == 0:
            return False
        signed = intent.quantity * intent.side.sign
        return held * signed < 0 and intent.quantity <= abs(held)

    def record_fill_pnl(self, pnl_inr: float, now: datetime | pd.Timestamp | None = None) -> None:
        self._roll_day(now)
        self.daily_pnl += pnl_inr

    def square_off_due(self, now: datetime | pd.Timestamp | None = None) -> bool:
        return self._now(now) >= self.limits.square_off

    def engage_kill_switch(self) -> None:
        self.kill_switch = True
        logger.warning("KILL SWITCH ENGAGED — no further orders will pass")

    def _roll_day(self, now: datetime | pd.Timestamp | None = None) -> None:
        today = self._now_date(now)
        if today != self.daily_pnl_date:
            self.daily_pnl = 0.0
            self.daily_pnl_date = today

    def _now(self, now: datetime | pd.Timestamp | None = None) -> time:
        return self._wall(now).time()

    def _now_date(self, now: datetime | pd.Timestamp | None = None) -> date:
        return self._wall(now).date()

    def _wall(self, now: datetime | pd.Timestamp | None = None) -> datetime:
        ts = now if now is not None else (self.clock() if self.clock else datetime.now())
        if isinstance(ts, pd.Timestamp):
            return ts.to_pydatetime()
        return ts
