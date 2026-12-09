"""M32.15 — the EOD official sync is "due and not done": a Mac asleep at 16:15 runs it on wake; it waits for live
capture's last bar; a failed official fetch is retried by the next catch-up; it never runs twice for one session."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from algo_dashboard.clock import IST, ReplayClock
from algo_dashboard.db import Database
from algo_dashboard.services import data_sync as ds
from algo_dashboard.services import data_sync_config


def _ist(*a):
    return datetime(*a, tzinfo=IST)


@pytest.fixture
def sched(tmp_path):
    db = Database(tmp_path / "algo.db")
    data_sync_config.put(db, {"enabled": True, "live_universe": "", "backfill_cap": 0})
    clock = ReplayClock(_ist(2026, 12, 9, 16, 0))
    flushed = {"ok": True}
    s = ds.EodScheduler(db, tmp_path, clock=clock, live_flushed=lambda day: flushed["ok"])
    ds.set_state(db, {"last_eod_date": "2026-12-08"})
    return s, db, clock, flushed


def _runs(db):
    with db.connection() as conn:
        return [dict(r) for r in conn.execute("SELECT trigger, state FROM sync_runs ORDER BY id")]


def test_off_by_default(tmp_path):
    db = Database(tmp_path / "algo.db")
    assert ds.EodScheduler(db, tmp_path, clock=ReplayClock(_ist(2026, 12, 9, 20, 0))).tick() == "off"


def test_due_after_eod_ready_and_once_per_session(sched):
    s, db, clock, _ = sched
    assert s.tick() == "not_due"  # 16:00 < 16:15
    clock.advance(timedelta(minutes=20))
    assert s.tick() == "ran"
    assert ds.get_state(db)["last_eod_date"] == "2026-12-09"
    assert s.tick() == "not_due"
    assert _runs(db) == [{"trigger": "eod", "state": "done"}]


def test_asleep_at_1615_runs_on_wake(sched):
    s, db, clock, _ = sched
    assert s.tick() == "not_due"
    clock.set_time(_ist(2026, 12, 10, 8, 5))  # woke next morning, before the open
    assert s.tick() == "ran"
    assert ds.get_state(db)["last_eod_date"] == "2026-12-09"


def test_waits_for_live_capture_to_flush(sched):
    s, _, clock, flushed = sched
    clock.set_time(_ist(2026, 12, 9, 16, 20))
    flushed["ok"] = False
    assert s.tick() == "waiting_live"
    flushed["ok"] = True
    assert s.tick() == "ran"


def test_a_failed_official_fetch_is_retried_by_the_next_catch_up(sched):
    _, db, _, _ = sched
    t = ds.PlannedTask(40, 0, "AAA", "1", "NSE_EQ", "daily", "2026-12-08", "2026-12-09", "increment")
    ds.enqueue(db, [t])
    with db.transaction() as conn:
        conn.execute("UPDATE sync_tasks SET state = 'failed', last_error = 'x'")
    assert ds.enqueue(db, [t]) == 0  # a plain re-plan leaves it failed
    assert ds.enqueue(db, [t], retry_failed=True) == 1
    with db.connection() as conn:
        assert conn.execute("SELECT state FROM sync_tasks").fetchone()[0] == "queued"


def test_catch_up_on_start_plans_even_when_eod_was_done(sched):
    s, db, _, _ = sched
    ds.set_state(db, {"last_eod_date": "2026-12-08"})
    assert s.tick(trigger="start") == "ran"
    assert _runs(db)[-1]["trigger"] == "start"


def test_after_run_step_runs_once_per_run_and_cannot_break_it(sched):
    s, db, clock, _ = sched
    seen = []

    def step(cfg):
        seen.append(cfg["enabled"])
        raise RuntimeError("dhan down")

    s.after_run = step
    clock.set_time(_ist(2026, 12, 9, 16, 20))
    assert s.tick() == "ran" and seen == [True]
    assert ds.get_state(db)["last_eod_date"] == "2026-12-09"
