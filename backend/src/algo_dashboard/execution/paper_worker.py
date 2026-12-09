"""PaperWorker: one isolated paper deployment = own TradingLoop + PaperBroker + risk + journal.

Nothing is shared between deployments: each worker owns its loop thread, broker
(cash/positions), RiskManager (limits, kill switch, daily P&L) and journal dir.
An exception in one loop only ends that worker's thread.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from pathlib import Path
from typing import Any

from ..backtest.costs import CostModel
from ..db import Database
from ..errors import AppError
from ..strategies import registry as strategy_registry
from ..types import Instrument, Segment
from .db_journal import DbJournal
from .paper import PaperBroker
from .portfolio_guard import build_portfolio_check
from .risk import RiskLimits, RiskManager
from .runner import LoopConfig, TradingLoop

logger = logging.getLogger(__name__)


_CAP_KEYS = (
    "max_loss_per_day_inr", "max_loss_per_week_inr", "max_loss_per_trade_inr",
    "max_positions", "max_orders_per_min", "max_orders_per_day", "phase1_live_max_eq_notional",
    "max_loss_per_structure_inr",
)


def effective_limits(deployment: dict[str, Any]) -> RiskLimits:
    """Global limits and the deployment's own limits merged; the tighter cap wins.

    Live deployments always start from the minimum-size caps (1 lot for derivatives, ₹50,000 notional); an
    explicit global `max_position_value` *replaces* the notional default (audited when changed via RSK-02)."""
    limits = RiskLimits()
    limits.allow_overnight = bool(deployment.get("allow_overnight", False))  # explicit per-deployment opt-in; default keeps intraday-only
    limits.allow_short_options = bool((deployment.get("fno") or {}).get("allow_shorts", False))
    merged: dict[str, float] = {}
    sources: list[dict[str, Any]] = [deployment.get("global_risk") or {}, deployment.get("risk") or {}]
    if deployment.get("mode") == "live":
        from ..services.live import PHASE1_MAX_LOTS, PHASE1_MAX_NOTIONAL

        limits.phase1_live_max_lots = PHASE1_MAX_LOTS
        limits.phase1_live_max_eq_notional = float((deployment.get("global_risk") or {}).get("phase1_live_max_eq_notional", PHASE1_MAX_NOTIONAL))
        sources = [{k: v for k, v in sources[0].items() if k != "phase1_live_max_eq_notional"}, sources[1]]
    for src in sources:
        for k, v in src.items():
            if k not in _CAP_KEYS:
                continue
            merged[k] = min(float(v), merged[k]) if k in merged else float(v)
    for k, v in merged.items():
        cur = getattr(limits, k)
        setattr(limits, k, int(v) if isinstance(cur, int) and not isinstance(cur, bool) else float(v))
    return limits


class _ThreadLogHandler(logging.Handler):
    """Captures log records emitted by one worker thread into a bounded buffer."""

    def __init__(self, thread_name: str, buf: deque) -> None:
        super().__init__(level=logging.INFO)
        self._thread_name = thread_name
        self._buf = buf

    def emit(self, record: logging.LogRecord) -> None:
        if record.threadName == self._thread_name:
            self._buf.append((record.levelname, record.getMessage()[:500]))


def _instrument_from_row(row: dict[str, Any]) -> Instrument:
    seg = str(row.get("segment") or "NSE_EQ")
    return Instrument(
        security_id=str(row.get("security_id") or ""),
        symbol=str(row["symbol"]),
        segment=Segment(seg) if seg in Segment.__members__ else Segment.NSE_EQ,
        instrument_type=str(row.get("instrument_type") or "EQUITY"),
        lot_size=int(row.get("lot_size") or 1),
        margin_pct=float(row.get("margin_pct") or 1.0),
        tick_size=float(row.get("tick_size") or 0.05),
        underlying=str(row.get("underlying") or ""),
    )


def loop_timing(deployment: dict[str, Any], symbols: list[str]) -> dict[str, Any]:
    """M31.3: the loop's clock from the deployment's timeframe — `daily` decides once a day on daily bars, `Nm` builds
    N-minute bars. Option contracts at a finer interval than the strategy (M27.1) keep the signal symbols at N."""
    tf = str(deployment.get("timeframe") or "5m")
    if tf == "daily":
        return {"timeframe": "daily", "bar_interval_min": 5, "bar_intervals": None}
    n = int(tf.removesuffix("m"))
    fno = deployment.get("fno") or {}
    step = int(fno.get("interval") or n) if fno.get("options") else n
    if step != n:
        return {"timeframe": "intraday", "bar_interval_min": step, "bar_intervals": dict.fromkeys(symbols, n)}
    return {"timeframe": "intraday", "bar_interval_min": n, "bar_intervals": None}


class PaperWorker:
    def __init__(
        self,
        deployment: dict[str, Any],
        *,
        db: Database,
        feed: Any,
        journal_root: Path,
        poll_seconds: float = 5.0,
        clock: Any = None,
        feed_label: str | None = None,
        mode: str = "paper",
    ) -> None:
        self.d = deployment
        self._sf, self._sf_at = float(deployment.get("size_factor", 1.0) or 1.0), -1e9
        self.db = db
        self.feed = feed
        self.journal_root = Path(journal_root)
        self.poll_seconds = poll_seconds
        self._clock = clock
        self.feed_label = feed_label
        self._mode = mode
        self._thread: threading.Thread | None = None
        self._loop: TradingLoop | None = None
        self._stopping = False
        self.exited_normally = False
        self._logs: deque[tuple[str, str]] = deque(maxlen=1000)
        self._log_handler: _ThreadLogHandler | None = None

    # ---- resolution ---------------------------------------------------------

    def _resolve_instruments(self) -> tuple[dict[str, Instrument], list[str]]:
        from ..services.instruments import get_instrument

        found: dict[str, Instrument] = {}
        missing: list[str] = []
        for iid in self.d["instrument_ids"]:
            row = get_instrument(self.db, iid)
            if row is None:
                missing.append(iid)
            else:
                found[str(row["symbol"])] = _instrument_from_row(row)
        return found, missing

    def preflight(self) -> list[dict[str, Any]]:
        checks: list[dict[str, Any]] = []
        cls = strategy_registry.get(self.d["strategy_id"])
        checks.append(
            {"id": "strategy", "passed": cls is not None,
             "detail": "registered" if cls else f"{self.d['strategy_id']!r} not registered"}
        )
        _, missing = self._resolve_instruments()
        checks.append(
            {"id": "instruments", "passed": not missing,
             "detail": "all instruments known" if not missing else f"unknown instruments: {missing}"}
        )
        if self.d.get("fno"):
            checks += self._fno_checks()
        checks.append(
            {"id": "feed", "passed": self.feed is not None,
             "detail": (self.feed_label or "quote feed available") if self.feed is not None else "no quote feed (Dhan credentials missing)"}
        )
        return checks

    def _data_dir(self) -> Path:
        return Path(self.db.path).parent

    def _load_fno_master(self):
        from ..data.instruments import InstrumentMaster

        try:
            return InstrumentMaster(self._data_dir() / "instruments")._load("NSE_FNO")
        except FileNotFoundError as exc:
            raise AppError("No cached NSE_FNO instrument master — sync instruments (F3) first",
                           error_code="PRECONDITION_FAILED", http_status=412) from exc

    def _fno_checks(self) -> list[dict[str, Any]]:
        from .fno_live import prepare_master

        checks: list[dict[str, Any]] = []
        try:
            rows = prepare_master(self._load_fno_master())
            have = set(rows["underlying_symbol"])
            missing = [u["symbol"] for u in self.d["fno"]["underlyings"] if u["symbol"] not in have]
            checks.append({"id": "fno_master", "passed": not missing,
                           "detail": "Dhan NSE_FNO master has all underlyings" if not missing else f"not in the Dhan F&O master: {missing}"})
        except AppError as exc:
            checks.append({"id": "fno_master", "passed": False, "detail": exc.message})
        found, _ = self._resolve_instruments()
        absent = [u["symbol"] for u in self.d["fno"]["underlyings"] if u["symbol"] not in found]
        checks.append({"id": "fno_underlyings", "passed": not absent,
                       "detail": "every F&O underlying is among the deployment's instruments" if not absent
                       else f"add these underlyings to the deployment's instruments (they supply the spot price): {absent}"})
        return checks

    def _build_chain(self, feed: Any):
        from ..services.app_settings import get_defaults
        from .fno_live import LiveChainManager, LiveFnoConfig

        cfg = LiveFnoConfig.from_dict(self.d["fno"], get_defaults(self.db)["fno"], data_dir=self._data_dir())
        return LiveChainManager(cfg, self._load_fno_master(), feed=feed)

    # ---- lifecycle ----------------------------------------------------------

    def start(self) -> None:
        cls = strategy_registry.require(self.d["strategy_id"])
        try:
            strategy = cls(**dict(self.d["params"]))
        except TypeError as exc:
            raise AppError(f"could not construct strategy: {exc}", error_code="INVALID_PARAMS", http_status=400) from exc
        instruments, missing = self._resolve_instruments()
        if missing:
            raise AppError(f"unknown instruments: {missing}", error_code="PRECONDITION_FAILED", http_status=412)
        feed = self.feed(instruments) if callable(self.feed) and not hasattr(self.feed, "fetch") else self.feed
        if feed is None:
            raise AppError("no quote feed available", error_code="PRECONDITION_FAILED", http_status=412)

        chain = self._build_chain(feed) if self.d.get("fno") else None
        capital = float(self.d["capital"])
        limits = effective_limits(self.d)
        sess = self._session_cfg()
        limits.entry_start, limits.entry_end, limits.square_off = sess["entry_start"], sess["entry_end"], sess["square_off"]
        risk = RiskManager(limits=limits, clock=self._clock)
        risk.portfolio_check = build_portfolio_check(self.db, self.d)  # cross-deployment concentration cap (None = no cap)
        risk.surveillance_loader = self._surveillance_loader()  # M26.4: refuse new entries in ASM/GSM/ESM/SMS stocks
        broker = self._make_broker(capital, instruments, feed)
        lev = self._intraday_margins(instruments)
        self.journal_root.mkdir(parents=True, exist_ok=True)
        self._loop = TradingLoop(
            strategy,
            broker,
            feed,
            instruments,
            config=LoopConfig(
                strategy_name=self.d["deployment_id"],
                mode=self._mode,
                poll_seconds=self.poll_seconds,
                sizing=self.d.get("sizing") or None,
                **loop_timing(self.d, list(instruments)),  # M31.3: the deployment's timeframe (M27.1 mixed intervals)
                size_factor=self.size_factor,  # M23: read per order from the deployment row
                intraday_margin=lev.rates if lev is not None else None,
                store_root=str(self._data_dir()),  # M31.1: warm up from the local bar store, Dhan tops up the tail
                **self._session_cfg(),
            ),
            cost_model=CostModel(),
            starting_capital=capital,
            risk=risk,
            journal=DbJournal(
                self.journal_root, db=self.db, deployment_id=self.d["deployment_id"], instruments=instruments
            ),
            clock=self._clock,
            on_event=self._on_event,
            chain=chain,
        )
        name = self._thread_name()
        self._log_handler = _ThreadLogHandler(name, self._logs)
        logging.getLogger("algo_dashboard").addHandler(self._log_handler)
        if lev is not None:
            logger.info("%s", lev.warning().replace("applied to the whole period - the sheet has no history", "used for sizing"))
        self._thread = threading.Thread(target=self._run, daemon=True, name=name)
        self._thread.start()

    def _surveillance_loader(self):
        """day -> {symbol: why}: the margin sheet's lists for that day (cached per day) plus Dhan's master ASM/GSM flag."""
        from ..services.margins import master_surveillance_flags, surveillance_on

        master = master_surveillance_flags(self._data_dir())
        cache: dict[Any, dict[str, str]] = {}

        def load(day):
            if day not in cache:
                cache.clear()
                cache[day] = {**master, **surveillance_on(self.db, day)}
            return cache[day]

        return load

    def _intraday_margins(self, instruments: dict[str, Any]):
        """M26.3: intraday equity margin per symbol from the latest margin-sheet snapshot and the Settings cap."""
        from ..services.app_settings import get_defaults
        from ..services.margins import intraday_margin_rates

        syms = [s for s, i in instruments.items() if not getattr(i, "is_deriv", False) and str(getattr(i.segment, "value", i.segment)) == "NSE_EQ"]
        if not syms:
            return None
        return intraday_margin_rates(self.db, syms, float(get_defaults(self.db)["margins"]["equity_intraday_leverage_cap"]))

    def size_factor(self) -> float:
        """M23: the deployment's size factor, re-read from its row at most every 10 s (the edge monitor or the owner may
        change it while the loop runs; in process isolation the child reads the same SQLite file)."""
        import json
        import time

        now = time.monotonic()
        if now - self._sf_at >= 10.0:
            self._sf_at = now
            try:
                with self.db.connection() as conn:
                    row = conn.execute("SELECT config_json FROM deployments WHERE deployment_id = ?", (self.d["deployment_id"],)).fetchone()
                if row is not None:
                    self._sf = float(json.loads(row["config_json"] or "{}").get("size_factor", 1.0))
            except Exception:  # keep the last known factor; never block an order on this read
                logger.warning("size factor read failed for %s", self.d.get("deployment_id"), exc_info=True)
        return self._sf

    def _session_cfg(self) -> dict[str, Any]:
        """entry_start / entry_end / square_off from SET-02 defaults overridden by the deployment's `session`."""
        from datetime import time as dtime

        from ..services.app_settings import get_defaults

        merged = {**get_defaults(self.db)["session"], **{k: v for k, v in (self.d.get("session") or {}).items() if v}}
        out: dict[str, Any] = {}
        for k in ("entry_start", "entry_end", "square_off"):
            hh, mm = str(merged[k]).split(":")
            out[k] = dtime(int(hh), int(mm))
        return out

    def _thread_name(self) -> str:
        return f"paper-{self.d['deployment_id']}"

    def _make_broker(self, capital: float, instruments: dict[str, Instrument], feed: Any = None):
        """M31.4: with a Dhan quote feed, paper fills at the quote touch (measured slippage); otherwise the cost model."""
        from .touch import DhanTouch

        client = getattr(feed, "client", None)
        touch = DhanTouch(client) if client is not None and callable(getattr(client, "quote", None)) else None
        return PaperBroker(starting_capital=capital, cost_model=CostModel(), touch=touch)

    @property
    def auth_failed(self) -> bool:
        return bool(self._loop and getattr(self._loop, "auth_failed", False))

    def _on_event(self, kind: str, payload: dict[str, Any], *_: Any) -> None:
        if kind == "alert":
            self._logs.append(("WARNING", str(payload.get("msg", payload))[:500]))

    def _run(self) -> None:
        try:
            assert self._loop is not None
            self._loop.run()
            # Loop returned on its own (session end) rather than via stop().
            self.exited_normally = not self._stopping and not getattr(self._loop.risk, "kill_switch", False)
        except Exception:
            logger.exception("paper worker %s crashed", self.d["deployment_id"])

    def kill(self) -> None:
        """Global kill switch: block entries, flatten, pause (loop keeps managing the session)."""
        if self._loop:
            loop = self._loop
            with loop._state_lock:
                loop.risk.engage_kill_switch()
                loop.square_off()
                loop._square_off_done = False  # keep the EOD square-off armed for after a release/resume
                loop.pause()

    def release_kill(self) -> None:
        if self._loop:
            self._loop.reset_kill_switch()
            self._loop.pause()  # reset_kill_switch keeps pause state; stay paused until resumed

    def snapshot(self) -> dict[str, Any]:
        loop = self._loop
        if loop is None:
            return {}
        with loop._state_lock:
            from datetime import datetime, timezone

            prices = dict(loop.prices)
            margins = {s: i.margin_pct for s, i in loop.instruments.items()}
            now_iso = datetime.now(timezone.utc).isoformat()
            positions = []
            for sym, p in loop.portfolio.positions.items():
                if not p.is_open:
                    continue
                inst = loop.instruments.get(sym)
                und = getattr(inst, "underlying", None) if inst else None
                positions.append({
                    "symbol": sym, "security_id": inst.security_id if inst else "",
                    "product": p.product.value, "qty": int(p.quantity), "avg_price": float(p.avg_price),
                    "opened_at": str(p.opened_at) if p.opened_at is not None else None,
                    "ltp": float(prices[sym]) if sym in prices else None,
                    "ltp_ts": now_iso if sym in prices else None,
                    "spot": float(prices[und]) if und and und in prices else None,
                })
            unrealized = sum(p.unrealized(prices[sym]) for sym, p in loop.portfolio.positions.items() if p.is_open and sym in prices)
            equity = loop.portfolio.equity(prices, margins)
        return {"equity": float(equity), "unrealized": float(unrealized), "positions": positions}

    def drain_logs(self) -> list[tuple[str, str]]:
        out = []
        while self._logs:
            out.append(self._logs.popleft())
        return out

    def cancel_order(self, broker_order_id: str) -> bool:
        if not self._loop:
            return False
        ok = bool(self._loop.broker.cancel(broker_order_id))
        self._loop._pending_orders.pop(broker_order_id, None)
        return ok

    def flatten(self, symbol: str) -> dict[str, Any]:
        if not self._loop:
            return {"symbol": symbol, "ok": False, "message": "worker not started"}
        return self._loop.flatten(symbol)

    def pause(self) -> None:
        if self._loop:
            self._loop.pause()

    def resume(self) -> None:
        if self._loop:
            self._loop.resume()

    def stop(self, square_off: bool = True) -> None:
        self._stopping = True
        if self._loop:
            self._loop.skip_shutdown_square_off = not square_off
            self._loop.request_stop()
        if self._thread:
            self._thread.join(timeout=10)
        if self._log_handler is not None:
            logging.getLogger("algo_dashboard").removeHandler(self._log_handler)
            self._log_handler = None

    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())
