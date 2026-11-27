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
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np
import pandas as pd

from ..accounting import apply_fill_accounting, mark_to_market_equity
from ..types import (
    Instrument,
    OrderIntent,
    OrderType,
    Position,
    ProductType,
    Side,
)
from .costs import CostModel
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

    def summary(self) -> dict:
        return self.metrics.as_dict()


class BacktestEngine:
    def __init__(
        self,
        instruments: dict[str, Instrument],
        cost_model: CostModel | None = None,
        starting_capital: float = 300_000.0,
        risk: RiskGate | None = None,
        order_ttl_bars: int = 1,
        universe=None,
    ) -> None:
        self.instruments = instruments
        self.costs = cost_model or CostModel()
        self.starting_capital = starting_capital
        self.risk = risk
        self.order_ttl_bars = order_ttl_bars
        self.universe = universe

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
        timeline = sorted(set().union(*[set(df.index) for df in data.values()]))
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
            sym: (df.index.asi8 if getattr(df.index, "unit", "ns") == "ns" else df.index.as_unit("ns").asi8)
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
                    if int(ts_arr[new_pos - 1]) == ts_i8:
                        present_bars[sym] = new_pos - 1
            self._last_prices = last_prices

            if is_intraday and ts.date() != prev_date:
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
            for intent in intents:
                if allowed is not None and intent.symbol not in allowed:
                    continue
                self._queue(intent, ts, visible_prices.get(intent.symbol, 0.0))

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
        return BacktestResult(
            equity=equity,
            trades=trades_df,
            orders=pd.DataFrame(self.order_log),
            fills=pd.DataFrame(self.fill_log),
            metrics=compute_metrics(
                equity, trades_df, self.starting_capital, invested=invested, benchmark_equity=bench_series
            ),
            final_cash=self.cash,
            final_positions=dict(self.positions),
        )

    def _invested_capital(self) -> float:
        return sum(
            abs(pos.quantity) * pos.avg_price * self.instruments[sym].margin_pct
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
                    order, pd.Series({"open": price, "high": price, "low": price, "close": price})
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
            fill_price = self._try_fill(order, pd.Series({"open": price, "high": price, "low": price, "close": price}))
            self._apply_fill(order, fill_price if fill_price is not None else price, ts)
            self.pending = [
                o for o in self.pending
                if not (o.intent.symbol == sym and o.intent.product == ProductType.INTRADAY)
            ]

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
        )

    def _equity(self, last_prices: dict[str, float]) -> float:
        margin_rates = {s: i.margin_pct for s, i in self.instruments.items()}
        return mark_to_market_equity(self.cash, self.positions, last_prices, margin_rates)

    def _queue(self, intent: OrderIntent, ts: pd.Timestamp, ref_price: float = 0.0) -> None:
        if intent.quantity <= 0:
            return
        inst = self.instruments[intent.symbol]
        reason = self._risk_approve(intent, ts, ref_price, inst.lot_size)
        if reason:
            self.order_log.append(_order_row(ts, intent, "rejected", reason))
            return
        self.pending.append(PendingOrder(intent=intent, emitted_at=ts, instrument=inst))
        self.order_log.append(_order_row(ts, intent, "queued", ""))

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

        ordered = sorted(self.pending, key=_priority)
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
            fill_price = self._try_fill(order, bar)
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
            elif order.bars_held > self.order_ttl_bars:
                self.order_log.append(_order_row(ts, order.intent, "expired", ""))
            else:
                still.append(order)
        self.pending = still

    def _try_fill(self, order: PendingOrder, bar: pd.Series) -> float | None:
        intent = order.intent
        side = intent.side
        tick = order.instrument.tick_size
        o, high, low = float(bar["open"]), float(bar["high"]), float(bar["low"])

        if intent.order_type == OrderType.MARKET:
            return self.costs.slippage_price(o, side.value, tick_size=tick)

        if intent.order_type == OrderType.LIMIT and intent.limit_price is not None:
            lim = intent.limit_price
            if side == Side.BUY and low <= lim:
                return self.costs.slippage_price(min(o, lim), side.value, tick_size=tick)
            if side == Side.SELL and high >= lim:
                return self.costs.slippage_price(max(o, lim), side.value, tick_size=tick)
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
            return self.costs.slippage_price(raw, side.value, tick_size=tick)
        return None

    def _apply_fill(self, order: PendingOrder, price: float, ts: pd.Timestamp) -> None:
        intent = order.intent
        sym = intent.symbol
        inst = order.instrument
        qty = intent.quantity

        dp_key = (ts.date(), sym)
        charge_dp = (not inst.is_deriv) and intent.product.value == "CNC" and intent.side == Side.SELL and (dp_key not in self._dp_charged)
        cost_breakdown = self.costs.fill_cost(
            price, qty, intent.side.value, intent.product, inst.segment, inst.instrument_type, charge_dp=charge_dp
        )
        if charge_dp and cost_breakdown.get("dp_charge", 0.0) > 0:
            self._dp_charged.add(dp_key)
        total_cost = sum(cost_breakdown.values())

        pos = self.positions.setdefault(sym, Position(symbol=sym))
        prev_qty = pos.quantity
        acc = apply_fill_accounting(
            prev_qty=prev_qty,
            prev_avg=pos.avg_price,
            fill_qty=qty,
            side_sign=intent.side.sign,
            price=price,
            total_cost=total_cost,
            margin_rate=inst.margin_pct,
        )

        if acc.opened_or_scaled:
            if -acc.cash_delta > self.cash:
                self.order_log.append(_order_row(ts, intent, "rejected", "insufficient capital"))
                return
            self.cash += acc.cash_delta
            if prev_qty == 0:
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
                }
            else:
                pos.avg_price = acc.new_avg_price
                key = (sym, pos.tag)
                if key in self._open_trades:
                    self._open_trades[key]["quantity"] += qty
                    self._open_trades[key]["costs"] += total_cost
                    # CR-06: keep the round-turn entry price consistent with the
                    # weighted average used for PnL arithmetic
                    self._open_trades[key]["entry_price"] = pos.avg_price
            pos.quantity = acc.new_qty

        else:  # closing / reducing, possibly with a reversal leftover
            # CR-06: validate the reversal's leftover margin BEFORE mutating cash,
            # so an underfunded flip is rejected atomically (no negative cash).
            if acc.reversed_side and self.cash + acc.cash_delta < 0:
                self.order_log.append(_order_row(ts, intent, "rejected", "insufficient capital"))
                return
            avg = pos.avg_price
            self.cash += acc.cash_delta

            key = (sym, pos.tag)
            entry = self._open_trades.get(key)
            if entry is None:
                entry = {
                    "entry_price": avg,
                    "entry_ts": pos.opened_at or ts,
                    "quantity": abs(prev_qty),
                    "side": Side.BUY if prev_qty > 0 else Side.SELL,
                    "costs": 0.0,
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
                }
            elif acc.new_qty == 0:
                self._open_trades.pop(key, None)
                self.positions[sym] = Position(symbol=sym)
            else:
                pos.quantity = acc.new_qty

        self.fill_log.append(
            {
                "ts": ts,
                "symbol": sym,
                "side": intent.side.value,
                "quantity": qty,
                "price": price,
                "tag": intent.tag,
                "costs": total_cost,
                **cost_breakdown,
            }
        )

    def _force_close(self, ts: pd.Timestamp, last_prices: dict[str, float]) -> None:
        for sym, pos in list(self.positions.items()):
            if not pos.is_open or sym not in last_prices:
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
            fill_price = self._try_fill(order, pd.Series({"open": price, "high": price, "low": price, "close": price}))
            self._apply_fill(order, fill_price if fill_price is not None else price, ts)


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
    }
