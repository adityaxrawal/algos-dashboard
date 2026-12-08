"""Risk gates that run before any order reaches a broker.

The RiskManager is the last line of defence: daily & weekly loss limits, max concurrent
positions, Phase-1 live caps, OPS rate caps, consecutive-reject breaker,
F&O ban list, physical-settlement guard, entry windows, and a kill switch that must be
flipped manually. Keep it dumb and strict — risk-reducing exits always pass.
"""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal

import pandas as pd

from ..clock import RealClock
from ..types import Instrument, OrderIntent, ProductType

logger = logging.getLogger(__name__)

Clock = Callable[[], object]


@dataclass
class RiskLimits:
    max_loss_per_day_inr: float = 30_000.0       # hard 3% daily stop (on ₹10L capital)
    max_loss_per_week_inr: float = 100_000.0     # hard 10% ISO-week stop (on ₹10L capital)
    max_loss_per_trade_inr: float = 30_000.0     # 3% per-trade risk check when stop known
    max_positions: int = 3
    entry_start: time = time(9, 20)
    entry_end: time = time(14, 45)               # no new intraday entries after this
    square_off: time = time(15, 0)
    equity_square_off: time = time(15, 0)
    fno_square_off: time = time(15, 10)
    allow_overnight: bool = False                # CNC/MARGIN only when True
    allow_short_options: bool = False            # opening a short CE/PE; only a deployment's F&O block (allow_shorts) turns it on
    max_orders_per_min: int = 8                  # strictly under SEBI 10 OPS threshold
    max_orders_per_day: int = 100
    max_consecutive_rejects: int = 3
    stock_fno_entry_cutoff_days: int = 4         # Q4 physical-settlement entry guard
    stock_fno_exit_before_days: int = 1          # force close by E-1 15:00 IST
    stock_fno_exit_time: time = time(15, 0)
    phase1_live_max_lots: int | None = None      # e.g. 1 lot for Phase-1 live
    phase1_live_max_eq_notional: float | None = None  # e.g. 50_000 for Phase-1 live
    max_loss_per_structure_inr: float = 0.0      # QS-RISK-05: an F&O leg group's max loss at expiry; 0 = no cap


@dataclass
class RiskManager:
    limits: RiskLimits = field(default_factory=RiskLimits)
    daily_pnl: float | Decimal = 0.0
    daily_pnl_date: date = field(default_factory=lambda: RealClock().today_ist())
    weekly_pnl: float | Decimal = 0.0
    weekly_iso: tuple[int, int] = field(default_factory=lambda: RealClock().today_ist().isocalendar()[:2])
    kill_switch: bool = False
    clock: Clock | None = None  # injectable for tests; defaults to wall clock
    ban_symbols: set[str] = field(default_factory=set)
    # per-date F&O ban lookup (e.g. FnOBanList.load_for_date) — consulted for derivatives
    ban_loader: Callable[[date], set[str]] | None = None
    # M26.4: day -> {symbol: "EXCH LIST stage"} of the exchange surveillance lists (services.margins.surveillance_on);
    # a new entry in a listed stock (or a derivative on one) is refused with SURVEILLANCE_LIST; exits always pass
    surveillance_loader: Callable[[date], dict[str, str]] | None = None
    circuit_breaker_tripped: bool = False
    # (intent, price, held_qty) -> reason|None; set by the worker for cross-deployment caps (execution/portfolio_guard.py)
    portfolio_check: Callable[[OrderIntent, float, int], str | None] | None = None
    _consecutive_rejects: int = 0
    _order_timestamps: deque[datetime] = field(default_factory=deque)
    _daily_orders: int = 0
    _daily_halt_date: date | None = field(default=None, init=False, repr=False)

    def approve(
        self,
        intent: OrderIntent,
        cash: float,
        equity: float,
        positions: dict,
        ref_price: float = 0.0,
        lot_size: int = 1,
        now: datetime | pd.Timestamp | None = None,
        *,
        instrument: Instrument | None = None,
        calendar=None,
    ) -> str | None:
        """Return None to approve, or a reason string to reject."""
        self._roll_day(now)
        wall_dt = self._wall(now)

        if intent.quantity <= 0:
            return "non-positive quantity"

        pos = positions.get(intent.symbol) if positions else None
        held = int(getattr(pos, "quantity", 0) or 0) if pos is not None else 0
        signed = intent.quantity * intent.side.sign
        reduces = held != 0 and (held * signed < 0)

        # Pure risk-reducing orders must always pass: never trap open positions.
        if reduces and intent.quantity <= abs(held):
            if lot_size > 1 and intent.quantity % lot_size != 0 and intent.quantity != abs(held):
                return f"quantity {intent.quantity} not a multiple of lot_size {lot_size}"
            return None

        open_qty = (intent.quantity - abs(held)) if reduces else intent.quantity

        # --- entry / risk-increasing orders ---------------------------------
        if self.kill_switch:
            return "kill switch engaged"
        if self.circuit_breaker_tripped:
            return f"circuit breaker tripped after {self._consecutive_rejects} consecutive rejects"
        if Decimal(str(self.daily_pnl)) <= -abs(Decimal(str(self.limits.max_loss_per_day_inr))) or self._daily_halt_date == wall_dt.date():
            return f"daily loss limit hit ({float(self.daily_pnl):.0f})"
        if Decimal(str(self.weekly_pnl)) <= -abs(Decimal(str(self.limits.max_loss_per_week_inr))):
            return f"weekly loss limit hit ({float(self.weekly_pnl):.0f})"

        if instrument is not None:
            itype = instrument.instrument_type.upper()
            if itype == "INDEX":
                return f"spot INDEX {instrument.symbol} is non-tradable"
            if itype.startswith("OPT") and intent.side.value == "SELL" and not self.limits.allow_short_options:
                return f"short option {intent.symbol} disallowed (long CE/PE only)"
            underlying = getattr(instrument, "underlying", "") or ""
            if instrument.is_deriv:
                banned = self.ban_symbols
                if self.ban_loader is not None:
                    try:
                        banned = banned | {s.upper() for s in (self.ban_loader(wall_dt.date()) or set())}
                    except Exception:
                        logger.debug("F&O ban list unavailable for %s", wall_dt.date(), exc_info=True)
                if intent.symbol.upper() in banned or (underlying and underlying.upper() in banned):
                    return f"{intent.symbol} is in NSE F&O ban list"
            if self.surveillance_loader is not None:
                try:
                    listed = self.surveillance_loader(wall_dt.date()) or {}
                except Exception:
                    logger.warning("surveillance lists unavailable for %s", wall_dt.date(), exc_info=True)
                    listed = {}
                for name in (intent.symbol, underlying):
                    if name and name.upper() in listed:
                        return f"SURVEILLANCE_LIST: {name.upper()} is on {listed[name.upper()]} - new entries refused"
            expiry = getattr(instrument, "expiry", None)
            if itype in ("FUTSTK", "OPTSTK") and expiry is not None:
                days_to_exp = _trading_days_between(wall_dt.date(), expiry, calendar=calendar)
                if days_to_exp <= self.limits.stock_fno_entry_cutoff_days:
                    return (
                        f"physical settlement guard: {intent.symbol} expires in {days_to_exp} trading days "
                        f"(<= {self.limits.stock_fno_entry_cutoff_days})"
                    )
            if self.limits.phase1_live_max_lots and instrument.is_deriv:
                step = max(instrument.lot_size, lot_size, 1)
                if open_qty > self.limits.phase1_live_max_lots * step:
                    return f"Phase-1 live cap: max {self.limits.phase1_live_max_lots} lot(s) allowed"

        if lot_size > 1 and open_qty % lot_size != 0:
            return f"quantity {open_qty} not a multiple of lot_size {lot_size}"

        if self._daily_orders >= self.limits.max_orders_per_day:
            return f"daily order cap {self.limits.max_orders_per_day} reached"
        recent = self._recent_orders_1m(wall_dt)
        if recent >= self.limits.max_orders_per_min:
            return f"rate limit {self.limits.max_orders_per_min}/min reached"

        open_count = sum(1 for p in positions.values() if getattr(p, "is_open", False))
        opening_new = intent.symbol not in positions or not getattr(positions.get(intent.symbol), "is_open", False)
        if opening_new and open_count >= self.limits.max_positions:
            return f"max positions {self.limits.max_positions} reached"

        price = intent.limit_price or intent.stop_price or ref_price or 0.0
        if price <= 0:
            return "no reference price for order"
        est_notional = open_qty * price
        if (
            self.limits.phase1_live_max_eq_notional
            and (instrument is None or not instrument.is_deriv)
            and est_notional > self.limits.phase1_live_max_eq_notional
        ):
            return (
                f"Phase-1 live equity cap: notional {est_notional:.0f} > "
                f"{self.limits.phase1_live_max_eq_notional:.0f}"
            )

        if self.portfolio_check is not None:
            blocked = self.portfolio_check(intent, price, held)
            if blocked:
                return blocked

        risk_stop = intent.stop_price or (getattr(intent, "meta", None) or {}).get("risk_stop")
        if risk_stop and ref_price > 0 and self.limits.max_loss_per_trade_inr > 0:
            est_risk = abs(ref_price - float(risk_stop)) * open_qty
            if est_risk > self.limits.max_loss_per_trade_inr:
                return f"per-trade risk {est_risk:.0f} > cap {self.limits.max_loss_per_trade_inr:.0f}"

        now_window_ok = self.limits.entry_start <= wall_dt.time() < self.limits.entry_end
        if intent.product == ProductType.INTRADAY and not now_window_ok:
            return "outside entry window"

        if intent.product != ProductType.INTRADAY and not self.limits.allow_overnight:
            return "overnight positions disabled"

        return None

    def approve_group(self, legs: list[OrderIntent], prices: dict[str, float], positions: dict) -> str | None:
        """QS-RISK-05 — size F&O by max loss, not margin: the group's loss at expiry in the worst case (wing width × qty,
        net of the premium received) must not exceed `max_loss_per_structure_inr`, and undefined risk is refused while
        a cap is set. Checked once for the whole group, before any leg is queued or sent. Groups that only close
        positions, and groups without a derivative leg, are not structures and pass."""
        cap = float(self.limits.max_loss_per_structure_inr or 0.0)
        if cap <= 0 or all(self._is_risk_reducing(leg, positions) for leg in legs):
            return None
        from ..data.fno_reference import parse_contract_symbol

        parsed = {leg.symbol: parse_contract_symbol(leg.symbol) for leg in legs}
        if not any(parsed.values()):
            return None
        rows = []
        for leg in legs:
            price = prices.get(leg.symbol)
            if price is None or price <= 0:
                return f"structure max loss: no price for {leg.symbol}, cannot size the group"
            p = parsed[leg.symbol] or {}
            rows.append({"qty": leg.quantity * leg.side.sign, "price": float(price),
                         "strike": p.get("strike"), "option_type": p.get("option_type")})
        from .payoff import summary

        _, max_loss, _ = summary(rows)
        if max_loss is None:
            return f"structure max loss is unbounded (undefined risk) while a ₹{cap:,.0f} per-structure cap is set"
        if max_loss > cap + 1e-6:
            return f"structure max loss ₹{max_loss:,.0f} exceeds the ₹{cap:,.0f} per-structure cap"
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

    def record_order_submitted(self, now: datetime | pd.Timestamp | None = None) -> None:
        self._roll_day(now)
        wall_dt = self._wall(now)
        self._daily_orders += 1
        self._order_timestamps.append(wall_dt)
        self._prune_order_window(wall_dt)

    def record_order_result(self, ok: bool) -> None:
        if ok:
            self._consecutive_rejects = 0
        else:
            self._consecutive_rejects += 1
            if self._consecutive_rejects >= self.limits.max_consecutive_rejects:
                self.circuit_breaker_tripped = True
                logger.error("CIRCUIT BREAKER TRIPPED after %d consecutive rejects", self._consecutive_rejects)

    def reset_circuit_breaker(self) -> None:
        self.circuit_breaker_tripped = False
        self._consecutive_rejects = 0

    def update_ban_list(self, symbols: set[str]) -> None:
        self.ban_symbols = {s.upper() for s in symbols}

    @property
    def daily_pnl_dec(self) -> Decimal:
        return Decimal(str(self.daily_pnl))

    @property
    def weekly_pnl_dec(self) -> Decimal:
        return Decimal(str(self.weekly_pnl))

    def record_fill_pnl(self, pnl_inr: float | Decimal, now: datetime | pd.Timestamp | None = None) -> None:
        self._roll_day(now)
        delta = Decimal(str(pnl_inr))
        self.daily_pnl = Decimal(str(self.daily_pnl)) + delta
        self.weekly_pnl = Decimal(str(self.weekly_pnl)) + delta

    def square_off_due(self, now: datetime | pd.Timestamp | None = None, instrument: Instrument | None = None) -> bool:
        t = self._now(now)
        if instrument is None:
            return t >= self.limits.square_off
        cutoff = self.limits.fno_square_off if instrument.is_deriv else self.limits.equity_square_off
        return t >= cutoff

    def physical_settlement_exits_due(
        self,
        positions: dict,
        instruments: dict[str, Instrument],
        now: datetime | pd.Timestamp | None = None,
        calendar=None,
    ) -> list[str]:
        """Return stock F&O symbols that must close by E-1 `stock_fno_exit_time` IST."""
        wall_dt = self._wall(now)
        due: list[str] = []
        for sym, pos in positions.items():
            if not getattr(pos, "is_open", False):
                continue
            inst = instruments.get(sym)
            if inst is None or inst.instrument_type.upper() not in ("FUTSTK", "OPTSTK") or inst.expiry is None:
                continue
            days_left = _trading_days_between(wall_dt.date(), inst.expiry, calendar=calendar)
            if days_left <= 0 or (days_left <= self.limits.stock_fno_exit_before_days and wall_dt.time() >= self.limits.stock_fno_exit_time):
                due.append(sym)
        return due

    def daily_loss_breached(self, unrealized_pnl: float | Decimal, now: datetime | pd.Timestamp | None = None) -> bool:
        """True when realized daily PnL + open unrealized PnL breaches the daily loss cap."""
        self._roll_day(now)
        limit = abs(Decimal(str(self.limits.max_loss_per_day_inr)))
        return limit > 0 and (Decimal(str(self.daily_pnl)) + Decimal(str(unrealized_pnl))) <= -limit

    def trip_daily_halt(self, now: datetime | pd.Timestamp | None = None) -> None:
        """Block further risk-increasing entries for the current trading day after a forced exit."""
        self._roll_day(now)
        self._daily_halt_date = self._now_date(now)

    def engage_kill_switch(self) -> None:
        self.kill_switch = True
        logger.warning("KILL SWITCH ENGAGED — no further orders will pass")

    def _prune_order_window(self, wall_dt: datetime) -> None:
        while self._order_timestamps and (wall_dt - self._order_timestamps[0]).total_seconds() >= 60.0:
            self._order_timestamps.popleft()

    def _recent_orders_1m(self, wall_dt: datetime) -> int:
        self._prune_order_window(wall_dt)
        return len(self._order_timestamps)

    def _roll_day(self, now: datetime | pd.Timestamp | None = None) -> None:
        today = self._now_date(now)
        if today != self.daily_pnl_date:
            self.daily_pnl = Decimal(0)
            self._daily_orders = 0
            self.daily_pnl_date = today
            self._daily_halt_date = None
        iso = today.isocalendar()[:2]
        if iso != self.weekly_iso:
            self.weekly_pnl = Decimal(0)
            self.weekly_iso = iso

    def _now(self, now: datetime | pd.Timestamp | None = None) -> time:
        return self._wall(now).time()

    def _now_date(self, now: datetime | pd.Timestamp | None = None) -> date:
        return self._wall(now).date()

    def _wall(self, now: datetime | pd.Timestamp | None = None) -> datetime:
        ts = now if now is not None else (self.clock() if self.clock else RealClock().now_ist())
        if isinstance(ts, pd.Timestamp):
            return ts.to_pydatetime()
        return ts


def _trading_days_between(start_d: date, end_d: date, calendar=None) -> int:
    if end_d <= start_d:
        return 0
    if calendar is not None:
        return len(calendar.trading_days(start_d, end_d)) - (1 if calendar.is_trading_day(start_d) else 0)
    count = 0
    cur = start_d
    while cur < end_d:
        cur = date.fromordinal(cur.toordinal() + 1)
        if cur.weekday() < 5:
            count += 1
    return count
