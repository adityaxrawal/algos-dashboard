"""TradingLoop: the live/paper event loop that ties feed → strategy → risk → broker.

Same strategy code path as the backtester. Modes:
  paper  — PaperBroker simulates fills at polled LTP ± slippage (default)
  live   — DhanBroker places real orders (requires pip install dhanhq + .env creds)

The loop is deliberately boring: poll quotes, finish bars, ask the strategy,
gate through RiskManager, place orders, journal everything, square off at the
configured time, sleep, repeat.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from datetime import time as dtime

import pandas as pd

from ..accounting import apply_fill_accounting, mark_to_market_equity
from ..backtest.contracts import ContractBook
from ..backtest.costs import CostModel
from ..backtest.engine import Context
from ..errors import (
    AuthError,
    classify_exception,
    is_retryable_error,
    report_critical_error,
)
from ..errors import (
    atomic_write_json as _atomic_write_json,
)
from ..logging_setup import log_context
from ..sizing import SizingConfig
from ..types import Instrument, OrderIntent, OrderType, Position, ProductType, Side
from .broker import Broker
from .feed import QuoteFeed
from .journal import TradeJournal
from .notify import Notifier
from .risk import RiskLimits, RiskManager

logger = logging.getLogger(__name__)

MARKET_OPEN = dtime(9, 15)
MARKET_CLOSE = dtime(15, 30)


def leg_group(intent: OrderIntent) -> str:
    """Leg-group id from `meta["leg_group"]` (QS-STR-06); '' for an ordinary single order."""
    return str((intent.meta or {}).get("leg_group") or "")


def scale_entry(intent: OrderIntent, position: int, lot: int, factor: float) -> OrderIntent | None:
    """M23: an order that opens or adds exposure is scaled by the deployment's size factor, down to whole lots (None =
    under one lot: no entry); one that reduces or closes a position is never cut."""
    if factor >= 1.0:
        return intent
    signed = intent.quantity * intent.side.sign
    if position and (position > 0) != (signed > 0):
        return intent  # an exit (or the closing part of a reversal) always goes through at full size
    lot = max(int(lot or 1), 1)
    qty = int(intent.quantity * factor) // lot * lot
    if qty <= 0:
        return None
    return replace(intent, quantity=qty)


@dataclass
class LoopConfig:
    strategy_name: str = "strategy"
    mode: str = "paper"                 # paper | live
    timeframe: str = "intraday"         # intraday | daily
    poll_seconds: float = 5.0
    bar_interval_min: int = 5
    daily_eval_time: dtime = dtime(15, 15)
    square_off: dtime = dtime(15, 0)
    entry_start: dtime = dtime(9, 20)
    entry_end: dtime = dtime(14, 45)
    warmup_days: int = 5                # Dhan intraday window
    daily_warmup_days: int = 90         # daily history lookback for S3/S5 (and the default when a plugin states none)
    # M31.1: the local bar store (the data dir) warm-up reads first; Dhan then only tops up the latest days. None = Dhan only
    store_root: str | None = None
    max_iterations: int | None = None  # tests use bounded loops
    feed_failure_limit: int = 5         # consecutive empty fetches before safe-mode halt
    max_consecutive_errors: int = 3     # consecutive retryable tick errors before halt (Option C)
    order_wait_s: float = 0.5           # bounded synchronous wait before async reconciliation
    reconcile_interval_s: float = 15.0  # continuous periodic broker position/order sync
    enable_protective_stops: bool = False  # exchange-side SL / SL-L placement after fills
    sizing: dict | None = None             # SizingConfig.to_dict(): what ctx.size() returns (UI-selected)
    # M27.1: symbol -> bar minutes for symbols built at another interval than bar_interval_min (e.g. an index signal at
    # 5 while contracts trade at 1); each bar is handed to the strategy only once its own interval has elapsed
    bar_intervals: dict | None = None
    # M26.3: symbol -> margin rate of an INTRADAY equity entry (1 / min(Dhan sheet leverage, Settings cap)); None = cash
    intraday_margin: dict | None = None
    # M23: () -> the deployment's size factor (0, 1], read per order (the edge monitor or the owner change it while it runs)
    size_factor: Callable[[], float] | None = None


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

    def flush_due(self, now_ts: pd.Timestamp) -> list[tuple[str, pd.Series]]:
        """Finalize any open bar whose slot has already elapsed as of `now_ts`."""
        current_slot = now_ts.floor(self.interval)
        for sym in list(self._state):
            if self._open_ts[sym] < current_slot:
                self._finalize(sym)
        return self.drain()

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


class MultiBarBuilder:
    """LiveBarBuilder per bar interval (M27.1); same interface. Symbols not in `intervals` use `default_min`."""

    def __init__(self, default_min: int, intervals: dict[str, int] | None = None) -> None:
        self.intervals = {k: int(v) for k, v in (intervals or {}).items()}
        self._builders = {m: LiveBarBuilder(m) for m in {int(default_min), *self.intervals.values()}}
        self.default_min = int(default_min)

    def interval_for(self, symbol: str) -> int:
        return self.intervals.get(symbol, self.default_min)

    def update(self, symbol: str, ts: pd.Timestamp, ltp: float, volume_delta: float | None = None) -> None:
        self._builders[self.interval_for(symbol)].update(symbol, ts, ltp, volume_delta)

    def flush_due(self, now_ts: pd.Timestamp) -> list[tuple[str, pd.Series]]:
        return [x for b in self._builders.values() for x in b.flush_due(now_ts)]

    def flush_open_bars(self) -> list[tuple[str, pd.Series]]:
        return [x for b in self._builders.values() for x in b.flush_open_bars()]


@dataclass
class PortfolioState:
    cash: float
    positions: dict[str, Position] = field(default_factory=dict)

    def apply(self, symbol: str, side: Side, qty: int, price: float, costs: float, margin_rate: float,
              tag: str, ts: pd.Timestamp, product: ProductType = ProductType.INTRADAY) -> dict | None:
        """Update cash/position from a fill. Returns a realized trade dict when a round turn closes."""
        pos = self.positions.setdefault(symbol, Position(symbol=symbol))
        prev = pos.quantity
        acc = apply_fill_accounting(
            prev_qty=prev,
            prev_avg=pos.avg_price,
            fill_qty=qty,
            side_sign=side.sign,
            price=price,
            total_cost=costs,
            margin_rate=margin_rate,
        )
        self.cash += acc.cash_delta
        realized = None

        if acc.opened_or_scaled:
            if prev == 0:
                pos.opened_at = ts
                pos.tag = tag or pos.tag
                pos.product = product
                pos.entry_costs = costs
            else:
                pos.entry_costs += costs
            pos.avg_price = acc.new_avg_price
            pos.quantity = acc.new_qty
        else:
            frac = acc.closed_qty / abs(prev)
            entry_cost_share = pos.entry_costs * frac
            pos.entry_costs = max(0.0, pos.entry_costs - entry_cost_share)
            total_round_turn_cost = entry_cost_share + costs
            realized = {
                "symbol": symbol, "tag": pos.tag or tag,
                "side": Side.BUY.value if prev > 0 else Side.SELL.value,
                "quantity": acc.closed_qty, "entry_price": pos.avg_price, "exit_price": price,
                "entry_ts": pos.opened_at, "exit_ts": ts,
                "gross_pnl": acc.gross_pnl, "costs": total_round_turn_cost,
                "net_pnl": acc.gross_pnl - total_round_turn_cost, "reason": tag,
            }
            if acc.new_qty == 0:
                self.positions[symbol] = Position(symbol=symbol)
            elif acc.reversed_side:
                pos.quantity = acc.new_qty
                pos.avg_price = acc.new_avg_price
                pos.opened_at = ts
                pos.entry_costs = 0.0
            else:
                pos.quantity = acc.new_qty
        return realized

    def equity(self, prices: dict[str, float], margin_rates: dict[str, float]) -> float:
        return mark_to_market_equity(self.cash, self.positions, prices, margin_rates)


class TradingLoop:
    def __init__(
        self,
        strategy,
        broker: Broker,
        feed: QuoteFeed,
        instruments: dict[str, Instrument],
        config: LoopConfig | None = None,
        cost_model: CostModel | None = None,
        starting_capital: float = 1_000_000.0,
        risk: RiskManager | None = None,
        journal: TradeJournal | None = None,
        notifier: Notifier | None = None,
        clock=None,
        stop_event: threading.Event | None = None,
        on_event=None,
        *,
        fsm=None,
        stop_manager=None,
        calendar=None,
        db_repo=None,
        chain=None,
    ) -> None:
        self.strategy = strategy
        self.broker = broker
        self.feed = feed
        self.instruments = instruments
        self.cfg = config or LoopConfig()
        self._sizing = SizingConfig.from_dict(self.cfg.sizing) if self.cfg.sizing else None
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
        self.daily_history: dict[str, pd.DataFrame] = {}
        self.benchmark_history: dict[str, pd.DataFrame] = {}
        self.prices: dict[str, float] = {}
        self.bars = MultiBarBuilder(self.cfg.bar_interval_min, self.cfg.bar_intervals)
        self._daily_state: dict[str, dict] = {}
        self._daily_date: date | None = None
        self._daily_eval_done: date | None = None
        self._pending_orders: dict[str, dict] = {}
        self._bar_watermarks: dict[str, str] = {}
        self._unknown_broker_positions: dict[str, dict] = {}
        self._last_reconcile_ts: pd.Timestamp | None = None
        self._brackets: dict[str, dict[str, float]] = {}  # software Super Order emulation: symbol -> stop/target/trail/anchor
        self.chain = chain  # LiveChainManager: F&O contracts discovered from the Dhan master (None = no F&O)
        self._margin_override: dict[str, float] = {}  # short option -> margin as a rate on its premium, fixed at entry
        self._positions_reliable = True  # False after a failed broker position read, until the next successful one
        self._square_off_done = False
        self._started = False
        self._paused = False
        self.skip_shutdown_square_off = False  # operator stop with square_off=False: leave positions open
        self.auth_failed = False  # broker rejected our credentials: paused, waiting for a token renewal + resume
        self._stop_event = stop_event or threading.Event()
        self._on_event = on_event
        self._feed_failures = 0
        self._consecutive_errors = 0
        self._last_error: str | None = None
        self._state_lock = threading.RLock()
        self.fsm = fsm
        self.stop_manager = stop_manager
        self.calendar = calendar
        self.db_repo = db_repo
        self._state_path = self.journal.root / f"state-{self.cfg.strategy_name}-{self.cfg.mode}.json"
        self._heartbeat_path = self.journal.root / f"heartbeat-{self.cfg.strategy_name}-{self.cfg.mode}.json"

    def acknowledge_unknown_positions(self) -> None:
        with self._state_lock:
            self._unknown_broker_positions.clear()
            if hasattr(self.risk, "kill_switch"):
                self.risk.kill_switch = False
            self._write_heartbeat("paused" if self._paused else "running")

    def pause(self) -> None:
        with self._state_lock:
            self._paused = True
            self._write_heartbeat("paused")

    def resume(self) -> None:
        with self._state_lock:
            self._paused = False
            self.auth_failed = False  # retry with whatever token is configured now
            self._write_heartbeat("running")

    def request_stop(self) -> None:
        self._stop_event.set()

    def reset_kill_switch(self) -> None:
        with self._state_lock:
            if hasattr(self.risk, "kill_switch"):
                self.risk.kill_switch = False
            self._last_error = None
            self._consecutive_errors = 0
            self._write_heartbeat("paused" if self._paused else "running")

    # ---- lifecycle --------------------------------------------------------

    def _warmup_days(self) -> int:
        """Calendar days of history: the plugin's `warmup_bars` (bars of its timeframe) when it states one, never less
        than the loop's default window (M31.1)."""
        try:
            bars = int(getattr(self.strategy, "warmup_bars", 0) or 0)
        except (TypeError, ValueError):
            bars = 0
        if self.cfg.timeframe == "daily":
            return max(self.cfg.daily_warmup_days, int(bars * 1.5) + 10 if bars else 0)
        sessions = -(-bars * self.cfg.bar_interval_min // 375) if bars else 0  # 375 minutes in an NSE session
        return max(self.cfg.warmup_days * 2, int(sessions * 1.5) + 3 if sessions else 0)

    def _stored(self, sym: str, timeframe: str, from_date: str, to_date: str) -> pd.DataFrame | None:
        if not self.cfg.store_root:
            return None
        from ..data.store import BarStore

        try:
            frame = BarStore(self.cfg.store_root).load(sym, timeframe)
        except Exception as exc:  # noqa: BLE001 - an unreadable or odd-named file falls back to Dhan
            logger.warning("warmup: stored %s %s unreadable (%s); using Dhan", sym, timeframe, exc)
            return None
        if frame is None or frame.empty:
            return None
        days = frame.index.date
        return frame[(days >= date.fromisoformat(from_date)) & (days <= date.fromisoformat(to_date))]

    def _warm_frame(self, sym: str, fetch, timeframe: str, from_date: str, to_date: str) -> pd.DataFrame | None:
        """Stored bars of the window, then Dhan from the last stored day on (it may have been stored part-way)."""
        stored = self._stored(sym, timeframe, from_date, to_date)
        if stored is None or stored.empty:
            return fetch(from_date, to_date)
        fresh = fetch(stored.index[-1].date().isoformat(), to_date)
        if fresh is None or fresh.empty:
            return stored
        if fresh.index.tz is None:
            fresh = fresh.tz_localize(stored.index.tz)
        both = pd.concat([stored[[c for c in fresh.columns if c in stored.columns]], fresh])
        return both[~both.index.duplicated(keep="last")].sort_index()

    def warmup(self) -> None:
        now = pd.Timestamp(self._clock())  # read once: one clock read per warm-up, as before
        today = now.date()
        lookback = self._warmup_days()
        from_date = (today - timedelta(days=lookback)).isoformat()
        to_date = today.isoformat()
        from ..data.quality import validate_ohlcv

        need_daily = self.cfg.timeframe != "daily" and bool(getattr(self.strategy, "needs_daily_history", False))
        daily_from = (today - timedelta(days=self.cfg.daily_warmup_days)).isoformat()
        for sym in self.instruments:
            if self.cfg.timeframe == "daily" and hasattr(self.feed, "daily_history"):
                frame = self._warm_frame(sym, lambda a, b, s=sym: self.feed.daily_history(s, a, b), "daily", from_date, to_date)
            else:
                iv = self.bars.interval_for(sym)
                frame = self._warm_frame(sym, lambda a, b, s=sym, i=iv: self.feed.history(s, i, a, b), f"{iv}m", from_date, to_date)
            if frame is not None and not frame.empty:
                # CR-07/CR-11: validate + dedupe on ingestion; do NOT also seed
                # the bar builder (that used to replay these bars a second time).
                # Timestamp tz enters at the feed boundary (DhanClient -> IST).
                self.history[sym] = validate_ohlcv(frame)
                self.prices[sym] = float(self.history[sym]["close"].iloc[-1])
            if need_daily and hasattr(self.feed, "daily_history"):
                d_frame = self._warm_frame(sym, lambda a, b, s=sym: self.feed.daily_history(s, a, b), "daily", daily_from, to_date)
                if d_frame is not None and not d_frame.empty:
                    self.daily_history[sym] = validate_ohlcv(d_frame)

        bench_sym = getattr(getattr(self.strategy, "cfg", None), "benchmark", "")
        if bench_sym and bench_sym not in self.instruments and hasattr(self.feed, "daily_history"):
            b_frame = self.feed.daily_history(bench_sym, daily_from, to_date)
            if b_frame is not None and not b_frame.empty:
                self.benchmark_history[bench_sym] = validate_ohlcv(b_frame)
        self._refresh_chain(now)
        self.reconcile_startup()
        self.strategy.on_start(self._context())
        self._started = True
        self._write_heartbeat("warmed")
        logger.info("warmup done: %s", {s: len(f) for s, f in self.history.items()})

    def reconcile_startup(self) -> None:
        """Adopt broker-side positions and restore persisted strategy state on restart.

        Restores strategy stops/targets/half_done flags from the atomic state
        snapshot when available so restarts continue managing open positions
        instead of flattening or orphaning them.
        """
        saved_positions = self._restore_state()
        self._restore_risk_from_heartbeat()
        if hasattr(self.broker, "reconcile"):
            pending_tags: list[str] = []
            for meta in saved_positions.values():
                tag = meta.get("tag") if isinstance(meta, dict) else None
                if tag and tag not in pending_tags:
                    pending_tags.append(str(tag))
            for oid in self._pending_orders:
                if oid and oid not in pending_tags:
                    pending_tags.append(str(oid))
            for corr_id in pending_tags:
                try:
                    self.broker.reconcile(corr_id)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("startup reconcile failed for %s: %s", corr_id, exc)
        sec_to_sym = {str(inst.security_id): sym for sym, inst in self.instruments.items()}
        entries: list[dict] = []
        try:
            if hasattr(self.broker, "position_details"):
                entries = self.broker.position_details()
            else:
                broker_pos = self.broker.positions()
                default_prod = ProductType.CNC if self.cfg.timeframe == "daily" else ProductType.INTRADAY
                entries = [
                    {"symbol": k, "quantity": qty, "product": default_prod, "avg_price": 0.0}
                    for k, qty in broker_pos.items()
                ]
        except Exception as exc:
            logger.exception("startup position reconciliation failed")
            if self.cfg.mode == "live":
                self.notifier.send(
                    f"[{self.cfg.strategy_name}] startup reconciliation failed: {exc}",
                    level="error",
                )
            return

        for item in entries:
            raw_sym = str(item.get("symbol", ""))
            sym = raw_sym if raw_sym in self.instruments else sec_to_sym.get(raw_sym, raw_sym)
            qty = int(item.get("quantity", 0) or 0)
            if not sym or not qty or (sym in self.portfolio.positions and self.portfolio.positions[sym].is_open):
                continue
            avg_price = float(item.get("avg_price") or 0.0)
            price = avg_price if avg_price > 0 else self.prices.get(sym, 0.0)
            product = item.get("product")
            if not isinstance(product, ProductType):
                try:
                    product = ProductType(str(product))
                except ValueError:
                    product = ProductType.CNC if self.cfg.timeframe == "daily" else ProductType.INTRADAY
            saved_meta = saved_positions.get(sym, {})
            restored_tag = saved_meta.get("tag") or "recovered"
            if self.cfg.mode == "live" and not saved_meta.get("tag"):
                # Broker holds an unknown pre-existing position not tracked by our saved state:
                # halt new entries until owner explicitly acknowledges.
                self._unknown_broker_positions[sym] = {
                    "symbol": sym,
                    "quantity": qty,
                    "avg_price": price,
                    "product": product.value,
                }
                if hasattr(self.risk, "engage_kill_switch"):
                    self.risk.engage_kill_switch()
                crit = (
                    f"CRITICAL [{self.cfg.strategy_name}] unknown broker position {sym} x{qty} "
                    f"({product.value}); new entries halted pending acknowledgement"
                )
                logger.critical(crit)
                self.notifier.send(crit, level="error")
                continue
            opened_at = pd.Timestamp(saved_meta["opened_at"]) if saved_meta.get("opened_at") else None
            entry_costs = float(saved_meta.get("entry_costs") or 0.0)
            self.portfolio.positions[sym] = Position(
                symbol=sym, quantity=qty, avg_price=price,
                product=product, tag=restored_tag, opened_at=opened_at, entry_costs=entry_costs,
            )
            level = "info" if saved_meta.get("tag") else "error"
            msg = f"[{self.cfg.strategy_name}] recovered open position {sym} x{qty} ({product.value}) tag={restored_tag}"
            logger.warning(msg)
            self.notifier.send(msg, level=level)

    def run(self) -> None:
        worker_id = f"{self.cfg.strategy_name}:{self.cfg.mode}"
        with log_context(worker=worker_id):
            iterations = 0
            try:
                if not self._started:
                    try:
                        self.warmup()
                    except Exception as exc:  # noqa: BLE001
                        self._handle_tick_error(exc, worker_id)
                        return
                while not self._stop_event.is_set() and (
                    self.cfg.max_iterations is None or iterations < self.cfg.max_iterations
                ):
                    iterations += 1
                    now_ts = pd.Timestamp(self._clock())
                    now_time = now_ts.tz_convert("Asia/Kolkata").time() if now_ts.tzinfo else now_ts.time()

                    try:
                        if not self._square_off_done and now_time >= self.cfg.square_off:
                            self.square_off()
                        if now_time >= MARKET_CLOSE:
                            break
                        self.run_once(now_ts)
                        self._consecutive_errors = 0
                        self._last_error = None
                    except Exception as exc:  # noqa: BLE001 - Option C split policy
                        if self._handle_tick_error(exc, worker_id):
                            break
                        if self.cfg.max_iterations is not None and iterations >= self.cfg.max_iterations:
                            break
                        backoff_s = min(max(self.cfg.poll_seconds, 0.25), 1.0 * self._consecutive_errors)
                        if self._stop_event.wait(backoff_s):
                            break
                        continue

                    if self._stop_event.wait(self.cfg.poll_seconds):
                        break
            finally:
                self._safe_shutdown()

    def _handle_tick_error(self, exc: Exception, worker_id: str) -> bool:
        """Option C split policy: fail fast on non-retryable/auth/logic errors, retry bounded transient errors.

        Returns True when the loop must halt immediately.
        """
        app_err = classify_exception(exc)
        self._last_error = f"[{app_err.error_code}] {app_err.message}"
        if isinstance(exc, AuthError):
            # Token expiry mid-session: pause (never retry-loop, never trade) until the operator renews and resumes.
            with self._state_lock:
                self.auth_failed = True
                self._paused = True
                self._write_heartbeat("paused")
            self.notifier.send(f"[{self.cfg.strategy_name}] broker auth failed — PAUSED: {app_err.message}", level="error")
            logger.error("broker auth failure in %s; pausing: %s", worker_id, app_err.message)
            report_critical_error(
                source=f"trading_loop:{worker_id}",
                exc=app_err,
                data_dir=self.journal.root.parent if self.journal is not None else None,
                worker=worker_id,
                dedupe_key=f"loop-auth-{worker_id}",
            )
            return False
        retryable = is_retryable_error(exc)
        data_dir = self.journal.root.parent if self.journal is not None else None

        if not retryable:
            logger.exception("Fatal non-retryable error in %s [%s]; halting immediately", worker_id, app_err.error_code)
            if hasattr(self.risk, "engage_kill_switch"):
                self.risk.engage_kill_switch()
            self.notifier.kill_switch(self.cfg.strategy_name, f"{app_err.error_code}: {app_err.message}")
            report_critical_error(
                source=f"trading_loop:{worker_id}",
                exc=app_err,
                data_dir=data_dir,
                worker=worker_id,
                dedupe_key=f"loop-fatal-{worker_id}-{app_err.error_code}",
            )
            self._write_heartbeat("halted")
            self._stop_event.set()
            return True

        self._consecutive_errors += 1
        logger.warning(
            "Transient error in %s (%d/%d) [%s]: %s",
            worker_id,
            self._consecutive_errors,
            self.cfg.max_consecutive_errors,
            app_err.error_code,
            app_err.message,
        )
        if self._consecutive_errors >= self.cfg.max_consecutive_errors:
            if hasattr(self.risk, "engage_kill_switch"):
                self.risk.engage_kill_switch()
            self.notifier.kill_switch(
                self.cfg.strategy_name,
                f"halted after {self._consecutive_errors} consecutive errors ({app_err.error_code})",
            )
            report_critical_error(
                source=f"trading_loop:{worker_id}",
                exc=app_err,
                data_dir=data_dir,
                worker=worker_id,
                dedupe_key=f"loop-circuit-{worker_id}-{app_err.error_code}",
            )
            self._write_heartbeat("halted")
            self._stop_event.set()
            return True

        if self._on_event is not None:
            try:
                self._on_event(
                    "alert",
                    {"msg": f"Transient error ({self._consecutive_errors}/{self.cfg.max_consecutive_errors}): {app_err.message}", "error_code": app_err.error_code},
                    worker_id,
                )
            except Exception as cb_exc:  # noqa: BLE001
                logger.debug("event callback failed: %s", cb_exc)
        self._write_heartbeat("degraded")
        return False

    def run_once(self, now_ts: pd.Timestamp) -> None:
        with self._state_lock:
            self._run_once_locked(now_ts)

    def _run_once_locked(self, now_ts: pd.Timestamp) -> None:
        if self.auth_failed:
            return  # idle until resume(): do not hammer the broker with a dead token
        settled = self._reconcile_pending(now_ts)
        if not settled:
            self._reconcile_periodic(now_ts)
        self._enforce_physical_settlement(now_ts)
        self._enforce_index_expiry(now_ts)
        raw_quotes = self.feed.fetch(list(self.instruments))
        max_age_s = 86_400.0 if self.cfg.timeframe == "daily" else max(self.cfg.poll_seconds * 12.0, 120.0)
        quotes: dict = {}
        if raw_quotes:
            now_ist = pd.Timestamp(now_ts)
            if now_ist.tzinfo is None:
                now_ist = now_ist.tz_localize("Asia/Kolkata")
            else:
                now_ist = now_ist.tz_convert("Asia/Kolkata")
            for sym, q in raw_quotes.items():
                if q.ts is not None:
                    q_ts = pd.Timestamp(q.ts)
                    if q_ts.tzinfo is None:
                        q_ts = q_ts.tz_localize("Asia/Kolkata")
                    else:
                        q_ts = q_ts.tz_convert("Asia/Kolkata")
                    if (now_ist - q_ts).total_seconds() > max_age_s:
                        logger.warning("dropping stale quote for %s (ts=%s)", sym, q.ts)
                        continue
                quotes[sym] = q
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
            self._write_heartbeat("halted" if self.risk.kill_switch else "feed_down")
            return
        self._feed_failures = 0
        for sym, quote in quotes.items():
            self.prices[sym] = quote.ltp
        self._refresh_chain(now_ts)
        self._service_brackets(now_ts)

        if self._enforce_daily_loss_limit(now_ts):
            return

        if self.cfg.timeframe == "daily":
            drained = self._update_daily_bars(quotes, now_ts)
        else:
            for sym, quote in quotes.items():
                self.bars.update(sym, now_ts, quote.ltp, quote.volume)
            drained = self.bars.flush_due(now_ts)

        if not drained:
            self._write_heartbeat("paused" if self._paused else "running")
            return

        for sym, bar in drained:
            self._append_bar(sym, self.chain.enrich_bar(sym, bar, self.prices) if self.chain is not None else bar)

        # Skip duplicate evaluation on already-processed bars across restarts
        fresh_drained = [
            (sym, bar)
            for sym, bar in drained
            if self._bar_watermarks.get(sym, "") < str(bar.name)
        ]
        if not fresh_drained:
            self._write_heartbeat("paused" if self._paused else "running")
            return
        for sym, bar in fresh_drained:
            self._bar_watermarks[sym] = str(bar.name)

        # Pass the completed bar's open timestamp as ctx.now so strategy time
        # gates (e.g. 09:25 < 09:30 for S1 OR) match BacktestEngine bar-for-bar.
        bar_ts = max(bar.name for _, bar in fresh_drained)
        if self.cfg.bar_intervals:  # M27.1 mixed intervals: the decision step is the last completed slot of the finest clock
            step = pd.Timedelta(minutes=min(self.bars.default_min, *self.bars.intervals.values()))
            now_slot = pd.Timestamp(now_ts)
            if now_slot.tzinfo is None and bar_ts.tzinfo is not None:
                now_slot = now_slot.tz_localize(bar_ts.tzinfo)
            elif now_slot.tzinfo is not None and bar_ts.tzinfo is None:
                now_slot = now_slot.tz_localize(None)
            bar_ts = max(bar_ts, now_slot.floor(step) - step)
        if self.calendar is not None and not self.calendar.is_trading_day(bar_ts.date()):
            self._write_heartbeat("holiday")
            return
        ctx = self._context(bar_ts)
        self._dispatch(self.strategy.on_bar(ctx) or [], now_ts)
        self._save_state()
        self._write_heartbeat("paused" if self._paused else "running")

    def _update_daily_bars(self, quotes: dict, now_ts: pd.Timestamp) -> list[tuple[str, pd.Series]]:
        """Accumulate intraday quotes into one bar per trading day, finalized once at daily_eval_time."""
        ts_ist = now_ts.tz_convert("Asia/Kolkata") if now_ts.tzinfo else now_ts
        today = ts_ist.date()
        completed: list[tuple[str, pd.Series]] = []

        # If the clock moved to a new date without flushing yesterday's bar, flush it first.
        has_tz = now_ts.tzinfo is not None or any(
            getattr(f.index, "tz", None) is not None for f in self.history.values() if not f.empty
        )
        if self._daily_date is not None and today != self._daily_date and self._daily_state:
            if self._daily_eval_done != self._daily_date:
                prev_stamp = self._daily_stamp(self._daily_date, has_tz)
                for sym, st in self._daily_state.items():
                    completed.append((sym, pd.Series(st, name=prev_stamp)))
                self._daily_eval_done = self._daily_date
            self._daily_state.clear()

        self._daily_date = today
        for sym, quote in quotes.items():
            st = self._daily_state.get(sym)
            vol = float(quote.volume or 0.0)
            if st is None:
                self._daily_state[sym] = {
                    "open": quote.ltp,
                    "high": quote.ltp,
                    "low": quote.ltp,
                    "close": quote.ltp,
                    "volume": vol,
                }
            else:
                st["high"] = max(st["high"], quote.ltp)
                st["low"] = min(st["low"], quote.ltp)
                st["close"] = quote.ltp
                st["volume"] += vol

        if ts_ist.time() >= self.cfg.daily_eval_time and self._daily_eval_done != today and self._daily_state:
            stamp = self._daily_stamp(today, has_tz)
            for sym, st in self._daily_state.items():
                completed.append((sym, pd.Series(st, name=stamp)))
            self._daily_eval_done = today
            self._daily_state.clear()

        return completed

    @staticmethod
    def _daily_stamp(day: date, tz_aware: bool) -> pd.Timestamp:
        stamp = pd.Timestamp(day)
        return stamp.tz_localize("Asia/Kolkata") if tz_aware else stamp

    def _enforce_daily_loss_limit(self, now_ts: pd.Timestamp) -> bool:
        """Flatten all open positions immediately if realized + unrealized daily loss breaches cap."""
        if not isinstance(self.risk, RiskManager):
            return False
        open_positions = [p for p in self.portfolio.positions.values() if p.is_open]
        if not open_positions:
            return False
        unrealized = sum(
            (float(self.prices.get(p.symbol, p.avg_price)) - p.avg_price) * p.quantity
            for p in open_positions
        )
        if not self.risk.daily_loss_breached(unrealized, now=now_ts):
            return False
        self.risk.trip_daily_halt(now_ts)
        for pos in list(open_positions):
            if self._has_pending(pos.symbol):
                continue
            self._execute(
                OrderIntent(
                    symbol=pos.symbol,
                    side=Side.SELL if pos.quantity > 0 else Side.BUY,
                    quantity=abs(pos.quantity),
                    order_type=OrderType.MARKET,
                    product=pos.product,
                    tag=pos.tag or "daily-loss-cap",
                    reason="daily loss limit",
                ),
                now_ts,
            )
        self.notifier.kill_switch(
            self.cfg.strategy_name,
            f"3% daily loss cap hit (realized={self.risk.daily_pnl:.0f}, unrealized={unrealized:.0f}); flattened open positions",
        )
        self._save_state()
        self._write_heartbeat("paused" if self._paused else "running")
        return True

    def flatten(self, symbol: str) -> dict:
        """Operator flatten of one position (ORD-04): a market order in the closing direction.

        Goes through the same `_execute` path (risk gate, journal, costs) as any other order;
        risk-reducing orders always pass the gate."""
        with self._state_lock:
            pos = self.portfolio.positions.get(symbol)
            if pos is None or not pos.is_open:
                return {"symbol": symbol, "ok": False, "message": "no open position"}
            intent = OrderIntent(
                symbol=symbol,
                side=Side.SELL if pos.quantity > 0 else Side.BUY,
                quantity=abs(pos.quantity),
                order_type=OrderType.MARKET,
                product=pos.product,
                tag=pos.tag or "flatten",
                reason="operator flatten",
            )
            self._execute(intent, pd.Timestamp(self._clock()))
            after = self.portfolio.positions.get(symbol)
            return {"symbol": symbol, "ok": after is None or not after.is_open}

    def square_off(self) -> None:
        """EOD flatten — INTRADAY (MIS) positions only.

        CNC/MARGIN positions belong to multi-day swing strategies (S3/S5) and
        must survive the session close; the strategy's own stops/time exits
        manage them.
        """
        with self._state_lock:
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

    def _safe_shutdown(self) -> None:
        """Ensure state persistence & heartbeat even if square_off/on_end fail during a crash."""
        with self._state_lock:
            try:
                if not self._square_off_done and not self.skip_shutdown_square_off:
                    self.square_off()
            except Exception:
                logger.exception("square_off during shutdown failed")
            try:
                self.strategy.on_end(self._context())
            except Exception:
                logger.exception("strategy.on_end during shutdown failed")
            try:
                self._save_state()
            except Exception:
                logger.exception("save_state during shutdown failed")
            try:
                final_status = "halted" if getattr(self.risk, "kill_switch", False) else "stopped"
                self._write_heartbeat(final_status)
            except Exception:
                logger.exception("write_heartbeat during shutdown failed")
            try:
                logger.info("loop finished | cash=%.0f | positions=%s", self.portfolio.cash, self.broker.positions())
            except Exception:  # noqa: BLE001
                logger.info("loop finished | cash=%.0f", self.portfolio.cash)

    def shutdown(self) -> None:
        self._safe_shutdown()

    # ---- internals --------------------------------------------------------

    def _append_bar(self, sym: str, bar: pd.Series) -> None:
        bar_ts = pd.Timestamp(bar.name)
        frame = self.history[sym]
        if frame.empty:
            self.history[sym] = pd.DataFrame([bar.values], columns=list(bar.index), index=pd.DatetimeIndex([bar_ts]))
            return
        frame_tz = getattr(frame.index, "tz", None)
        if frame_tz is not None:
            bar_ts = bar_ts.tz_localize(frame_tz) if bar_ts.tzinfo is None else bar_ts.tz_convert(frame_tz)
        elif bar_ts.tzinfo is not None:
            frame = frame.copy()
            frame.index = frame.index.tz_localize("Asia/Kolkata")
            bar_ts = bar_ts.tz_convert("Asia/Kolkata")
        row = pd.DataFrame([bar.values], columns=list(bar.index), index=pd.DatetimeIndex([bar_ts]))
        # CR-07: an in-progress bar from warmup may be rebuilt live — keep the
        # latest version instead of duplicating the timestamp.
        if bar_ts in frame.index:
            frame = frame.drop(index=bar_ts)
        max_rows = max(self.cfg.warmup_days * 100, self.cfg.daily_warmup_days, 2000)
        self.history[sym] = pd.concat([frame, row]).iloc[-max_rows:]

    def _reconcile_periodic(self, now_ts: pd.Timestamp) -> None:
        """Periodic live broker-vs-local position check; halt new entries on drift."""
        if self.cfg.mode != "live" or self.cfg.reconcile_interval_s <= 0:
            return
        if (
            self._last_reconcile_ts is not None
            and (now_ts - self._last_reconcile_ts).total_seconds() < self.cfg.reconcile_interval_s
        ):
            return
        self._last_reconcile_ts = now_ts
        if self._pending_orders:
            return
        dhan_sdk = getattr(self.broker, "_dhan", None)
        if dhan_sdk is not None and not hasattr(dhan_sdk, "get_positions"):
            return
        try:
            broker_pos = {s: int(q) for s, q in self.broker.positions().items() if q != 0}
        except Exception as exc:  # noqa: BLE001
            logger.warning("periodic reconciliation fetch failed: %s", exc)
            self._positions_reliable = False  # keep local state, but tell strategies not to size off it
            return
        self._positions_reliable = True
        local_pos = {s: int(p.quantity) for s, p in self.portfolio.positions.items() if p.is_open}
        if broker_pos != local_pos:
            msg = f"CRITICAL [{self.cfg.strategy_name}] position mismatch local={local_pos} broker={broker_pos}"
            logger.critical(msg)
            self.notifier.send(msg, level="error")
            if hasattr(self.risk, "engage_kill_switch"):
                self.risk.engage_kill_switch()
            # Adopt broker truth so risk-reducing exits work with accurate quantities
            for sym in set(local_pos) | set(broker_pos):
                bqty = broker_pos.get(sym, 0)
                if bqty == 0:
                    self.portfolio.positions.pop(sym, None)
                elif sym not in self.portfolio.positions or self.portfolio.positions[sym].quantity != bqty:
                    cur = self.portfolio.positions.get(sym)
                    self.portfolio.positions[sym] = Position(
                        symbol=sym,
                        quantity=bqty,
                        avg_price=(cur.avg_price if cur else self.prices.get(sym, 0.0)),
                        product=(cur.product if cur else ProductType.INTRADAY),
                        tag=(cur.tag if cur else "reconciled"),
                    )

    def _enforce_physical_settlement(self, now_ts: pd.Timestamp) -> None:
        """Close stock F&O (FUTSTK/OPTSTK) positions by E-1 15:00 IST."""
        if not isinstance(self.risk, RiskManager):
            return
        due = self.risk.physical_settlement_exits_due(
            self.portfolio.positions, self.instruments, now=now_ts, calendar=self.calendar
        )
        for sym in due:
            pos = self.portfolio.positions.get(sym)
            if pos is None or not pos.is_open or self._has_pending(sym):
                continue
            self._execute(
                OrderIntent(
                    symbol=sym,
                    side=Side.SELL if pos.quantity > 0 else Side.BUY,
                    quantity=abs(pos.quantity),
                    order_type=OrderType.MARKET,
                    product=pos.product,
                    tag=pos.tag or "phys-settle",
                    reason="physical settlement cutoff",
                ),
                now_ts,
            )

    # ---- bracket (Super Order) emulation: stop / target / trailing, evaluated on every quote ------------------------------

    def _register_bracket(self, intent: OrderIntent, fill) -> None:
        br = (intent.meta or {}).get("bracket")
        if not br:
            return
        pos = self.portfolio.positions.get(fill.symbol)
        if pos is None or not pos.is_open or pos.quantity * intent.side.sign <= 0:
            return  # a reducing fill never (re)arms a bracket
        supports = getattr(self.broker, "supports_super_order", None)
        if callable(supports) and supports(intent):
            return  # the exchange manages the exits (Dhan Super Order); emulating them too would exit twice
        try:
            stop, target, trail = float(br["stop"]), float(br["target"]), float(br.get("trail") or 0)
        except (KeyError, TypeError, ValueError):
            stop = target = trail = float("nan")
        anchor, long = float(pos.avg_price), pos.quantity > 0
        coherent = not math.isnan(trail) and trail >= 0 and ((long and stop < anchor < target) or (not long and target < anchor < stop))
        if not coherent:
            self.notifier.send(
                f"[{self.cfg.strategy_name}] bracket for {fill.symbol} refused (stop/target incoherent with fill {anchor:g}); the position is UNPROTECTED",
                level="error",
            )
            return
        self._brackets[fill.symbol] = {"stop": stop, "target": target, "trail": trail, "anchor": anchor}

    def _service_brackets(self, now_ts: pd.Timestamp) -> None:
        for sym, b in list(self._brackets.items()):
            pos = self.portfolio.positions.get(sym)
            px = self.prices.get(sym)
            if pos is None or not pos.is_open:
                self._brackets.pop(sym, None)
                continue
            if px is None or self._has_pending(sym):
                continue
            long = pos.quantity > 0
            stop_hit = px <= b["stop"] if long else px >= b["stop"]
            target_hit = px >= b["target"] if long else px <= b["target"]
            if stop_hit or target_hit:
                self._execute(
                    OrderIntent(sym, Side.SELL if long else Side.BUY, abs(pos.quantity), OrderType.MARKET, product=pos.product,
                                tag=pos.tag or "bracket", reason="bracket stop" if stop_hit else "bracket target"),
                    now_ts,
                )
                after = self.portfolio.positions.get(sym)
                if after is None or not after.is_open:
                    self._brackets.pop(sym, None)  # exited; if the order is still working the next tick re-checks
                continue
            if b["trail"] > 0:
                steps = int(((px - b["anchor"]) if long else (b["anchor"] - px)) // b["trail"])
                if steps > 0:
                    move = steps * b["trail"] * (1 if long else -1)
                    b["stop"] += move
                    b["anchor"] += move

    def _reconcile_pending(self, now_ts: pd.Timestamp) -> bool:
        """Poll broker for previously timed-out pending orders before making new decisions."""
        if not self._pending_orders or not hasattr(self.broker, "check_order"):
            return False
        settled = False
        for order_id, meta in list(self._pending_orders.items()):
            intent: OrderIntent = meta["intent"]
            inst = self.instruments[intent.symbol]
            status, fill, reason = self.broker.check_order(order_id, intent, inst)
            if status in ("filled", "part_traded") and fill is not None:
                if status == "filled":
                    self._pending_orders.pop(order_id, None)
                self._record_fill(intent, order_id, fill, self._margin_rates().get(intent.symbol, inst.margin_pct), now_ts)
                settled = True
            elif status == "rejected":
                self._pending_orders.pop(order_id, None)
                settled = True
                if isinstance(self.risk, RiskManager):
                    self.risk.record_order_result(False)
                self.journal.log_order(self.cfg.strategy_name, self.cfg.mode, {
                    "symbol": intent.symbol, "side": intent.side.value, "quantity": intent.quantity,
                    "order_type": intent.order_type.value, "status": "rejected",
                    "order_id": order_id, "reason": reason or intent.reason,
                })
                self.notifier.rejection(self.cfg.strategy_name, intent.symbol, reason)
        return settled

    def _has_pending(self, symbol: str) -> bool:
        return any(m["intent"].symbol == symbol for m in self._pending_orders.values())

    def _cancel_pending(self, symbol: str, now_ts: pd.Timestamp) -> None:
        """Strategy asked to drop its working order(s) for `symbol` (a partly filled order keeps what already filled)."""
        for order_id, meta in list(self._pending_orders.items()):
            intent: OrderIntent = meta["intent"]
            if intent.symbol != symbol:
                continue
            try:
                ok = bool(self.broker.cancel(order_id))
            except Exception as exc:  # noqa: BLE001
                logger.warning("cancel of %s failed: %s", order_id, exc)
                ok = False
            if not ok:
                continue  # still working at the broker: keep tracking it rather than pretending it is gone
            self._pending_orders.pop(order_id, None)
            self.journal.log_order(self.cfg.strategy_name, self.cfg.mode, {
                "symbol": symbol, "side": intent.side.value, "quantity": intent.quantity, "order_type": intent.order_type.value,
                "status": "cancelled", "order_id": order_id, "reason": "cancelled by strategy",
            })

    def _execute(self, intent: OrderIntent, now_ts: pd.Timestamp) -> str:
        """Send one order. Returns filled | pending | rejected | skipped | cancelled (broker exceptions propagate)."""
        if (intent.meta or {}).get("action") == "cancel_pending":
            self._cancel_pending(intent.symbol, now_ts)
            return "cancelled"
        if self._has_pending(intent.symbol):
            logger.warning("skipping %s %s: pending order already open", intent.side.value, intent.symbol)
            return "skipped"
        inst = self.instruments[intent.symbol]
        factor = float(self.cfg.size_factor()) if self.cfg.size_factor else 1.0
        if factor < 1.0:
            pos = self.portfolio.positions.get(intent.symbol)
            scaled = scale_entry(intent, int(getattr(pos, "quantity", pos) or 0), int(inst.lot_size or 1), factor)
            if scaled is None:
                self.journal.log_order(self.cfg.strategy_name, self.cfg.mode, {
                    "symbol": intent.symbol, "side": intent.side.value, "quantity": intent.quantity,
                    "status": "skipped", "reason": f"size factor {factor:g} leaves less than one lot",
                })
                return "skipped"
            intent = scaled
        equity = self.portfolio.equity(self.prices, self._margin_rates())
        ref_price = self.prices.get(intent.symbol, 0.0)
        margin_rate, short_rejection = self._option_margin(intent, inst, ref_price)
        if short_rejection:
            self.journal.log_order(self.cfg.strategy_name, self.cfg.mode, {
                "symbol": intent.symbol, "side": intent.side.value, "quantity": intent.quantity,
                "status": "rejected", "reason": short_rejection,
            })
            self.notifier.rejection(self.cfg.strategy_name, intent.symbol, short_rejection)
            return "rejected"
        if isinstance(self.risk, RiskManager):
            rejection = self.risk.approve(
                intent, self.portfolio.cash, equity, self.portfolio.positions, ref_price,
                lot_size=inst.lot_size, now=now_ts, instrument=inst, calendar=self.calendar,
            )
        else:
            rejection = self.risk.approve(
                intent, self.portfolio.cash, equity, self.portfolio.positions, ref_price
            )
        if rejection:
            self.journal.log_order(self.cfg.strategy_name, self.cfg.mode, {
                "symbol": intent.symbol, "side": intent.side.value, "quantity": intent.quantity,
                "status": "rejected", "reason": rejection,
            })
            self.notifier.rejection(self.cfg.strategy_name, intent.symbol, rejection)
            return "rejected"

        pos_before = self.portfolio.positions.get(intent.symbol)
        is_reducing = (
            pos_before is not None
            and pos_before.is_open
            and (pos_before.quantity * intent.side.sign < 0)
        )
        if is_reducing and self.stop_manager is not None:
            self.stop_manager.cancel_for_exit(self.broker, intent.symbol)

        if isinstance(self.risk, RiskManager):
            self.risk.record_order_submitted(now=now_ts)
        try:
            try:
                place_inst = replace(inst, margin_pct=margin_rate) if margin_rate != inst.margin_pct else inst
                result = self.broker.place(intent, place_inst, ref_price, timeout_s=self.cfg.order_wait_s)
            except TypeError:
                result = self.broker.place(intent, place_inst, ref_price)
        except Exception as exc:
            if isinstance(self.risk, RiskManager):
                self.risk.record_order_result(False)
            self.journal.log_order(self.cfg.strategy_name, self.cfg.mode, {
                "symbol": intent.symbol, "side": intent.side.value, "quantity": intent.quantity,
                "order_type": intent.order_type.value, "status": "error",
                "order_id": "", "reason": str(exc)[:200],
            })
            self.notifier.rejection(self.cfg.strategy_name, intent.symbol, str(exc))
            raise
        if isinstance(self.risk, RiskManager):
            self.risk.record_order_result(result.ok)
        if not result.ok:
            self.journal.log_order(self.cfg.strategy_name, self.cfg.mode, {
                "symbol": intent.symbol, "side": intent.side.value, "quantity": intent.quantity,
                "order_type": intent.order_type.value, "status": "rejected",
                "order_id": result.order_id, "reason": result.message or intent.reason,
            })
            self.notifier.rejection(self.cfg.strategy_name, intent.symbol, result.message)
            return "rejected"

        if result.fill is None:
            # accepted by the venue but not yet filled: track for reconciliation & do NOT touch portfolio state
            if result.order_id:
                self._pending_orders[result.order_id] = {"intent": intent, "ts": now_ts}
            self.journal.log_order(self.cfg.strategy_name, self.cfg.mode, {
                "symbol": intent.symbol, "side": intent.side.value, "quantity": intent.quantity,
                "order_type": intent.order_type.value, "status": "pending",
                "order_id": result.order_id, "reason": result.message or intent.reason,
            })
            self.notifier.send(
                f"[{self.cfg.strategy_name}] order {result.order_id} {intent.side.value} "
                f"{intent.symbol} x{intent.quantity}: {result.message}"
            )
            return "pending"

        if result.fill.ref_price is None:
            result.fill.ref_price = ref_price or None
        self._record_fill(intent, result.order_id, result.fill, margin_rate, now_ts)
        return "filled"

    def _dispatch(self, intents: list[OrderIntent], now_ts: pd.Timestamp) -> None:
        """Send a bar's intents in strategy order; intents sharing `meta["leg_group"]` go out together as one group."""
        groups: dict[str, list[OrderIntent]] = {}
        steps: list[OrderIntent | str] = []  # a single order, or a leg group id placed where its first leg was
        for intent in intents:
            if (intent.meta or {}).get("margin_prechecked"):  # only _execute_group may set it, after the basket check
                intent = replace(intent, meta={k: v for k, v in intent.meta.items() if k != "margin_prechecked"})
            group = leg_group(intent)
            if not group:
                steps.append(intent)
            elif group not in groups:
                groups[group] = [intent]
                steps.append(group)
            else:
                groups[group].append(intent)
        for step in steps:
            legs = groups[step] if isinstance(step, str) else [step]
            if self._paused and not all(self._is_closing(leg) for leg in legs):
                continue  # paused: only orders that reduce positions go out (a group only if every leg does)
            if isinstance(step, str):
                self._execute_group(step, legs, now_ts)
            else:
                self._execute(step, now_ts)

    def _is_closing(self, intent: OrderIntent) -> bool:
        pos = self.portfolio.positions.get(intent.symbol)
        return pos is not None and pos.is_open and pos.quantity * intent.side.sign < 0

    def _held(self, symbol: str) -> int:
        pos = self.portfolio.positions.get(symbol)
        return pos.quantity if pos is not None else 0

    def _group_precheck(self, legs: list[OrderIntent], now_ts: pd.Timestamp) -> str | None:
        """Every leg must pass before any is sent: no working order on its symbol, the short-option rules and the risk
        checks; then the basket's capital (paper: cash; live: Dhan's multi-order margin, hedge benefit included)."""
        equity = self.portfolio.equity(self.prices, self._margin_rates())
        need = 0.0
        for leg in legs:
            if (leg.meta or {}).get("action") == "cancel_pending":
                return "a leg group cannot contain a cancel"
            inst = self.instruments.get(leg.symbol)
            if inst is None:
                return f"{leg.symbol} is not an instrument of this deployment"
            if self._has_pending(leg.symbol):
                return f"{leg.symbol} already has a working order"
            ref = self.prices.get(leg.symbol, 0.0)
            rate, short_rejection = self._option_margin(leg, inst, ref, record=False)
            if short_rejection:
                return short_rejection
            if isinstance(self.risk, RiskManager):
                rejection = self.risk.approve(leg, self.portfolio.cash, equity, self.portfolio.positions, ref,
                                              lot_size=inst.lot_size, now=now_ts, instrument=inst, calendar=self.calendar)
            else:
                rejection = self.risk.approve(leg, self.portfolio.cash, equity, self.portfolio.positions, ref)
            if rejection:
                return f"{leg.symbol}: {rejection}"
            if not self._is_closing(leg):
                need += leg.quantity * ref * rate
        group_check = getattr(self.risk, "approve_group", None)
        if callable(group_check):  # QS-RISK-05: the group's max loss at expiry, before any leg is sent
            reason = group_check(legs, dict(self.prices), self.portfolio.positions)
            if reason:
                return reason
        if self.cfg.mode == "paper" and need > self.portfolio.cash:
            return f"the legs need ₹{need:,.0f} of capital, ₹{self.portfolio.cash:,.0f} is free"
        check = getattr(self.broker, "group_margin_check", None)
        if self.cfg.mode == "live" and callable(check):
            return check(legs, {leg.symbol: self.instruments[leg.symbol] for leg in legs}, dict(self.prices))
        return None

    def _execute_group(self, group: str, legs: list[OrderIntent], now_ts: pd.Timestamp) -> None:
        """QS-STR-06 in paper/live: all legs or none. Pre-check every leg, send BUY legs (hedges) first, one at a time;
        if a leg is refused or does not fill within the order wait, cancel it and close the legs already filled at market."""
        legs = sorted(legs, key=lambda leg: 0 if leg.side == Side.BUY else 1)
        reason = self._group_precheck(legs, now_ts)
        if reason:
            for leg in legs:
                self.journal.log_order(self.cfg.strategy_name, self.cfg.mode, {
                    "symbol": leg.symbol, "side": leg.side.value, "quantity": leg.quantity,
                    "status": "rejected", "reason": f"leg group {group}: {reason}",
                })
            self.notifier.rejection(self.cfg.strategy_name, ",".join(leg.symbol for leg in legs), f"leg group {group}: {reason}")
            return
        if self.cfg.mode == "live":  # the basket's margin was checked as a whole; per-order checks would ignore the hedge
            legs = [replace(leg, meta={**(leg.meta or {}), "margin_prechecked": True}) for leg in legs]
        filled: list[tuple[OrderIntent, int]] = []
        for i, leg in enumerate(legs):
            before = self._held(leg.symbol)
            error: Exception | None = None
            try:
                status = self._execute(leg, now_ts)
            except Exception as exc:  # noqa: BLE001 - unwind first, then let the loop's error handling see it
                status, error = "error", exc
            still_working = False
            if status == "pending":
                self._cancel_pending(leg.symbol, now_ts)
                still_working = self._has_pending(leg.symbol)
            moved = self._held(leg.symbol) - before
            if moved:
                filled.append((leg, moved))
            if status == "filled":
                continue
            self._unwind_group(group, filled, legs[i + 1:], f"{leg.symbol} {status}", still_working, now_ts)
            if error is not None:
                raise error
            return

    def _unwind_group(self, group: str, filled: list[tuple[OrderIntent, int]], unsent: list[OrderIntent], why: str,
                      still_working: bool, now_ts: pd.Timestamp) -> None:
        for leg in unsent:
            self.journal.log_order(self.cfg.strategy_name, self.cfg.mode, {
                "symbol": leg.symbol, "side": leg.side.value, "quantity": leg.quantity,
                "status": "cancelled", "reason": f"leg group {group}: not sent ({why})",
            })
        outcomes = []
        for leg, moved in reversed(filled):
            back = OrderIntent(symbol=leg.symbol, side=Side.SELL if moved > 0 else Side.BUY, quantity=abs(moved),
                               order_type=OrderType.MARKET, product=leg.product, tag=leg.tag,
                               reason=f"leg group {group} unwound ({why})")
            try:
                outcomes.append(f"{leg.symbol} {self._execute(back, now_ts)}")
            except Exception as exc:  # noqa: BLE001
                outcomes.append(f"{leg.symbol} error: {exc}")
        msg = (f"[{self.cfg.strategy_name}] leg group {group} failed ({why}); unwind: {', '.join(outcomes) or 'nothing had filled'}")
        if still_working:
            msg += " — an order is STILL WORKING at the broker and could not be cancelled: check it now"
        if any(not o.endswith(" filled") for o in outcomes) or still_working:
            msg += " — NOT FULLY UNWOUND, positions may be left open"
        logger.warning(msg)
        self.notifier.send(msg)

    def _record_fill(self, intent: OrderIntent, order_id: str, fill, margin_rate: float, now_ts: pd.Timestamp) -> None:
        self.journal.log_order(self.cfg.strategy_name, self.cfg.mode, {
            "symbol": intent.symbol, "side": intent.side.value, "quantity": intent.quantity,
            "order_type": intent.order_type.value, "status": "filled",
            "order_id": order_id, "reason": intent.reason,
        })

        self.journal.log_fill(self.cfg.strategy_name, self.cfg.mode, fill, reason=intent.reason)
        realized = self.portfolio.apply(
            fill.symbol, fill.side, fill.quantity, fill.price, fill.total_cost,
            margin_rate, intent.tag or intent.reason, now_ts, product=intent.product,
        )
        if realized:
            self.journal.log_trade(self.cfg.strategy_name, self.cfg.mode, realized)
            if isinstance(self.risk, RiskManager):
                self.risk.record_fill_pnl(realized["net_pnl"], now=now_ts)
            else:
                self.risk.record_fill_pnl(realized["net_pnl"])
        if intent.symbol in self._margin_override and not self.portfolio.positions.get(intent.symbol, Position(symbol=intent.symbol)).is_open:
            self._margin_override.pop(intent.symbol, None)
        self._register_bracket(intent, fill)
        self._save_state()
        self.notifier.fill(self.cfg.strategy_name, fill.side.value, fill.symbol, fill.quantity, fill.price)

    def _save_state(self) -> None:
        """Atomically persist strategy state and open position metadata."""
        if not hasattr(self.strategy, "dump_state"):
            return
        pos_meta = {
            sym: {
                "tag": pos.tag,
                "opened_at": pos.opened_at.isoformat() if pos.opened_at is not None else None,
                "entry_costs": float(pos.entry_costs),
            }
            for sym, pos in self.portfolio.positions.items()
            if pos.is_open
        }
        payload = {
            "strategy": self.cfg.strategy_name,
            "mode": self.cfg.mode,
            "strategy_state": self.strategy.dump_state(),
            "position_tags": pos_meta,
            "bar_watermarks": dict(self._bar_watermarks),
            "brackets": {k: dict(v) for k, v in self._brackets.items()},
        }
        _atomic_write_json(self._state_path, payload)

    def _restore_state(self) -> dict[str, dict]:
        if not self._state_path.exists():
            return {}
        try:
            payload = json.loads(self._state_path.read_text())
        except Exception as exc:  # noqa: BLE001
            logger.warning("ignoring corrupt state snapshot %s: %s", self._state_path, exc)
            return {}
        if hasattr(self.strategy, "load_state") and isinstance(payload.get("strategy_state"), dict):
            self.strategy.load_state(payload["strategy_state"])
        if isinstance(payload.get("bar_watermarks"), dict):
            self._bar_watermarks = {str(k): str(v) for k, v in payload["bar_watermarks"].items()}
        if isinstance(payload.get("brackets"), dict):  # entries for symbols no longer held are dropped on the next tick
            self._brackets = {str(k): {kk: float(vv) for kk, vv in v.items()} for k, v in payload["brackets"].items() if isinstance(v, dict)}
        pos_tags = payload.get("position_tags")
        return pos_tags if isinstance(pos_tags, dict) else {}

    def _restore_risk_from_heartbeat(self) -> None:
        """Restore same-day IST daily_pnl and kill_switch from the persisted heartbeat."""
        if not self._heartbeat_path.exists():
            return
        try:
            hb = json.loads(self._heartbeat_path.read_text())
        except Exception as exc:  # noqa: BLE001
            logger.warning("ignoring corrupt heartbeat %s: %s", self._heartbeat_path, exc)
            return
        hb_ts = hb.get("ts")
        if not hb_ts:
            return
        try:
            hb_day = pd.Timestamp(hb_ts)
            if hb_day.tzinfo is None:
                hb_day = hb_day.tz_localize("Asia/Kolkata")
            else:
                hb_day = hb_day.tz_convert("Asia/Kolkata")
            now_ist = pd.Timestamp(self._clock())
            if now_ist.tzinfo is None:
                now_ist = now_ist.tz_localize("Asia/Kolkata")
            else:
                now_ist = now_ist.tz_convert("Asia/Kolkata")
        except Exception:  # noqa: BLE001
            return
        if hb_day.date() == now_ist.date():
            self.risk.daily_pnl = float(hb.get("daily_pnl", 0.0) or 0.0)
            self.risk.daily_pnl_date = now_ist.date()
            if hb.get("kill_switch"):
                self.risk.kill_switch = True

    def _write_heartbeat(self, status: str = "running") -> None:
        margin_rates = self._margin_rates()
        equity = self.portfolio.equity(self.prices, margin_rates)
        positions_out = {
            sym: {
                "quantity": int(pos.quantity),
                "avg_price": float(pos.avg_price),
                "ltp": float(self.prices.get(sym, pos.avg_price)),
                "unrealized_pnl": float(pos.unrealized(self.prices.get(sym, pos.avg_price))),
                "product": pos.product.value,
                "tag": pos.tag,
            }
            for sym, pos in self.portfolio.positions.items()
            if pos.is_open
        }
        strat_state = self.strategy.dump_state() if hasattr(self.strategy, "dump_state") else {}
        payload = {
            "strategy": self.cfg.strategy_name,
            "mode": self.cfg.mode,
            "status": status,
            "paused": self._paused,
            "pid": os.getpid(),
            "ts": pd.Timestamp(self._clock()).isoformat(),
            "cash": float(self.portfolio.cash),
            "equity": float(equity),
            "daily_pnl": float(getattr(self.risk, "daily_pnl", 0.0)),
            "kill_switch": bool(getattr(self.risk, "kill_switch", False)),
            "pending_orders": len(self._pending_orders),
            "consecutive_errors": self._consecutive_errors,
            "last_error": self._last_error,
            "positions": positions_out,
            "strategy_state": strat_state,
        }
        _atomic_write_json(self._heartbeat_path, payload)
        if self._on_event is not None:
            try:
                self._on_event("heartbeat", payload, f"{self.cfg.strategy_name}:{self.cfg.mode}")
            except Exception as exc:  # noqa: BLE001
                logger.debug("heartbeat callback failed: %s", exc)

    # ---- F&O: contract discovery, short-option margin, index expiry ------------------------------------------------------------

    def _refresh_chain(self, now_ts: pd.Timestamp) -> None:
        """Add contracts that have entered the strike window, drop expired ones nobody holds, and tell feed + broker about the new ids."""
        if self.chain is None:
            return
        keep = {s for s, p in self.portfolio.positions.items() if p.is_open} | {m["intent"].symbol for m in self._pending_orders.values()}
        new, expired = self.chain.refresh(self.prices, pd.Timestamp(now_ts).date(), keep)
        if new:
            self.instruments.update(new)
            for sym in new:
                self.history.setdefault(sym, pd.DataFrame(columns=["open", "high", "low", "close", "volume"]))
            for target in (self.feed, self.broker):
                register = getattr(target, "register_instruments", None)
                if callable(register):
                    register(new)
            logger.info("F&O chain: +%d contracts (%d tracked)", len(new), len(self.chain.contracts))
        for sym in expired:
            self.instruments.pop(sym, None)
            self.history.pop(sym, None)
            self.prices.pop(sym, None)

    def _margin_rates(self) -> dict[str, float]:
        """Margin as a fraction of traded notional per symbol. A SHORT option ties up `short_option_margin_pct` of the UNDERLYING's value,
        expressed as a rate on its (small) premium; the rate is fixed when the position opens (same rule as the backtest engine)."""
        rates = {s: i.margin_pct for s, i in self.instruments.items()}
        for sym, pos in self.portfolio.positions.items():  # a restart loses the override: intraday equity keeps its leverage
            lev = (self.cfg.intraday_margin or {}).get(sym)
            inst = self.instruments.get(sym)
            if lev is not None and pos.is_open and inst is not None and not inst.is_deriv and pos.product == ProductType.INTRADAY:
                rates[sym] = float(lev)
        rates.update(self._margin_override)
        if self.chain is not None:
            for sym, pos in self.portfolio.positions.items():  # a restart loses the override: rebuild it from the entry price
                inst = self.instruments.get(sym)
                if pos.is_open and pos.quantity < 0 and sym not in self._margin_override and inst is not None \
                        and inst.instrument_type.upper().startswith("OPT") and pos.avg_price > 0:
                    spot = self.prices.get(inst.underlying)
                    if spot and spot > 0:
                        rates[sym] = self.chain.cfg.rates.short(inst.underlying, pos.product) * spot / pos.avg_price
        return rates

    def _option_margin(self, intent: OrderIntent, inst: Instrument, price: float, record: bool = True) -> tuple[float, str | None]:
        """(margin rate to account this order at, rejection reason or None). `record=False` only checks."""
        if self.chain is None or not inst.instrument_type.upper().startswith("OPT"):
            lev = (self.cfg.intraday_margin or {}).get(intent.symbol)
            if lev is not None and not inst.is_deriv and intent.product == ProductType.INTRADAY:
                prev = self.portfolio.positions.get(intent.symbol)
                if prev is None or not prev.is_open:
                    if record:
                        self._margin_override[intent.symbol] = float(lev)  # adds and the exit use the entry's rate
                    return float(lev), None
            if self.chain is not None and inst.instrument_type.upper().startswith("FUT") \
                    and (inst.underlying or "").upper() in self.chain.cfg.rates.futures:
                prev = self.portfolio.positions.get(intent.symbol)
                if prev is None or not prev.is_open:  # M26.5: the opening product's rate; adds and the exit reuse it
                    rate = self.chain.cfg.rates.future(inst.underlying, intent.product)
                    if record:
                        self._margin_override[intent.symbol] = rate
                    return rate, None
            return self._margin_override.get(intent.symbol, inst.margin_pct), None
        prev = self.portfolio.positions.get(intent.symbol)
        prev_qty = prev.quantity if prev is not None else 0
        opens_short = intent.side == Side.SELL and prev_qty <= 0
        if not opens_short and prev_qty >= 0:
            return inst.margin_pct, None
        if prev_qty < 0 and intent.symbol in self._margin_override:
            return self._margin_override[intent.symbol], None
        if not self.chain.cfg.allow_shorts and prev_qty == 0:
            return inst.margin_pct, "short options are disabled for this deployment (F&O: allow shorts is off)"
        spot = self.prices.get(inst.underlying)
        if not spot or spot <= 0 or price <= 0:
            return inst.margin_pct, f"cannot size margin for a short {intent.symbol}: no live price for {inst.underlying or 'the underlying'}"
        rate = self.chain.cfg.rates.short(inst.underlying, intent.product) * float(spot) / price
        if prev_qty == 0 and record:
            self._margin_override[intent.symbol] = rate
        return rate, None

    def _enforce_index_expiry(self, now_ts: pd.Timestamp) -> None:
        """Close index F&O before it settles: `index_expiry_exit_days` trading days ahead, or on expiry day at the square-off time."""
        if self.chain is None:
            return
        ts = pd.Timestamp(now_ts)
        today = ts.date()
        for sym, pos in list(self.portfolio.positions.items()):
            inst = self.instruments.get(sym)
            if not pos.is_open or inst is None or inst.expiry is None or not inst.instrument_type.upper().endswith("IDX") or self._has_pending(sym):
                continue
            days = self.chain.cfg.index_expiry_exit_days
            exit_day = inst.expiry
            for _ in range(days):
                exit_day = self.calendar.prev_trading_day(exit_day) if self.calendar is not None else exit_day - timedelta(days=1)
            if today > exit_day or (today == exit_day and ts.time() >= self.cfg.square_off):
                self._execute(
                    OrderIntent(symbol=sym, side=Side.SELL if pos.quantity > 0 else Side.BUY, quantity=abs(pos.quantity),
                                order_type=OrderType.MARKET, product=pos.product, tag=pos.tag or "expiry", reason="index expiry exit"),
                    now_ts,
                )

    def _context(self, now_ts: pd.Timestamp | None = None) -> Context:
        margin_rates = self._margin_rates()
        pending = frozenset(m["intent"].symbol for m in self._pending_orders.values())
        return Context(
            now=now_ts or pd.Timestamp(self._clock()),
            cash=self.portfolio.cash,
            equity=self.portfolio.equity(self.prices, margin_rates),
            history=self.history,
            last_prices=self.prices,
            positions=self.portfolio.positions,
            instruments=self.instruments,
            pending_symbols=pending,
            daily_history=self.daily_history,
            benchmark_history=self.benchmark_history,
            sizing=self._sizing,
            positions_reliable=self._positions_reliable,
            intraday_margin=dict(self.cfg.intraday_margin or {}),
            contracts=ContractBook(self.instruments, self.history, pd.Timestamp(now_ts) if now_ts is not None else pd.Timestamp(self._clock())) if self.chain is not None else None,
        )
