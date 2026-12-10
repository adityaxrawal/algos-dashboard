"""Fix plan P8-3 (ADR 0013) — `algod data-sync --once --workers N`: N workers lease from the same queue, share the account's
budget lanes, curate under the one data lock (so a series file has one writer), and every one of them stops when the token,
the budget or the circuit says stop. Dhan only; the default is one worker, unchanged."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

import pandas as pd
import pytest

from algo_dashboard import cli
from algo_dashboard.clock import ReplayClock
from algo_dashboard.data.dhan_client import DhanAuthError
from algo_dashboard.data.store import BarStore
from algo_dashboard.db import Database
from algo_dashboard.services import data_sync as ds
from algo_dashboard.services import data_sync_config

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)
N_TASKS = 9


def _bars():
    idx = pd.DatetimeIndex([pd.Timestamp("2026-12-01"), pd.Timestamp("2026-12-02")]).tz_localize("Asia/Kolkata")
    return pd.DataFrame({"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10}, index=idx)


class SlowClient:
    """Thread-safe; remembers how many requests were in flight at once."""

    def __init__(self, delay=0.05, error=None):
        self.delay, self.error = delay, error
        self.lock = threading.Lock()
        self.in_flight = self.max_in_flight = 0
        self.seen: list[str] = []

    def historical_daily(self, security_id, *a, **k):
        with self.lock:
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            self.seen.append(security_id)
        try:
            time.sleep(self.delay)
            if self.error is not None:
                raise self.error
            return _bars()
        finally:
            with self.lock:
                self.in_flight -= 1


@pytest.fixture
def env(tmp_path):
    db = Database(tmp_path / "algo.db")
    data_sync_config.put(db, {"live_universe": "", "timeframes": ["daily"], "backfill_cap": 0})  # only the tasks queued here run
    tasks = [ds.PlannedTask(40, 0, f"S{i}", str(100 + i), "NSE_EQ", "daily", "2026-12-01", "2026-12-09", "backfill")
             for i in range(N_TASKS)]
    ds.enqueue(db, tasks)
    return tmp_path, db


def _states(db):
    with db.connection() as conn:
        return [r["state"] for r in conn.execute("SELECT state FROM sync_tasks")]


def _sync(env, client, workers):
    tmp, db = env
    return ds.sync_once(db, tmp, client_factory=lambda: client, owner="cli:1", clock=ReplayClock(NOW), workers=workers)


def test_one_worker_is_serial_and_unchanged(env):
    client = SlowClient(delay=0.01)
    rc, rep = _sync(env, client, 1)
    assert rc == 0 and client.max_in_flight == 1 and _states(env[1]) == ["done"] * N_TASKS
    assert rep["results"]["done"] == N_TASKS


def test_several_workers_overlap_and_work_every_task_exactly_once(env):
    client = SlowClient()
    rc, rep = _sync(env, client, 3)
    assert rc == 0 and rep["state"] == "done" and rep["workers"] == 3
    assert 2 <= client.max_in_flight <= 3
    assert sorted(client.seen) == sorted(str(100 + i) for i in range(N_TASKS))  # none twice, none missed
    assert _states(env[1]) == ["done"] * N_TASKS and rep["results"]["done"] == N_TASKS
    assert len(BarStore(env[0]).symbols("daily")) == N_TASKS  # one curated file per series


def test_a_token_rejection_stops_every_worker(env):
    client = SlowClient(error=DhanAuthError("expired"))
    rc, rep = _sync(env, client, 3)
    assert rc == 2 and rep["state"] == "waiting_token"
    assert len(client.seen) <= 3  # at most one request per worker was already in flight
    assert _states(env[1]).count("done") == 0


def test_the_worker_count_is_validated(env):
    for bad in (0, 5):
        with pytest.raises(ValueError, match="workers"):
            _sync(env, SlowClient(), bad)


def test_cli_flag_is_range_checked(env, monkeypatch):
    monkeypatch.setenv("ALGO_DATA_DIR", str(env[0]))
    with pytest.raises(SystemExit) as ei:
        cli.main(["data-sync", "--once", "--workers", "9"])
    assert ei.value.code not in (0, None)
