"""M32.13 — durable task queue + worker.

Leased tasks; raw first -> curate -> catalog, so a crash after any step resumes without refetching; token errors park
the task as `waiting_token`; network failures requeue and 5 in a row open a 5-minute circuit; an increment never
shrinks an existing curated series (no legacy snapshot -> the task fails and says why)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from algo_dashboard.clock import ReplayClock
from algo_dashboard.data.catalog import refresh
from algo_dashboard.data.dhan_client import DhanAPIError, DhanAuthError
from algo_dashboard.data.raw_store import RawStore
from algo_dashboard.data.store import BarStore
from algo_dashboard.db import Database
from algo_dashboard.services import data_sync as ds

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)  # 20:30 IST


def _bars(days: list[str]) -> pd.DataFrame:
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in days]).tz_localize("Asia/Kolkata")
    n = len(idx)
    return pd.DataFrame({"open": [100.0] * n, "high": [101.0] * n, "low": [99.0] * n, "close": [100.5] * n,
                         "volume": [1000] * n}, index=idx)


class FakeClient:
    def __init__(self, frame=None, error=None):
        self.frame, self.error, self.calls = frame, error, []

    def historical_daily(self, security_id, exchange_segment, instrument, from_date, to_date, **_):
        self.calls.append(("daily", security_id, exchange_segment, instrument, from_date, to_date))
        if self.error is not None:
            raise self.error
        return self.frame

    def intraday_minute(self, security_id, exchange_segment, instrument, from_date, to_date, interval=5, **_):
        self.calls.append((f"{interval}m", security_id, exchange_segment, instrument, from_date, to_date))
        if self.error is not None:
            raise self.error
        return self.frame


def _task(kind="backfill", start="2026-12-01", end="2026-12-09", tf="daily"):
    return ds.PlannedTask(priority=40, tf_rank=0, symbol="AAA", security_id="1", segment="NSE_EQ", tf=tf,
                          window_start=start, window_end=end, kind=kind)


@pytest.fixture
def env(tmp_path):
    (tmp_path / "instruments").mkdir()
    (tmp_path / "instruments" / "NSE_EQ.csv").write_text(
        "exch_id,segment,security_id,underlying_symbol,series\nNSE,E,1,AAA,EQ\n")
    db = Database(tmp_path / "algo.db")
    clock = ReplayClock(NOW)
    return tmp_path, db, clock


def _worker(env, client, **kw):
    tmp, db, clock = env
    return ds.SyncWorker(db, tmp, client_factory=lambda: client, clock=clock, owner="w1", **kw)


def _states(db):
    with db.connection() as conn:
        return [r["state"] for r in conn.execute("SELECT state FROM sync_tasks ORDER BY id")]


def test_a_backfill_goes_raw_then_curated_then_catalog(env):
    tmp, db, _ = env
    ds.enqueue(db, [_task()])
    client = FakeClient(_bars(["2026-12-01", "2026-12-02", "2026-12-03"]))
    assert _worker(env, client).run_once() == "done"
    assert client.calls == [("daily", "1", "NSE_EQ", "EQUITY", "2026-12-01", "2026-12-09")]
    assert [e["request_id"] for e in RawStore(tmp).manifest("daily")] == ["sync-1-backfill"]
    assert len(BarStore(tmp).load("AAA", "daily")) == 3
    assert [s.last_ts for s in ds.load_series(db)] == ["2026-12-02T18:30:00.000000Z"]
    assert _states(db) == ["done"]
    assert _worker(env, client).run_once() == "idle"


def test_index_and_intraday_requests(env):
    _, db, _ = env
    ds.enqueue(db, [ds.PlannedTask(20, 1, "NIFTY", "13", "IDX_I", "1m", "2026-12-08", "2026-12-09", "increment")])
    client = FakeClient(_bars([]))
    _worker(env, client).run_once()
    assert client.calls == [("1m", "13", "IDX_I", "INDEX", "2026-12-08", "2026-12-09")]


@pytest.mark.parametrize("crash_after", ["raw", "curate"])
def test_a_crash_after_any_step_resumes_without_refetching(env, crash_after, monkeypatch):
    tmp, db, clock = env
    ds.enqueue(db, [_task()])
    client = FakeClient(_bars(["2026-12-01", "2026-12-02"]))
    w = _worker(env, client)

    def boom(*_a, **_k):
        raise SystemExit("killed")

    monkeypatch.setattr(ds, "_curate" if crash_after == "raw" else "_catalog", boom)
    with pytest.raises(SystemExit):
        w.run_once()
    monkeypatch.undo()
    assert _states(db) == ["leased"]
    assert _worker(env, client).run_once() == "idle"  # the lease is still live: nobody else takes it
    clock.advance(timedelta(seconds=ds.TASK_LEASE_S + 1))
    assert _worker(env, client).run_once() == "done"
    assert len(client.calls) == 1  # resumed from its raw file
    assert len(BarStore(tmp).load("AAA", "daily")) == 2 and _states(db) == ["done"]


def test_token_error_parks_the_task(env):
    _, db, _ = env
    ds.enqueue(db, [_task()])
    assert _worker(env, FakeClient(error=DhanAuthError("token expired"))).run_once() == "waiting_token"
    assert _states(db) == ["waiting_token"]
    assert ds.release_waiting_token(db) == 1 and _states(db) == ["queued"]


def test_network_failures_requeue_and_open_the_circuit(env):
    _, db, clock = env
    ds.enqueue(db, [_task()])
    down = FakeClient(error=DhanAPIError("down", error_code="DHAN_UNAVAILABLE", retryable=True))
    w = _worker(env, down)
    for _ in range(ds.CIRCUIT_FAILURES):
        assert w.run_once() == "network"
        assert _states(db) == ["queued"]
    assert w.run_once() == "circuit_open" and len(down.calls) == ds.CIRCUIT_FAILURES
    clock.advance(timedelta(seconds=ds.CIRCUIT_OPEN_S + 1))
    down.error, down.frame = None, _bars(["2026-12-01"])
    assert w.run_once() == "done"


def test_a_bad_request_fails_the_task(env):
    _, db, _ = env
    ds.enqueue(db, [_task()])
    bad = FakeClient(error=DhanAPIError("bad security", error_code="DHAN_REQUEST_FAILED", retryable=False))
    assert _worker(env, bad).run_once() == "failed"
    with db.connection() as conn:
        row = conn.execute("SELECT state, last_error FROM sync_tasks").fetchone()
    assert row["state"] == "failed" and "bad security" in row["last_error"]


def test_budget_exhausted_requeues_and_pauses(env):
    from algo_dashboard.data.dhan_budget import BudgetExhausted

    _, db, _ = env
    ds.enqueue(db, [_task()])
    assert _worker(env, FakeClient(error=BudgetExhausted("sync", 10, 10))).run_once() == "budget"
    assert _states(db) == ["queued"]


def test_an_increment_never_shrinks_the_curated_series(env):
    tmp, db, _ = env
    BarStore(tmp).save("AAA", _bars([f"2026-11-{d:02d}" for d in range(2, 28)]), "daily", raw=False)
    refresh(db, tmp)
    ds.enqueue(db, [_task(kind="increment", start="2026-12-08")])
    assert _worker(env, FakeClient(_bars(["2026-12-08", "2026-12-09"]))).run_once() == "failed"
    with db.connection() as conn:
        err = conn.execute("SELECT last_error FROM sync_tasks").fetchone()[0]
    assert "data-freeze-legacy" in err
    assert len(BarStore(tmp).load("AAA", "daily")) == 26  # untouched


def test_an_increment_on_a_frozen_series_extends_it(env):
    tmp, db, _ = env
    old = _bars([f"2026-11-{d:02d}" for d in range(2, 28)])
    BarStore(tmp).save("AAA", old, "daily", raw=False)
    legacy = tmp / "raw" / "legacy" / "bars_daily"
    legacy.mkdir(parents=True)
    BarStore(tmp).load("AAA", "daily").to_parquet(legacy / "AAA.parquet")
    refresh(db, tmp)
    ds.enqueue(db, [_task(kind="increment", start="2026-11-27")])
    assert _worker(env, FakeClient(_bars(["2026-11-27", "2026-12-08", "2026-12-09"]))).run_once() == "done"
    assert len(BarStore(tmp).load("AAA", "daily")) == 28


def test_run_forever_works_only_as_leader_and_stops(env):
    import threading

    _, db, _ = env
    ds.enqueue(db, [_task()])
    client = FakeClient(_bars(["2026-12-01"]))
    w = _worker(env, client)
    stop = threading.Event()
    leader = {"on": False}
    t = threading.Thread(target=w.run_forever, args=(stop, lambda: leader["on"]), kwargs={"idle_s": 0.01, "pause_s": 0.01})
    t.start()
    try:
        for _ in range(50):
            stop.wait(0.01)
        assert client.calls == []
        leader["on"] = True
        for _ in range(500):
            if _states(db) == ["done"]:
                break
            stop.wait(0.01)
        assert _states(db) == ["done"]
    finally:
        stop.set()
        t.join(timeout=2)
    assert not t.is_alive()
