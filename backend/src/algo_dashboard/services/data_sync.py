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
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from ..clock import IST, parse_utc, utc_iso
from ..data.calendar import NSECalendar
from ..db import Database
from ..errors import AppError

DAILY_HISTORY_START = date(2000, 1, 1)  # Dhan's daily history: ask from here; it answers from the listing
INTRADAY_HISTORY_YEARS = 5              # Dhan serves 5 years of minute bars (dhan_client.INTRADAY_MAX_HISTORY_YEARS)

PRIORITY = {"deployed": 10, "index": 20, "live_intraday": 30, "daily": 40, "rest": 50}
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
    kind: str  # increment | backfill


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
    from ..data.instruments import INDEX_SEEDS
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
                "AND state IN ('queued', 'leased', 'waiting_token')", (t.security_id, t.tf)).fetchall()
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
                 live_flushed=lambda day: True, after_run=None) -> None:
        from ..clock import RealClock

        self.db = db
        self.data_dir = Path(data_dir)
        self.clock = clock or RealClock()
        self.calendar = calendar or NSECalendar()
        self.live_flushed = live_flushed
        self.after_run = after_run  # e.g. the F&O day extension (M32.16); its failure never undoes the run

    def tick(self, trigger: str = "eod") -> str:
        """off | not_due | waiting_live | ran"""
        from . import data_sync_config

        cfg = data_sync_config.get(self.db)
        if not cfg["enabled"]:
            return "off"
        now = self.clock.now_utc()
        session = self.calendar.last_official_session(now, _hhmm(cfg["eod_ready_time"]))
        last = get_state(self.db).get("last_eod_date")
        due = last is None or last < session.isoformat()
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
    from ..data.fno_backfill import BulkFetchBusy, run_backfill
    from ..data.instruments import INDEX_SEEDS
    from ..data.layout import DataLayout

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
    instrument = _INSTRUMENT.get(seg, "EQUITY")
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


def _catalog(db: Database, data_dir: str | Path, symbol: str, tf: str) -> None:
    from ..data.catalog import refresh

    refresh(db, data_dir, timeframes=(tf,), symbols={symbol})


class SyncWorker:
    """Works the queue one task at a time: lease -> fetch (unless this task's raw file is already there) -> raw ->
    curate -> catalog -> done. Every step is idempotent, so a crash anywhere resumes on the next lease."""

    def __init__(self, db: Database, data_dir: str | Path, *, client_factory, clock=None, owner: str = "worker",
                 credentials_generation=None) -> None:
        from ..clock import RealClock

        self.db = db
        self.data_dir = Path(data_dir)
        self.client_factory = client_factory
        self.clock = clock or RealClock()
        self.owner = owner
        self.failures_in_a_row = 0
        self.circuit_until: datetime | None = None
        if credentials_generation is None:
            from .broker import credentials_generation
        self.credentials_generation = credentials_generation
        self.token_blocked_at: int | None = None  # the credentials generation that failed; nothing is leased until it changes

    def _now(self) -> datetime:
        return self.clock.now_utc()

    def lease_next(self) -> dict[str, Any] | None:
        now = self._now()
        with self.db.transaction() as conn:
            conn.execute("UPDATE sync_tasks SET state = 'queued', lease_owner = NULL, lease_expires_at = NULL "
                         "WHERE state = 'leased' AND lease_expires_at < ?", (utc_iso(now),))
            row = conn.execute("SELECT * FROM sync_tasks WHERE state = 'queued' ORDER BY priority, id LIMIT 1").fetchone()
            if row is None:
                return None
            conn.execute("UPDATE sync_tasks SET state = 'leased', lease_owner = ?, lease_expires_at = ?, "
                         "attempts = attempts + 1, updated_at = ? WHERE id = ?",
                         (self.owner, utc_iso(now + timedelta(seconds=TASK_LEASE_S)), utc_iso(now), row["id"]))
            return dict(row)

    def _finish(self, task_id: int, state: str, error: str | None = None) -> None:
        with self.db.transaction() as conn:
            conn.execute("UPDATE sync_tasks SET state = ?, lease_owner = NULL, lease_expires_at = NULL, last_error = ?, "
                         "updated_at = ? WHERE id = ?", (state, error, utc_iso(self._now()), task_id))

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
        start = history_start(task["tf"], date.fromisoformat(task["window_end"])).isoformat()
        note = (f"overlap moved by a constant ratio {verdict['ratio']:.6f} over {verdict['bars']} bar(s): "
                "corporate action or re-adjustment; refetching the full history")
        with self.db.transaction() as conn:
            conn.execute("UPDATE sync_tasks SET kind = 'rebase', window_start = ?, state = 'queued', lease_owner = NULL, "
                         "lease_expires_at = NULL, last_error = ?, updated_at = ? WHERE id = ?",
                         (start, note, utc_iso(self._now()), task["id"]))
        StateRepository(self.db).append_event(
            "data_sync.rebase", {"symbol": task["symbol"], "security_id": task["security_id"], "tf": task["tf"],
                                 "task_id": task["id"], **verdict}, severity="warning", now=self._now())
        return True

    def run_once(self) -> str:
        """Work one task. Returns done | rebase | failed | waiting_token | network | budget | circuit_open | idle."""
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
        task = self.lease_next()
        if task is None:
            return "idle"
        tid, symbol, tf = task["id"], task["symbol"], task["tf"]
        request_id = f"sync-{tid}-{task['kind']}"
        raw = RawStore(self.data_dir)
        try:
            if not any(e.get("request_id") == request_id for e in raw.manifest(tf)):
                with dhan_budget.lane("sync"):
                    frame = _fetch(self.client_factory(), task)
                raw.write_bars(tf, symbol, frame, security_id=task["security_id"], request_id=request_id,
                               fetched_at=self._now(), kind="rebase" if task["kind"] in ("backfill", "rebase") else "increment")
            self.failures_in_a_row = 0
            if task["kind"] == "increment" and self._adjusted(task, raw, request_id):
                return "rebase"
            _curate(self.data_dir, symbol, tf, guard=task["kind"] == "increment")
            _catalog(self.db, self.data_dir, symbol, tf)
        except DhanAuthError as exc:
            self._finish(tid, "waiting_token", str(exc))
            self.token_blocked_at = self.credentials_generation()
            return "waiting_token"
        except dhan_budget.BudgetExhausted as exc:
            self._finish(tid, "queued", str(exc))
            return "budget"
        except DhanAPIError as exc:
            if not getattr(exc, "retryable", False):
                self._finish(tid, "failed", str(exc))
                return "failed"
            self._finish(tid, "queued", str(exc))
            self.failures_in_a_row += 1
            if self.failures_in_a_row >= CIRCUIT_FAILURES:
                self.circuit_until = self._now() + timedelta(seconds=CIRCUIT_OPEN_S)
                self.failures_in_a_row = 0
            return "network"
        except (CurateRefused, ValueError, OSError) as exc:
            self._finish(tid, "failed", str(exc))
            return "failed"
        self._finish(tid, "done")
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
            if not released:  # a restart may come with a new token: let parked tasks try once more
                release_waiting_token(self.db, self._now())
                released = True
            try:
                from . import data_sync_config

                apply_budget(data_sync_config.get(self.db))
            except Exception:
                log.warning("data sync: budget settings not applied", exc_info=True)
            try:
                if scheduler is not None and scheduler.tick(trigger=trigger) in ("ran", "not_due", "off"):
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
