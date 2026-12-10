"""Bulk back-fill of intraday equity bars (`algod bars-backfill`) into the BarStore backtests read (`data/<tf>/`).

Dhan serves minute bars up to 5 years back, at most 90 days per request, so one stock over 5 years is about 21 requests.
Since fix plan P3-3 this is a planner over the data-sync queue: each 90-day request is one manual `sync_tasks` row,
worked by the sync worker (raw -> curate -> catalog, the `bulk` budget lane), with the worker's retry policy: a
retryable error is asked again, and the run stops when the worker's circuit opens.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from ..clock import Clock, RealClock, file_stamp
from ..config import ensure_within
from .calendar import NSECalendar
from .fno_backfill import DEFAULT_MAX_REQUESTS, RequestBudget, requests_sent
from .layout import DataLayout
from .locks import bulk_fetch_lock
from .store import BarStore
from .universe import PointInTimeUniverse

logger = logging.getLogger(__name__)
CHUNK_DAYS = 90  # Dhan: at most 90 days per intraday request
INTERVALS = {"1m": 1, "5m": 5, "15m": 15, "25m": 25, "60m": 60}


@dataclass(frozen=True)
class Target:
    symbol: str
    security_id: str


@dataclass(frozen=True)
class Job:
    target: Target
    start: date
    end: date


@dataclass
class BarsBackfillResult:
    timeframe: str
    start: str
    end: str
    symbols: int = 0
    done: int = 0
    skipped: int = 0
    requests: int = 0
    rate_waits: int = 0  # kept for the report's shape; the sync worker retries without a separate wait (P3-3)
    stopped: str | None = None
    message: str = ""
    failures: list[str] = field(default_factory=list)


def chunks(start: date, end: date) -> list[tuple[date, date]]:
    out, cur = [], start
    while cur <= end:
        stop = min(end, cur + timedelta(days=CHUNK_DAYS - 1))
        out.append((cur, stop))
        cur = stop + timedelta(days=1)
    return out


SERIES_PREFERENCE = ("EQ", "BE")  # normal market first, then trade-for-trade (still traded, still has intraday bars)


def universe_targets(data_dir: str | Path, universe: str, start: date, end: date) -> tuple[list[Target], dict[str, str]]:
    """Members of a point-in-time universe at any time in [start, end], with their Dhan NSE_EQ security ids from
    `data/instruments/NSE_EQ.csv`. A symbol Dhan no longer lists, or lists under two ids, is returned in `unresolved` with
    the reason (never guessed): delisted members are the survivorship gap the prereg declares."""
    data_dir = Path(data_dir)
    base = data_dir / "universes"
    members = sorted(set(PointInTimeUniverse(ensure_within(base / f"{universe}.csv", base)).members_over(start, end)))
    eq = pd.read_csv(data_dir / "instruments" / "NSE_EQ.csv", dtype=str, low_memory=False)
    eq.columns = [c.strip().lower() for c in eq.columns]
    eq = eq[(eq["segment"] == "E") & eq["series"].isin(SERIES_PREFERENCE)]
    targets, unresolved = [], {}
    for sym in members:
        rows = eq[eq["underlying_symbol"] == sym]
        for series in SERIES_PREFERENCE:
            ids = sorted(set(rows.loc[rows["series"] == series, "security_id"]))
            if ids:
                break
        if not ids:
            unresolved[sym] = "not in Dhan's NSE_EQ list"
        elif len(ids) > 1:
            unresolved[sym] = f"{len(ids)} Dhan ids ({', '.join(ids)})"
        else:
            targets.append(Target(sym, ids[0]))
    return targets, unresolved


def last_bar_date(store: BarStore, symbol: str, timeframe: str) -> date | None:
    """IST date of the newest stored bar (reads the index only), or None when there is no file."""
    path = store._path(symbol, timeframe)
    if not path.exists():
        return None
    idx = pd.read_parquet(path, columns=["close"]).index
    if len(idx) == 0:
        return None
    ts = pd.Timestamp(idx.max())
    ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts
    return ts.tz_convert("Asia/Kolkata").date()


def first_bar_date(store: BarStore, symbol: str, timeframe: str) -> date | None:
    """IST date of the oldest stored bar (reads the index only), or None when there is no file."""
    path = store._path(symbol, timeframe)
    if not path.exists():
        return None
    idx = pd.read_parquet(path, columns=["close"]).index
    if len(idx) == 0:
        return None
    ts = pd.Timestamp(idx.min())
    ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts
    return ts.tz_convert("Asia/Kolkata").date()


def plan_jobs(store: BarStore, targets: list[Target], timeframe: str, start: date, end: date,
              cal: NSECalendar | None = None) -> tuple[list[Job], int]:
    """What is still to fetch: a stock with no file gets the whole window; one whose oldest bar is after the first session
    of the window gets the head (through that bar's day: P3-3, an earlier `--from` is fetched); one whose newest bar is
    before the last session gets the tail (from that bar's day, so a part-fetched day is completed); a covered one is
    skipped. Returns (jobs, skipped): a stock may have a head and a tail job, head first."""
    cal = cal or NSECalendar()
    last_session = end if cal.is_trading_day(end) else cal.prev_trading_day(end)
    first_session = start if cal.is_trading_day(start) else cal.next_trading_day(start)
    jobs, skipped = [], 0
    for t in targets:
        last = last_bar_date(store, t.symbol, timeframe)
        if last is None:
            jobs.append(Job(t, start, end))
            continue
        first = first_bar_date(store, t.symbol, timeframe)
        mine = []
        if first is not None and first > first_session:
            mine.append(Job(t, start, min(first, end)))
        if last < last_session:
            mine.append(Job(t, max(start, last), end))
        if mine:
            jobs.extend(mine)
        else:
            skipped += 1
    return jobs, skipped


class _SkipStock(Exception):
    pass


class _Stop(Exception):
    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason, self.message = reason, message


def run_bars_backfill(client: Any, store: BarStore, data_dir: str | Path, targets: list[Target], *, timeframe: str,
                      start: date, end: date, workers: int = 1, max_requests: int = DEFAULT_MAX_REQUESTS,
                      clock: Clock | None = None, log: Callable[[str], None] = print, db=None) -> BarsBackfillResult:
    """Queue what `plan_jobs` says is missing (one manual sync task per 90-day request) and work it with the sync worker.
    `workers` stocks are worked at once, each stock's requests in order, oldest first; the client's shared rate limiter
    caps the request rate across them. Holds the bulk-fetch lock: no other bulk Dhan fetch runs meanwhile."""
    if db is None:
        from ..db import Database

        db = Database(Path(data_dir) / "algo.db")
    with bulk_fetch_lock(DataLayout(data_dir).logs(), f"bars-backfill {timeframe}"):
        return _run_bars_backfill(client, store, data_dir, targets, timeframe=timeframe, start=start, end=end,
                                  workers=workers, max_requests=max_requests, clock=clock or RealClock(), log=log, db=db)


def _enqueue(db, jobs: list[Job], timeframe: str, stored: set[Target], now) -> dict[Target, list[int]]:
    """Each job's 90-day requests as manual sync tasks, in order (ids grouped per stock, head before tail). Only the
    first request of a stock with nothing stored is a `backfill` (curated without the shrink guard); every other one is
    an `increment`, merged over what is stored."""
    from ..services import data_sync as ds

    out: dict[Target, list[int]] = {}
    for job in jobs:
        first = job.target not in stored and job.target not in out
        items = [{"security_id": job.target.security_id, "symbol": job.target.symbol, "segment": "NSE_EQ",
                  "instrument": "EQUITY", "tf": timeframe, "window_start": a.isoformat(), "window_end": b.isoformat(),
                  "kind": "backfill" if first and i == 0 else "increment"}
                 for i, (a, b) in enumerate(chunks(job.start, job.end))]
        out.setdefault(job.target, []).extend(ds.enqueue_manual(db, items, now))
    return out


def _run_bars_backfill(client: Any, store: BarStore, data_dir: str | Path, targets: list[Target], *, timeframe: str,
                       start: date, end: date, workers: int, max_requests: int, clock: Clock,
                       log: Callable[[str], None], db) -> BarsBackfillResult:
    from ..services import data_sync as ds

    logs = DataLayout(data_dir).logs()
    budget = RequestBudget(logs, clock)
    res = BarsBackfillResult(timeframe, start.isoformat(), end.isoformat(), symbols=len(targets))
    jobs, res.skipped = plan_jobs(store, targets, timeframe, start, end)
    res.done = res.skipped
    stored = {t for t in targets if last_bar_date(store, t.symbol, timeframe) is not None}
    tasks = _enqueue(db, jobs, timeframe, stored, clock.now_utc())
    lock = threading.Lock()
    queue = list(reversed(list(tasks.items())))
    state: dict[str, Any] = {"stop": None, "sent_start": requests_sent(client), "sent_counted": 0, "in_flight": 0}

    def count_request() -> None:
        """Add the requests sent since the last count to the run and to the shared per-day budget (with a limiter this
        includes the client's own retries, so the budget matches what Dhan saw)."""
        with lock:
            sent = requests_sent(client)
            if sent is None or state["sent_start"] is None:
                n = 1
            else:
                n = max(0, sent - state["sent_start"] - state["sent_counted"])
                state["sent_counted"] += n
            if n:
                budget.add(n)
                res.requests += n

    def work(worker: ds.SyncWorker, task_id: int) -> str:
        """One task to an end: done | failed | stop. The worker's policy: a retryable error requeues the task and
        it is asked again, until the worker's circuit opens."""
        while True:
            with lock:
                if state["stop"]:
                    return "stop"
                if ds.task_state(db, task_id)[0] == "done":
                    return "done"
                # P2-9: count requests other workers have in flight, then reserve this one
                if budget.used() + state["in_flight"] + 1 > max_requests:
                    state["stop"] = ("budget", (f"{budget.used():,} requests used today (IST {budget.today}); "
                                                f"the cap is {max_requests:,}"))
                    return "stop"
                state["in_flight"] += 1
            try:
                result = worker.run_once(task_id)
            finally:
                with lock:
                    state["in_flight"] -= 1
            if result != "idle":
                count_request()
            if result == "done":
                return "done"
            if result in ("rebase", "network"):  # asked again: the full history, or after a retryable error
                continue
            if result == "failed":
                return "failed"
            if result == "idle":  # another worker (the server's) holds it: wait for it
                st = ds.task_state(db, task_id)[0]
                if st == "done":
                    return "done"
                if st != "leased":
                    return "failed"
                clock.sleep(1.0)
                continue
            reason = {"waiting_token": "auth", "budget": "daily-cap", "circuit_open": "upstream"}.get(result, "upstream")
            msg = {"auth": "Dhan rejected the token; renew it, then run the same command again",
                   "daily-cap": ds.task_state(db, task_id)[1] or "the day's Dhan request budget is used up",
                   "upstream": f"{ds.CIRCUIT_FAILURES} failed requests in a row (last: "
                               f"{ds.task_state(db, task_id)[1]}); Dhan or the network is down"}[reason]
            with lock:
                state["stop"] = state["stop"] or (reason, msg)
            return "stop"

    def run_worker(i: int) -> None:
        worker = ds.SyncWorker(db, data_dir, client_factory=lambda: client, clock=clock, lane="bulk",
                               owner=f"bars-backfill-{i}")
        while True:
            with lock:
                if state["stop"] or not queue:
                    return
                t, ids = queue.pop()
            outcome = "done"
            for task_id in ids:
                outcome = work(worker, task_id)
                if outcome != "done":
                    break
            if outcome == "stop":
                return
            with lock:
                if outcome == "failed":
                    err = ds.task_state(db, task_id)[1]
                    msg = f"{t.symbol}: {err}"
                    log(f"skipped {msg}")
                    res.failures.append(msg)
                    continue
                res.done += 1
                if res.done % 25 == 0:
                    log(f"{timeframe}: {res.done}/{res.symbols} stocks, {res.requests:,} requests, "
                        f"{len(res.failures)} failed")

    threads = [threading.Thread(target=run_worker, args=(i,), name=f"bars-backfill-{i}", daemon=True)
               for i in range(max(1, workers))]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    if state["stop"]:
        res.stopped, res.message = state["stop"]
    path = _write_log(logs, res, clock)
    left = res.symbols - res.done - len(res.failures)
    if res.stopped:
        log(f"stopped ({res.stopped}): {res.message}. {left} stock(s) left: run the same command again to resume")
    else:
        log(f"{timeframe} done: {res.done}/{res.symbols} stocks ({res.skipped} already on disk), {res.requests:,} requests, "
            f"{len(res.failures)} failed" + (" (re-run to retry them)" if res.failures else ""))
    log(f"report: {path}")
    return res


def _write_log(logs: Path, res: BarsBackfillResult, clock: Clock) -> Path:
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / f"bars-backfill-{res.timeframe}-{file_stamp(clock.now_utc())}.json"
    path.write_text(json.dumps(asdict(res), indent=2, default=str))
    return path
