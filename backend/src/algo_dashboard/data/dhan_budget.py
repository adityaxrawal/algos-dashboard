"""M32.2 — the shared Dhan request budget, across every process on this data directory.

The old limiter was per process with an in-memory day count, so a CLI backfill and the dashboard together could exceed
Dhan's 5 req/s (the likely cause of the 2026-12-08 429 cooldown). Here every process takes its tokens from one SQLite
file (`data/state/dhan_budget.db`, `BEGIN IMMEDIATE`, about a millisecond a request):

- one token bucket per category at 90 % of Dhan's published rate, burst 1 (data 4.5/s, marketfeed 0.9/s, option chain
  0.3/s), so no one-second window ever holds more than Dhan's limit;
- the background lanes (`sync`, `bulk`) also pass a second bucket at 3 req/s, which leaves ≥ 1.5 req/s to interactive
  calls (the dashboard user, trading);
- per-IST-day counts for the data category, persisted (a restart keeps them): sync ≤ 15,000, bulk ≤ 83,000,
  everything together ≤ 100,000 — the rest is the interactive reserve;
- a 429 / DH-904 anywhere sets the category's `cooldown_until`, which every process waits out.

Orders never come here: they stay on the in-process limiter so the order path's latency is unchanged."""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

PUBLISHED = {"data": 5.0, "marketfeed": 1.0, "optionchain": 1.0 / 3.0}
SAFETY = 0.9
BACKGROUND_RATE = 3.0
BACKGROUND = frozenset({"sync", "bulk"})
LANES = ("interactive", "sync", "bulk")
DAILY_TOTAL = 100_000
DEFAULT_ALLOTMENTS = {"sync": 15_000, "bulk": 83_000}
COOLDOWN_S = 30.0
_EPS = 1e-9

_SCHEMA = """
CREATE TABLE IF NOT EXISTS buckets (name TEXT PRIMARY KEY, tokens REAL NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS daily (day TEXT NOT NULL, lane TEXT NOT NULL, count INTEGER NOT NULL, PRIMARY KEY (day, lane));
CREATE TABLE IF NOT EXISTS cooldown (category TEXT PRIMARY KEY, until REAL NOT NULL, reason TEXT);
"""


class BudgetExhausted(RuntimeError):
    """The lane's (or the day's) allotment of Dhan data requests is used up until IST midnight."""

    def __init__(self, lane: str, used: int, cap: int) -> None:
        super().__init__(f"Dhan daily budget for lane {lane!r} used up ({used}/{cap}); resumes after IST midnight")
        self.lane, self.used, self.cap = lane, used, cap


def _ist_today() -> str:
    from ..clock import RealClock

    return RealClock().today_ist().isoformat()


class DhanBudget:
    def __init__(self, path: str | Path, *, allotments: dict[str, int] | None = None,
                 now: Callable[[], float] = time.time, today: Callable[[], str] = _ist_today,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.allotments = {**DEFAULT_ALLOTMENTS, **(allotments or {})}
        self.background_rate = BACKGROUND_RATE
        self._now, self._today, self._sleep = now, today, sleep
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, timeout=30.0, isolation_level=None, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)

    # ---------------------------------------------------------------- internals
    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def _rates(self, category: str, lane: str) -> dict[str, float]:
        total = PUBLISHED[category] * SAFETY
        out = {category: total}
        if lane in BACKGROUND:
            out[f"{category}:background"] = min(self.background_rate, BACKGROUND_RATE, total)
        return out

    def _check_day(self, conn: sqlite3.Connection, lane: str, day: str) -> None:
        rows = dict(conn.execute("SELECT lane, count FROM daily WHERE day = ?", (day,)).fetchall())
        total = sum(rows.values())
        if total >= DAILY_TOTAL:
            raise BudgetExhausted("all lanes", total, DAILY_TOTAL)
        cap = self.allotments.get(lane)
        if cap is not None and rows.get(lane, 0) >= cap:
            raise BudgetExhausted(lane, rows.get(lane, 0), cap)

    # ---------------------------------------------------------------- API
    def acquire(self, category: str = "data", lane: str = "interactive") -> None:
        """Block until one request of `category` may go out for `lane`; raises `BudgetExhausted` past the day's share."""
        if category not in PUBLISHED:
            raise ValueError(f"{category!r} is not a shared category (orders stay on the in-process limiter)")
        if lane not in LANES:
            raise ValueError(f"unknown lane {lane!r}")
        rates = self._rates(category, lane)
        while True:
            with self._tx() as conn:
                now = self._now()
                cd = conn.execute("SELECT until FROM cooldown WHERE category = ?", (category,)).fetchone()
                if cd and cd[0] > now:
                    wait = cd[0] - now
                else:
                    if category == "data":
                        self._check_day(conn, lane, self._today())
                    tokens: dict[str, float] = {}
                    for name, rate in rates.items():
                        row = conn.execute("SELECT tokens, at FROM buckets WHERE name = ?", (name,)).fetchone()
                        t = 1.0 if row is None else min(1.0, row[0] + max(0.0, now - row[1]) * rate)
                        tokens[name] = t
                    if all(t >= 1.0 - _EPS for t in tokens.values()):
                        for name, t in tokens.items():
                            conn.execute("INSERT OR REPLACE INTO buckets (name, tokens, at) VALUES (?, ?, ?)",
                                         (name, max(0.0, t - 1.0), now))
                        if category == "data":
                            conn.execute("INSERT INTO daily (day, lane, count) VALUES (?, ?, 1) "
                                         "ON CONFLICT (day, lane) DO UPDATE SET count = count + 1", (self._today(), lane))
                        return
                    for name, t in tokens.items():
                        conn.execute("INSERT OR REPLACE INTO buckets (name, tokens, at) VALUES (?, ?, ?)", (name, t, now))
                    wait = max((1.0 - t) / rates[name] for name, t in tokens.items())
            self._sleep(min(max(wait, 0.001), 1.0))

    def rate_limited(self, category: str = "data", seconds: float = COOLDOWN_S, reason: str = "") -> None:
        """Dhan answered 429 / DH-904: every process waits `seconds` before its next request of this category."""
        with self._tx() as conn:
            until = self._now() + seconds
            conn.execute("INSERT INTO cooldown (category, until, reason) VALUES (?, ?, ?) ON CONFLICT (category) "
                         "DO UPDATE SET until = MAX(until, excluded.until), reason = excluded.reason",
                         (category, until, reason[:200]))

    def usage(self) -> dict[str, int]:
        with self._lock:
            rows = dict(self._conn.execute("SELECT lane, count FROM daily WHERE day = ?", (self._today(),)).fetchall())
        return {lane: int(rows.get(lane, 0)) for lane in LANES}

    def state(self) -> dict[str, Any]:
        with self._lock:
            cds = {c: (u, r) for c, u, r in self._conn.execute("SELECT category, until, reason FROM cooldown")}
        now = self._now()
        data = cds.get("data")
        return {"day": self._today(), "usage": self.usage(), "allotments": dict(self.allotments), "daily_total": DAILY_TOTAL,
                "cooldown_until": data[0] if data and data[0] > now else None,
                "cooldown_reason": data[1] if data and data[0] > now else None}


# ---------------------------------------------------------------- process wiring

_PROCESS: dict[str, Any] = {"budget": None, "lane": "interactive"}
_LANE: ContextVar[str | None] = ContextVar("dhan_budget_lane", default=None)


def configure(data_dir: str | Path, lane: str = "interactive", **kw: Any) -> DhanBudget:
    """Called once per process (the API on start, the CLI per command): every Dhan data call of this process then
    goes through the shared budget, in `lane` unless a `lane()` block says otherwise."""
    from .layout import DataLayout

    budget = DhanBudget(DataLayout(data_dir).budget_db(), **kw)
    _PROCESS.update(budget=budget, lane=lane)
    return budget


def configure_for(settings: Any, lane: str) -> DhanBudget | None:
    """Configure the budget for a process talking to Dhan's own servers; a local fake (tests, the e2e stack) needs none."""
    from urllib.parse import urlparse

    host = (urlparse(str(getattr(settings, "api_base", "") or "")).hostname or "").lower()
    if not (host == "dhan.co" or host.endswith(".dhan.co")):
        return None
    return configure(settings.data_dir, lane)


def reset() -> None:
    _PROCESS.update(budget=None, lane="interactive")


def current() -> tuple[DhanBudget | None, str]:
    return _PROCESS["budget"], _LANE.get() or _PROCESS["lane"]


@contextmanager
def lane(name: str) -> Iterator[None]:
    """Run the enclosed Dhan calls in `name` (e.g. the sync worker's thread uses `sync`)."""
    if name not in LANES:
        raise ValueError(f"unknown lane {name!r}")
    token = _LANE.set(name)
    try:
        yield
    finally:
        _LANE.reset(token)
