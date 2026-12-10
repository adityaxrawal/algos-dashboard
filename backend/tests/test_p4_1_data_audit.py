"""Fix plan P4-1 — hole detection and repair (decisions D-15, D-16, D-17, D-20, D-21, D-22, D-23).

A hole is a run of missing sessions strictly inside a stored series (first bar .. last stored bar; the tail is the
planner's). Sessions come from the NSE calendar from 2011 and, before it, from what the stored NSE archive proves; a
day neither settles is `unverifiable`. A missing day the stored bhavcopy shows the stock did not trade is skipped, but
only with proof: the symbol is in the bhavcopy of a stored session next to the hole. A repair window reaches one stored
session past each side, so the worker can compare prices; a day Dhan still has no bar for is recorded in
`series_no_data` and never asked again."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pandas as pd
import pytest

from algo_dashboard.clock import ReplayClock
from algo_dashboard.data.calendar import NSECalendar
from algo_dashboard.data.nse_archives import IngestResult, NSEArchive
from algo_dashboard.data.store import BarStore
from algo_dashboard.db import Database
from algo_dashboard.services import data_audit as da
from algo_dashboard.services import data_sync as ds

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)  # 20:30 IST, after the EOD-ready time
DEC = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10",
       "2026-12-11", "2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]
HOLE = ["2026-12-08", "2026-12-09", "2026-12-10"]


def _bars(days: list[str], scale: float = 1.0) -> pd.DataFrame:
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in days]).tz_localize("Asia/Kolkata")
    n = len(idx)
    return pd.DataFrame({"open": [100.0 * scale] * n, "high": [101.0 * scale] * n, "low": [99.0 * scale] * n,
                         "close": [100.5 * scale] * n, "volume": [1000] * n}, index=idx)


class FakeClient:
    def __init__(self, frame=None):
        self.frame, self.calls = frame, []

    def historical_daily(self, security_id, exchange_segment, instrument, from_date, to_date, **_):
        self.calls.append(("daily", security_id, from_date, to_date))
        return self.frame

    def intraday_minute(self, security_id, exchange_segment, instrument, from_date, to_date, interval=5, **_):
        self.calls.append((f"{interval}m", security_id, from_date, to_date))
        return self.frame


@pytest.fixture
def env(tmp_path):
    (tmp_path / "instruments").mkdir()
    (tmp_path / "instruments" / "NSE_EQ.csv").write_text(
        "exch_id,segment,security_id,underlying_symbol,series\nNSE,E,1,AAA,EQ\n")
    db = Database(tmp_path / "algo.db")
    return tmp_path, db, ReplayClock(NOW)


def _worker(env, client):
    tmp, db, clock = env
    return ds.SyncWorker(db, tmp, client_factory=lambda: client, clock=clock, owner="w1")


def _seed(env, days, tf="daily"):
    """A stored series of AAA (security id 1) built the way the sync builds one: a backfill task."""
    _tmp, db, _ = env
    ds.enqueue(db, [ds.PlannedTask(40, 0, "AAA", "1", "NSE_EQ", tf, days[0][:10], days[-1][:10], "backfill")])
    assert _worker(env, FakeClient(_bars(days))).run_once() == "done"


def _audit(env, **kw):
    tmp, db, _ = env
    return da.audit_bars(db, tmp, now=NOW, calendar=NSECalendar(), **kw)


def _days(xs):
    return [date.fromisoformat(x) for x in xs]


def _archive(env):
    tmp, db, _ = env
    return NSEArchive(tmp, db, clock=ReplayClock(NOW))


def _bhavcopy(archive, day: str, symbols: list[str]):
    d = date.fromisoformat(day)
    archive._write_parsed("bhavcopy", d, pd.DataFrame({"symbol": symbols, "series": ["EQ"] * len(symbols),
                                                       "close": [1.0] * len(symbols)}))
    archive._record(IngestResult("bhavcopy", d, "ok", rows=len(symbols)))


# ---- find_holes (pure) --------------------------------------------------------------------------------------------

def _cal_state(d: date) -> bool | None:
    return NSECalendar().is_trading_day(d)


def test_three_missing_days_are_one_hole_bracketed_by_stored_sessions():
    stored = set(_days([d for d in DEC if d not in HOLE]))
    holes, unverifiable = da.find_holes(stored, _cal_state, skip=set())
    assert [(h.before, h.days, h.after) for h in holes] == [
        (date(2026, 12, 7), tuple(_days(HOLE)), date(2026, 12, 11))]
    assert unverifiable == []


def test_weekends_and_holidays_are_not_holes_and_a_weekend_does_not_split_a_hole():
    stored = set(_days([d for d in DEC if d not in ("2026-12-04", "2026-12-07")]))  # Fri + Mon missing
    holes, _ = da.find_holes(stored, _cal_state, skip=set())
    assert [h.days for h in holes] == [tuple(_days(["2026-12-04", "2026-12-07"]))]
    xmas = set(_days(["2026-12-24", "2026-12-28"]))  # 25th is a holiday, 26-27 a weekend
    assert da.find_holes(xmas, _cal_state, skip=set()) == ([], [])


def test_the_range_is_first_to_last_stored_bar_so_the_tail_is_not_a_hole():
    stored = set(_days(DEC[:5]))
    assert da.find_holes(stored, _cal_state, skip=set()) == ([], [])


def test_skipped_days_are_not_holes():
    stored = set(_days([d for d in DEC if d not in HOLE]))
    holes, _ = da.find_holes(stored, _cal_state, skip=set(_days(HOLE[:2])))
    assert [h.days for h in holes] == [(date(2026, 12, 10),)]
    assert da.find_holes(stored, _cal_state, skip=set(_days(HOLE))) == ([], [])


def test_an_unsettled_day_is_unverifiable_not_a_hole():
    state = {date(2005, 1, 4): True, date(2005, 1, 5): None, date(2005, 1, 6): False}
    stored = {date(2005, 1, 3), date(2005, 1, 7)}
    holes, unverifiable = da.find_holes(stored, lambda d: state.get(d, True), skip=set())
    assert [h.days for h in holes] == [(date(2005, 1, 4),)]
    assert unverifiable == [date(2005, 1, 5)]


# ---- session state before the calendar (D-17) ---------------------------------------------------------------------

def test_before_2011_the_archive_settles_sessions_and_holidays(env):
    archive = _archive(env)
    for day, status in (("2005-01-04", "ok"), ("2005-01-05", "no_session")):
        archive._record(IngestResult("bhavcopy_legacy", date.fromisoformat(day), status))
    state = da.session_state_fn(NSECalendar(), archive, date(2005, 1, 1), date(2005, 1, 31))
    assert state(date(2005, 1, 4)) is True
    assert state(date(2005, 1, 5)) is False
    assert state(date(2005, 1, 6)) is None  # nothing in the archive: unverifiable
    assert state(date(2005, 1, 8)) is False  # Saturday
    assert state(date(2026, 12, 25)) is False and state(date(2026, 12, 24)) is True  # the calendar from 2011


# ---- audit_bars -------------------------------------------------------------------------------------------------

def test_audit_finds_the_hole_and_plans_one_repair_reaching_a_stored_session_each_side(env):
    _seed(env, [d for d in DEC if d not in HOLE])
    (rep,) = _audit(env)
    assert (rep.symbol, rep.tf) == ("AAA", "daily")
    assert [h.days for h in rep.holes] == [tuple(_days(HOLE))]
    assert rep.behind == 1  # 2026-12-21 is the last official session; the tail is reported, not repaired
    (task,) = da.repair_tasks([rep])
    assert (task.kind, task.window_start, task.window_end, task.priority) == ("repair", "2026-12-07", "2026-12-11",
                                                                              da.REPAIR_PRIORITY)


def test_a_repaired_series_audits_clean(env):
    tmp, db, _ = env
    _seed(env, [d for d in DEC if d not in HOLE])
    assert da.enqueue_repairs(db, da.repair_tasks(_audit(env)), NOW) == 1
    client = FakeClient(_bars(["2026-12-07", *HOLE, "2026-12-11"]))
    assert _worker(env, client).run_once() == "done"
    assert client.calls == [("daily", "1", "2026-12-07", "2026-12-11")]
    assert BarStore(tmp).load("AAA", "daily").shape[0] == len(DEC)
    assert _audit(env)[0].holes == []


def test_days_dhan_has_no_bar_for_are_recorded_and_never_asked_again(env):
    _tmp, db, _ = env
    _seed(env, [d for d in DEC if d not in HOLE])
    da.enqueue_repairs(db, da.repair_tasks(_audit(env)), NOW)
    client = FakeClient(_bars(["2026-12-07", "2026-12-09", "2026-12-11"]))  # Dhan has only the 9th
    assert _worker(env, client).run_once() == "done"
    with db.connection() as conn:
        rows = [tuple(r) for r in conn.execute("SELECT day, reason FROM series_no_data ORDER BY day")]
    assert rows == [("2026-12-08", "dhan_empty"), ("2026-12-10", "dhan_empty")]
    (rep,) = _audit(env)
    assert rep.holes == [] and rep.no_data == 2
    assert da.repair_tasks([rep]) == []


def test_enqueue_repairs_is_idempotent_and_the_planner_does_not_fold_a_repair(env):
    _tmp, db, _ = env
    _seed(env, [d for d in DEC if d not in HOLE])
    tasks = da.repair_tasks(_audit(env))
    assert da.enqueue_repairs(db, tasks, NOW) == 1
    assert da.enqueue_repairs(db, tasks, NOW) == 0
    ds.enqueue(db, [ds.PlannedTask(40, 0, "AAA", "1", "NSE_EQ", "daily", "2026-12-18", "2026-12-21", "increment")])
    with db.connection() as conn:
        rows = [tuple(r) for r in conn.execute(
            "SELECT kind, window_start, window_end, state FROM sync_tasks WHERE state = 'queued' ORDER BY id")]
    assert rows == [("repair", "2026-12-07", "2026-12-11", "queued"), ("increment", "2026-12-18", "2026-12-21", "queued")]


def test_a_failed_repair_is_queued_again_by_the_next_fix(env):
    _tmp, db, _ = env
    _seed(env, [d for d in DEC if d not in HOLE])
    tasks = da.repair_tasks(_audit(env))
    da.enqueue_repairs(db, tasks, NOW)
    with db.transaction() as conn:
        conn.execute("UPDATE sync_tasks SET state = 'failed' WHERE kind = 'repair'")
    assert da.enqueue_repairs(db, tasks, NOW) == 1


# ---- bhavcopy proof (D-16, D-21) ------------------------------------------------------------------------------

def test_a_day_the_bhavcopy_proves_untraded_is_skipped(env):
    _seed(env, [d for d in DEC if d not in HOLE])
    archive = _archive(env)
    _bhavcopy(archive, "2026-12-07", ["AAA", "BBB"])
    _bhavcopy(archive, "2026-12-08", ["BBB"])  # AAA suspended on the 8th
    (rep,) = _audit(env, archive=archive)
    assert rep.not_traded == [date(2026, 12, 8)]
    assert [h.days for h in rep.holes] == [tuple(_days(HOLE[1:]))]  # the 9th and 10th: no bhavcopy stored, one try


def test_without_the_symbol_next_to_the_hole_there_is_no_proof(env):
    _seed(env, [d for d in DEC if d not in HOLE])
    archive = _archive(env)
    _bhavcopy(archive, "2026-12-07", ["OLDNAME"])  # listed under a name the rename file does not know
    _bhavcopy(archive, "2026-12-08", ["BBB"])
    (rep,) = _audit(env, archive=archive)
    assert rep.not_traded == []
    assert [h.days for h in rep.holes] == [tuple(_days(HOLE))]


def test_a_known_earlier_name_counts_as_the_symbol(env):
    tmp, _, _ = env
    _seed(env, [d for d in DEC if d not in HOLE])
    ref = tmp / "reference"
    ref.mkdir(exist_ok=True)
    (ref / "symbol_renames.jsonl").write_text('{"security_id": "1", "old": "OLDAAA", "new": "AAA", "on": "2026-12-15"}\n')
    archive = _archive(env)
    _bhavcopy(archive, "2026-12-11", ["OLDAAA"])
    for d in HOLE:
        _bhavcopy(archive, d, ["BBB"])
    (rep,) = _audit(env, archive=archive)
    assert rep.not_traded == _days(HOLE) and rep.holes == []


# ---- intraday (D-19, D-22) -------------------------------------------------------------------------------------

def test_intraday_holes_are_whole_sessions_and_older_than_dhans_window_are_not_queued(env):
    days = [f"{d} 09:15" for d in DEC if d not in HOLE]
    _seed(env, days, tf="5m")
    (rep,) = _audit(env)
    assert [h.days for h in rep.holes] == [tuple(_days(HOLE))]
    tmp, _db, _ = env
    old = ["2021-01-04 09:15", "2021-01-06 09:15"]  # the 5th is missing, more than 5 years back
    BarStore(tmp).save("AAA", pd.concat([_bars(old), BarStore(tmp).load("AAA", "5m")]), "5m", raw=False)
    (rep,) = _audit(env)
    # the 5th, and the gap from 2021-01-07 up to December 2026 (it starts before the window too): reported, not queued
    assert [h.days[0] for h in rep.beyond_window] == [date(2021, 1, 5), date(2021, 1, 7)]
    assert rep.beyond_window[0].days == (date(2021, 1, 5),)
    assert [t.window_start for t in da.repair_tasks([rep])] == ["2026-12-07"]


# ---- an adjustment seen by a repair (D-23) ---------------------------------------------------------------------

def test_a_repair_that_sees_adjusted_prices_rebases_up_to_the_last_stored_session(env):
    tmp, db, _ = env
    _seed(env, [d for d in DEC if d not in HOLE])
    da.enqueue_repairs(db, da.repair_tasks(_audit(env)), NOW)
    client = FakeClient(_bars(["2026-12-07", *HOLE, "2026-12-11"], scale=0.5))  # every price halved: a split
    assert _worker(env, client).run_once() == "rebase"
    with db.connection() as conn:
        open_ = [tuple(r) for r in conn.execute(
            "SELECT kind, window_start, window_end FROM sync_tasks WHERE state = 'queued'")]
    assert open_ == [("rebase", "2000-01-01", "2026-12-18")]
    assert BarStore(tmp).load("AAA", "daily").shape[0] == len(DEC) - len(HOLE)  # nothing written from the repair
