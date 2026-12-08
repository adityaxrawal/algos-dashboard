"""Event-driven bar backtester.

Contract (no lookahead):
- Strategy sees bars up to and including bar t's close and may emit orders.
- Orders are filled against bar t+1 (market at open ± slippage; limits/stops
  against t+1's range, gap-aware).

Capital model:
- Cash equities (margin_pct=1.0): full notional moves cash.
- Derivatives (margin_pct<1.0): only margin is reserved; PnL settles to cash.
- Equity = cash + margin tied in open positions + unrealized PnL.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from datetime import date, time, timedelta
from decimal import Decimal
from typing import Any, Protocol

import numpy as np
import pandas as pd

from ..accounting import apply_fill_accounting, mark_to_market_equity
from ..data.fno_margin_sample import FnoMarginRates
from ..data.fno_reference import parse_contract_symbol
from ..sizing import SizingConfig, compute_qty
from ..types import (
    Instrument,
    OrderIntent,
    OrderType,
    Position,
    ProductType,
    Side,
)
from .contracts import ContractBook
from .costs import CostModel
from .fillmodel import FillModel
from .metrics import Metrics, compute_metrics

logger = logging.getLogger(__name__)


class RiskGate(Protocol):
    def approve(
        self,
        intent: OrderIntent,
        cash: float,
        equity: float,
        positions: dict,
        ref_price: float = 0.0,
    ) -> str | None:
        """Return None to approve, or a reason string to reject."""
        ...


@dataclass
class PendingOrder:
    intent: OrderIntent
    emitted_at: pd.Timestamp
    instrument: Instrument
    bars_held: int = 0
    ref_price: float = 0.0  # fill price before slippage/spread, set when the order fills
    from_strategy: bool = False  # sent by the strategy (may be refused); engine-forced closes are never refused
    group_size: int = 0  # legs in this order's leg group when it was queued (0 = not a leg)


_DAY_NS = 86_400 * 10**9


def _visibility_shifts(data: dict[str, pd.DataFrame]) -> dict[str, int]:
    """{symbol: ns to delay its bars} when intraday series of different bar lengths share a run (M27.1): a bar of
    length D on a clock of finest length F is complete at the step stamped stamp + D - F. {} for a single timeframe."""
    lengths: dict[str, int] = {}
    for sym, df in data.items():
        if len(df) < 2:
            continue
        i8 = df.index.as_unit("ns").asi8 if getattr(df.index, "unit", "ns") != "ns" else df.index.asi8
        d = np.diff(i8)
        d = d[(d > 0) & (d < _DAY_NS)]
        if len(d):  # the most common gap: an illiquid 1-min contract with missing minutes is still a 1-min series
            vals, counts = np.unique(d, return_counts=True)
            lengths[sym] = int(vals[np.argmax(counts)])
    if len(set(lengths.values())) < 2:
        return {}
    finest = min(lengths.values())
    return {sym: n - finest for sym, n in lengths.items() if n > finest}


def _bump_day(skip_log: dict[str, dict[str, int]], ts, reason: str, count: int = 1) -> None:
    """Attribute a skip to its calendar day (A6-i per-day skip log)."""
    day = ts.strftime("%Y-%m-%d") if hasattr(ts, "strftime") else str(ts)[:10]
    per_day = skip_log.setdefault(day, {})
    per_day[reason] = per_day.get(reason, 0) + count


@dataclass
class Context:
    """Read-only view handed to strategies on each bar."""

    now: pd.Timestamp
    cash: float
    equity: float
    history: dict[str, pd.DataFrame]
    last_prices: dict[str, float]
    positions: dict[str, Position]
    instruments: dict[str, Instrument]
    pending_symbols: frozenset[str] = field(default_factory=frozenset)
    daily_history: dict[str, pd.DataFrame] = field(default_factory=dict)
    benchmark_history: dict[str, pd.DataFrame] = field(default_factory=dict)
    diagnostics: dict[str, int] = field(default_factory=dict)
    skip_log: dict[str, dict[str, int]] = field(default_factory=dict)
    sizing: SizingConfig | None = None
    contracts: ContractBook | None = None  # option chain view; backtests with an F&O universe only
    # False when the live loop could not read the broker's positions: strategies must not size trades off `positions`
    positions_reliable: bool = True
    # M26.3: margin rate of an INTRADAY (MIS) equity entry per symbol (see BacktestEngine.intraday_margin)
    intraday_margin: dict[str, float] = field(default_factory=dict)

    def daily_vol(self, symbol: str, lookback: int = 20) -> float | None:
        """Std-dev of the last `lookback` daily close-to-close returns (None until enough history)."""
        frame = self.daily_history.get(symbol)
        if frame is None or len(frame) < lookback + 1:
            return None
        closes = frame["close"].iloc[-(lookback + 1):].to_numpy(dtype=float)
        if (closes <= 0).any():
            return None
        returns = np.diff(np.log(closes))
        return float(returns.std(ddof=1)) if len(returns) > 1 else None

    def size(self, symbol: str, stop: float | None = None, price: float | None = None,
             product: ProductType = ProductType.INTRADAY) -> int:
        """Quantity for a new entry per the run's sizing config (UI-selected); 0 = cannot size.

        Without a config this is one lot, the old fallback. `stop` is required by `risk_per_trade`. `product` picks the
        margin: an INTRADAY equity entry uses the symbol's intraday leverage (M26.3), anything else the instrument's.
        """
        inst = self.instruments.get(symbol)
        lot = max(int((inst.lot_size if inst is not None else 1) or 1), 1)
        cfg = self.sizing
        if cfg is None:
            return lot
        px = float(price if price is not None else self.last_prices.get(symbol, 0.0))
        return compute_qty(
            cfg,
            price=px,
            equity=self.equity,
            cash=self.cash,
            lot_size=lot,
            margin_rate=self._entry_margin(symbol, inst, product),
            stop=stop,
            daily_vol=self.daily_vol(symbol, cfg.vol_lookback) if cfg.mode == "vol_target" else None,
        )

    def _entry_margin(self, symbol: str, inst: Instrument | None, product: ProductType) -> float:
        if inst is not None and not inst.is_deriv and product == ProductType.INTRADAY and symbol in self.intraday_margin:
            return float(self.intraday_margin[symbol])
        return float((inst.margin_pct if inst is not None else 1.0) or 1.0)

    def record_skip(self, reason: str, count: int = 1) -> None:
        self.diagnostics[reason] = self.diagnostics.get(reason, 0) + count
        _bump_day(self.skip_log, self.now, reason, count)

    def history_of(self, symbol: str, n: int | None = None) -> pd.DataFrame:
        frame = self.history[symbol]
        return frame if n is None else frame.iloc[-n:]

    def last_price(self, symbol: str) -> float:
        return self.last_prices[symbol]

    def position(self, symbol: str) -> Position:
        return self.positions.get(symbol) or Position(symbol=symbol)

    def instrument(self, symbol: str) -> Instrument:
        return self.instruments[symbol]

    def has_pending(self, symbol: str) -> bool:
        return symbol in self.pending_symbols


@dataclass
class BacktestResult:
    equity: pd.Series
    trades: pd.DataFrame
    orders: pd.DataFrame
    fills: pd.DataFrame
    metrics: Metrics
    final_cash: float
    final_positions: dict[str, Position] = field(default_factory=dict)
    skipped_trades: dict[str, int] = field(default_factory=dict)
    skip_log: dict[str, dict[str, int]] = field(default_factory=dict)
    rejected_count: int = 0

    def summary(self) -> dict:
        return self.metrics.as_dict()


class BacktestEngine:
    def __init__(
        self,
        instruments: dict[str, Instrument],
        cost_model: CostModel | None = None,
        starting_capital: float = 1_000_000.0,
        risk: RiskGate | None = None,
        order_ttl_bars: int = 1,
        universe=None,
        *,
        enforce_max_hold: bool = False,
        max_hold_trading_days: int = 5,
        max_hold_calendar_days: int = 7,
        reject_zero_volume_fills: bool = False,
        force_intraday_squareoff: bool = False,
        equity_squareoff_time: time = time(15, 0),
        fno_squareoff_time: time = time(15, 10),
        calendar=None,
        allow_overnight: bool = False,
        sizing: SizingConfig | None = None,
        fill_model: FillModel | None = None,
        allow_short_options: bool = False,
        short_option_margin_pct: float = 0.15,
        expiry_exit_days: int = 1,
        index_expiry_exit_days: int = 0,
        settlement_closes: dict[str, dict[date, float]] | None = None,
        option_spread_ticks: float | None = None,
        intraday_margin: dict[str, float] | None = None,
        fno_margin: FnoMarginRates | None = None,
    ) -> None:
        # M26.3: symbol -> margin rate of an INTRADAY (MIS) equity entry = 1 / min(Dhan sheet leverage, Settings cap);
        # CNC and symbols not in the map stay at the instrument's margin_pct (1.0 = cash)
        self.intraday_margin = {k: float(v) for k, v in (intraday_margin or {}).items()}
        self.allow_short_options = allow_short_options
        self.short_option_margin_pct = float(short_option_margin_pct)
        # M26.5: per-underlying rates by product (MIS for INTRADAY, NRML otherwise); without them every underlying uses
        # `short_option_margin_pct` and futures keep their instrument's margin_pct
        self.fno_margin = fno_margin or FnoMarginRates(default_short_option=self.short_option_margin_pct)
        self.expiry_exit_days = int(expiry_exit_days)
        self.index_expiry_exit_days = int(index_expiry_exit_days)
        # underlying -> {expiry date -> NSE official closing index value} (QS-DATA-07); index F&O settles against it
        self.settlement_closes = {k.upper(): v for k, v in (settlement_closes or {}).items()}
        # QS-STR-08: options pay half this bid-ask spread (in ticks) per fill INSTEAD of % slippage; None = % slippage
        self.option_spread_ticks = None if option_spread_ticks is None else float(option_spread_ticks)
        self._brackets: dict[str, dict[str, float]] = {}  # symbol -> {stop, target, trail, anchor} (Super Order emulation)
        self._has_fno = any(i.expiry is not None for i in instruments.values())
        self._margin_override: dict[str, float] = {}  # short options: margin rate on the PREMIUM that equals pct x spot
        self.sizing = sizing
        self.fill = fill_model or FillModel()
        self._data: dict[str, pd.DataFrame] = {}
        self.instruments = instruments
        self.costs = cost_model or CostModel()
        self.starting_capital = starting_capital
        self.risk = risk
        self.order_ttl_bars = order_ttl_bars
        self.universe = universe
        self.enforce_max_hold = enforce_max_hold
        self.max_hold_trading_days = max_hold_trading_days
        self.max_hold_calendar_days = max_hold_calendar_days
        self.reject_zero_volume_fills = reject_zero_volume_fills
        self.force_intraday_squareoff = force_intraday_squareoff
        self.equity_squareoff_time = equity_squareoff_time
        self.fno_squareoff_time = fno_squareoff_time
        self.calendar = calendar
        self.allow_overnight = allow_overnight

        self.cash = starting_capital
        self.positions: dict[str, Position] = {}
        self.pending: list[PendingOrder] = []
        self.trades: list[dict] = []
        self.fill_log: list[dict] = []
        self.order_log: list[dict] = []
        # (symbol, tag) -> entry state for the current round turn
        self._open_trades: dict[tuple[str, str], dict] = {}
        self._last_prices: dict[str, float] = {}
        self._dp_charged: set[tuple[object, str]] = set()
        self._hold_bars: dict[str, int] = {}
        self._hold_last_date: dict[str, object] = {}
        self._diagnostics: dict[str, int] = {
            "skipped_size": 0,
            "skipped_data": 0,
            "skipped_holiday": 0,
            "skipped_option_short": 0,
            "rejected_margin": 0,
            "circuit_locked": 0,
        }
        self._skip_log: dict[str, dict[str, int]] = {}
        self._rejected_count: int = 0

    # ---- public API -------------------------------------------------------

    def run(
        self,
        strategy,
        data: dict[str, pd.DataFrame],
        trade_start: pd.Timestamp | str | None = None,
        benchmark: pd.DataFrame | None = None,
        benchmark_symbol: str = "NIFTY",
    ) -> BacktestResult:
        for sym in data:
            if sym not in self.instruments:
                raise KeyError(f"{sym} missing from instruments map")
        self._data = data
        # M27.1: mixed intraday timeframes step on the finest clock; a coarser series is exposed bar by bar only once
        # the bar has closed (stamp + its length - the finest length), and is a signal only (never "present" for fills)
        shifts = _visibility_shifts(data)
        timeline = sorted(set().union(*[set(df.index + pd.Timedelta(shifts[sym], "ns") if sym in shifts else df.index)
                                        for sym, df in data.items()]))
        if not timeline:
            empty = pd.Series(dtype="float64", name="equity")
            trades_df = pd.DataFrame(self.trades)
            return BacktestResult(
                equity=empty,
                trades=trades_df,
                orders=pd.DataFrame(self.order_log),
                fills=pd.DataFrame(self.fill_log),
                metrics=compute_metrics(empty, trades_df, self.starting_capital),
                final_cash=self.cash,
                final_positions=dict(self.positions),
            )
        start_ts = pd.Timestamp(trade_start) if trade_start is not None else None
        if start_ts is not None and timeline[0].tzinfo is not None and start_ts.tzinfo is None:
            start_ts = start_ts.tz_localize(timeline[0].tzinfo)

        # CR (Phase 4): zero-copy prefix views updated only when a symbol's cursor advances
        cursors: dict[str, int] = {sym: 0 for sym in data}
        views: dict[str, pd.DataFrame] = {sym: df.iloc[:0] for sym, df in data.items()}
        empty_views: dict[str, pd.DataFrame] = {sym: df.iloc[:0] for sym, df in data.items()}
        sym_ts_i8: dict[str, np.ndarray] = {
            sym: (df.index.asi8 if getattr(df.index, "unit", "ns") == "ns" else df.index.as_unit("ns").asi8) + shifts.get(sym, 0)
            for sym, df in data.items()
        }
        sym_closes: dict[str, np.ndarray] = {sym: df["close"].to_numpy(dtype=float) for sym, df in data.items()}
        sym_n: dict[str, int] = {sym: len(df) for sym, df in data.items()}
        timeline_i8 = pd.DatetimeIndex(timeline).as_unit("ns").asi8
        last_prices: dict[str, float] = {}
        equity_curve: list[tuple[pd.Timestamp, float]] = []
        invested_curve: list[tuple[pd.Timestamp, float]] = []
        bench_cursor = 0
        has_bench = benchmark is not None and not benchmark.empty
        bench_view: dict[str, pd.DataFrame] = (
            {benchmark_symbol: benchmark.iloc[:0]} if has_bench else {}
        )
        bench_closes = benchmark["close"].to_numpy(dtype=float) if has_bench else None
        bench_curve: list[tuple[pd.Timestamp, float]] = []

        def _prefixes(allowed: set[str] | None) -> dict[str, pd.DataFrame]:
            if allowed is None:
                return views
            return {sym: (views[sym] if sym in allowed else empty_views[sym]) for sym in data}

        init_allowed = set(self.universe.members_at(timeline[0].date())) if self.universe is not None else None
        is_intraday = any(ts_val.hour != 0 or ts_val.minute != 0 for ts_val in timeline[:10])
        daily_by_sym: dict[str, pd.DataFrame] = {}
        daily_dates_by_sym: dict[str, np.ndarray] = {}
        if is_intraday:
            for sym, df in data.items():
                if not df.empty:
                    d_df = (
                        df.resample("1D")
                        .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
                        .dropna(subset=["close"])
                    )
                    daily_by_sym[sym] = d_df
                    daily_dates_by_sym[sym] = d_df.index.date

        def _daily_for(cur_date, allowed_syms: set[str] | None) -> dict[str, pd.DataFrame]:
            if not is_intraday:
                return _prefixes(allowed_syms)
            out: dict[str, pd.DataFrame] = {}
            for sym, d_df in daily_by_sym.items():
                if allowed_syms is not None and sym not in allowed_syms:
                    out[sym] = d_df.iloc[:0]
                else:
                    idx_end = int(np.searchsorted(daily_dates_by_sym[sym], cur_date, side="left"))
                    out[sym] = d_df.iloc[:idx_end]
            return out

        cached_daily_date = timeline[0].date()
        daily_view = _daily_for(cached_daily_date, init_allowed)
        strategy.on_start(self._context(timeline[0], _prefixes(init_allowed), last_prices, bench_view, daily_view))
        prev_date = timeline[0].date()

        for bar_i, ts in enumerate(timeline):
            ts_i8 = int(timeline_i8[bar_i])
            allowed = set(self.universe.members_at(ts.date())) if self.universe is not None else None
            present_bars: dict[str, int] = {}
            for sym, df in data.items():
                cur = cursors[sym]
                n_sym = sym_n[sym]
                ts_arr = sym_ts_i8[sym]
                if cur < n_sym and int(ts_arr[cur]) <= ts_i8:
                    new_pos = cur + 1
                    if new_pos < n_sym and int(ts_arr[new_pos]) <= ts_i8:
                        new_pos = int(np.searchsorted(ts_arr, ts_i8, side="right"))
                    cursors[sym] = new_pos
                    views[sym] = df.iloc[:new_pos]
                    last_prices[sym] = float(sym_closes[sym][new_pos - 1])
                    if int(ts_arr[new_pos - 1]) == ts_i8 and sym not in shifts:
                        present_bars[sym] = new_pos - 1
            self._last_prices = last_prices

            if is_intraday and ts.date() != prev_date and not self.allow_overnight:
                self._close_missed_intraday(ts, data, present_bars, last_prices)
            prev_date = ts.date()

            if has_bench:
                b_ts = ts
                if benchmark.index.tz is not None and b_ts.tzinfo is None:
                    b_ts = b_ts.tz_localize(benchmark.index.tz)
                elif benchmark.index.tz is None and b_ts.tzinfo is not None:
                    b_ts = b_ts.tz_localize(None)
                b_pos = int(benchmark.index.searchsorted(b_ts, side="right"))
                if b_pos > bench_cursor:
                    bench_cursor = b_pos
                    bench_view = {benchmark_symbol: benchmark.iloc[:b_pos]}
                if bench_cursor > 0:
                    bench_curve.append((ts, float(bench_closes[bench_cursor - 1])))

            if start_ts is not None and ts < start_ts:
                continue

            # Close positions whose symbol left the point-in-time universe (survivorship control)
            if allowed is not None:
                self._close_delisted(ts, allowed, last_prices)
                self.pending = [o for o in self.pending if o.intent.symbol in allowed]

            self._resolve_pending(ts, data, present_bars)
            self._service_brackets(ts, data, present_bars)
            if self.risk is not None:
                self._enforce_daily_loss_limit(ts, data, present_bars, last_prices)
            if self.force_intraday_squareoff and is_intraday:
                self._enforce_intraday_squareoff(ts, data, present_bars, last_prices)
            if self.enforce_max_hold:
                self._enforce_max_hold(ts, data, present_bars, last_prices)
            day_end = bar_i + 1 >= len(timeline) or timeline[bar_i + 1].date() != ts.date()
            self._enforce_expiry(ts, data, present_bars, last_prices, day_end=day_end)

            visible_prices = (
                {s: p for s, p in last_prices.items() if s in allowed}
                if allowed is not None
                else last_prices
            )
            if ts.date() != cached_daily_date or not is_intraday:
                cached_daily_date = ts.date()
                daily_view = _daily_for(cached_daily_date, allowed)
            ctx = self._context(ts, _prefixes(allowed), visible_prices, bench_view, daily_view)
            intents = strategy.on_bar(ctx) or []
            groups: dict[str, list[OrderIntent]] = {}
            for intent in intents:
                if allowed is not None and intent.symbol not in allowed:
                    continue
                group = _leg_group(intent)
                if group:
                    groups.setdefault(group, []).append(intent)
                else:
                    self._queue(intent, ts, visible_prices.get(intent.symbol, 0.0))
            for legs in groups.values():
                self._queue_group(legs, ts, visible_prices)

            equity_curve.append((ts, self._equity(last_prices)))
            invested_curve.append((ts, self._invested_capital()))

        final_ts = equity_curve[-1][0] if equity_curve else timeline[-1]
        self._force_close(final_ts, last_prices)
        # CR-06: the final equity point must include force-close fills/costs
        if equity_curve:
            equity_curve[-1] = (final_ts, self._equity(last_prices))
            invested_curve[-1] = (final_ts, self._invested_capital())
        end_allowed = set(self.universe.members_at(final_ts.date())) if self.universe is not None else None
        strategy.on_end(
            self._context(final_ts, _prefixes(end_allowed), last_prices, bench_view, _daily_for(final_ts.date(), end_allowed))
        )

        equity = pd.Series(dict(equity_curve), name="equity")
        invested = pd.Series(dict(invested_curve), name="invested")
        bench_series = pd.Series(dict(bench_curve), name="benchmark") if bench_curve else None
        trades_df = pd.DataFrame(self.trades)
        fills_df = pd.DataFrame(self.fill_log)
        return BacktestResult(
            equity=equity,
            trades=trades_df,
            orders=pd.DataFrame(self.order_log),
            fills=fills_df,
            metrics=compute_metrics(
                equity,
                trades_df,
                self.starting_capital,
                invested=invested,
                benchmark_equity=bench_series,
                fills=fills_df,
            ),
            final_cash=self.cash,
            final_positions=dict(self.positions),
            skipped_trades=dict(self._diagnostics),
            skip_log={d: dict(r) for d, r in self._skip_log.items()},
            rejected_count=int(self._rejected_count),
        )

    def _invested_capital(self) -> float:
        return sum(
            abs(pos.quantity) * pos.avg_price * self._margin_override.get(sym, self.instruments[sym].margin_pct)
            for sym, pos in self.positions.items()
            if pos.is_open and sym in self.instruments
        )

    def _close_delisted(self, ts: pd.Timestamp, allowed: set[str], last_prices: dict[str, float]) -> None:
        for sym, pos in list(self.positions.items()):
            if pos.is_open and sym not in allowed and sym in last_prices:
                price = last_prices[sym]
                intent = OrderIntent(
                    symbol=sym,
                    side=Side.SELL if pos.quantity > 0 else Side.BUY,
                    quantity=abs(pos.quantity),
                    order_type=OrderType.MARKET,
                    product=pos.product,
                    tag=pos.tag or "universe-exit",
                    reason="universe exit",
                )
                order = PendingOrder(intent=intent, emitted_at=ts, instrument=self.instruments[sym])
                fill_price = self._try_fill(
                    order, pd.Series({"open": price, "high": price, "low": price, "close": price}), ts
                )
                self._apply_fill(order, fill_price if fill_price is not None else price, ts)

    def _close_missed_intraday(
        self,
        ts: pd.Timestamp,
        data: dict[str, pd.DataFrame],
        present_bars: dict[str, int],
        last_prices: dict[str, float],
    ) -> None:
        """Flatten any lingering INTRADAY (MIS) position when a session ended without 15:00."""
        for sym, pos in list(self.positions.items()):
            if not pos.is_open or pos.product != ProductType.INTRADAY:
                continue
            if sym in present_bars:
                price = float(data[sym]["open"].iloc[present_bars[sym]])
            elif sym in last_prices:
                price = last_prices[sym]
            else:
                continue
            intent = OrderIntent(
                symbol=sym,
                side=Side.SELL if pos.quantity > 0 else Side.BUY,
                quantity=abs(pos.quantity),
                order_type=OrderType.MARKET,
                product=pos.product,
                tag=pos.tag or "missed-eod",
                reason="missed-eod square-off",
            )
            order = PendingOrder(intent=intent, emitted_at=ts, instrument=self.instruments[sym])
            fill_price = self._try_fill(order, pd.Series({"open": price, "high": price, "low": price, "close": price}), ts)
            self._apply_fill(order, fill_price if fill_price is not None else price, ts)
            self.pending = [
                o for o in self.pending
                if not (o.intent.symbol == sym and o.intent.product == ProductType.INTRADAY)
            ]

    def _enforce_max_hold(
        self,
        ts: pd.Timestamp,
        data: dict[str, pd.DataFrame],
        present_bars: dict[str, int],
        last_prices: dict[str, float],
    ) -> None:
        """Hard cap: no single trade may remain open past max_hold_trading_days or max_hold_calendar_days.

        `max_hold_trading_days` counts distinct trading SESSIONS (dates) held —
        not bars — so intraday bars do not collapse the cap to a few minutes.
        """
        cur_naive = ts.tz_localize(None) if ts.tzinfo is not None else ts
        for sym, pos in list(self.positions.items()):
            if not pos.is_open:
                self._hold_bars.pop(sym, None)
                self._hold_last_date.pop(sym, None)
                continue
            if sym in present_bars:
                cur_day = ts.date()
                if self._hold_last_date.get(sym) != cur_day:
                    self._hold_last_date[sym] = cur_day
                    self._hold_bars[sym] = self._hold_bars.get(sym, 0) + 1
            opened = pos.opened_at or ts
            opened_naive = opened.tz_localize(None) if opened.tzinfo is not None else opened
            cal_days = (cur_naive.normalize() - opened_naive.normalize()).days
            bars_held = self._hold_bars.get(sym, 0)
            if bars_held >= self.max_hold_trading_days or cal_days >= self.max_hold_calendar_days:
                if sym in present_bars:
                    price = float(data[sym]["open"].iloc[present_bars[sym]])
                elif sym in last_prices:
                    price = last_prices[sym]
                else:
                    continue
                intent = OrderIntent(
                    symbol=sym,
                    side=Side.SELL if pos.quantity > 0 else Side.BUY,
                    quantity=abs(pos.quantity),
                    order_type=OrderType.MARKET,
                    product=pos.product,
                    tag=pos.tag or "max-hold",
                    reason="max hold cap",
                )
                order = PendingOrder(intent=intent, emitted_at=ts, instrument=self.instruments[sym])
                fill_price = self._try_fill(
                    order, pd.Series({"open": price, "high": price, "low": price, "close": price}), ts
                )
                self._apply_fill(order, fill_price if fill_price is not None else price, ts)
                self.pending = [o for o in self.pending if o.intent.symbol != sym]
                self._hold_bars.pop(sym, None)

    # ---- F&O: short-option margin, uncovered flag, expiry ------------------------------------------

    def _spot_at(self, sym: str, ts: pd.Timestamp) -> float | None:
        frame = self._data.get(sym)
        if frame is None or "spot" not in frame.columns:
            return None
        pos = frame.index.searchsorted(ts, side="right") - 1
        if pos < 0:
            return None
        v = float(frame["spot"].iloc[pos])
        return v if v > 0 else None

    def _margin_for_fill(self, sym: str, inst: Instrument, intent: OrderIntent, prev_qty: int, price: float, ts: pd.Timestamp) -> tuple[float, bool]:
        """(margin rate on the traded price, whether this fill OPENS a short option). A short option ties up
        `short_option_margin_pct` of the UNDERLYING's value, expressed as a rate on the (small) premium."""
        is_opt = inst.instrument_type.upper().startswith("OPT")
        if is_opt and (prev_qty < 0 or (prev_qty == 0 and intent.side == Side.SELL)):
            if sym in self._margin_override:
                return self._margin_override[sym], False
            spot = self._spot_at(sym, ts)
            if spot and price > 0:
                return self._short_option_unit_margin(sym, intent.quantity, spot, product=intent.product) / price, prev_qty == 0
            return inst.margin_pct, prev_qty == 0
        if prev_qty == 0 and not inst.is_deriv and intent.product == ProductType.INTRADAY and sym in self.intraday_margin:
            return self.intraday_margin[sym], False  # kept in _margin_override while the position is open
        if prev_qty == 0 and inst.instrument_type.upper().startswith("FUT") and (inst.underlying or "").upper() in self.fno_margin.futures:
            return self.fno_margin.future(inst.underlying, intent.product), False  # kept in _margin_override while open
        return self._margin_override.get(sym, inst.margin_pct), False

    def _hedge_for(self, sym: str, short_qty: int, skip_long: str | None = None, long_qty_change: int = 0) -> tuple[int, float]:
        """(units of `sym`'s short covered, widest strike gap) by LONG options of the same underlying, expiry and type
        already held (QS-STR-09). Longs already covering other shorts of that group are not counted twice.
        `skip_long`/`long_qty_change` evaluate the book as if that long's quantity changed by the given amount."""
        me = parse_contract_symbol(sym)
        if me is None or me["kind"] != "OPT":
            return 0, 0.0
        longs, other_shorts, width = 0, 0, 0.0
        for other, p in self.positions.items():
            o = parse_contract_symbol(other)
            if other == sym or o is None or o["kind"] != "OPT" or (o["underlying"], o["expiry"], o["option_type"]) != (me["underlying"], me["expiry"], me["option_type"]):
                continue
            qty = p.quantity + (long_qty_change if other == skip_long else 0)
            if qty > 0:
                longs += qty
                width = max(width, abs(float(o["strike"]) - float(me["strike"])))
            elif qty < 0:
                other_shorts += -qty
        return max(0, min(short_qty, longs - other_shorts)), width

    def _short_option_unit_margin(self, sym: str, short_qty: int, spot: float, product: Any = "MARGIN", **book_change) -> float:
        """Margin per unit of a short option: the underlying's naked rate for `product` (M26.5) x spot for the naked part;
        for the part covered by a long option (entered FIRST) the spread's worst case, the strike gap, if that is smaller."""
        info = parse_contract_symbol(sym) or {}
        naked = self.fno_margin.short(str(info.get("underlying") or ""), product) * spot
        if short_qty <= 0:
            return naked
        covered, width = self._hedge_for(sym, short_qty, **book_change)
        return (covered * min(width, naked) + (short_qty - covered) * naked) / short_qty

    def _rerate_shorts_after_long_change(self, long_sym: str, qty_change: int, ts: pd.Timestamp) -> dict[str, float]:
        """New margin rates for open shorts whose cover changes when `long_sym` changes by `qty_change` units; only
        increases are returned (a later hedge never lowers an existing short's margin)."""
        out: dict[str, float] = {}
        for other, p in self.positions.items():
            if other == long_sym or p.quantity >= 0 or other not in self._margin_override or p.avg_price <= 0:
                continue
            spot = self._spot_at(other, ts)
            if not spot:
                continue
            rate = self._short_option_unit_margin(other, -p.quantity, spot, product=p.product, skip_long=long_sym,
                                                  long_qty_change=qty_change) / p.avg_price
            if rate > self._margin_override[other] + 1e-12:
                out[other] = rate
        return out

    def _note_short_option_entry(self, sym: str, inst: Instrument, rate: float) -> None:
        self._margin_override[sym] = rate
        info = parse_contract_symbol(sym) or {"underlying": inst.underlying, "expiry": inst.expiry}
        hedged = False
        for other, p in self.positions.items():
            if other == sym or p.quantity <= 0:
                continue
            o = parse_contract_symbol(other)
            if o and o["kind"] == "OPT" and o["underlying"] == info["underlying"] and o["expiry"] == info["expiry"]:
                hedged = True
                break
        if not hedged:
            self._diagnostics["uncovered_short_option_entries"] = self._diagnostics.get("uncovered_short_option_entries", 0) + 1

    def _exit_date(self, expiry: date, days: int) -> date:
        d = expiry
        for _ in range(days):
            d = self.calendar.prev_trading_day(d) if self.calendar is not None else d - timedelta(days=1)
        return d

    def _enforce_expiry(self, ts: pd.Timestamp, data: dict[str, pd.DataFrame], present_bars: dict[str, int], last_prices: dict[str, float],
                        day_end: bool = False) -> None:
        """Index F&O cash-settles at the run's last bar of expiry day (`day_end`, across ALL symbols: a contract whose own
        bars stop early, e.g. one that drifted out of Dhan's ATM window, still exists until the close); stock F&O is closed
        `expiry_exit_days` trading days before expiry (no physical settlement is modelled — counted as
        `physical_settlement_avoided`)."""
        today = ts.date()
        # shorts first: a hedge settling before the short it covers would leave that short naked for an instant
        for sym, pos in sorted(self.positions.items(), key=lambda kv: kv[1].quantity):
            inst = self.instruments.get(sym)
            if not pos.is_open or inst is None or inst.expiry is None:
                continue
            is_index = inst.instrument_type.upper().endswith("IDX")
            days = self.index_expiry_exit_days if is_index else self.expiry_exit_days
            row = present_bars.get(sym)
            if is_index and days == 0:
                if today > inst.expiry or (today == inst.expiry and day_end):
                    self._settle_at_expiry(sym, pos, inst, ts, last_prices)
                continue
            else:
                due = today >= self._exit_date(inst.expiry, days)
                reason = "expiry exit"
                price = float(data[sym]["open"].iloc[row]) if row is not None else last_prices.get(sym)
            if not due or price is None:
                continue
            intent = OrderIntent(
                symbol=sym, side=Side.SELL if pos.quantity > 0 else Side.BUY, quantity=abs(pos.quantity),
                order_type=OrderType.MARKET, product=pos.product, tag=pos.tag or "expiry", reason=reason,
            )
            order = PendingOrder(intent=intent, emitted_at=ts, instrument=inst)
            fill_price = self._try_fill(order, pd.Series({"open": price, "high": price, "low": price, "close": price}), ts)
            self._apply_fill(order, fill_price if fill_price is not None else price, ts)
            self.pending = [o for o in self.pending if o.intent.symbol != sym]
            self._diagnostics["expiry_forced_close"] = self._diagnostics.get("expiry_forced_close", 0) + 1
            if not is_index:
                self._diagnostics["physical_settlement_avoided"] = self._diagnostics.get("physical_settlement_avoided", 0) + 1

    def _settlement_price(self, sym: str, inst: Instrument, ts: pd.Timestamp, last_prices: dict[str, float]) -> float | None:
        """Final settlement price of an index contract: intrinsic value (options) or the index value (futures) against
        NSE's official close on expiry day; Dhan's spot on the contract's last bar if that close is missing; the
        contract's own last price only when neither exists (each fallback is counted)."""
        assert inst.expiry is not None
        underlying_value: float | None = self.settlement_closes.get((inst.underlying or "").upper(), {}).get(inst.expiry)
        if underlying_value is not None:
            self._bump_skip("expiry_settled_official_close", ts)
        else:
            underlying_value = self._spot_at(sym, ts)
            if underlying_value is not None:
                self._bump_skip("expiry_settled_on_spot", ts)
        info = parse_contract_symbol(sym)
        if underlying_value is None or (info is None and not inst.instrument_type.upper().startswith("FUT")):
            self._bump_skip("expiry_settled_on_last_price", ts)
            return last_prices.get(sym)
        s_val = Decimal(str(underlying_value))
        if info is None or info["kind"] == "FUT":
            return float(s_val)
        k_val = Decimal(str(info["strike"]))
        intrinsic = s_val - k_val if info["option_type"] == "CE" else k_val - s_val
        return float(max(intrinsic, Decimal(0)))

    def _settle_at_expiry(self, sym: str, pos: Position, inst: Instrument, ts: pd.Timestamp, last_prices: dict[str, float]) -> None:
        """Cash-settle an index contract at expiry: no order, no slippage; charges per `CostModel.settlement_cost_decimal`."""
        assert inst.expiry is not None
        frame = self._data.get(sym)
        if frame is not None and not bool((frame.index.date == inst.expiry).any()):
            self._bump_skip("expiry_day_bars_missing", ts)  # QS-DATA-04: a data gap, not a reason to skip settlement
        price = self._settlement_price(sym, inst, ts, last_prices)
        if price is None:
            return
        intent = OrderIntent(
            symbol=sym, side=Side.SELL if pos.quantity > 0 else Side.BUY, quantity=abs(pos.quantity),
            order_type=OrderType.MARKET, product=pos.product, tag=pos.tag or "expiry", reason="expiry settlement",
        )
        order = PendingOrder(intent=intent, emitted_at=ts, instrument=inst, ref_price=price)
        costs = self.costs.settlement_cost_decimal(price, abs(pos.quantity), is_long=pos.quantity > 0, instrument_type=inst.instrument_type)
        self._apply_fill(order, price, ts, cost_breakdown={k: float(v) for k, v in costs.items()})
        self.pending = [o for o in self.pending if o.intent.symbol != sym]
        self._diagnostics["expiry_forced_close"] = self._diagnostics.get("expiry_forced_close", 0) + 1

    # ---- bracket (Super Order) emulation -----------------------------------------------------------------------------

    @staticmethod
    def _bracket_problem(intent: OrderIntent, ref_price: float) -> str | None:
        """None when the intent has no bracket or a coherent one (long: stop < price < target; short mirrored)."""
        br = (intent.meta or {}).get("bracket")
        if not br:
            return None
        try:
            stop, target, trail = float(br["stop"]), float(br["target"]), float(br.get("trail") or 0)
        except (KeyError, TypeError, ValueError):
            return "needs numeric stop and target"
        if trail < 0:
            return "trail must be >= 0"
        px = ref_price or intent.limit_price or 0.0
        if px <= 0:
            return None  # no reference to judge against yet; re-checked when the entry fills
        long = intent.side == Side.BUY
        if (long and not stop < px < target) or (not long and not target < px < stop):
            return "stop and target must sit on opposite sides of the entry price, in the trade's direction"
        return None

    def _register_bracket(self, sym: str, intent: OrderIntent, avg_price: float, new_qty: int, ts: pd.Timestamp) -> None:
        br = (intent.meta or {}).get("bracket")
        if not br or new_qty == 0:
            return
        long = new_qty > 0
        stop, target = float(br["stop"]), float(br["target"])
        if (long and not stop < avg_price < target) or (not long and not target < avg_price < stop):
            self._bump_skip("invalid_bracket", ts)  # filled somewhere that makes the levels incoherent
            return
        self._brackets[sym] = {"stop": stop, "target": target, "trail": float(br.get("trail") or 0), "anchor": float(avg_price)}

    def _service_brackets(self, ts: pd.Timestamp, data: dict[str, pd.DataFrame], present_bars: dict[str, int]) -> None:
        """Per bar: stop first (conservative), then target; gaps fill at the open; then ratchet the trailing stop in whole steps."""
        for sym in list(self._brackets):
            pos = self.positions.get(sym)
            row = present_bars.get(sym)
            if pos is None or not pos.is_open:
                self._brackets.pop(sym, None)
                continue
            if row is None:
                continue
            bar = data[sym].iloc[row]
            o, hi, lo = float(bar["open"]), float(bar["high"]), float(bar["low"])
            b = self._brackets[sym]
            long = pos.quantity > 0
            hit_stop = lo <= b["stop"] if long else hi >= b["stop"]
            hit_target = hi >= b["target"] if long else lo <= b["target"]
            if hit_stop or hit_target:
                if hit_stop:
                    price = min(o, b["stop"]) if long else max(o, b["stop"])
                    reason = "bracket stop"
                else:
                    price = max(o, b["target"]) if long else min(o, b["target"])
                    reason = "bracket target"
                intent = OrderIntent(
                    symbol=sym, side=Side.SELL if long else Side.BUY, quantity=abs(pos.quantity), order_type=OrderType.MARKET,
                    product=pos.product, tag=pos.tag or "bracket", reason=reason,
                )
                order = PendingOrder(intent=intent, emitted_at=ts, instrument=self.instruments[sym])
                fill_price = self._try_fill(order, pd.Series({"open": price, "high": price, "low": price, "close": price}), ts)
                self._apply_fill(order, fill_price if fill_price is not None else price, ts)
                self.pending = [o2 for o2 in self.pending if o2.intent.symbol != sym]
                self._brackets.pop(sym, None)
                continue
            if b["trail"] > 0:
                steps = int(((hi - b["anchor"]) if long else (b["anchor"] - lo)) // b["trail"])
                if steps > 0:
                    b["stop"] += steps * b["trail"] * (1 if long else -1)
                    b["anchor"] += steps * b["trail"] * (1 if long else -1)

    def _enforce_intraday_squareoff(
        self,
        ts: pd.Timestamp,
        data: dict[str, pd.DataFrame],
        present_bars: dict[str, int],
        last_prices: dict[str, float],
    ) -> None:
        """Close INTRADAY (MIS) positions past segment cutoff (Equity 15:00, F&O 15:10 IST)."""
        t_cur = ts.time()
        for sym, pos in list(self.positions.items()):
            if not pos.is_open or pos.product != ProductType.INTRADAY:
                continue
            inst = self.instruments[sym]
            cutoff = self.fno_squareoff_time if inst.is_deriv else self.equity_squareoff_time
            if t_cur < cutoff:
                continue
            has_reducing_pending = any(
                o.intent.symbol == sym and (pos.quantity * o.intent.side.sign < 0)
                for o in self.pending
            )
            # Give a just-emitted strategy square-off at 15:00 one bar unless already past 15:05 / 15:15.
            hard_limit = time(15, 15) if inst.is_deriv else time(15, 5)
            if has_reducing_pending and t_cur < hard_limit:
                continue
            if sym in present_bars:
                price = float(data[sym]["open"].iloc[present_bars[sym]])
            elif sym in last_prices:
                price = last_prices[sym]
            else:
                continue
            intent = OrderIntent(
                symbol=sym,
                side=Side.SELL if pos.quantity > 0 else Side.BUY,
                quantity=abs(pos.quantity),
                order_type=OrderType.MARKET,
                product=pos.product,
                tag=pos.tag or "intraday-squareoff",
                reason="intraday square-off",
            )
            order = PendingOrder(intent=intent, emitted_at=ts, instrument=inst)
            fill_price = self._try_fill(
                order, pd.Series({"open": price, "high": price, "low": price, "close": price}), ts
            )
            self._apply_fill(order, fill_price if fill_price is not None else price, ts)
            self.pending = [o for o in self.pending if o.intent.symbol != sym]

    def _enforce_daily_loss_limit(
        self,
        ts: pd.Timestamp,
        data: dict[str, pd.DataFrame],
        present_bars: dict[str, int],
        last_prices: dict[str, float],
    ) -> None:
        """Hard daily loss cap: flatten all open positions if realized + unrealized loss hits limit."""
        if self.risk is None or not hasattr(self.risk, "limits"):
            return
        limit = abs(float(getattr(self.risk.limits, "max_loss_per_day_inr", 0.0) or 0.0))
        if limit <= 0:
            return
        if hasattr(self.risk, "_roll_day"):
            self.risk._roll_day(ts)
        open_positions = [(sym, pos) for sym, pos in list(self.positions.items()) if pos.is_open]
        if not open_positions:
            return

        realized_today = float(getattr(self.risk, "daily_pnl", 0.0))
        exit_prices: dict[str, float] = {}

        if len(open_positions) == 1:
            sym, pos = open_positions[0]
            budget_left = limit + realized_today
            if sym in present_bars:
                bar = data[sym].iloc[present_bars[sym]]
                o, h, l = float(bar["open"]), float(bar["high"]), float(bar["low"])
                if budget_left <= 0:
                    exit_prices[sym] = o
                else:
                    thresh = pos.avg_price - (budget_left / pos.quantity)
                    if pos.quantity > 0 and l <= thresh:
                        exit_prices[sym] = min(o, thresh)
                    elif pos.quantity < 0 and h >= thresh:
                        exit_prices[sym] = max(o, thresh)
            elif sym in last_prices:
                px = float(last_prices[sym])
                if realized_today + (px - pos.avg_price) * pos.quantity <= -limit:
                    exit_prices[sym] = px
        else:
            total_unrealized = sum(
                (float(last_prices.get(sym, pos.avg_price)) - pos.avg_price) * pos.quantity
                for sym, pos in open_positions
            )
            if realized_today + total_unrealized <= -limit:
                for sym, pos in open_positions:
                    exit_prices[sym] = float(last_prices.get(sym, pos.avg_price))

        if not exit_prices:
            return

        for sym, raw_px in exit_prices.items():
            pos = self.positions.get(sym)
            if pos is None or not pos.is_open:
                continue
            inst = self.instruments[sym]
            intent = OrderIntent(
                symbol=sym,
                side=Side.SELL if pos.quantity > 0 else Side.BUY,
                quantity=abs(pos.quantity),
                order_type=OrderType.MARKET,
                product=pos.product,
                tag=pos.tag or "daily-loss-cap",
                reason="daily loss limit",
            )
            order = PendingOrder(intent=intent, emitted_at=ts, instrument=inst)
            fill_price = self._try_fill(
                order, pd.Series({"open": raw_px, "high": raw_px, "low": raw_px, "close": raw_px}), ts
            )
            self._apply_fill(order, fill_price if fill_price is not None else raw_px, ts)
            self.pending = [o for o in self.pending if o.intent.symbol != sym]

        if hasattr(self.risk, "trip_daily_halt"):
            self.risk.trip_daily_halt(ts)

    # ---- internals -------------------------------------------------------

    def _context(self, ts, seen, last_prices, benchmark_history=None, daily_history=None) -> Context:
        return Context(
            now=ts,
            cash=self.cash,
            equity=self._equity(last_prices),
            history=seen,
            last_prices=last_prices,
            positions=self.positions,
            instruments=self.instruments,
            pending_symbols=frozenset(o.intent.symbol for o in self.pending),
            benchmark_history=benchmark_history or {},
            daily_history=daily_history or {},
            diagnostics=self._diagnostics,
            skip_log=self._skip_log,
            sizing=self.sizing,
            contracts=ContractBook(self.instruments, seen, ts) if self._has_fno else None,
            intraday_margin=self.intraday_margin,
        )

    def _bump_skip(self, reason: str, ts, count: int = 1) -> None:
        self._diagnostics[reason] = self._diagnostics.get(reason, 0) + count
        _bump_day(self._skip_log, ts, reason, count)

    def _equity(self, last_prices: dict[str, float]) -> float:
        margin_rates = {s: self._margin_override.get(s, i.margin_pct) for s, i in self.instruments.items()}
        return mark_to_market_equity(self.cash, self.positions, last_prices, margin_rates)

    def _queue(self, intent: OrderIntent, ts: pd.Timestamp, ref_price: float = 0.0) -> None:
        if intent.quantity <= 0:
            return
        if (intent.meta or {}).get("action") == "cancel_pending":
            for o in [o for o in self.pending if o.intent.symbol == intent.symbol]:
                self.order_log.append(_order_row(ts, o.intent, "cancelled", "cancelled by strategy"))
            self.pending = [o for o in self.pending if o.intent.symbol != intent.symbol]
            return  # nothing working is a quiet no-op
        inst = self.instruments[intent.symbol]
        pos = self.positions.get(intent.symbol)
        is_reducing = pos is not None and pos.is_open and (pos.quantity * intent.side.sign < 0)
        if (bad := self._bracket_problem(intent, ref_price)) and not is_reducing:
            self._bump_skip("invalid_bracket", ts)
            self._rejected_count += 1
            self.order_log.append(_order_row(ts, intent, "rejected", f"invalid bracket: {bad}"))
            return
        if not self.allow_short_options and not is_reducing and inst.instrument_type.upper().startswith("OPT") and intent.side == Side.SELL:
            self._bump_skip("skipped_option_short", ts)
            self._rejected_count += 1
            self.order_log.append(_order_row(ts, intent, "rejected", "short options disallowed"))
            return
        if not is_reducing and self.calendar is not None and not self.calendar.is_trading_day(ts.date()):
            self._bump_skip("skipped_holiday", ts)
            self.order_log.append(_order_row(ts, intent, "rejected", "nse holiday"))
            return
        reason = self._risk_approve(intent, ts, ref_price, inst.lot_size)
        if reason:
            self._rejected_count += 1
            self._bump_skip("rejected_risk", ts)
            self.order_log.append(_order_row(ts, intent, "rejected", reason))
            return
        self.pending.append(PendingOrder(intent=intent, emitted_at=ts, instrument=inst, from_strategy=True))
        self.order_log.append(_order_row(ts, intent, "queued", ""))

    def _queue_group(self, legs: list[OrderIntent], ts: pd.Timestamp, prices: dict[str, float]) -> None:
        """QS-STR-06: a leg group is queued whole or not at all. Buy legs (the hedges) go first, so they also fill first."""
        legs = sorted(legs, key=lambda i: 0 if i.side == Side.BUY else 1)
        group_check = getattr(self.risk, "approve_group", None)
        reason = group_check(legs, prices, self.positions) if callable(group_check) else None
        if reason:  # QS-RISK-05: refused as a whole, before any leg is queued
            for leg in legs:
                self.order_log.append(_order_row(ts, leg, "rejected", f"leg group {_leg_group(leg)}: {reason}"))
            self._bump_skip("structure_max_loss", ts)
            return
        mark = len(self.pending)
        for i, leg in enumerate(legs):
            self._queue(leg, ts, prices.get(leg.symbol, 0.0))
            if len(self.pending) != mark + i + 1:  # this leg was refused: withdraw the ones already queued
                for queued in self.pending[mark:]:
                    self.order_log.append(_order_row(ts, queued.intent, "cancelled", f"leg group {_leg_group(leg)}: another leg was refused"))
                del self.pending[mark:]
                for later in legs[i + 1:]:
                    self.order_log.append(_order_row(ts, later, "cancelled", f"leg group {_leg_group(leg)}: another leg was refused"))
                self._bump_skip("multileg_rejected", ts)
                return
        for queued in self.pending[mark:]:
            queued.group_size = len(legs)

    def _risk_approve(self, intent: OrderIntent, ts: pd.Timestamp, ref_price: float, lot_size: int) -> str | None:
        if self.risk is None:
            return None
        equity = self._equity(self._last_prices)
        from ..execution.risk import RiskManager

        if isinstance(self.risk, RiskManager):
            return self.risk.approve(
                intent, self.cash, equity, self.positions, ref_price, lot_size=lot_size, now=ts
            )
        return self.risk.approve(intent, self.cash, equity, self.positions, ref_price)

    def _resolve_pending(
        self, ts: pd.Timestamp, data: dict[str, pd.DataFrame], present_bars: dict[str, int] | None = None
    ) -> None:
        # Conservative intrabar ordering: evaluate STOP_* orders before LIMIT orders
        # so simultaneous stop+target hits on the same bar always trigger stop-first,
        # and cancel sibling reducing orders once a position is flattened.
        def _priority(order: PendingOrder) -> int:
            if order.intent.order_type in (OrderType.STOP_MARKET, OrderType.STOP_LIMIT):
                return 0
            if order.intent.order_type == OrderType.MARKET:
                return 1
            return 2

        grouped = [o for o in self.pending if _leg_group(o.intent)]
        ordered = sorted([o for o in self.pending if not _leg_group(o.intent)], key=_priority)
        still: list[PendingOrder] = []
        closed_this_bar: set[str] = set()
        for order in ordered:
            sym = order.intent.symbol
            if sym in closed_this_bar:
                pos = self.positions.get(sym)
                if pos is None or not pos.is_open:
                    self.order_log.append(_order_row(ts, order.intent, "cancelled", "oco sibling filled"))
                    continue
            if present_bars is not None:
                row_idx = present_bars.get(sym)
                if row_idx is None:
                    still.append(order)
                    continue
                bar = data[sym].iloc[row_idx]
            else:
                if ts not in data[sym].index:
                    still.append(order)
                    continue
                bar = data[sym].loc[ts]
            order.bars_held += 1
            if order.bars_held <= self.fill.latency_bars:
                still.append(order)  # order is still "in flight"
                continue
            fill_price = self._try_fill(order, bar, ts)
            if fill_price is not None and not self._cap_participation(order, bar, ts):
                fill_price = None
            if fill_price is not None:
                pos_before = self.positions.get(sym)
                was_reducing = (
                    pos_before is not None
                    and pos_before.is_open
                    and (pos_before.quantity * order.intent.side.sign < 0)
                )
                self._apply_fill(order, fill_price, ts)
                pos_after = self.positions.get(sym)
                if was_reducing and (pos_after is None or not pos_after.is_open):
                    closed_this_bar.add(sym)
            elif order.bars_held > self.order_ttl_bars + self.fill.latency_bars:
                self.order_log.append(_order_row(ts, order.intent, "expired", ""))
            else:
                still.append(order)
        by_group: dict[str, list[PendingOrder]] = {}
        for order in grouped:
            by_group.setdefault(_leg_group(order.intent), []).append(order)
        for legs in by_group.values():
            still.extend(self._resolve_group(legs, ts, data, present_bars))
        self.pending = still

    def _resolve_group(self, legs: list[PendingOrder], ts: pd.Timestamp, data: dict[str, pd.DataFrame],
                       present_bars: dict[str, int] | None) -> list[PendingOrder]:
        """Fill every leg on this bar or none; a leg refused while filling unwinds the legs already filled (same bar)."""
        bars: dict[int, pd.Series] = {}
        for i, order in enumerate(legs):
            sym = order.intent.symbol
            if present_bars is not None:
                row = present_bars.get(sym)
                if row is not None:
                    bars[i] = data[sym].iloc[row]
            elif ts in data[sym].index:
                bars[i] = data[sym].loc[ts]
        for order in legs:
            order.bars_held += 1
        group = _leg_group(legs[0].intent)
        if len(legs) != legs[0].group_size:  # a forced close dropped a leg: never fill the rest of the group alone
            for order in legs:
                self.order_log.append(_order_row(ts, order.intent, "cancelled", f"leg group {group}: a leg was withdrawn"))
            self._bump_skip("multileg_rejected", ts)
            return []
        expired = legs[0].bars_held > self.order_ttl_bars + self.fill.latency_bars
        prices: list[float] = []
        if len(bars) == len(legs) and legs[0].bars_held > self.fill.latency_bars:
            for i, order in enumerate(legs):
                want = order.intent.quantity
                price = self._try_fill(order, bars[i], ts)
                if price is None or not self._cap_participation(order, bars[i], ts) or order.intent.quantity != want:
                    order.intent = replace(order.intent, quantity=want)
                    prices = []
                    break
                prices.append(price)
        if not prices:
            if expired:
                for order in legs:
                    self.order_log.append(_order_row(ts, order.intent, "expired", f"leg group {group}: not every leg could fill on one bar"))
                return []
            return legs
        done: list[tuple[PendingOrder, int]] = []
        for i, (order, price) in enumerate(zip(legs, prices, strict=True)):
            if self._apply_fill(order, price, ts):
                done.append((order, i))
                continue
            for filled, j in reversed(done):  # unwind: trade each filled leg back at this bar
                back = OrderIntent(symbol=filled.intent.symbol, side=Side.SELL if filled.intent.side == Side.BUY else Side.BUY,
                                   quantity=filled.intent.quantity, order_type=OrderType.MARKET, product=filled.intent.product,
                                   tag=filled.intent.tag, reason=f"leg group {group} unwound", meta=dict(filled.intent.meta or {}))
                unwind = PendingOrder(intent=back, emitted_at=ts, instrument=filled.instrument)
                bar = bars[j]
                fill_price = self._try_fill(unwind, pd.Series({"open": float(bar["close"]) if self.fill.fill_price == "close" else float(bar["open"]),
                                                               "high": float(bar["high"]), "low": float(bar["low"]), "close": float(bar["close"])}), ts)
                self._apply_fill(unwind, fill_price if fill_price is not None else float(bar["open"]), ts)
            for later in legs[i + 1:]:
                self.order_log.append(_order_row(ts, later.intent, "cancelled", f"leg group {group}: another leg was refused"))
            self._bump_skip("multileg_unwound", ts)
            break
        return []

    def _extra_slip_pct(self, symbol: str, bar: pd.Series) -> float:
        """Half-spread + vol-scaled slippage (prior 20 bars only, so never uses the fill bar's range)."""
        extra = self.fill.extra_pct_fixed
        if self.fill.slippage_vol_mult > 0:
            frame = self._data.get(symbol)
            if frame is not None:
                idx = frame.index.get_loc(bar.name)
                if isinstance(idx, int) and idx > 0:
                    prior = frame.iloc[max(0, idx - 20):idx]
                    rng = ((prior["high"] - prior["low"]) / prior["close"]).replace([np.inf, -np.inf], np.nan).dropna()
                    if len(rng):
                        extra += self.fill.slippage_vol_mult * float(rng.mean())
        return extra

    def _cap_participation(self, order: PendingOrder, bar: pd.Series, ts: pd.Timestamp) -> bool:
        """Apply max_participation: shrink the order to the allowed volume. False = nothing can fill this bar."""
        frac = self.fill.max_participation
        if frac <= 0:
            return True
        lot = max(int(order.instrument.lot_size or 1), 1)
        allowed = (int(float(bar.get("volume", 0.0)) * frac) // lot) * lot
        if allowed <= 0:
            self._bump_skip("capped_fills", ts)
            return False
        if allowed < order.intent.quantity:
            self._bump_skip("capped_fills", ts)
            order.intent = replace(order.intent, quantity=allowed)
        return True

    def _slip(self, order: PendingOrder, ref: float, side: str, tick: float, extra: float) -> float:
        order.ref_price = float(ref)
        if self.option_spread_ticks is not None and order.instrument.instrument_type.upper().startswith("OPT"):
            return self.costs.half_spread_price(ref, side, spread_ticks=self.option_spread_ticks, tick_size=tick)
        return self.costs.slippage_price(ref, side, tick_size=tick, extra_pct=extra)

    def _try_fill(self, order: PendingOrder, bar: pd.Series, ts: pd.Timestamp) -> float | None:
        intent = order.intent
        side = intent.side
        tick = order.instrument.tick_size
        if bool(bar.get("circuit_locked", False)) or bool(bar.get("halted", False)):
            self._bump_skip("circuit_locked", ts)
            return None
        if self.reject_zero_volume_fills and float(bar.get("volume", 1.0)) <= 0:
            self._bump_skip("skipped_data", ts)
            return None
        o, high, low = float(bar["open"]), float(bar["high"]), float(bar["low"])

        extra = self._extra_slip_pct(order.instrument.symbol, bar)
        if intent.order_type == OrderType.MARKET:
            base = float(bar["close"]) if self.fill.fill_price == "close" else o
            return self._slip(order, base, side.value, tick, extra)

        if intent.order_type == OrderType.LIMIT and intent.limit_price is not None:
            lim = intent.limit_price
            if side == Side.BUY and low <= lim:
                return self._slip(order, min(o, lim), side.value, tick, extra)
            if side == Side.SELL and high >= lim:
                return self._slip(order, max(o, lim), side.value, tick, extra)
            return None

        if intent.order_type in (OrderType.STOP_MARKET, OrderType.STOP_LIMIT) and intent.stop_price is not None:
            stop = intent.stop_price
            triggered = (side == Side.BUY and high >= stop) or (side == Side.SELL and low <= stop)
            if not triggered:
                return None
            raw = max(o, stop) if side == Side.BUY else min(o, stop)  # gap-aware fill
            if intent.order_type == OrderType.STOP_LIMIT and intent.limit_price is not None:
                lim = intent.limit_price
                if side == Side.BUY and raw > lim:
                    if low > lim:
                        return None  # bar never traded back down to limit
                    raw = lim
                elif side == Side.SELL and raw < lim:
                    if high < lim:
                        return None  # bar never traded back up to limit
                    raw = lim
            return self._slip(order, raw, side.value, tick, extra)
        return None

    def _apply_fill(self, order: PendingOrder, price: float, ts: pd.Timestamp, cost_breakdown: dict[str, float] | None = None) -> bool:
        """Apply one fill; False when it was refused (capital/margin) and nothing changed."""
        intent = order.intent
        sym = intent.symbol
        inst = order.instrument
        qty = intent.quantity
        meta_cols = _meta_cols(getattr(intent, "meta", None) or {})

        dp_key = (ts.date(), sym)
        charge_dp = (not inst.is_deriv) and intent.product.value == "CNC" and intent.side == Side.SELL and (dp_key not in self._dp_charged)
        if cost_breakdown is None:
            cost_breakdown = self.costs.fill_cost(
                price, qty, intent.side.value, intent.product, inst.segment, inst.instrument_type, charge_dp=charge_dp
            )
        if charge_dp and cost_breakdown.get("dp_charge", 0.0) > 0:
            self._dp_charged.add(dp_key)
        total_cost = sum(cost_breakdown.values())

        pos = self.positions.setdefault(sym, Position(symbol=sym))
        prev_qty = pos.quantity
        margin_rate, opens_short_option = self._margin_for_fill(sym, inst, intent, prev_qty, price, ts)
        acc = apply_fill_accounting(
            prev_qty=prev_qty,
            prev_avg=pos.avg_price,
            fill_qty=qty,
            side_sign=intent.side.sign,
            price=price,
            total_cost=total_cost,
            margin_rate=margin_rate,
        )

        if acc.opened_or_scaled:
            if -acc.cash_delta > self.cash:
                self._bump_skip("rejected_margin", ts)
                self._rejected_count += 1
                self.order_log.append(_order_row(ts, intent, "rejected", "insufficient capital"))
                return False
            self.cash += acc.cash_delta
            self._register_bracket(sym, intent, acc.new_avg_price, acc.new_qty, ts)
            if opens_short_option:
                self._note_short_option_entry(sym, inst, margin_rate)
                if self._hedge_for(sym, qty)[0]:
                    self._bump_skip("hedged_short_option_entries", ts)
            if prev_qty == 0 and not opens_short_option and margin_rate != inst.margin_pct:
                self._margin_override[sym] = margin_rate  # intraday leverage / futures by product: adds and the exit use the entry's rate
            if prev_qty == 0:
                self._hold_bars[sym] = 0
                self._hold_last_date.pop(sym, None)
                pos.avg_price = acc.new_avg_price
                pos.opened_at = ts
                pos.product = intent.product
                pos.tag = intent.tag or pos.tag
                self._open_trades[(sym, pos.tag)] = {
                    "entry_price": acc.new_avg_price,
                    "entry_ts": ts,
                    "quantity": qty,
                    "side": intent.side,
                    "costs": total_cost,
                    "meta": dict(getattr(intent, "meta", None) or {}),
                }
            else:
                pos.avg_price = acc.new_avg_price
                key = (sym, pos.tag)
                if key in self._open_trades:
                    self._open_trades[key]["quantity"] += qty
                    self._open_trades[key]["costs"] += total_cost
                    self._open_trades[key].setdefault("meta", {}).update(getattr(intent, "meta", None) or {})
                    # CR-06: keep the round-turn entry price consistent with the
                    # weighted average used for PnL arithmetic
                    self._open_trades[key]["entry_price"] = pos.avg_price
            pos.quantity = acc.new_qty

        else:  # closing / reducing, possibly with a reversal leftover
            # CR-06: validate the reversal's leftover margin BEFORE mutating cash,
            # so an underfunded flip is rejected atomically (no negative cash).
            if acc.reversed_side and self.cash + acc.cash_delta < 0:
                self.order_log.append(_order_row(ts, intent, "rejected", "insufficient capital"))
                return False
            # QS-STR-09: selling a long option that covers a short moves that short back towards naked margin
            rerate: dict[str, float] = {}
            extra_margin = 0.0
            if prev_qty > 0 and inst.instrument_type.upper().startswith("OPT"):
                rerate = self._rerate_shorts_after_long_change(sym, -acc.closed_qty, ts)
                extra_margin = sum(abs(self.positions[s].quantity) * self.positions[s].avg_price * (r - self._margin_override[s])
                                   for s, r in rerate.items())
                if extra_margin and order.from_strategy and self.cash + acc.cash_delta < extra_margin:
                    self._bump_skip("rejected_margin", ts)
                    self._rejected_count += 1
                    self.order_log.append(_order_row(ts, intent, "rejected", "closing this hedge needs more margin for the short it covers"))
                    return False
            avg = pos.avg_price
            self.cash += acc.cash_delta - extra_margin
            for s_sym, r in rerate.items():
                self._margin_override[s_sym] = r
            if extra_margin and not order.from_strategy:
                self._bump_skip("hedge_closed_before_short", ts)

            key = (sym, pos.tag)
            entry = self._open_trades.get(key)
            if entry is None:
                entry = {
                    "entry_price": avg,
                    "entry_ts": pos.opened_at or ts,
                    "quantity": abs(prev_qty),
                    "side": Side.BUY if prev_qty > 0 else Side.SELL,
                    "costs": 0.0,
                    "meta": {},
                }
            # HIGH-01: pro-rate entry costs across partial exits (matching PortfolioState.apply)
            frac = min(acc.closed_qty / max(abs(prev_qty), 1), 1.0)
            entry_cost_share = entry.get("costs", 0.0) * frac
            entry["costs"] = max(0.0, entry.get("costs", 0.0) - entry_cost_share)
            entry["quantity"] = max(0, int(entry.get("quantity", abs(prev_qty))) - acc.closed_qty)
            entry_costs = entry_cost_share + total_cost
            net_pnl = acc.gross_pnl - entry_costs
            self.trades.append(
                {
                    "symbol": sym,
                    "tag": pos.tag or intent.tag,
                    "side": (entry["side"].value if isinstance(entry["side"], Side) else entry["side"]),
                    "quantity": acc.closed_qty,
                    # CR-06: log the weighted average entry so that
                    # gross_pnl == (exit_price - entry_price) * qty * direction
                    "entry_price": avg,
                    "exit_price": price,
                    "entry_ts": entry["entry_ts"],
                    "exit_ts": ts,
                    "gross_pnl": acc.gross_pnl,
                    "costs": entry_costs,
                    "net_pnl": net_pnl,
                    "reason": intent.reason,
                    **_meta_cols({**entry.get("meta", {}), **(getattr(intent, "meta", None) or {})}),
                }
            )
            if self.risk is not None and hasattr(self.risk, "record_fill_pnl"):
                from ..execution.risk import RiskManager

                if isinstance(self.risk, RiskManager):
                    self.risk.record_fill_pnl(net_pnl, now=ts)
                else:
                    self.risk.record_fill_pnl(net_pnl)
            if acc.reversed_side:
                self._open_trades.pop(key, None)
                # leftover opens a fresh round turn in the opposite direction
                pos.avg_price = acc.new_avg_price
                pos.opened_at = ts
                pos.product = intent.product
                pos.tag = intent.tag or pos.tag
                pos.quantity = acc.new_qty
                self._open_trades[(sym, pos.tag)] = {
                    "entry_price": acc.new_avg_price,
                    "entry_ts": ts,
                    "quantity": abs(acc.new_qty),
                    "side": intent.side,
                    "costs": 0.0,
                    "meta": dict(getattr(intent, "meta", None) or {}),
                }
            elif acc.new_qty == 0:
                self._open_trades.pop(key, None)
                self._hold_bars.pop(sym, None)
                self._hold_last_date.pop(sym, None)
                self.positions[sym] = Position(symbol=sym)
            else:
                pos.quantity = acc.new_qty

        if not pos.is_open:
            self._margin_override.pop(sym, None)
            self._brackets.pop(sym, None)
        self.fill_log.append(
            {
                "ts": ts,
                "symbol": sym,
                "side": intent.side.value,
                "quantity": qty,
                "price": price,
                "ref_price": order.ref_price or price,
                "tag": intent.tag,
                "costs": total_cost,
                **cost_breakdown,
                **meta_cols,
            }
        )
        return True

    def _force_close(self, ts: pd.Timestamp, last_prices: dict[str, float]) -> None:
        for sym, pos in list(self.positions.items()):
            if not pos.is_open or sym not in last_prices:
                continue
            inst = self.instruments[sym]
            if (inst.expiry is not None and inst.expiry <= ts.date() and inst.instrument_type.upper().endswith("IDX")
                    and self.index_expiry_exit_days == 0):
                self._settle_at_expiry(sym, pos, inst, ts, last_prices)  # data ends on/after expiry day: settle, don't trade
                continue
            price = last_prices[sym]
            intent = OrderIntent(
                symbol=sym,
                side=Side.SELL if pos.quantity > 0 else Side.BUY,
                quantity=abs(pos.quantity),
                order_type=OrderType.MARKET,
                product=pos.product,
                tag=pos.tag or "force-close",
                reason="end-of-backtest",
            )
            inst = self.instruments[sym]
            order = PendingOrder(intent=intent, emitted_at=ts, instrument=inst)
            fill_price = self._try_fill(order, pd.Series({"open": price, "high": price, "low": price, "close": price}), ts)
            self._apply_fill(order, fill_price if fill_price is not None else price, ts)


def _leg_group(intent: OrderIntent) -> str:
    """Leg-group id from `meta["leg_group"]` ('' = an ordinary single order)."""
    return str((intent.meta or {}).get("leg_group") or "")


def _meta_cols(meta: dict) -> dict:
    """Flatten strategy metadata into stable `meta_*` scalar columns."""
    return {f"meta_{k}": v for k, v in sorted(meta.items()) if isinstance(v, (int, float, bool, str))}


def _order_row(ts: pd.Timestamp, intent: OrderIntent, status: str, reason: str) -> dict:
    return {
        "ts": ts,
        "symbol": intent.symbol,
        "side": intent.side.value,
        "quantity": intent.quantity,
        "order_type": intent.order_type.value,
        "limit_price": intent.limit_price,
        "stop_price": intent.stop_price,
        "tag": intent.tag,
        "status": status,
        "reason": reason,
        **_meta_cols(getattr(intent, "meta", None) or {}),
    }
