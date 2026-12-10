"""Fix plan P4-1: holes inside stored bar series, and the `repair` tasks that fill them (D-15..D-17, D-19..D-23).

A hole is a run of missing sessions strictly inside a series: between its first and last stored bar (the tail after
the last stored bar is the planner's increment). Every series in `bar_series` served by Dhan is audited, any timeframe;
an intraday series by whole sessions (a session with any bar counts as stored).

Sessions. From 2011, when the NSE calendar's holiday list starts, the calendar decides. Before it, a weekday is a
session when the stored NSE archive holds a session file for it and a holiday when the archive proves the market was
closed (`NSEArchive.derived_holidays`); a missing day neither settles is reported as `unverifiable`, never queued.

Skipped days. A day already in `series_no_data` (Dhan answered a repair with no bar for it) is never a hole again. For
NSE cash series a day the stored bhavcopy shows the stock did not trade is not a hole either, but only with proof: the
symbol (or a known earlier name) is in the bhavcopy of the stored session right before or after the hole, and that
day's bhavcopy is stored without it. Otherwise the day is a hole and gets its one repair.

Repairs. One task per hole, window = [stored session before, stored session after], so the worker can compare the
prices Dhan returns with the stored ones on both edges (an adjustment rebases the series, D-23). Intraday holes older
than Dhan's 5-year window are reported as `beyond_window` and not queued. After a repair, any day of its window still
without a bar is recorded in `series_no_data` (`record_no_data`)."""

from __future__ import annotations

import itertools
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from ..clock import IST, utc_iso
from ..data.calendar import NSECalendar
from ..db import Database
from . import data_sync as ds

REPAIR_PRIORITY = 60  # after every regular sync priority (10..50): a repair never delays today's bars
NO_DATA_REASON = "dhan_empty"
ARCHIVE_FROM = date(1990, 1, 1)  # earliest day the archive proofs are read for
_BHAV_DATASETS = ("bhavcopy", "bhavcopy_legacy")

SessionState = Callable[[date], "bool | None"]


@dataclass(frozen=True)
class Hole:
    before: date            # the stored session before the missing days
    days: tuple[date, ...]  # the missing sessions
    after: date             # the stored session after them


@dataclass
class SeriesReport:
    security_id: str
    symbol: str
    segment: str
    tf: str
    first: date
    last: date
    holes: list[Hole] = field(default_factory=list)
    unverifiable: list[date] = field(default_factory=list)
    not_traded: list[date] = field(default_factory=list)
    beyond_window: list[Hole] = field(default_factory=list)
    no_data: int = 0  # days recorded in series_no_data
    behind: int = 0   # sessions after the last stored bar up to the last official session (the planner's tail)

    def as_dict(self) -> dict[str, Any]:
        def hole(h: Hole) -> dict[str, Any]:
            return {"from": h.days[0].isoformat(), "to": h.days[-1].isoformat(), "days": len(h.days)}

        return {"security_id": self.security_id, "symbol": self.symbol, "segment": self.segment, "tf": self.tf,
                "first": self.first.isoformat(), "last": self.last.isoformat(),
                "holes": [hole(h) for h in self.holes], "missing_days": sum(len(h.days) for h in self.holes),
                "beyond_window": [hole(h) for h in self.beyond_window],
                "unverifiable": len(self.unverifiable), "not_traded": len(self.not_traded),
                "no_data": self.no_data, "behind": self.behind}


def find_holes(stored: set[date], state: SessionState, *, skip: set[date]) -> tuple[list[Hole], list[date]]:
    """Holes between consecutive stored days, and the missing days `state` cannot settle (`None`). Pure."""
    days = sorted(stored)
    holes: list[Hole] = []
    unverifiable: list[date] = []
    for prev, nxt in itertools.pairwise(days):
        missing: list[date] = []
        d = prev + timedelta(days=1)
        while d < nxt:
            if d not in skip:
                s = state(d)
                if s is None:
                    unverifiable.append(d)
                elif s:
                    missing.append(d)
            d += timedelta(days=1)
        if missing:
            holes.append(Hole(prev, tuple(missing), nxt))
    return holes, unverifiable


def calendar_from(calendar: NSECalendar) -> date:
    """The first day the calendar's holiday list covers (1 January of its earliest holiday's year)."""
    return date(min(calendar.holidays).year, 1, 1) if calendar.holidays else date.min


def session_state_fn(calendar: NSECalendar, archive, start: date = ARCHIVE_FROM, end: date | None = None) -> SessionState:
    """True (a session), False (closed) or None (unverifiable) for a day: the calendar from `calendar_from`, the
    archive's proofs before it (D-17)."""
    cal_from = calendar_from(calendar)
    hi = min(end or cal_from, cal_from - timedelta(days=1))
    sessions: set[date] = set()
    holidays: set[date] = set()
    if archive is not None and start <= hi:
        sessions = archive.proven_sessions(start, hi)
        holidays = set(archive.derived_holidays(start, hi))

    def state(d: date) -> bool | None:
        if d >= cal_from:
            return calendar.is_trading_day(d)
        if d in sessions:
            return True
        if d.weekday() >= 5 or d in holidays:
            return False
        return None

    return state


class _BhavIndex:
    """symbols in the stored equity bhavcopies, per trade date (None = no bhavcopy stored that day), read per year."""

    def __init__(self, archive) -> None:
        self.archive = archive
        self.years: dict[int, dict[date, set[str]]] = {}

    def symbols_on(self, d: date) -> set[str] | None:
        if d.year not in self.years:
            by_day: dict[date, set[str]] = {}
            for name in _BHAV_DATASETS:
                frame = self.archive.load(name, date(d.year, 1, 1), date(d.year, 12, 31))
                if frame.empty:
                    continue
                for day, syms in frame.groupby(frame["trade_date"].dt.date)["symbol"]:
                    by_day.setdefault(day, set()).update(str(s) for s in syms)
            self.years[d.year] = by_day
        return self.years[d.year].get(d)


def _prove_not_traded(hole: Hole, names: set[str], bhav: _BhavIndex) -> tuple[Hole | None, list[date]]:
    """Drop the days the bhavcopy proves untraded (D-21); None when no day is left."""
    if not any(s is not None and names & s for s in (bhav.symbols_on(hole.before), bhav.symbols_on(hole.after))):
        return hole, []
    absent = [d for d in hole.days if (s := bhav.symbols_on(d)) is not None and not names & s]
    if not absent:
        return hole, []
    keep = tuple(d for d in hole.days if d not in absent)
    return (Hole(hole.before, keep, hole.after) if keep else None), absent


def stored_sessions(frame) -> set[date]:
    """IST dates holding at least one bar."""
    import pandas as pd

    if frame is None or not len(frame):
        return set()
    idx = pd.DatetimeIndex(pd.to_datetime(frame.index, utc=True)).tz_convert(IST)
    return set(idx.date)


def _no_data(db: Database) -> dict[tuple[str, str], set[date]]:
    out: dict[tuple[str, str], set[date]] = {}
    with db.connection() as conn:
        for r in conn.execute("SELECT security_id, tf, day FROM series_no_data"):
            out.setdefault((r["security_id"], r["tf"]), set()).add(date.fromisoformat(r["day"]))
    return out


def audit_bars(db: Database, data_dir: str | Path, *, now: datetime, calendar: NSECalendar | None = None,
               archive=None) -> list[SeriesReport]:
    """One report per stored Dhan series (read-only: nothing is queued or written)."""
    from ..data.nse_archives import NSEArchive
    from ..data.renames import aliases
    from ..data.store import BarStore
    from . import data_sync_config

    calendar = calendar or NSECalendar()
    archive = archive if archive is not None else NSEArchive(data_dir, db)
    eod = ds._hhmm(data_sync_config.get(db)["eod_ready_time"])
    last_official = calendar.last_official_session(now, eod)
    state = session_state_fn(calendar, archive)
    bhav = _BhavIndex(archive)
    no_data = _no_data(db)
    store = BarStore(data_dir)
    reports: list[SeriesReport] = []
    for s in sorted(ds.load_series(db), key=lambda x: (x.symbol, x.tf)):
        if s.source != "dhan" or s.security_id.startswith("NSE:"):
            continue
        stored = stored_sessions(store.load(s.symbol, s.tf))
        if not stored:
            continue
        skip = no_data.get((s.security_id, s.tf), set())
        holes, unverifiable = find_holes(stored, state, skip=skip)
        rep = SeriesReport(s.security_id, s.symbol, s.segment, s.tf, min(stored), max(stored),
                           unverifiable=unverifiable, no_data=len(skip))
        if s.tf != "daily":
            oldest = ds.history_start(s.tf, last_official)
            rep.beyond_window = [h for h in holes if h.days[0] < oldest]
            holes = [h for h in holes if h.days[0] >= oldest]
        if s.segment == "NSE_EQ" and holes:
            names = {s.symbol, *aliases(data_dir, s.symbol)}
            kept: list[Hole] = []
            for h in holes:
                left, absent = _prove_not_traded(h, names, bhav)
                rep.not_traded += absent
                if left is not None:
                    kept.append(left)
            holes = kept
        rep.holes = holes
        if rep.last < last_official:
            rep.behind = len(calendar.trading_days_between(rep.last + timedelta(days=1), last_official))
        reports.append(rep)
    return reports


def repair_tasks(reports: list[SeriesReport]) -> list[ds.PlannedTask]:
    return sorted(ds.PlannedTask(REPAIR_PRIORITY, 0, r.symbol, r.security_id, r.segment, r.tf, h.before.isoformat(),
                                 h.after.isoformat(), "repair") for r in reports for h in r.holes)


def enqueue_repairs(db: Database, tasks: list[ds.PlannedTask], now: datetime | None = None) -> int:
    """Queue repairs; returns how many were added. A window already open is left alone and a done repair is not asked
    again (one try, D-16). A failed or cancelled task of the same window, or a finished task of another kind ending
    there (the queue is unique on series and window end), is turned into the repair and queued."""
    ts = utc_iso(now)
    added = 0
    with db.transaction() as conn:
        for t in tasks:
            row = conn.execute("SELECT id, kind, state FROM sync_tasks WHERE security_id = ? AND tf = ? AND window_end = ?",
                               (t.security_id, t.tf, t.window_end)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO sync_tasks (security_id, symbol, segment, tf, window_start, window_end, kind, priority, "
                    "state, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'repair', ?, 'queued', ?, ?)",
                    (t.security_id, t.symbol, t.segment, t.tf, t.window_start, t.window_end, t.priority, ts, ts))
            elif row["state"] in ("queued", "leased", "waiting_token") or (row["kind"] == "repair" and row["state"] == "done"):
                continue
            else:
                conn.execute("UPDATE sync_tasks SET kind = 'repair', window_start = ?, priority = ?, state = 'queued', "
                             "lease_owner = NULL, lease_expires_at = NULL, last_error = NULL, updated_at = ? WHERE id = ?",
                             (t.window_start, t.priority, ts, row["id"]))
            added += 1
    return added


def record_no_data(db: Database, data_dir: str | Path, task: dict[str, Any], now: datetime | None = None,
                   calendar: NSECalendar | None = None) -> int:
    """After a repair: every session of its window still without a bar is recorded as one Dhan has no bar for."""
    from ..data.store import BarStore

    calendar = calendar or NSECalendar()
    cal_from = calendar_from(calendar)
    stored = stored_sessions(BarStore(data_dir).load(task["symbol"], task["tf"]))
    d, end = date.fromisoformat(task["window_start"]), date.fromisoformat(task["window_end"])
    missing: list[date] = []
    while d <= end:
        session = calendar.is_trading_day(d) if d >= cal_from else d.weekday() < 5
        if session and d not in stored:
            missing.append(d)
        d += timedelta(days=1)
    with db.transaction() as conn:
        for day in missing:
            conn.execute("INSERT OR IGNORE INTO series_no_data (security_id, tf, day, reason, task_id, recorded_at) "
                         "VALUES (?, ?, ?, ?, ?, ?)",
                         (task["security_id"], task["tf"], day.isoformat(), NO_DATA_REASON, task["id"], utc_iso(now)))
    return len(missing)


# ---- P4-2: the whole audit (`algod data-audit`) ----------------------------------------------------------------------

FNO_UNDERLYINGS = ("NIFTY", "BANKNIFTY")
FNO_FROM = date(2021, 12, 1)  # the option cache's start (`fno-backfill` / `make data-fno`)
NSE_FINAL = ("ok", "no_session")


def _ranges(days: list[date], breaks: Callable[[date], bool]) -> list[tuple[date, date, int]]:
    """Group sorted `days` into runs that no `breaks` day (a stored session) separates."""
    out: list[tuple[date, date, int]] = []
    run: list[date] = []
    for d in days:
        if run:
            cur = run[-1] + timedelta(days=1)
            while cur < d and not breaks(cur):
                cur += timedelta(days=1)
            if cur < d:
                out.append((run[0], run[-1], len(run)))
                run = []
        run.append(d)
    if run:
        out.append((run[0], run[-1], len(run)))
    return out


def audit_nse(archive, state: SessionState) -> dict[str, dict[str, Any]]:
    """Per NSE archive dataset with stored files: sessions inside [first, last `ok` day] never fetched or stored as an
    error are holes (each run with the `nse-fetch` command that fills it); final 404s are `missing_at_source` (D-24)."""
    from ..data.nse_archives import DATASETS

    out: dict[str, dict[str, Any]] = {}
    for name in DATASETS:
        first, last = archive._ok_span(name)
        if first is None:
            continue
        lo, hi = date.fromisoformat(first), date.fromisoformat(last)
        status = {r["trade_date"]: r["status"] for r in archive.log(name, lo, hi)}
        holes: list[date] = []
        at_source: list[str] = []
        unverifiable = 0
        d = lo
        while d <= hi:
            st = status.get(d.isoformat())
            if st not in NSE_FINAL:
                session = state(d)
                if session is None:
                    unverifiable += 1
                elif session and st == "not_published":
                    at_source.append(d.isoformat())
                elif session:
                    holes.append(d)
            d += timedelta(days=1)
        runs = _ranges(holes, lambda x, st=status: st.get(x.isoformat()) in NSE_FINAL)
        out[name] = {"from": first, "to": last,
                     "holes": [{"from": a.isoformat(), "to": b.isoformat(), "days": n} for a, b, n in runs],
                     "missing_days": len(holes), "missing_at_source": at_source, "unverifiable": unverifiable,
                     "fill": [f"algod nse-fetch {name} --from {a.isoformat()} --to {b.isoformat()}" for a, b, _ in runs]}
    return out


def audit_fno(db: Database, data_dir: str | Path, today: date, calendar: NSECalendar | None = None
              ) -> dict[str, dict[str, Any]]:
    """Per index underlying: option-cache series never fetched (`fno-coverage`'s `not_fetched`; series Dhan answered
    empty are not holes), with the `fno-backfill` command that fills them. Probes are left to the gate."""
    from ..data import fno_coverage
    from ..data.fno_reference import FnoReference
    from ..data.layout import DataLayout

    ref = FnoReference(db, calendar)
    end = ref.cal.prev_trading_day(today)
    out: dict[str, dict[str, Any]] = {}
    for u in FNO_UNDERLYINGS:
        rep = fno_coverage.coverage_report(DataLayout(data_dir).fno(), ref, u, FNO_FROM, end, probes=[])
        s = rep["sessions"]
        listed = [x["day"] for x in s["incomplete_sessions"] if x["not_fetched"]]
        out[u] = {"from": rep["from"], "to": rep["to"], "sessions": s["sessions"], "not_fetched": s["not_fetched"],
                  "sessions_not_fetched": len(listed), "empty_at_dhan": s["empty"],
                  "fill": (f"algod fno-backfill --underlying {u} --from {listed[0]} --to {listed[-1]}" if listed else None)}
    return out


def run_audit(db: Database, data_dir: str | Path, *, now: datetime, fix: bool = False,
              calendar: NSECalendar | None = None, archive=None) -> dict[str, Any]:
    """`algod data-audit`: bars, NSE datasets and the option cache; `fix` queues the bar repairs."""
    from ..data.nse_archives import NSEArchive

    calendar = calendar or NSECalendar()
    archive = archive if archive is not None else NSEArchive(data_dir, db)
    reports = audit_bars(db, data_dir, now=now, calendar=calendar, archive=archive)
    with db.connection() as conn:
        catalog_rows = conn.execute("SELECT COUNT(*) FROM bar_series").fetchone()[0]
    nse = audit_nse(archive, session_state_fn(calendar, archive))
    fno = audit_fno(db, data_dir, now.astimezone(IST).date(), calendar)
    bars_holes = sum(len(r.holes) for r in reports)
    nse_holes = sum(len(v["holes"]) for v in nse.values())
    fno_sessions = sum(v["sessions_not_fetched"] for v in fno.values())
    summary: dict[str, Any] = {
        "holes": bars_holes + nse_holes + fno_sessions,
        "bars_series": len(reports), "bars_holes": bars_holes,
        "bars_missing_days": sum(len(h.days) for r in reports for h in r.holes),
        "bars_beyond_window": sum(len(r.beyond_window) for r in reports),
        "bars_unverifiable": sum(len(r.unverifiable) for r in reports),
        "bars_behind": sum(1 for r in reports if r.behind),
        "nse_holes": nse_holes, "nse_missing_days": sum(v["missing_days"] for v in nse.values()),
        "fno_not_fetched": sum(v["not_fetched"] for v in fno.values()),
        "catalog_empty": catalog_rows == 0,
    }
    if fix:
        summary["queued"] = enqueue_repairs(db, repair_tasks(reports), now)
    return {"as_of": utc_iso(now), "summary": summary,
            "bars": {"series": [r.as_dict() for r in reports if r.holes or r.beyond_window or r.unverifiable
                                or r.not_traded]},
            "nse": nse, "fno": fno}
