"""Bulk back-fill of intraday equity bars (`algod bars-backfill`) into the BarStore backtests read (`data/<tf>/`).

Dhan serves minute bars up to 5 years back, at most 90 days per request, so one stock over 5 years is about 21 requests.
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
from .dhan_client import DhanAPIError, DhanAuthError
from .fno_backfill import (  # one rate-limit policy for both back-fills
    DEFAULT_MAX_REQUESTS,
    RATE_WAITS,
    RequestBudget,
    is_rate_limit,
    requests_sent,
)
from .layout import DataLayout
from .locks import bulk_fetch_lock
from .store import BarStore
from .universe import PointInTimeUniverse

logger = logging.getLogger(__name__)
CHUNK_DAYS = 90  # Dhan: at most 90 days per intraday request
MAX_FAILED_IN_A_ROW = 5  # this many stocks failing back to back means Dhan (or the network) is down: stop, resume later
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
    rate_waits: int = 0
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


def plan_jobs(store: BarStore, targets: list[Target], timeframe: str, start: date, end: date,
              cal: NSECalendar | None = None) -> tuple[list[Job], int]:
    """What is still to fetch: a stock with no file gets the whole window; one whose newest bar is before the last session
    of the window gets only the tail (from that bar's day, so a part-fetched day is completed); a covered one is skipped.
    Returns (jobs, skipped)."""
    cal = cal or NSECalendar()
    last_session = end if cal.is_trading_day(end) else cal.prev_trading_day(end)
    jobs, skipped = [], 0
    for t in targets:
        last = last_bar_date(store, t.symbol, timeframe)
        if last is None:
            jobs.append(Job(t, start, end))
        elif last >= last_session:
            skipped += 1
        else:
            jobs.append(Job(t, max(start, last), end))
    return jobs, skipped


class _SkipStock(Exception):
    pass


class _Stop(Exception):
    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason, self.message = reason, message


def run_bars_backfill(client: Any, store: BarStore, data_dir: str | Path, targets: list[Target], *, timeframe: str,
                      start: date, end: date, workers: int = 1, max_requests: int = DEFAULT_MAX_REQUESTS,
                      clock: Clock | None = None, log: Callable[[str], None] = print) -> BarsBackfillResult:
    """Fetch what `plan_jobs` says is missing. `workers` stocks are fetched at once (each stock's chunks in order, oldest
    first, appended as they arrive, so an interrupted stock resumes from its newest bar); the client's shared rate limiter
    caps the request rate across them. A rate-limit error pauses every worker (RATE_WAITS) and retries the same request.
    Holds the bulk-fetch lock: no other bulk Dhan fetch runs meanwhile."""
    with bulk_fetch_lock(DataLayout(data_dir).logs(), f"bars-backfill {timeframe}"):
        return _run_bars_backfill(client, store, data_dir, targets, timeframe=timeframe, start=start, end=end,
                                  workers=workers, max_requests=max_requests, clock=clock or RealClock(), log=log)


def _run_bars_backfill(client: Any, store: BarStore, data_dir: str | Path, targets: list[Target], *, timeframe: str,
                       start: date, end: date, workers: int, max_requests: int, clock: Clock,
                       log: Callable[[str], None]) -> BarsBackfillResult:
    interval = INTERVALS[timeframe]
    logs = DataLayout(data_dir).logs()
    budget = RequestBudget(logs, clock)
    res = BarsBackfillResult(timeframe, start.isoformat(), end.isoformat(), symbols=len(targets))
    jobs, res.skipped = plan_jobs(store, targets, timeframe, start, end)
    res.done = res.skipped
    lock = threading.Lock()
    queue = list(reversed(jobs))
    state: dict[str, Any] = {"failed_in_a_row": 0, "pause_until": None, "stop": None,
                             "sent_start": requests_sent(client), "sent_counted": 0, "in_flight": 0}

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

    def wait_out_pause() -> None:
        while True:
            with lock:
                until = state["pause_until"]
            left = (until - clock.now_utc()).total_seconds() if until else 0
            if left <= 0:
                return
            clock.sleep(left)

    def fetch(t: Target, a: date, b: date) -> pd.DataFrame | None:
        waits = 0
        while True:
            wait_out_pause()
            with lock:
                if state["stop"]:
                    raise _Stop(*state["stop"])
                # P2-9: count requests other workers have in flight, then reserve this one
                if budget.used() + state["in_flight"] + 1 > max_requests:
                    raise _Stop("budget", f"{budget.used():,} requests used today (IST {budget.today}); "
                                          f"the cap is {max_requests:,}")
                state["in_flight"] += 1
            try:
                return client.intraday_minute(security_id=t.security_id, exchange_segment="NSE_EQ", instrument="EQUITY",
                                              from_date=a.isoformat(), to_date=b.isoformat(), interval=interval)
            except DhanAuthError as exc:
                raise _Stop("auth", f"Dhan rejected the token ({exc}); renew it, then run the same command again") from exc
            except DhanAPIError as exc:
                if not is_rate_limit(exc) or waits >= len(RATE_WAITS):
                    raise _SkipStock(f"{t.symbol}: {a}..{b}: {exc}") from exc
                wait = RATE_WAITS[waits]
                waits += 1
                with lock:
                    res.rate_waits += 1
                    until = clock.now_utc() + timedelta(seconds=wait)
                    if state["pause_until"] is None or until > state["pause_until"]:
                        state["pause_until"] = until
                log(f"rate limited on {t.symbol} {a}; every worker waits {wait}s")
            except RuntimeError as exc:  # the shared limiter's own daily cap (DhanAPIError is a RuntimeError: caught above)
                raise _Stop("daily-cap", str(exc)) from exc
            finally:
                count_request()
                with lock:
                    state["in_flight"] -= 1

    def worker() -> None:
        while True:
            with lock:
                if state["stop"] or not queue:
                    return
                job = queue.pop()
            t = job.target
            try:
                for a, b in chunks(job.start, job.end):
                    frame = fetch(t, a, b)
                    if frame is not None and not frame.empty:
                        store.append(t.symbol, frame, timeframe, security_id=t.security_id)
            except _SkipStock as exc:
                log(f"skipped {exc}")
                with lock:
                    res.failures.append(str(exc))
                    state["failed_in_a_row"] += 1
                    if state["failed_in_a_row"] >= MAX_FAILED_IN_A_ROW and not state["stop"]:
                        state["stop"] = ("upstream", f"{state['failed_in_a_row']} stocks in a row failed, last: {exc}")
                continue
            except _Stop as stop:
                with lock:
                    state["stop"] = state["stop"] or (stop.reason, stop.message)
                return
            with lock:
                state["failed_in_a_row"] = 0
                res.done += 1
                if res.done % 25 == 0:
                    log(f"{timeframe}: {res.done}/{res.symbols} stocks, {res.requests:,} requests, "
                        f"{res.rate_waits} rate-limit waits, {len(res.failures)} failed")

    threads = [threading.Thread(target=worker, name=f"bars-backfill-{i}", daemon=True) for i in range(max(1, workers))]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    if state["stop"]:
        res.stopped, res.message = state["stop"]
    path = _write_log(logs, res, clock)
    left = res.symbols - res.done
    if res.stopped:
        log(f"stopped ({res.stopped}): {res.message}. {left} stock(s) left: run the same command again to resume")
    else:
        log(f"{timeframe} done: {res.done}/{res.symbols} stocks ({res.skipped} already on disk), {res.requests:,} requests, "
            f"{res.rate_waits} rate-limit waits, {len(res.failures)} failed" + (" (re-run to retry them)" if res.failures else ""))
    log(f"report: {path}")
    return res


def _write_log(logs: Path, res: BarsBackfillResult, clock: Clock) -> Path:
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / f"bars-backfill-{res.timeframe}-{file_stamp(clock.now_utc())}.json"
    path.write_text(json.dumps(asdict(res), indent=2, default=str))
    return path
