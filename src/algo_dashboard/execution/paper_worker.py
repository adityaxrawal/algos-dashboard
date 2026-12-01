"""PaperWorker: one isolated paper deployment = own TradingLoop + PaperBroker + risk + journal.

Nothing is shared between deployments: each worker owns its loop thread, broker
(cash/positions), RiskManager (limits, kill switch, daily P&L) and journal dir.
An exception in one loop only ends that worker's thread.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from ..backtest.costs import CostModel
from ..db import Database
from ..errors import AppError
from ..strategies import registry as strategy_registry
from ..types import Instrument, Segment
from .journal import TradeJournal
from .paper import PaperBroker
from .risk import RiskLimits, RiskManager
from .runner import LoopConfig, TradingLoop

logger = logging.getLogger(__name__)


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
    ) -> None:
        self.d = deployment
        self.db = db
        self.feed = feed
        self.journal_root = Path(journal_root)
        self.poll_seconds = poll_seconds
        self._clock = clock
        self._thread: threading.Thread | None = None
        self._loop: TradingLoop | None = None
        self._stopping = False
        self.exited_normally = False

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
        checks.append(
            {"id": "feed", "passed": self.feed is not None,
             "detail": "quote feed available" if self.feed is not None else "no quote feed (Dhan credentials missing)"}
        )
        return checks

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

        capital = float(self.d["capital"])
        risk_over = {k: v for k, v in (self.d.get("risk") or {}).items()}
        limits = RiskLimits()
        for k, v in risk_over.items():
            cur = getattr(limits, k)
            setattr(limits, k, int(v) if isinstance(cur, int) else float(v))
        risk = RiskManager(limits=limits)
        broker = PaperBroker(starting_capital=capital, cost_model=CostModel())
        self.journal_root.mkdir(parents=True, exist_ok=True)
        self._loop = TradingLoop(
            strategy,
            broker,
            feed,
            instruments,
            config=LoopConfig(strategy_name=self.d["deployment_id"], mode="paper", poll_seconds=self.poll_seconds),
            cost_model=CostModel(),
            starting_capital=capital,
            risk=risk,
            journal=TradeJournal(self.journal_root),
            clock=self._clock,
        )
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"paper-{self.d['deployment_id']}")
        self._thread.start()

    def _run(self) -> None:
        try:
            assert self._loop is not None
            self._loop.run()
            # Loop returned on its own (session end) rather than via stop().
            self.exited_normally = not self._stopping and not getattr(self._loop.risk, "kill_switch", False)
        except Exception:
            logger.exception("paper worker %s crashed", self.d["deployment_id"])

    def pause(self) -> None:
        if self._loop:
            self._loop.pause()

    def resume(self) -> None:
        if self._loop:
            self._loop.resume()

    def stop(self, square_off: bool = True) -> None:
        self._stopping = True
        if self._loop:
            self._loop.request_stop()
        if self._thread:
            self._thread.join(timeout=10)

    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())
