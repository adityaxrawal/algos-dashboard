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

import pandas as pd

from ..types import (
    Instrument,
    OrderIntent,
    OrderType,
    Position,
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

    def history_of(self, symbol: str, n: int | None = None) -> pd.DataFrame:
        frame = self.history[symbol]
        return frame if n is None else frame.iloc[-n:]

    def last_price(self, symbol: str) -> float:
        return self.last_prices[symbol]

    def position(self, symbol: str) -> Position:
        return self.positions.get(symbol) or Position(symbol=symbol)

    def instrument(self, symbol: str) -> Instrument:
        return self.instruments[symbol]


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
    ) -> None:
        self.instruments = instruments
        self.costs = cost_model or CostModel()
        self.starting_capital = starting_capital
        self.risk = risk
        self.order_ttl_bars = order_ttl_bars

        self.cash = starting_capital
        self.positions: dict[str, Position] = {}
        self.pending: list[PendingOrder] = []
        self.trades: list[dict] = []
        self.fill_log: list[dict] = []
        self.order_log: list[dict] = []
        # (symbol, tag) -> entry state for the current round turn
        self._open_trades: dict[tuple[str, str], dict] = {}
        self._last_prices: dict[str, float] = {}

    # ---- public API -------------------------------------------------------

    def run(self, strategy, data: dict[str, pd.DataFrame]) -> BacktestResult:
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
        # CR (Phase 4): zero-copy prefix views instead of per-bar pd.concat
        cursors: dict[str, int] = {sym: 0 for sym in data}
        last_prices: dict[str, float] = {}
        equity_curve: list[tuple[pd.Timestamp, float]] = []

        def _prefixes() -> dict[str, pd.DataFrame]:
            return {sym: df.iloc[: cursors[sym]] for sym, df in data.items()}

        strategy.on_start(self._context(timeline[0], _prefixes(), last_prices))

        for ts in timeline:
            for sym, df in data.items():
                new_pos = int(df.index.searchsorted(ts, side="right"))
                if new_pos > cursors[sym]:
                    cursors[sym] = new_pos
                    last_prices[sym] = float(df["close"].iloc[new_pos - 1])
            self._last_prices = last_prices

            self._resolve_pending(ts, data)

            ctx = self._context(ts, _prefixes(), last_prices)
            intents = strategy.on_bar(ctx) or []
            for intent in intents:
                self._queue(intent, ts, last_prices.get(intent.symbol, 0.0))

            equity_curve.append((ts, self._equity(last_prices)))

        self._force_close(timeline[-1], last_prices)
        # CR-06: the final equity point must include force-close fills/costs
        if equity_curve:
            equity_curve[-1] = (timeline[-1], self._equity(last_prices))
        strategy.on_end(self._context(timeline[-1], _prefixes(), last_prices))

        equity = pd.Series(dict(equity_curve), name="equity")
        trades_df = pd.DataFrame(self.trades)
        return BacktestResult(
            equity=equity,
            trades=trades_df,
            orders=pd.DataFrame(self.order_log),
            fills=pd.DataFrame(self.fill_log),
            metrics=compute_metrics(equity, trades_df, self.starting_capital),
            final_cash=self.cash,
            final_positions=dict(self.positions),
        )

    # ---- internals -------------------------------------------------------

    def _context(self, ts, seen, last_prices) -> Context:
        return Context(
            now=ts,
            cash=self.cash,
            equity=self._equity(last_prices),
            history=seen,
            last_prices=last_prices,
            positions=self.positions,
            instruments=self.instruments,
        )

    def _equity(self, last_prices: dict[str, float]) -> float:
        value = self.cash
        for sym, pos in self.positions.items():
            if not pos.is_open or sym not in last_prices:
                continue
            inst = self.instruments[sym]
            margin_rate = inst.margin_pct
            tied = abs(pos.quantity) * pos.avg_price * margin_rate
            unrealized = (last_prices[sym] - pos.avg_price) * pos.quantity
            value += tied + unrealized
        return value

    def _queue(self, intent: OrderIntent, ts: pd.Timestamp, ref_price: float = 0.0) -> None:
        if intent.quantity <= 0:
            return
        inst = self.instruments[intent.symbol]
        reason = (
            self.risk.approve(intent, self.cash, self._equity(self._last_prices), self.positions, ref_price)
            if self.risk
            else None
        )
        if reason:
            self.order_log.append(_order_row(ts, intent, "rejected", reason))
            return
        self.pending.append(PendingOrder(intent=intent, emitted_at=ts, instrument=inst))
        self.order_log.append(_order_row(ts, intent, "queued", ""))

    def _resolve_pending(self, ts: pd.Timestamp, data: dict[str, pd.DataFrame]) -> None:
        still: list[PendingOrder] = []
        for order in self.pending:
            sym = order.intent.symbol
            order.bars_held += 1
            if ts not in data[sym].index:
                still.append(order)
                continue
            bar = data[sym].loc[ts]
            fill_price = self._try_fill(order, bar)
            if fill_price is not None:
                self._apply_fill(order, fill_price, ts)
            elif order.bars_held > self.order_ttl_bars:
                self.order_log.append(_order_row(ts, order.intent, "expired", ""))
            else:
                still.append(order)
        self.pending = still

    def _try_fill(self, order: PendingOrder, bar: pd.Series) -> float | None:
        intent = order.intent
        side = intent.side
        o, high, low = float(bar["open"]), float(bar["high"]), float(bar["low"])

        if intent.order_type == OrderType.MARKET:
            return self.costs.slippage_price(o, side.value)

        if intent.order_type == OrderType.LIMIT and intent.limit_price is not None:
            lim = intent.limit_price
            if side == Side.BUY and low <= lim:
                return self.costs.slippage_price(min(o, lim), side.value)
            if side == Side.SELL and high >= lim:
                return self.costs.slippage_price(max(o, lim), side.value)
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
                    return self.costs.slippage_price(lim, side.value)
                if side == Side.SELL and raw < lim:
                    return self.costs.slippage_price(lim, side.value)
            return self.costs.slippage_price(raw, side.value)
        return None

    def _apply_fill(self, order: PendingOrder, price: float, ts: pd.Timestamp) -> None:
        intent = order.intent
        sym = intent.symbol
        inst = order.instrument
        qty = intent.quantity
        signed = qty * intent.side.sign

        cost_breakdown = self.costs.fill_cost(
            price, qty, intent.side.value, intent.product, inst.segment, inst.instrument_type
        )
        total_cost = sum(cost_breakdown.values())

        pos = self.positions.setdefault(sym, Position(symbol=sym))
        prev_qty = pos.quantity
        new_qty = prev_qty + signed
        margin_rate = inst.margin_pct

        opening = prev_qty == 0 or (prev_qty > 0 and signed > 0) or (prev_qty < 0 and signed < 0)

        if opening:
            required = price * qty * margin_rate + total_cost
            if required > self.cash:
                self.order_log.append(_order_row(ts, intent, "rejected", "insufficient capital"))
                return
            self.cash -= required
            if prev_qty == 0:
                pos.avg_price = price
                pos.opened_at = ts
                pos.product = intent.product
                pos.tag = intent.tag or pos.tag
                self._open_trades[(sym, pos.tag)] = {
                    "entry_price": price,
                    "entry_ts": ts,
                    "quantity": qty,
                    "side": intent.side,
                    "costs": total_cost,
                }
            else:
                total_units = abs(prev_qty) + qty
                pos.avg_price = (pos.avg_price * abs(prev_qty) + price * qty) / total_units
                key = (sym, pos.tag)
                if key in self._open_trades:
                    self._open_trades[key]["quantity"] += qty
                    self._open_trades[key]["costs"] += total_cost
                    # CR-06: keep the round-turn entry price consistent with the
                    # weighted average used for PnL arithmetic
                    self._open_trades[key]["entry_price"] = pos.avg_price
            pos.quantity = new_qty

        else:  # closing / reducing, possibly with a reversal leftover
            closed = min(abs(prev_qty), qty)
            direction = 1 if prev_qty > 0 else -1
            avg = pos.avg_price
            gross = (price - avg) * closed * direction
            released_margin = closed * avg * margin_rate
            reverses = new_qty * prev_qty < 0
            leftover = abs(new_qty) if reverses else 0
            delta = released_margin + gross - total_cost
            if reverses:
                delta -= price * leftover * margin_rate
            # CR-06: validate the reversal's leftover margin BEFORE mutating cash,
            # so an underfunded flip is rejected atomically (no negative cash).
            if reverses and self.cash + delta < 0:
                self.order_log.append(_order_row(ts, intent, "rejected", "insufficient capital"))
                return
            self.cash += delta

            key = (sym, pos.tag)
            entry = self._open_trades.pop(key, None) or {
                "entry_price": avg,
                "entry_ts": pos.opened_at or ts,
                "quantity": closed,
                "side": Side.BUY if prev_qty > 0 else Side.SELL,
                "costs": 0.0,
            }
            entry_costs = entry.get("costs", 0.0) + total_cost
            self.trades.append(
                {
                    "symbol": sym,
                    "tag": pos.tag or intent.tag,
                    "side": (entry["side"].value if isinstance(entry["side"], Side) else entry["side"]),
                    "quantity": closed,
                    # CR-06: log the weighted average entry so that
                    # gross_pnl == (exit_price - entry_price) * qty * direction
                    "entry_price": avg,
                    "exit_price": price,
                    "entry_ts": entry["entry_ts"],
                    "exit_ts": ts,
                    "gross_pnl": gross,
                    "costs": entry_costs,
                    "net_pnl": gross - entry_costs,
                    "reason": intent.reason,
                }
            )
            if reverses:
                # leftover opens a fresh round turn in the opposite direction
                pos.avg_price = price
                pos.opened_at = ts
                pos.product = intent.product
                pos.tag = intent.tag or pos.tag
                pos.quantity = new_qty
                self._open_trades[(sym, pos.tag)] = {
                    "entry_price": price,
                    "entry_ts": ts,
                    "quantity": leftover,
                    "side": intent.side,
                    "costs": 0.0,
                }
            elif new_qty == 0:
                self.positions[sym] = Position(symbol=sym)
            else:
                pos.quantity = new_qty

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
