"""M25.2 — bulk back-fill of 1-minute index option series: every NSE session x strike offset (ATM-N..ATM+N) x CE/PE.

Writes into the cache backtests already read (`data/fno/`, file names from `fno_data.cache_key`), so a later backtest makes
no API calls. Per session the near expiry is WEEK or MONTH from the verified rules (`FnoReference.near_expiry_flag`:
BANKNIFTY is monthly-only after 13 Nov 2024).

Honest and resumable:
- a file that exists is never fetched again; a series Dhan answers EMPTY is recorded in `MissingLedger` (no file), and is
  skipped next time unless `retry_missing`; an API ERROR is only counted, so the next run retries it;
- Dhan's data API allows 100,000 requests a day. Requests are counted per IST day in `data/logs/fno-backfill-budget.json`
  (the in-process limiter forgets on exit), and a session is started only if all of it fits under `max_requests`;
- Dhan's 429 (DH-904) is waited out (RATE_WAITS) and the same series asked again; it is never counted as a failure;
- files are written atomically (tmp + rename): a killed run never leaves a half file that would count as fetched;
- one bulk fetch at a time (`bulk_fetch_lock`): two at once would add up to more than Dhan's 5 requests a second;
- an expired token, the limiter's daily cap, a rate limit that outlasts every wait, or a run of consecutive errors stops
  the run cleanly. Every run writes `data/logs/fno-backfill-<UL>-<UTC stamp>.json` and says which session to resume from.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import logging
import os
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from ..clock import Clock, RealClock, file_stamp, utc_iso
from ..errors import atomic_write_text
from .dhan_client import DhanAPIError, DhanAuthError
from .fno_data import MissingLedger, RollingClient, _leg_frame, _strike_arg, cache_key
from .fno_reference import FnoReference
from .layout import DataLayout
from .store import atomic_write_parquet

logger = logging.getLogger(__name__)
DEFAULT_MAX_REQUESTS = 83_000  # M32.2: the bulk lane's daily allotment (sync 15,000, interactive reserve 2,000)
MAX_CONSECUTIVE_ERRORS = 25
TYPES = ("CE", "PE")
BUDGET_FILE = "fno-backfill-budget.json"
BULK_LOCK_FILE = "dhan-bulk-fetch.lock"
RATE_WAITS = (60, 120, 240, 300, 300, 300)  # seconds slept after each rate-limit error on one request (~22 min in all)


def is_rate_limit(exc: BaseException | None) -> bool:
    """Dhan's 429 (DH-904), whether raised directly or wrapped by the client once its own short retries ran out."""
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:  # `seen`: a cause chain that loops back must not spin forever
        seen.add(id(exc))
        if getattr(exc, "http_status", None) == 429 or getattr(exc, "error_code", None) == "DHAN_RATE_LIMIT":
            return True
        exc = getattr(exc, "cause", None) or exc.__cause__
    return False


class BulkFetchBusy(Exception):
    """Another bulk Dhan fetch holds the lock (not a RuntimeError: callers treat those as the limiter's daily cap)."""


@contextlib.contextmanager
def bulk_fetch_lock(logs: Path, what: str) -> Iterator[None]:
    """One bulk Dhan fetch at a time on this machine. Each process has its own rate limiter, so two bulk fetches together
    would exceed Dhan's 5 requests a second and start its 429 cooldown. The OS drops the lock if the process dies."""
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / BULK_LOCK_FILE
    with path.open("a+") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fh.seek(0)
            holder = fh.read().strip() or "another bulk fetch"
            raise BulkFetchBusy(f"{holder} is already fetching from Dhan; wait for it to finish (or stop it), "
                                f"then run this again") from None
        try:
            fh.seek(0)
            fh.truncate()
            fh.write(f"{what} (pid {os.getpid()})")
            fh.flush()
            yield
        finally:
            fh.seek(0)
            fh.truncate()
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


@dataclass(frozen=True)
class Request:
    day: date
    expiry_flag: str
    offset: int
    opt_type: str
    key: str


@dataclass
class BackfillResult:
    underlying: str
    start: str
    end: str
    offsets: int
    interval: int
    sessions: int = 0
    sessions_done: int = 0
    requests: int = 0
    written: int = 0
    empty: int = 0
    failed: int = 0
    rate_waits: int = 0
    stopped: str | None = None  # None (finished) | budget | auth | daily-cap | rate-limit | upstream
    message: str = ""
    resume_from: date | None = None
    failures: list[str] = field(default_factory=list)


def offsets_for(n: int) -> list[int]:
    return list(range(-n, n + 1))


def session_requests(ref: FnoReference, cache: Path, ledger: MissingLedger, underlying: str, day: date, offsets: int,
                     interval: int, retry_missing: bool = False) -> list[Request]:
    flag = ref.near_expiry_flag(underlying, day)
    out = []
    for off in offsets_for(offsets):
        for t in TYPES:
            key = cache_key(underlying, flag, 1, off, t, day, interval)
            if (cache / key).exists() or (ledger.has(key) and not retry_missing):
                continue
            out.append(Request(day, flag, off, t, key))
    return out


def pending_requests(ref: FnoReference, cache: Path, underlying: str, start: date, end: date, offsets: int, interval: int,
                     retry_missing: bool = False) -> list[Request]:
    """Every request still needed for [start, end] (an estimate before a run: one request each)."""
    ledger = MissingLedger(cache)
    und = underlying.upper()
    return [r for d in ref.cal.trading_days_between(start, end)
            for r in session_requests(ref, cache, ledger, und, d, offsets, interval, retry_missing)]


class RequestBudget:
    """Requests sent per IST day, kept on disk so every run on one day shares the cap. The file is re-read under a lock
    on every add, so two open budgets (fno-backfill, bars-backfill) add up instead of overwriting each other."""

    def __init__(self, logs: Path, clock: Clock) -> None:
        self.path, self.clock = logs / BUDGET_FILE, clock
        self.days: dict[str, int] = self._read()

    def _read(self) -> dict[str, int]:
        try:
            return {k: int(v) for k, v in json.loads(self.path.read_text()).items()} if self.path.exists() else {}
        except (OSError, ValueError):
            logger.warning("request budget %s unreadable; counting from 0", self.path)
            return {}

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a+") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    @property
    def today(self) -> str:
        return self.clock.today_ist().isoformat()

    def used(self) -> int:
        with self._locked():
            self.days = self._read()
        return int(self.days.get(self.today, 0))

    def add(self, n: int) -> None:
        with self._locked():
            days = self._read()
            days[self.today] = int(days.get(self.today, 0)) + n
            self.days = dict(sorted(days.items())[-30:])
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.days, indent=1))
            os.replace(tmp, self.path)


def requests_sent(client: Any) -> int | None:
    """Requests the client's shared limiter has let through today (counts retries); None for clients without one."""
    limiter = getattr(client, "rate_limiter", None)
    usage = getattr(limiter, "daily_usage", None)
    return int(usage().get("data", 0)) if callable(usage) else None


def run_backfill(client: RollingClient, ref: FnoReference, data_dir: str | Path, *, underlying: str, security_id: str,
                 start: date, end: date, offsets: int = 10, interval: int = 1, max_requests: int = DEFAULT_MAX_REQUESTS,
                 retry_missing: bool = False, clock: Clock | None = None, log: Callable[[str], None] = print) -> BackfillResult:
    data_dir = Path(data_dir)
    with bulk_fetch_lock(DataLayout(data_dir).logs(), f"fno-backfill {underlying.upper()}"):
        return _run_backfill(client, ref, data_dir, underlying=underlying, security_id=security_id, start=start, end=end,
                             offsets=offsets, interval=interval, max_requests=max_requests, retry_missing=retry_missing,
                             clock=clock or RealClock(), log=log)


def _run_backfill(client: RollingClient, ref: FnoReference, data_dir: Path, *, underlying: str, security_id: str,
                  start: date, end: date, offsets: int, interval: int, max_requests: int, retry_missing: bool, clock: Clock,
                  log: Callable[[str], None]) -> BackfillResult:
    cache, logs = DataLayout(data_dir).fno(), DataLayout(data_dir).logs()
    cache.mkdir(parents=True, exist_ok=True)
    ledger, budget = MissingLedger(cache), RequestBudget(logs, clock)
    und = underlying.upper()
    days = ref.cal.trading_days_between(start, end)
    res = BackfillResult(und, start.isoformat(), end.isoformat(), offsets, interval, sessions=len(days))
    consecutive_errors = 0

    def stop(reason: str, day: date, message: str) -> None:
        res.stopped, res.resume_from, res.message = reason, day, message

    def count(before: int | None) -> None:
        """Requests sent for one call, retries by the client included (so the budget matches what Dhan saw)."""
        n = max(1, (requests_sent(client) or 0) - before) if before is not None else 1
        budget.add(n)
        res.requests += n

    for day in days:
        todo = session_requests(ref, cache, ledger, und, day, offsets, interval, retry_missing)
        if not todo:
            res.sessions_done += 1
            continue
        if budget.used() + len(todo) > max_requests:
            stop("budget", day, f"{budget.used():,} requests used today (IST {budget.today}); the cap is {max_requests:,}")
            break
        halted = False
        for req in todo:
            waits = 0
            body = None
            while body is None and not halted:
                before = requests_sent(client)
                try:
                    body = client.rolling_option(
                        security_id=security_id, exchange_segment="NSE_FNO", instrument="OPTIDX", from_date=day.isoformat(),
                        to_date=day.isoformat(), interval=interval, expiry_flag=req.expiry_flag, expiry_code=1,
                        strike=_strike_arg(req.offset), drv_option_type="CALL" if req.opt_type == "CE" else "PUT")
                except DhanAuthError as exc:
                    count(before)
                    if "DH-902" in str(exc):  # account-level: Dhan says no Data API plan (seen briefly mid-run 2026-12-08)
                        why = (f"Dhan refused the request for lack of a Data API plan ({exc}); this has been transient - run "
                               "the same command again, and if it repeats check the Data API subscription in Dhan")
                    else:
                        why = f"Dhan rejected the token ({exc}); renew it, then run the same command again"
                    stop("auth", day, why)
                    halted = True
                except DhanAPIError as exc:
                    count(before)
                    if is_rate_limit(exc):
                        if waits >= len(RATE_WAITS):
                            stop("rate-limit", day, f"Dhan kept answering 429 (rate limit) for {sum(RATE_WAITS) // 60} "
                                                    f"minutes, last: {exc}; run the same command again later")
                            halted = True
                            break
                        wait = RATE_WAITS[waits]
                        waits += 1
                        res.rate_waits += 1
                        log(f"rate limited at {req.key}; waiting {wait}s, then asking again")
                        clock.sleep(wait)
                        continue
                    res.failed += 1
                    res.failures.append(f"{req.key}: {exc}")
                    consecutive_errors += 1
                    if consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                        stop("upstream", day, f"{consecutive_errors} errors in a row, last: {exc}")
                        halted = True
                    break  # next series; this one is retried by the next run
                except RuntimeError as exc:  # the shared limiter's own daily cap (DhanAPIError is a RuntimeError: caught above)
                    stop("daily-cap", day, str(exc))
                    halted = True
            if halted:
                break
            if body is None:
                continue
            count(before)
            consecutive_errors = 0
            leg = (body.get("data") or {}).get("ce" if req.opt_type == "CE" else "pe")
            frame = _leg_frame(leg) if isinstance(leg, dict) and leg.get("timestamp") else None
            if frame is None or frame.empty:
                ledger.add(req.key, "empty", utc_iso(clock.now_utc()))
                res.empty += 1
                continue
            atomic_write_parquet(frame, cache / req.key)
            ledger.discard(req.key)
            res.written += 1
        ledger.save()
        if halted:
            break
        res.sessions_done += 1
        if res.sessions_done % 25 == 0:
            log(f"{und} {day}: {res.sessions_done}/{res.sessions} sessions, {res.requests:,} requests, "
                f"{res.written:,} written, {res.empty:,} empty, {res.failed:,} failed, {res.rate_waits} rate-limit waits")
    _write_log(logs, res, clock)
    if res.stopped:
        log(f"stopped ({res.stopped}): {res.message}. Resume: --underlying {und} --from {res.resume_from} --to {res.end}")
    else:
        log(f"{und} done: {res.sessions} sessions, {res.requests:,} requests, {res.written:,} written, "
            f"{res.empty:,} empty, {res.failed:,} failed" + (" (re-run to retry the failed ones)" if res.failed else ""))
    return res


def _write_log(logs: Path, res: BackfillResult, clock: Clock) -> Path:
    logs.mkdir(parents=True, exist_ok=True)
    stamp = file_stamp(clock.now_utc())
    path = logs / f"fno-backfill-{res.underlying}-{stamp}.json"
    atomic_write_text(path, json.dumps(asdict(res), indent=2, default=str))
    return path
