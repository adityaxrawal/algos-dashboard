"""TradingLoop: the live/paper event loop that ties feed → strategy → risk → broker.

Same strategy code path as the backtester. Modes:
  paper  — PaperBroker simulates fills at polled LTP ± slippage (default)
  live   — DhanBroker places real orders (requires pip install dhanhq + .env creds)

The loop is deliberately boring: poll quotes, finish bars, ask the strategy,
gate through RiskManager, place orders, journal everything, square off at the
configured time, sleep, repeat.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from datetime import time as dtime

import pandas as pd

from ..backtest.costs import CostModel
from ..backtest.engine import Context
from ..types import Instrument, OrderIntent, OrderType, Position, ProductType, Side
from .broker import Broker
from .feed import QuoteFeed
from .journal import TradeJournal
from .notify import Notifier
from .risk import RiskLimits, RiskManager

logger = logging.getLogger(__name__)

MARKET_OPEN = dtime(9, 15)
MARKET_CLOSE = dtime(15, 30)


@dataclass
class LoopConfig:
    strategy_name: str = "strategy"
    mode: str = "paper"                 # paper | live
    poll_seconds: float = 5.0
    bar_interval_min: int = 5
    square_off: dtime = dtime(15, 0)
    entry_start: dtime = dtime(9, 20)
    entry_end: dtime = dtime(14, 45)
    warmup_days: int = 5                # Dhan intraday window
    max_iterations: int | None = None  # tests use bounded loops
    feed_failure_limit: int = 5         # consecutive empty fetches before safe-mode halt


class LiveBarBuilder:
    """Aggregates polled quotes into OHLCV bars of `interval_min` minutes.

    Bar timestamps follow the backtester convention: the bar is stamped with its
    OPEN time and considered complete once the interval has elapsed.
    """

    def __init__(self, interval_min: int = 5) -> None:
        self.interval = pd.Timedelta(minutes=interval_min)
        self._open_ts: dict[str, pd.Timestamp] = {}
        self._state: dict[str, dict] = {}
        self.completed: list[tuple[str, pd.Series]] = []

    def seed(self, symbol: str, frame: pd.DataFrame) -> None:
        """Deprecated: warmup now loads history directly (with dedupe).

        Kept so older call sites fail loudly rather than silently duplicate bars.
        """
        raise RuntimeError("LiveBarBuilder.seed() is unused: TradingLoop.warmup() loads history directly")

    def update(self, symbol: str, ts: pd.Timestamp, ltp: float, volume_delta: float | None = None) -> None:
        slot = ts.floor(self.interval)
        state = self._state.get(symbol)
        if state is None or self._open_ts[symbol] != slot:
            if state is not None:
                self._finalize(symbol)
            self._open_ts[symbol] = slot
            self._state[symbol] = {"open": ltp, "high": ltp, "low": ltp, "close": ltp,
                                   "volume": float(volume_delta or 0.0)}
            return
        state["high"] = max(state["high"], ltp)
        state["low"] = min(state["low"], ltp)
        state["close"] = ltp
        if volume_delta is not None:
            state["volume"] += float(volume_delta)

    def flush_open_bars(self) -> list[tuple[str, pd.Series]]:
        """Force-complete any in-progress bars (session end / shutdown)."""
        for sym in list(self._state):
            self._finalize(sym)
        return self.drain()

    def drain(self) -> list[tuple[str, pd.Series]]:
        out = self.completed
        self.completed = []
        return out

    def _finalize(self, symbol: str) -> None:
        state = self._state.pop(symbol, None)
        slot = self._open_ts.pop(symbol, None)
        if state is None or slot is None:
            return
        self.completed.append((symbol, pd.Series(state, name=slot)))


@dataclass
class PortfolioState:
    cash: float
    positions: dict[str, Position] = field(default_factory=dict)

    def apply(self, symbol: str, side: Side, qty: int, price: float, costs: float, margin_rate: float,
              tag: str, ts: pd.Timestamp, product: ProductType = ProductType.INTRADAY) -> dict | None:
        """Update cash/position from a fill. Returns a realized trade dict when a round turn closes."""
        signed = qty * side.sign
        pos = self.positions.setdefault(symbol, Position(symbol=symbol))
        prev = pos.quantity
        realized = None

        if prev == 0 or prev * signed > 0:
            self.cash -= price * qty * margin_rate + costs
            if prev == 0:
                pos.avg_price = price
                pos.opened_at = ts
                pos.tag = tag or pos.tag
                pos.product = product
            else:
                pos.avg_price = (pos.avg_price * abs(prev) + price * qty) / (abs(prev) + qty)
            pos.quantity = prev + signed
        else:
            closed = min(abs(prev), qty)
            direction = 1 if prev > 0 else -1
            gross = (price - pos.avg_price) * closed * direction
            self.cash += closed * pos.avg_price * margin_rate + gross - costs
            realized = {
                "symbol": symbol, "tag": pos.tag or tag,
                "side": Side.BUY.value if prev > 0 else Side.SELL.value,
                "quantity": closed, "entry_price": pos.avg_price, "exit_price": price,
                "entry_ts": pos.opened_at, "exit_ts": ts,
                "gross_pnl": gross, "costs": costs, "net_pnl": gross - costs, "reason": tag,
            }
            new_qty = prev + signed
            if new_qty == 0:
                self.positions[symbol] = Position(symbol=symbol)
            elif new_qty * prev < 0:
                pos.quantity = new_qty
                pos.avg_price = price
                pos.opened_at = ts
            else:
                pos.quantity = new_qty
        return realized

    def equity(self, prices: dict[str, float], margin_rates: dict[str, float]) -> float:
        value = self.cash
        for sym, pos in self.positions.items():
            if not pos.is_open or sym not in prices:
                continue
            rate = margin_rates.get(sym, 1.0)
            value += abs(pos.quantity) * pos.avg_price * rate + (prices[sym] - pos.avg_price) * pos.quantity
        return value


class TradingLoop:
    def __init__(
        self,
        strategy,
        broker: Broker,
        feed: QuoteFeed,
        instruments: dict[str, Instrument],
        config: LoopConfig | None = None,
        cost_model: CostModel | None = None,
        starting_capital: float = 300_000.0,
        risk: RiskManager | None = None,
        journal: TradeJournal | None = None,
        notifier: Notifier | None = None,
        clock=None,
    ) -> None:
        self.strategy = strategy
        self.broker = broker
        self.feed = feed
        self.instruments = instruments
        self.cfg = config or LoopConfig()
        self.costs = cost_model or CostModel()
        self._clock = clock or (lambda: pd.Timestamp.now(tz="Asia/Kolkata"))
        self.risk = risk or RiskManager(
            RiskLimits(entry_start=self.cfg.entry_start, entry_end=self.cfg.entry_end, square_off=self.cfg.square_off),
            clock=self._clock,
        )
        self.journal = journal or TradeJournal()
        self.notifier = notifier or Notifier()
        self.portfolio = PortfolioState(cash=starting_capital)
        self.history: dict[str, pd.DataFrame] = {s: pd.DataFrame(columns=["open", "high", "low", "close", "volume"]) for s in instruments}
        self.prices: dict[str, float] = {}
        self.bars = LiveBarBuilder(self.cfg.bar_interval_min)
        self._square_off_done = False
        self._started = False
        self._feed_failures = 0

    # ---- lifecycle --------------------------------------------------------

    def warmup(self) -> None:
        today = date.today()
        from_date = (today - timedelta(days=self.cfg.warmup_days * 2)).isoformat()
        to_date = today.isoformat()
        for sym in self.instruments:
            frame = self.feed.history(sym, self.cfg.bar_interval_min, from_date, to_date)
            if frame is not None and not frame.empty:
                # CR-07/CR-11: validate + dedupe on ingestion; do NOT also seed
                # the bar builder (that used to replay these bars a second time).
                # Timestamp tz enters at the feed boundary (DhanClient -> IST).
                from ..data.quality import validate_ohlcv

                self.history[sym] = validate_ohlcv(frame)
                self.prices[sym] = float(self.history[sym]["close"].iloc[-1])
        self.reconcile_startup()
        self.strategy.on_start(self._context())
        self._started = True
        logger.info("warmup done: %s", {s: len(f) for s, f in self.history.items()})

    def reconcile_startup(self) -> None:
        """Adopt broker-side positions the loop does not know about (restart).

        Without this, a restarted loop would double-order against live holdings.
        Recovered positions are marked with tag "recovered": strategies flatten
        unknown-position state, and the square-off timer still applies.
        """
        try:
            broker_pos = self.broker.positions()
        except Exception:  # noqa: BLE001 - paper brokers without state, offline runs
            return
        for sym, qty in broker_pos.items():
            if not qty or sym in self.portfolio.positions and self.portfolio.positions[sym].is_open:
                continue
            price = self.prices.get(sym, 0.0)
            self.portfolio.positions[sym] = Position(
                symbol=sym, quantity=int(qty), avg_price=price,
                product=ProductType.INTRADAY, tag="recovered",
            )
            msg = f"[{self.cfg.strategy_name}] recovered open position {sym} x{qty} from broker at startup"
            logger.warning(msg)
            self.notifier.send(msg, level="error")

    def run(self) -> None:
        if not self._started:
            self.warmup()
        iterations = 0
        while self.cfg.max_iterations is None or iterations < self.cfg.max_iterations:
            iterations += 1
            now_ts = pd.Timestamp(self._clock())
            now_time = now_ts.tz_convert("Asia/Kolkata").time() if now_ts.tzinfo else now_ts.time()

            if not self._square_off_done and now_time >= self.cfg.square_off:
                self.square_off()
            if now_time >= MARKET_CLOSE:
                break
            self.run_once(now_ts)
            time.sleep(self.cfg.poll_seconds)

        self.shutdown()

    def run_once(self, now_ts: pd.Timestamp) -> None:
        quotes = self.feed.fetch(list(self.instruments))
        if not quotes:
            # CR-12 (ops): surface a dead feed and halt new risk instead of
            # silently trading on stale prices
            self._feed_failures += 1
            if self._feed_failures >= self.cfg.feed_failure_limit:
                self.notifier.kill_switch(
                    self.cfg.strategy_name,
                    f"market feed down ({self._feed_failures} consecutive empty fetches)",
                )
                self.risk.engage_kill_switch()
            return
        self._feed_failures = 0
        for sym, quote in quotes.items():
            self.prices[sym] = quote.ltp
            self.bars.update(sym, now_ts, quote.ltp, quote.volume)

        for sym, bar in self.bars.drain():
            self._append_bar(sym, bar)

        ctx = self._context(now_ts)
        intents = self.strategy.on_bar(ctx) or []
        for intent in intents:
            self._execute(intent, now_ts)

    def square_off(self) -> None:
        """EOD flatten — INTRADAY (MIS) positions only.

        CNC/MARGIN positions belong to multi-day swing strategies (S3/S5) and
        must survive the session close; the strategy's own stops/time exits
        manage them.
        """
        logger.info("square-off triggered")
        for sym, pos in list(self.portfolio.positions.items()):
            if not pos.is_open or pos.product != ProductType.INTRADAY:
                continue
            intent = OrderIntent(
                symbol=sym,
                side=Side.SELL if pos.quantity > 0 else Side.BUY,
                quantity=abs(pos.quantity),
                order_type=OrderType.MARKET,
                product=pos.product,
                tag=pos.tag or "square-off",
                reason="time exit",
            )
            self._execute(intent, pd.Timestamp(self._clock()))
        for sym, bar in self.bars.flush_open_bars():
            self._append_bar(sym, bar)
        self._square_off_done = True
        self.notifier.send(f"[{self.cfg.strategy_name}] squared off intraday positions")

    def shutdown(self) -> None:
        if not self._square_off_done:
            self.square_off()
        self.strategy.on_end(self._context())
        logger.info("loop finished | cash=%.0f | positions=%s", self.portfolio.cash, self.broker.positions())

    # ---- internals --------------------------------------------------------

    def _append_bar(self, sym: str, bar: pd.Series) -> None:
        row = pd.DataFrame([bar.values], columns=list(bar.index), index=pd.DatetimeIndex([bar.name]))
        frame = self.history[sym]
        if frame.empty:
            self.history[sym] = row
            return
        # CR-07: an in-progress bar from warmup may be rebuilt live — keep the
        # latest version instead of duplicating the timestamp.
        if row.index[0] in frame.index:
            frame = frame.drop(index=row.index[0])
        self.history[sym] = pd.concat([frame, row])

    def _execute(self, intent: OrderIntent, now_ts: pd.Timestamp) -> None:
        margin_rate = self.instruments[intent.symbol].margin_pct
        equity = self.portfolio.equity(self.prices, {s: i.margin_pct for s, i in self.instruments.items()})
        ref_price = self.prices.get(intent.symbol, 0.0)
        rejection = self.risk.approve(
            intent, self.portfolio.cash, equity, self.portfolio.positions, ref_price
        )
        if rejection:
            self.journal.log_order(self.cfg.strategy_name, self.cfg.mode, {
                "symbol": intent.symbol, "side": intent.side.value, "quantity": intent.quantity,
                "status": "rejected", "reason": rejection,
            })
            self.notifier.rejection(self.cfg.strategy_name, intent.symbol, rejection)
            return

        result = self.broker.place(intent, self.instruments[intent.symbol], ref_price)
        if not result.ok:
            self.journal.log_order(self.cfg.strategy_name, self.cfg.mode, {
                "symbol": intent.symbol, "side": intent.side.value, "quantity": intent.quantity,
                "order_type": intent.order_type.value, "status": "rejected",
                "order_id": result.order_id, "reason": result.message or intent.reason,
            })
            self.notifier.rejection(self.cfg.strategy_name, intent.symbol, result.message)
            return

        if result.fill is None:
            # accepted by the venue but not yet filled: do NOT touch portfolio state
            self.journal.log_order(self.cfg.strategy_name, self.cfg.mode, {
                "symbol": intent.symbol, "side": intent.side.value, "quantity": intent.quantity,
                "order_type": intent.order_type.value, "status": "pending",
                "order_id": result.order_id, "reason": result.message or intent.reason,
            })
            self.notifier.send(
                f"[{self.cfg.strategy_name}] order {result.order_id} {intent.side.value} "
                f"{intent.symbol} x{intent.quantity}: {result.message}"
            )
            return

        self.journal.log_order(self.cfg.strategy_name, self.cfg.mode, {
            "symbol": intent.symbol, "side": intent.side.value, "quantity": intent.quantity,
            "order_type": intent.order_type.value, "status": "filled",
            "order_id": result.order_id, "reason": result.message or intent.reason,
        })

        fill = result.fill
        self.journal.log_fill(self.cfg.strategy_name, self.cfg.mode, fill, reason=intent.reason)
        realized = self.portfolio.apply(
            fill.symbol, fill.side, fill.quantity, fill.price, fill.total_cost,
            margin_rate, intent.tag or intent.reason, now_ts, product=intent.product,
        )
        if realized:
            self.journal.log_trade(self.cfg.strategy_name, self.cfg.mode, realized)
            self.risk.record_fill_pnl(realized["net_pnl"])
        self.notifier.fill(self.cfg.strategy_name, fill.side.value, fill.symbol, fill.quantity, fill.price)

    def _context(self, now_ts: pd.Timestamp | None = None) -> Context:
        margin_rates = {s: i.margin_pct for s, i in self.instruments.items()}
        return Context(
            now=now_ts or pd.Timestamp(self._clock()),
            cash=self.portfolio.cash,
            equity=self.portfolio.equity(self.prices, margin_rates),
            history=self.history,
            last_prices=self.prices,
            positions=self.portfolio.positions,
            instruments=self.instruments,
        )
