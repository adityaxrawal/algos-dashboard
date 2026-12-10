"""M32 data sync: planner (M32.12), durable queue + worker (M32.13) and the EOD scheduler (M32.15).

Planner. From the series catalog (`bar_series`) and the NSE calendar, per series the gap is (last official bar, last
official session]; the fetch window re-reads the last stored session (the overlap M32.14 compares). The last official
session is today once the EOD-ready time has passed (`data_sync.eod_ready_time`, probe V4), else the previous trading
day. Only the timeframes the sync keeps current (`data_sync.timeframes`) are planned; series not served by Dhan
(NSE-built delisted names, source `nse`) are refreshed by `algod nse-prices`, never here. Targets that have no series
yet (a new universe member) get a full-history `backfill`, at most `backfill_cap` new ones per IST day so a first
start never spends the day's budget. Priority: deployed symbols -> indices -> live-universe 1-min/5-min -> daily ->
the rest. The plan is a pure function of its inputs (deterministic)."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from time import monotonic
from typing import Any

from ..clock import IST, parse_utc, utc_iso
from ..data.calendar import NSECalendar
from ..db import Database
from ..errors import AppError
from ..exit_codes import BUDGET

logger = logging.getLogger(__name__)

DAILY_HISTORY_START = date(2000, 1, 1)  # Dhan's daily history: ask from here; it answers from the listing
INTRADAY_HISTORY_YEARS = 5              # Dhan serves 5 years of minute bars (dhan_client.INTRADAY_MAX_HISTORY_YEARS)

PRIORITY = {"deployed": 10, "index": 20, "live_intraday": 30, "daily": 40, "rest": 50}
MANUAL_PRIORITY = 0  # UI ingest tasks: first in the queue, worked by their own job (M32.18)
OPEN_STATES = ("queued", "waiting_token")


@dataclass(frozen=True)
class Series:
    security_id: str
    symbol: str
    segment: str
    tf: str
    source: str
    last_ts: str | None


@dataclass(frozen=True)
class Target:
    symbol: str
    segment: str
    role: str  # deployed | index | live


@dataclass(frozen=True, order=True)
class PlannedTask:
    priority: int
    tf_rank: int
    symbol: str
    security_id: str
    segment: str
    tf: str
    window_start: str
    window_end: str
    kind: str  # increment | backfill | repair (data_audit)


def _hhmm(text: str) -> time:
    h, m = str(text).split(":")
    return time(int(h), int(m))


def _session_of(ts_text: str) -> date:
    return parse_utc(ts_text).astimezone(IST).date()


def history_start(tf: str, last_official: date) -> date:
    if tf == "daily":
        return DAILY_HISTORY_START
    oldest = last_official.replace(year=last_official.year - INTRADAY_HISTORY_YEARS, day=min(last_official.day, 28))
    return oldest + timedelta(days=1)


def _priority(target: Target | None, tf: str) -> int:
    if target is not None and target.role == "deployed":
        return PRIORITY["deployed"]
    if target is not None and target.role == "index":
        return PRIORITY["index"]
    if target is not None and tf != "daily":
        return PRIORITY["live_intraday"]
    if tf == "daily":
        return PRIORITY["daily"] if target is not None else PRIORITY["rest"]
    return PRIORITY["rest"]


def plan(*, now: datetime, calendar: NSECalendar, config: dict[str, Any], series: list[Series],
         targets: dict[str, Target], backfills_started_today: int = 0) -> list[PlannedTask]:
    last_official = calendar.last_official_session(now, _hhmm(config["eod_ready_time"]))
    tfs = list(config["timeframes"])
    rank = {tf: i for i, tf in enumerate(tfs)}
    end = last_official.isoformat()
    out: list[PlannedTask] = []
    known: set[tuple[str, str]] = set()
    for s in series:
        known.add((s.security_id, s.tf))
        if s.tf not in rank or s.source != "dhan" or s.security_id.startswith("NSE:"):
            continue
        tgt = targets.get(s.security_id)
        if s.last_ts is None:
            start, kind = history_start(s.tf, last_official), "backfill"
        else:
            last_session = _session_of(s.last_ts)
            if last_session >= last_official:
                continue
            start, kind = last_session, "increment"  # re-read the last stored session (overlap check, M32.14)
        out.append(PlannedTask(_priority(tgt, s.tf), rank[s.tf], s.symbol, s.security_id, s.segment, s.tf,
                               start.isoformat(), end, kind))
    fresh = sorted(
        PlannedTask(_priority(t, tf), rank[tf], t.symbol, sid, t.segment, tf, history_start(tf, last_official).isoformat(),
                    end, "backfill")
        for sid, t in targets.items() for tf in tfs if (sid, tf) not in known
    )
    out += fresh[: max(0, int(config["backfill_cap"]) - backfills_started_today)]
    return sorted(out)


# ---- inputs from the database and the data directory ----------------------------------------------------------------


def load_series(db: Database) -> list[Series]:
    with db.connection() as conn:
        rows = conn.execute("SELECT security_id, symbol, segment, tf, source, last_official_ts FROM bar_series").fetchall()
    return [Series(r["security_id"], r["symbol"], r["segment"], r["tf"], r["source"], r["last_official_ts"]) for r in rows]


def targets(db: Database, data_dir: str | Path, config: dict[str, Any], today: date) -> dict[str, Target]:
    """security id -> what the sync must keep current: the live universe's members today, the indices, and every
    active deployment's NSE cash / index instruments (deployed wins over the other roles)."""
    from ..data.catalog import security_map
    from ..data.instruments import INDEX_SEEDS, REFERENCE_INDICES
    from .deployments import ACTIVE_STATES
    from .universes import load_point_in_time

    out: dict[str, Target] = {}
    ids = security_map(data_dir)
    name = str(config.get("live_universe") or "")
    if name:
        try:
            members = load_point_in_time(Path(data_dir), name).members_at(today)
        except (AppError, FileNotFoundError, ValueError):  # an unknown universe leaves the live list empty
            members = []
        for sym in sorted(members):
            if sym in ids and ids[sym][1] == "NSE_EQ":
                out[ids[sym][0]] = Target(sym, "NSE_EQ", "live")
    for sym, inst in sorted(INDEX_SEEDS.items()):
        out[inst.security_id] = Target(sym, "IDX_I", "index")
    for sym, sid in sorted(REFERENCE_INDICES.items()):
        out[sid] = Target(sym, "IDX_I", "index")
    marks = ",".join("?" for _ in ACTIVE_STATES)
    with db.connection() as conn:
        rows = conn.execute(f"SELECT config_json FROM deployments WHERE state IN ({marks})", ACTIVE_STATES).fetchall()  # nosec B608 - placeholders only
    for r in rows:
        for iid in (json.loads(r["config_json"] or "{}").get("instrument_ids") or []):
            parts = str(iid).split("|")
            if len(parts) >= 4 and parts[0] in ("NSE_EQ", "IDX_I") and parts[3]:
                out[parts[3]] = Target(parts[1], parts[0], "deployed")
    return out


def backfills_started_today(db: Database, now: datetime) -> int:
    midnight = datetime.combine(now.astimezone(IST).date(), time(0), tzinfo=IST)
    with db.connection() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM sync_tasks WHERE kind = 'backfill' AND created_at >= ?",
                                (utc_iso(midnight),)).fetchone()[0])


def plan_from_db(db: Database, data_dir: str | Path, now: datetime, config: dict[str, Any],
                 calendar: NSECalendar | None = None) -> list[PlannedTask]:
    return plan(now=now, calendar=calendar or NSECalendar(), config=config, series=load_series(db),
                targets=targets(db, data_dir, config, now.astimezone(IST).date()),
                backfills_started_today=backfills_started_today(db, now))


def enqueue(db: Database, tasks: list[PlannedTask], now: datetime | None = None, *, retry_failed: bool = False) -> int:
    """Queue the plan; returns how many tasks were added. Idempotent: a window already queued is not queued again (unique
    (security id, tf, window end)). An older open task of the same series is cancelled and its start folded into the
    new, wider window; a series with a task being worked on (`leased`) is left to it. `retry_failed` (a catch-up) puts
    a failed task of the same window back in the queue."""
    ts = utc_iso(now)
    added = 0
    with db.transaction() as conn:
        for t in tasks:
            open_rows = conn.execute(
                "SELECT id, state, window_start, window_end FROM sync_tasks WHERE security_id = ? AND tf = ? "
                "AND state IN ('queued', 'leased', 'waiting_token') AND priority > ? AND kind != 'repair'",
                (t.security_id, t.tf, MANUAL_PRIORITY)).fetchall()  # a manual task (UI ingest) is its job's and a repair
            # fills a hole inside the series (fix plan P4-1): neither is folded into the planner's window
            if any(r["state"] == "leased" for r in open_rows):
                continue
            if retry_failed:
                n = conn.execute("UPDATE sync_tasks SET state = 'queued', updated_at = ? WHERE security_id = ? AND tf = ? "
                                 "AND window_end = ? AND state = 'failed'", (ts, t.security_id, t.tf, t.window_end)).rowcount
                if n:
                    added += n
                    continue
            start = t.window_start
            for r in open_rows:
                if r["window_end"] == t.window_end:
                    continue
                start = min(start, r["window_start"])
                conn.execute("UPDATE sync_tasks SET state = 'cancelled', updated_at = ?, last_error = ? WHERE id = ?",
                             (ts, f"superseded by the window ending {t.window_end}", r["id"]))
            cur = conn.execute(
                "INSERT OR IGNORE INTO sync_tasks (security_id, symbol, segment, tf, window_start, window_end, kind, priority, "
                "state, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?)",
                (t.security_id, t.symbol, t.segment, t.tf, start, t.window_end, t.kind, t.priority, ts, ts))
            added += cur.rowcount
    return added


# ---- EOD scheduler (M32.15) ------------------------------------------------------------------------------------------

STATE_KEY = "data_sync_state"


def get_state(db: Database) -> dict[str, Any]:
    from .kv import kv_get

    return kv_get(db, STATE_KEY)[0]


def set_state(db: Database, changes: dict[str, Any]) -> None:
    from .kv import kv_put

    kv_put(db, STATE_KEY, {**get_state(db), **changes}, actor="data_sync")


class EodScheduler:
    """"Due and not done": the official sync of session D is due once D is the last official session and
    `last_eod_date` < D, so a Mac asleep at 16:15 runs it on wake. It waits until live capture has flushed D's last bar
    (`live_flushed`; with no live capture there is nothing to wait for — the live.db hand-over is M32.22). A `start`
    tick (catch-up) plans even when the EOD run was done, and puts failed tasks back in the queue."""

    def __init__(self, db: Database, data_dir: str | Path, *, clock=None, calendar: NSECalendar | None = None,
                 live_flushed=lambda day: True, after_run=None, overrides: dict[str, Any] | None = None) -> None:
        from ..clock import RealClock

        self.db = db
        self.data_dir = Path(data_dir)
        self.clock = clock or RealClock()
        self.calendar = calendar or NSECalendar()
        self.live_flushed = live_flushed
        self.after_run = after_run  # e.g. the F&O day extension (M32.16); its failure never undoes the run
        self.overrides = overrides or {}  # one run's planning settings (P3-4: `data-sync --once --backfill-cap`); never stored

    def tick(self, trigger: str = "eod") -> str:
        """off | paused (not for "manual": `algod data-sync --once` is explicit) | not_due | waiting_live | ran"""
        from . import data_sync_config

        cfg = {**data_sync_config.get(self.db), **self.overrides}
        if not cfg["enabled"] and trigger != "manual":  # `algod data-sync --once` runs with auto-sync off too
            return "off"
        now = self.clock.now_utc()
        session = self.calendar.last_official_session(now, _hhmm(cfg["eod_ready_time"]))
        last = get_state(self.db).get("last_eod_date")
        due = last is None or last < session.isoformat()
        if get_state(self.db).get("paused") and trigger != "manual":
            return "paused"
        if trigger == "eod" and not due:
            return "not_due"
        if not self.live_flushed(session):
            return "waiting_live"
        tasks = plan_from_db(self.db, self.data_dir, now, cfg, self.calendar)
        added = enqueue(self.db, tasks, now, retry_failed=True)
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO sync_runs (trigger, started_at, finished_at, planned, state, note) "
                         "VALUES (?, ?, ?, ?, 'done', ?)",
                         (trigger, utc_iso(now), utc_iso(now), added, f"session {session.isoformat()}"))
        if due:
            set_state(self.db, {"last_eod_date": session.isoformat()})
        if self.after_run is not None:
            try:
                self.after_run(cfg)
            except Exception:  # logged; the next run tries again
                import logging

                logging.getLogger(__name__).warning("data sync: after-run step failed", exc_info=True)
        return "ran"


# ---- F&O day extension (M32.16) -------------------------------------------------------------------------------------

FNO_UNDERLYINGS = ("NIFTY", "BANKNIFTY")
FNO_OFFSETS = 10   # ATM±10
FNO_INTERVAL = 1


def _last_cached_session(cache: Path, underlying: str, interval: int) -> date | None:
    best: date | None = None
    for p in cache.glob(f"{underlying}_*_{interval}m.parquet"):
        try:
            d = date.fromisoformat(p.name.split("_")[4])
        except (IndexError, ValueError):
            continue
        best = d if best is None or d > best else best
    ledger = cache / "_missing.json"
    for key in json.loads(ledger.read_text()) if ledger.exists() else {}:
        if key.startswith(f"{underlying}_") and key.endswith(f"_{interval}m.parquet"):
            try:
                d = date.fromisoformat(key.split("_")[4])
            except (IndexError, ValueError):
                continue
            best = d if best is None or d > best else best
    return best


def fno_end_session(ref, underlying: str, now: datetime, config: dict[str, Any]) -> date | None:
    """The newest session to fetch: the last official one when `fno_same_day` (probe V5), else the newest session whose
    near expiry is already behind us (Dhan's rolling-option data is the expired-options series)."""
    cal = ref.cal
    last = cal.last_official_session(now, _hhmm(config["eod_ready_time"]))
    if config.get("fno_same_day"):
        return last
    today = now.astimezone(IST).date()
    d: date | None = last
    for _ in range(60):
        if d is None:
            return None
        kind = "weekly" if ref.near_expiry_flag(underlying, d) == "WEEK" else "monthly"
        exp = ref.expiry_for(underlying, kind, d)
        if exp is not None and exp < today:
            return d
        d = cal.prev_trading_day(d)
    return None


def fno_extend(data_dir: str | Path, ref, client, clock, config: dict[str, Any], *, offsets: int = FNO_OFFSETS,
               log=lambda _m: None) -> dict[str, Any]:
    """Extend the 1-min index-option cache from its last cached session to `fno_end_session`, per underlying, through
    `fno_backfill.run_backfill` (same files, `_missing.json`, bulk lock and request ledger), in the `sync` budget lane.
    An underlying with no cache yet is skipped: its first fill is `algod fno-backfill` (M25)."""
    from ..data import dhan_budget
    from ..data.fno_backfill import run_backfill
    from ..data.instruments import INDEX_SEEDS
    from ..data.layout import DataLayout
    from ..data.locks import BulkFetchBusy

    cache = DataLayout(data_dir).fno()
    now = clock.now_utc()
    out: dict[str, Any] = {}
    for und in FNO_UNDERLYINGS:
        start = _last_cached_session(cache, und, FNO_INTERVAL) if cache.exists() else None
        if start is None:
            out[und] = {"skipped": "no_cache"}
            continue
        end = fno_end_session(ref, und, now, config)
        if end is None or end < start:
            out[und] = {"skipped": "not_due", "requests": 0}
            continue
        try:
            with dhan_budget.lane("sync"):
                res = run_backfill(client, ref, data_dir, underlying=und, security_id=INDEX_SEEDS[und].security_id,
                                   start=start, end=end, offsets=offsets, interval=FNO_INTERVAL, clock=clock, log=log)
        except BulkFetchBusy as exc:
            out[und] = {"skipped": "busy", "message": str(exc)}
            continue
        out[und] = {"start": start.isoformat(), "end": end.isoformat(), "requests": res.requests, "written": res.written,
                    "empty": res.empty, "failed": res.failed, "stopped": res.stopped}
        if res.stopped:
            break
    return out


def live_handover(data_dir: str | Path):
    """The worker's after-task hook in the server: official 1-min bars in -> that day's live bars superseded."""
    def hook(task: dict[str, Any], state: str) -> None:
        from ..data.layout import DataLayout
        from ..data.live_store import LiveStore

        LiveStore(DataLayout(data_dir)).after_official(task, state, data_dir)

    return hook


def fno_step(db: Database, data_dir: str | Path):
    """The EOD scheduler's after-run step in the server: extend the option cache with a fresh client."""
    def step(config: dict[str, Any]) -> dict[str, Any]:
        from ..clock import RealClock
        from ..data.fno_reference import FnoReference

        return fno_extend(data_dir, FnoReference(db), dhan_client_factory(), RealClock(), config)

    return step


# ---- durable queue + worker (M32.13) --------------------------------------------------------------------------------

TASK_LEASE_S = 120      # a leased task whose worker died is retaken after this
CIRCUIT_FAILURES = 5    # network failures in a row before the circuit opens
CIRCUIT_OPEN_S = 300    # ... for 5 minutes; the tasks stay queued (network trouble is not a task failure)
_INTERVAL = {"1m": 1, "5m": 5, "15m": 15, "25m": 25, "60m": 60}
_INSTRUMENT = {"NSE_EQ": "EQUITY", "IDX_I": "INDEX"}


class CurateRefused(RuntimeError):
    """The curated build from raw would lose history the curated file has (no legacy snapshot yet)."""


def release_waiting_token(db: Database, now: datetime | None = None) -> int:
    """A fresh token: every task parked on the old one goes back to the queue (M32.17 calls this)."""
    with db.transaction() as conn:
        return conn.execute("UPDATE sync_tasks SET state = 'queued', lease_owner = NULL, lease_expires_at = NULL, "
                            "updated_at = ? WHERE state = 'waiting_token'", (utc_iso(now),)).rowcount


def _fetch(client: Any, task: dict[str, Any]):
    sid, seg, tf = task["security_id"], task["segment"], task["tf"]
    instrument = task.get("instrument") or _INSTRUMENT.get(seg, "EQUITY")
    if tf == "daily":
        return client.historical_daily(sid, seg, instrument, task["window_start"], task["window_end"])
    return client.intraday_minute(sid, seg, instrument, task["window_start"], task["window_end"], interval=_INTERVAL[tf])


def _curate(data_dir: str | Path, symbol: str, tf: str, *, guard: bool = True) -> dict[str, Any]:
    """Rebuild the curated file from raw, refusing a build that would start later or hold fewer bars than the file has
    now (an increment over a series that has no legacy snapshot and no rebase: `algod data-freeze-legacy` first)."""
    import pandas as pd

    from ..data import curate
    from ..data.store import BarStore

    frame, rep = curate.build(data_dir, symbol, tf)
    if frame is None:
        return {**rep, "written": False}
    store = BarStore(data_dir)
    existing = store.load(symbol, tf)
    if guard and existing is not None and len(existing):
        old_first = pd.DatetimeIndex(pd.to_datetime(existing.index, utc=True)).min()
        if len(frame) < len(existing) or pd.DatetimeIndex(frame.index).min() > old_first:
            raise CurateRefused(
                f"{symbol} {tf}: the build from raw ({len(frame)} bars) would replace {len(existing)} curated bars "
                f"(base {rep.get('base')}); run `algod data-freeze-legacy` (M32.4) first, then retry")
    store.save(symbol, frame, tf, raw=False)
    return {**rep, "written": True}


@contextmanager
def _curate_lock(data_dir: str | Path) -> Iterator[None]:
    """One curated rebuild at a time across threads and processes (an ingest job and the sync worker may both finish a
    task of one series; each build must see the other's raw file)."""
    import fcntl

    from ..data.layout import DataLayout

    path = DataLayout(data_dir).state("curate.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _catalog(db: Database, data_dir: str | Path, symbol: str, tf: str) -> None:
    from ..data.catalog import refresh

    refresh(db, data_dir, timeframes=(tf,), symbols={symbol})


class SyncWorker:
    """Works the queue one task at a time: lease -> fetch (unless this task's raw file is already there) -> raw ->
    curate -> catalog -> done. Every step is idempotent, so a crash anywhere resumes on the next lease."""

    def __init__(self, db: Database, data_dir: str | Path, *, client_factory, clock=None, owner: str = "worker",
                 credentials_generation=None, lane: str = "sync", after_task=None) -> None:
        from ..clock import RealClock

        self.db = db
        self.data_dir = Path(data_dir)
        self.client_factory = client_factory
        self.clock = clock or RealClock()
        self.owner = owner
        self.lane = lane  # the budget lane: `sync` for the background sync, `interactive` for a UI ingest job
        self.after_task = after_task  # (task, "done" | "failed") -> None: e.g. hand live bars over (M32.22)
        self.failures_in_a_row = 0
        self.circuit_until: datetime | None = None
        if credentials_generation is None:
            from .broker import credentials_generation
        self.credentials_generation = credentials_generation
        self.token_blocked_at: int | None = None  # the credentials generation that failed; nothing is leased until it changes

    def _now(self) -> datetime:
        return self.clock.now_utc()

    def lease_next(self, task_id: int | None = None) -> dict[str, Any] | None:
        now = self._now()
        with self.db.transaction() as conn:
            conn.execute("UPDATE sync_tasks SET state = 'queued', lease_owner = NULL, lease_expires_at = NULL "
                         "WHERE state = 'leased' AND lease_expires_at < ?", (utc_iso(now),))
            if task_id is None:
                row = conn.execute("SELECT * FROM sync_tasks WHERE state = 'queued' ORDER BY priority, id LIMIT 1").fetchone()
            else:
                row = conn.execute("SELECT * FROM sync_tasks WHERE id = ? AND state = 'queued'", (task_id,)).fetchone()
            if row is None:
                return None
            conn.execute("UPDATE sync_tasks SET state = 'leased', lease_owner = ?, lease_expires_at = ?, "
                         "attempts = attempts + 1, updated_at = ? WHERE id = ?",
                         (self.owner, utc_iso(now + timedelta(seconds=TASK_LEASE_S)), utc_iso(now), row["id"]))
            return dict(row)

    def _finish(self, task_id: int, state: str, error: str | None = None, task: dict[str, Any] | None = None) -> None:
        with self.db.transaction() as conn:
            conn.execute("UPDATE sync_tasks SET state = ?, lease_owner = NULL, lease_expires_at = NULL, last_error = ?, "
                         "updated_at = ? WHERE id = ?", (state, error, utc_iso(self._now()), task_id))
        emit_progress(self.db, {"id": task_id, "state": state, **({k: task.get(k) for k in ("symbol", "tf", "kind")}
                                                               if task else {})})
        if task is not None and self.after_task is not None and state in ("done", "failed"):
            try:
                self.after_task(task, state)
            except Exception:  # the task's outcome stands; the hook is told again by a later task of the series
                import logging

                logging.getLogger(__name__).warning("data sync: after-task hook failed", exc_info=True)

    def _adjusted(self, task: dict[str, Any], raw, request_id: str) -> bool:
        """M32.14: compare this fetch with the curated bars it overlaps. An adjustment turns the task into a full
        `rebase` of the series (requeued; event logged) and nothing is curated from the increment."""
        import pandas as pd

        from ..data.curate import classify_overlap
        from ..data.store import BarStore
        from ..db import StateRepository

        existing = BarStore(self.data_dir).load(task["symbol"], task["tf"])
        rows = raw.read_bars(task["tf"], task["symbol"])
        rows = rows[rows["request_id"] == request_id] if "request_id" in rows.columns else rows.iloc[0:0]
        if existing is None or not len(existing) or not len(rows):
            return False
        new = rows.set_index(pd.DatetimeIndex(pd.to_datetime(rows["ts"], utc=True)))
        verdict = classify_overlap(existing, new)
        if verdict["kind"] != "adjustment":
            return False
        note = (f"overlap moved by a constant ratio {verdict['ratio']:.6f} over {verdict['bars']} bar(s): "
                "corporate action or re-adjustment; refetching the full history")
        if task["kind"] == "repair":
            self._rebase_for_repair(task, existing, note)
        else:
            start = history_start(task["tf"], date.fromisoformat(task["window_end"])).isoformat()
            with self.db.transaction() as conn:
                conn.execute("UPDATE sync_tasks SET kind = 'rebase', window_start = ?, state = 'queued', lease_owner = NULL, "
                             "lease_expires_at = NULL, last_error = ?, updated_at = ? WHERE id = ?",
                             (start, note, utc_iso(self._now()), task["id"]))
        StateRepository(self.db).append_event(
            "data_sync.rebase", {"symbol": task["symbol"], "security_id": task["security_id"], "tf": task["tf"],
                                 "task_id": task["id"], **verdict}, severity="warning", now=self._now())
        return True

    def _rebase_for_repair(self, task: dict[str, Any], existing, note: str) -> None:
        """Fix plan P4-1 (D-23): a repair whose edges show adjusted prices rebases the series up to its last stored
        session, never only to the hole: a rebase's build drops every bar fetched before it, so a shorter window would
        lose the bars after the hole. The queue is unique on (series, window end): a task already ending on that day
        becomes the rebase and the repair is cancelled; one being worked on is left to finish and the repair waits."""
        from .data_audit import stored_sessions

        end = max(stored_sessions(existing))
        start = history_start(task["tf"], end).isoformat()
        ts = utc_iso(self._now())
        with self.db.transaction() as conn:
            other = conn.execute("SELECT id, state FROM sync_tasks WHERE security_id = ? AND tf = ? AND window_end = ? "
                                 "AND id != ?", (task["security_id"], task["tf"], end.isoformat(), task["id"])).fetchone()
            if other is not None and other["state"] == "leased":
                conn.execute("UPDATE sync_tasks SET state = 'queued', lease_owner = NULL, lease_expires_at = NULL, "
                             "last_error = ?, updated_at = ? WHERE id = ?",
                             (f"{note}; waits for task {other['id']}", ts, task["id"]))
            elif other is not None:
                conn.execute("UPDATE sync_tasks SET kind = 'rebase', window_start = ?, state = 'queued', lease_owner = NULL, "
                             "lease_expires_at = NULL, last_error = ?, updated_at = ? WHERE id = ?",
                             (start, note, ts, other["id"]))
                conn.execute("UPDATE sync_tasks SET state = 'cancelled', lease_owner = NULL, lease_expires_at = NULL, "
                             "last_error = ?, updated_at = ? WHERE id = ?",
                             (f"{note}; folded into rebase task {other['id']}", ts, task["id"]))
            else:
                conn.execute("UPDATE sync_tasks SET kind = 'rebase', window_start = ?, window_end = ?, state = 'queued', "
                             "lease_owner = NULL, lease_expires_at = NULL, last_error = ?, updated_at = ? WHERE id = ?",
                             (start, end.isoformat(), note, ts, task["id"]))

    def run_once(self, task_id: int | None = None) -> str:
        """Work one task (the next by priority, or `task_id` if it is queued). Returns done | rebase | failed |
        waiting_token | network | budget | circuit_open | idle (nothing to lease)."""
        from ..data import dhan_budget
        from ..data.dhan_client import DhanAPIError, DhanAuthError
        from ..data.raw_store import RawStore

        if self.circuit_until is not None and self._now() < self.circuit_until:
            return "circuit_open"
        if self.token_blocked_at is not None:
            if self.credentials_generation() == self.token_blocked_at:
                return "waiting_token"  # no request until new credentials: one failure, not one per task
            self.token_blocked_at = None
            release_waiting_token(self.db, self._now())
        task = self.lease_next(task_id)
        if task is None:
            return "idle"
        tid, symbol, tf = task["id"], task["symbol"], task["tf"]
        request_id = f"sync-{tid}-{task['kind']}"
        raw = RawStore(self.data_dir)
        try:
            if not any(e.get("request_id") == request_id for e in raw.manifest(tf)):
                with dhan_budget.lane(self.lane):
                    frame = _fetch(self.client_factory(), task)
                raw.write_bars(tf, symbol, frame, security_id=task["security_id"], request_id=request_id,
                               fetched_at=self._now(), kind="rebase" if task["kind"] in ("backfill", "rebase") else "increment")
            self.failures_in_a_row = 0
            with _curate_lock(self.data_dir):
                merge = task["kind"] in ("increment", "repair")  # added to the stored bars, never replacing them
                if merge and self._adjusted(task, raw, request_id):
                    return "rebase"
                _curate(self.data_dir, symbol, tf, guard=merge)
                _catalog(self.db, self.data_dir, symbol, tf)
                if task["kind"] == "repair":
                    from .data_audit import record_no_data

                    record_no_data(self.db, self.data_dir, task, self._now())
        except DhanAuthError as exc:
            self._finish(tid, "waiting_token", str(exc))
            self.token_blocked_at = self.credentials_generation()
            return "waiting_token"
        except dhan_budget.BudgetExhausted as exc:
            self._finish(tid, "queued", str(exc))
            return "budget"
        except DhanAPIError as exc:
            if not getattr(exc, "retryable", False):
                self._finish(tid, "failed", str(exc), task)
                return "failed"
            self._finish(tid, "queued", str(exc))
            self.failures_in_a_row += 1
            if self.failures_in_a_row >= CIRCUIT_FAILURES:
                self.circuit_until = self._now() + timedelta(seconds=CIRCUIT_OPEN_S)
                self.failures_in_a_row = 0
            return "network"
        except (CurateRefused, ValueError, OSError) as exc:
            self._finish(tid, "failed", str(exc), task)
            return "failed"
        self._finish(tid, "done", None, task)
        return "done"

    def run_forever(self, stop, is_leader=lambda: True, idle_s: float = 30.0, pause_s: float = 60.0,
                    scheduler: EodScheduler | None = None) -> None:
        """The server's worker thread: works while this process holds the sync leader lease, until `stop` is set. With a
        scheduler it plans a catch-up the first time it leads, then checks the EOD run every loop."""
        import logging

        log = logging.getLogger(__name__)
        trigger = "start"
        released = False
        while not stop.is_set():
            if not is_leader():
                stop.wait(idle_s)
                continue
            if get_state(self.db).get("paused"):
                stop.wait(idle_s)
                continue
            if not released:  # a restart may come with a new token: let parked tasks try once more
                release_waiting_token(self.db, self._now())
                released = True
            try:
                from . import data_sync_config

                apply_budget(data_sync_config.get(self.db))
            except Exception:
                log.warning("data sync: budget settings not applied", exc_info=True)
            try:
                if scheduler is not None and scheduler.tick(trigger=trigger) in ("ran", "not_due", "off", "paused"):
                    trigger = "eod"
            except Exception:  # a planning error must not stop the queue; it is retried next loop
                log.exception("data sync: planning failed")
            try:
                result = self.run_once()
            except Exception:  # the thread must outlive one bad task; its lease expires and it is retried
                log.exception("data sync worker: task crashed")
                result = "crashed"
            if result in ("idle", "circuit_open", "budget", "crashed", "waiting_token"):
                stop.wait(idle_s if result == "idle" else pause_s)


def apply_budget(config: dict[str, Any], budget=None) -> None:
    """The sync lane's daily share and background rate from `data_sync` settings, applied to this process's budget."""
    if budget is None:
        from ..data import dhan_budget

        budget = dhan_budget.current()[0]
    if budget is None:
        return
    budget.allotments["sync"] = int(config["daily_allotment"])
    budget.background_rate = float(config["background_rate"])


def dhan_client_factory():
    """A Dhan data client from the current settings (re-read per task, so a fresh token is picked up)."""
    from ..config import Settings
    from ..data.dhan_client import DhanAuthError, DhanClient

    s = Settings.load()
    if not s.has_dhan_credentials:
        raise DhanAuthError("no Dhan credentials configured")
    return DhanClient(s.dhan_client_id, s.dhan_access_token, s.api_base)


# ---- one code path for nightly and manual runs (M32.18) -------------------------------------------------------------

STOP_RESULTS = ("idle", "budget", "circuit_open", "waiting_token")


MAX_WORKERS = 4


def _run_parallel(db: Database, data_dir: str | Path, *, client_factory, owner: str, clock, hb, workers: int,
                  counts) -> str:
    """Fix plan P8-3: `workers` threads lease from the one queue. Leasing is one IMMEDIATE transaction, so no task is
    taken twice; every request goes through the process's budget lanes; curation runs under the single data lock, so a
    series file has one writer. The first stop result (token, budget, circuit) stops all of them. Returns that result,
    or `idle`."""
    import threading

    stop = threading.Event()
    lock = threading.Lock()
    stops: list[str] = []

    def loop(i: int) -> None:
        w = SyncWorker(db, data_dir, client_factory=client_factory, clock=clock, owner=f"{owner}#{i}")
        while hb.is_leader and not stop.is_set():
            result = w.run_once()
            with lock:
                counts[result] += 1
                if result in STOP_RESULTS and result != "idle":
                    stops.append(result)
            if result == "idle":
                return
            if result in STOP_RESULTS:
                stop.set()
                return

    threads = [threading.Thread(target=loop, args=(i,), name=f"sync-worker-{i}", daemon=True) for i in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if not stops:  # a retryable failure requeued after the others went idle: finish it on one worker
        w = SyncWorker(db, data_dir, client_factory=client_factory, clock=clock, owner=owner)
        while hb.is_leader:
            result = w.run_once()
            counts[result] += 1
            if result in STOP_RESULTS:
                if result != "idle":
                    stops.append(result)
                break
    return stops[0] if stops else "idle"


def sync_once(db: Database, data_dir: str | Path, *, client_factory, owner: str, clock=None, dry_run: bool = False,
              after_run=None, overrides: dict[str, Any] | None = None, workers: int = 1) -> tuple[int, dict[str, Any]]:
    """`algod data-sync --once`: take the sync leader lease (or do nothing, with a note, when a server holds it), plan
    like a catch-up, then work the queue until it is empty or the budget / token / network says stop. Returns (exit
    code, report): 0 = done, 4 = budget used up for today (the next run continues), 1 = failed tasks or the network,
    2 = waiting for a new Dhan token."""
    from collections import Counter

    from . import data_sync_config
    from .instance import LeaderHeartbeat, SyncLeader

    overrides = data_sync_config.validate(dict(overrides or {}))  # P3-4: refused before anything runs; never stored
    if not 1 <= workers <= MAX_WORKERS:
        raise ValueError(f"workers must be 1..{MAX_WORKERS}, got {workers}")
    leader = SyncLeader(db, owner, clock=clock)
    if not leader.try_acquire():
        return 0, {"state": "skipped", "note": f"the sync lease is held by {leader.holder()}; that process runs the sync"}
    hb = LeaderHeartbeat(leader)
    hb.start()
    try:
        if dry_run:
            from ..clock import utc_now

            now = clock.now_utc() if clock is not None else utc_now()
            tasks = plan_from_db(db, data_dir, now, {**data_sync_config.get(db), **overrides})
            return 0, {"state": "dry_run", "planned": len(tasks),
                       "tasks": [{"symbol": t.symbol, "tf": t.tf, "from": t.window_start, "to": t.window_end, "kind": t.kind}
                                 for t in tasks[:50]]}
        EodScheduler(db, data_dir, clock=clock, after_run=after_run, overrides=overrides).tick(trigger="manual")
        counts: Counter[str] = Counter()
        result = "idle"
        t0 = monotonic()
        if workers > 1:
            result = _run_parallel(db, data_dir, client_factory=client_factory, owner=owner, clock=clock, hb=hb,
                                   workers=workers, counts=counts)
        else:
            worker = SyncWorker(db, data_dir, client_factory=client_factory, clock=clock, owner=owner)
            while hb.is_leader:
                result = worker.run_once()
                counts[result] += 1
                if result in STOP_RESULTS:
                    break
        report = {"state": "done" if result == "idle" else result, "results": dict(counts)}
        elapsed = monotonic() - t0
        report["seconds"] = round(elapsed, 1)  # for the P8-3 benchmark (ADR 0013): tasks per minute at 1, 2, 3 workers
        report["tasks_per_minute"] = round(counts["done"] * 60 / elapsed, 1) if elapsed > 0 else 0.0
        if workers > 1:
            report["workers"] = workers
        if result == "waiting_token":
            return 2, {**report, "note": "Dhan rejected the token: store a new one, then run again"}
        if result == "budget":
            return BUDGET, {**report, "note": "today's sync budget is used up; the next run continues"}
        return (1 if counts["failed"] or result == "circuit_open" else 0), report
    finally:
        hb.stop()


def enqueue_manual(db: Database, items: list[dict[str, Any]], now: datetime | None = None) -> list[int]:
    """Queue manual windows (UI ingest, `fetch-history`) as priority-0 tasks and return their ids, in order. An item's
    `kind` defaults to `increment` (`backfill` curates without the shrink guard: only for a series with nothing stored).
    A task already there for the same series and window end is reused (requeued unless a worker holds it, which the job
    then waits for), except that a finished one is replaced by a new task when the item is `fresh` or starts earlier:
    the worker skips a request whose raw file it already has (keyed by task id and kind), so a deliberate refetch, or a
    wider window, needs a new id."""
    ts = utc_iso(now)
    ids: list[int] = []
    with db.transaction() as conn:
        for it in items:
            kind = it.get("kind", "increment")
            key = (it["security_id"], it["tf"], it["window_end"])
            row = conn.execute("SELECT id, state, window_start FROM sync_tasks WHERE security_id = ? AND tf = ? "
                               "AND window_end = ?", key).fetchone()
            if row is not None and row["state"] not in ("queued", "leased") and (
                    it.get("fresh") or it["window_start"] < row["window_start"]):  # its raw file misses the earlier days
                conn.execute("DELETE FROM sync_tasks WHERE id = ?", (row["id"],))
                row = None
            if row is None:
                cur = conn.execute(
                    "INSERT INTO sync_tasks (security_id, symbol, segment, instrument, tf, window_start, window_end, kind, "
                    "priority, state, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?)",
                    (it["security_id"], it["symbol"], it["segment"], it.get("instrument"), it["tf"], it["window_start"],
                     it["window_end"], kind, MANUAL_PRIORITY, ts, ts))
                ids.append(int(cur.lastrowid))
                continue
            if row["state"] != "leased":
                start = min(row["window_start"], it["window_start"]) if row["state"] == "queued" else it["window_start"]
                conn.execute("UPDATE sync_tasks SET state = 'queued', priority = ?, kind = ?, window_start = ?, "
                             "instrument = ?, last_error = NULL, updated_at = ? WHERE id = ?",
                             (MANUAL_PRIORITY, kind, start, it.get("instrument"), ts, row["id"]))
            ids.append(int(row["id"]))
    return ids


def manual_window(store, symbol: str, tf: str, start: date, end: date, *, refetch: bool = False
                  ) -> tuple[str, str] | None:
    """The window and kind a manual fetch of [start, end] needs, or None when the store already holds it (fix plan
    P3-2). It starts at the last stored session (re-read: the overlap check, M32.14), never before `start`. Bars before
    the first stored one are not looked for (Dhan answers daily history from the listing, so a gap there is normal):
    `refetch` asks for the whole window again, as an increment (merged over the stored bars, shrink guard on), never a
    rebase: a rebase drops every bar before its window."""
    import pandas as pd

    stored = store.load(symbol, tf)
    if stored is None or not len(stored):
        return start.isoformat(), "backfill"
    if refetch:
        return start.isoformat(), "increment"
    last = pd.Timestamp(stored.index[-1])
    last_session = (last.tz_convert(IST) if last.tzinfo else last).date()
    if last_session >= end:
        return None
    return max(start, last_session).isoformat(), "increment"


def cancel_queued(db: Database, ids: list[int], reason: str) -> int:
    if not ids:
        return 0
    marks = ",".join("?" for _ in ids)
    with db.transaction() as conn:
        return conn.execute(f"UPDATE sync_tasks SET state = 'cancelled', last_error = ?, updated_at = ? "  # nosec B608 - placeholders only
                            f"WHERE state = 'queued' AND id IN ({marks})", (reason, utc_iso(), *ids)).rowcount


def task_state(db: Database, task_id: int) -> tuple[str, str | None]:
    with db.connection() as conn:
        row = conn.execute("SELECT state, last_error FROM sync_tasks WHERE id = ?", (task_id,)).fetchone()
    return (row["state"], row["last_error"]) if row else ("missing", None)


def fetched_rows(data_dir: str | Path, tf: str, task_id: int) -> int:
    """Bars Dhan returned for this task (all its raw files: an increment, and a rebase if the overlap asked for one)."""
    from ..data.raw_store import RawStore

    return sum(int(e.get("rows") or 0) for e in RawStore(data_dir).manifest(tf)
               if str(e.get("request_id", "")).startswith(f"sync-{task_id}-"))


def work_task(worker: SyncWorker, task_id: int, *, wait=None, check=lambda: None, poll_s: float = 1.0) -> str:
    """Work one known task to an end state through the worker (the ingest job's path). Waits while another worker
    holds it. Returns `done`, or raises AppError saying why not."""
    import threading

    from ..errors import AppError

    wait = wait or threading.Event().wait
    while True:
        check()
        result = worker.run_once(task_id)
        if result == "done":
            return "done"
        if result == "rebase":
            continue  # the overlap moved: the same task now fetches the full history
        state, err = task_state(worker.db, task_id)
        if result == "idle":
            if state == "done":
                return "done"
            if state == "leased":
                wait(poll_s)
                continue
        if result == "waiting_token" or state == "waiting_token":
            raise AppError(f"Dhan rejected the token: {err or 'store a new one'}", error_code="DHAN_AUTH_ERROR",
                           http_status=401)
        if result == "budget":
            raise AppError(err or "today's Dhan request budget is used up", error_code="BUDGET_EXHAUSTED", http_status=429)
        if result in ("network", "circuit_open"):
            raise AppError(err or "Dhan is unreachable", error_code="DHAN_UNAVAILABLE", http_status=502)
        raise AppError(err or f"sync task {task_id} ended {state}", error_code="INGEST_FAILED", http_status=502)


# ---- the API's view and controls (M32.25) ---------------------------------------------------------------------------

TASK_STATES = ("queued", "leased", "done", "failed", "waiting_token", "cancelled")


def progress(db: Database) -> dict[str, Any]:
    """The compact progress the real-time `system` channel carries (M32.26); GET /data/sync has the full view."""
    with db.connection() as conn:
        counts = {s: 0 for s in TASK_STATES}
        counts.update({r["state"]: int(r["n"]) for r in conn.execute("SELECT state, COUNT(*) AS n FROM sync_tasks GROUP BY state")})
    return {"tasks": counts, "open": counts["queued"] + counts["leased"], "paused": bool(get_state(db).get("paused"))}


def emit_progress(db: Database, last: dict[str, Any] | None = None) -> None:
    """Sync progress on the telemetry bus; the hub coalesces it to <= 1 frame/s. Never fails the caller."""
    try:
        from ..data.ws_feed import TELEMETRY_BUS

        TELEMETRY_BUS.emit("data_sync", {**progress(db), "last": last}, worker="data_sync")
    except Exception:  # progress is cosmetic; the task's outcome is already stored
        logger.debug("data sync: progress event failed", exc_info=True)


def set_paused(db: Database, paused: bool) -> dict[str, Any]:
    set_state(db, {"paused": bool(paused)})
    emit_progress(db)
    return {"paused": bool(paused)}


def status(db: Database, data_dir: str | Path, now: datetime | None = None) -> dict[str, Any]:
    """GET /data/sync: switches, queue counts, today's progress, budget, cooldown, last EOD run, live capture."""
    from ..clock import utc_now
    from ..data import dhan_budget
    from ..data.layout import DataLayout
    from . import data_sync_config
    from .instance import SyncLeader
    from .live_capture import active_status

    now = now or utc_now()
    cfg, st = data_sync_config.get(db), get_state(db)
    midnight = utc_iso(datetime.combine(now.astimezone(IST).date(), time(0), tzinfo=IST))
    with db.connection() as conn:
        counts = {s: 0 for s in TASK_STATES}
        counts.update({r["state"]: int(r["n"]) for r in conn.execute("SELECT state, COUNT(*) AS n FROM sync_tasks GROUP BY state")})
        done_today = int(conn.execute("SELECT COUNT(*) FROM sync_tasks WHERE state = 'done' AND updated_at >= ?",
                                      (midnight,)).fetchone()[0])
        run = conn.execute("SELECT trigger, started_at, finished_at, planned, done, failed, state, note FROM sync_runs "
                           "ORDER BY id DESC LIMIT 1").fetchone()
    budget = dhan_budget.current()[0] or dhan_budget.DhanBudget(DataLayout(data_dir).budget_db())
    b = budget.state()
    used, allot = int(b["usage"].get("sync", 0)), int(b["allotments"].get("sync", cfg["daily_allotment"]))
    cooldown = b.get("cooldown_until")
    open_n = counts["queued"] + counts["leased"]
    holder = SyncLeader(db, owner="status").holder()
    active = bool(cfg["enabled"]) or holder is not None  # someone is (or will be) working the queue
    if st.get("paused"):
        state = "paused"
    elif counts["waiting_token"]:
        state = "waiting_token"
    elif cooldown:
        state = "cooldown"
    elif active and used >= allot and open_n:
        state = "budget_exhausted"
    elif active and open_n:
        state = "syncing"
    elif counts["failed"]:
        state = "error"  # failures matter even with auto-sync off (a manual `--once` run leaves them too)
    elif not active:
        state = "off"
    else:
        state = "current"
    return {
        "state": state, "enabled": cfg["enabled"], "live_capture": cfg["live_capture"], "paused": bool(st.get("paused")),
        "leader": holder, "tasks": counts,
        "progress": {"done_today": done_today, "open": open_n, "total": done_today + open_n},
        "budget": {"used": used, "allotment": allot, "left": max(0, allot - used), "day": b.get("day")},
        "cooldown_until": utc_iso(datetime.fromtimestamp(cooldown, tz=timezone.utc)) if cooldown else None,
        "cooldown_reason": b.get("cooldown_reason"),
        "last_eod_date": st.get("last_eod_date"), "last_universe_refresh": st.get("last_universe_refresh"),
        "last_run": dict(run) if run else None, "live": active_status(),
        **_detail(db, data_dir, midnight),
    }


def _detail(db: Database, data_dir: str | Path, midnight: str) -> dict[str, Any]:
    """The F6 panel's view: per timeframe progress and last official bar, recent rebases, provisional days, agreement."""
    from ..data.layout import DataLayout
    from ..data.live_store import LiveStore

    with db.connection() as conn:
        tfs: dict[str, dict[str, Any]] = {}
        for r in conn.execute("SELECT tf, COUNT(*) AS series, MAX(last_official_ts) AS last_official FROM bar_series "
                              "GROUP BY tf"):
            tfs[r["tf"]] = {"series": int(r["series"]), "last_official": r["last_official"], "open": 0, "failed": 0,
                            "done_today": 0}
        for r in conn.execute("SELECT tf, SUM(state IN ('queued', 'leased')) AS open, SUM(state = 'failed') AS failed, "
                              "SUM(state = 'done' AND updated_at >= ?) AS done_today FROM sync_tasks GROUP BY tf",
                              (midnight,)):
            row = tfs.setdefault(r["tf"], {"series": 0, "last_official": None})
            row.update(open=int(r["open"] or 0), failed=int(r["failed"] or 0), done_today=int(r["done_today"] or 0))
        rebases = [dict(r) for r in conn.execute("SELECT id, symbol, tf, state, updated_at FROM sync_tasks WHERE kind = "
                                                 "'rebase' ORDER BY id DESC LIMIT 10")]
    lay = DataLayout(data_dir)
    live = LiveStore(lay).summary() if lay.live_db().exists() else {"provisional_days": [], "agreement": []}
    return {"timeframes": [{"tf": tf, **v} for tf, v in sorted(tfs.items())], "rebases": rebases, **live}


def list_tasks(db: Database, state: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    if state is not None and state not in TASK_STATES:
        raise ValueError(f"state must be one of {', '.join(TASK_STATES)}")
    sql = ("SELECT id, security_id, symbol, segment, instrument, tf, window_start, window_end, kind, priority, state, "
           "attempts, last_error, created_at, updated_at FROM sync_tasks")
    args: tuple[Any, ...] = ()
    if state is not None:
        sql, args = sql + " WHERE state = ?", (state,)
    with db.connection() as conn:
        return [dict(r) for r in conn.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, int(limit)))]


def retry_task(db: Database, task_id: int, now: datetime | None = None) -> dict[str, Any]:
    """A failed, cancelled or token-parked task back in the queue. KeyError: no such task; ValueError: not retryable."""
    with db.transaction() as conn:
        row = conn.execute("SELECT state FROM sync_tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise KeyError(task_id)
        if row["state"] not in ("failed", "cancelled", "waiting_token"):
            raise ValueError(f"task {task_id} is {row['state']}; only failed, cancelled or waiting_token tasks are retried")
        conn.execute("UPDATE sync_tasks SET state = 'queued', lease_owner = NULL, lease_expires_at = NULL, "
                     "updated_at = ? WHERE id = ?", (utc_iso(now), task_id))
    emit_progress(db, {"id": task_id, "state": "queued"})
    return {"id": task_id, "state": "queued"}


def run_now(db: Database, data_dir: str | Path, *, owner: str, start_thread=None) -> dict[str, Any]:
    """POST /data/sync/run: plan a catch-up now. When this process leads the sync its worker picks the tasks up;
    otherwise a one-shot pass (`sync_once`) runs in a background thread. ValueError: paused; RuntimeError: another
    process holds the sync."""
    import threading

    from .instance import SyncLeader

    if get_state(db).get("paused"):
        raise ValueError("the sync is paused; resume it first")
    holder = SyncLeader(db, owner="status").holder()
    if holder == owner:  # this process leads: plan now, its worker drains the queue
        EodScheduler(db, data_dir).tick(trigger="manual")
        return {"mode": "planned", "leader": holder}
    if holder is not None:
        raise RuntimeError(f"the sync lease is held by {holder}")

    def once() -> None:
        sync_once(db, data_dir, client_factory=dhan_client_factory, owner=owner, after_run=fno_step(db, data_dir))

    (start_thread or (lambda fn: threading.Thread(target=fn, daemon=True, name="sync-run-once").start()))(once)
    return {"mode": "started", "leader": owner}
