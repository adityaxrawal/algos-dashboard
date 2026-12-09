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


def enqueue(db: Database, tasks: list[PlannedTask], now: datetime | None = None) -> int:
    """Queue the plan; returns how many tasks were added. Idempotent: a window already queued is not queued again (unique
    (security id, tf, window end)). An older open task of the same series is cancelled and its start folded into the
    new, wider window; a series with a task being worked on (`leased`) is left to it."""
    ts = utc_iso(now)
    added = 0
    with db.transaction() as conn:
        for t in tasks:
            open_rows = conn.execute(
                "SELECT id, state, window_start, window_end FROM sync_tasks WHERE security_id = ? AND tf = ? "
                "AND state IN ('queued', 'leased', 'waiting_token')", (t.security_id, t.tf)).fetchall()
            if any(r["state"] == "leased" for r in open_rows):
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
