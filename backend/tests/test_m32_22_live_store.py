"""M32.22 — live.db: own schema, one transaction per minute, precedence official > intraday_fetch > ws, hand-over
after the official fetch (superseded + agreement, or kept and flagged when it failed), 10-day retention, concurrent
write/read."""

from __future__ import annotations

import threading
from datetime import date, datetime, time, timedelta, timezone

import pandas as pd
import pytest

from algo_dashboard.clock import IST
from algo_dashboard.data.layout import DataLayout
from algo_dashboard.data.live_bars import Bar
from algo_dashboard.data.live_store import LiveStore
from algo_dashboard.data.store import BarStore

DAY = date(2026, 12, 9)


def _m(hh, mm, day=DAY):
    return datetime.combine(day, time(hh, mm), tzinfo=IST)


def _bar(mm, close=100.0, vol=10, sid="1", day=DAY, hh=9):
    return Bar(sid, "NSE_EQ", _m(hh, mm, day), close, close + 1, close - 1, close, vol, 1)


@pytest.fixture
def store(tmp_path):
    return LiveStore(DataLayout(tmp_path))


def test_own_schema_and_decimal_text_prices(store, tmp_path):
    assert store.path == tmp_path / "state" / "live.db" and store.version() == 1
    store.write_bars([_bar(15, close=101.05000305)])
    import sqlite3

    row = sqlite3.connect(store.path).execute("SELECT open, close, typeof(close), day FROM live_bars").fetchone()
    assert row == ("101.05", "101.05", "text", "2026-12-09")
    assert LiveStore(DataLayout(tmp_path)).version() == 1  # reopening applies nothing twice


def test_intraday_fetch_beats_ws_and_official_beats_both(store):
    store.write_bars([_bar(15, 100), _bar(16, 101), _bar(17, 102)], source="ws")
    store.write_bars([_bar(16, 111)], source="intraday_fetch")
    live = store.read("1", _m(9, 0), _m(10, 0))
    assert list(live["close"]) == [100.0, 111.0, 102.0] and list(live["source"]) == ["ws", "intraday_fetch", "ws"]
    official = pd.DataFrame({"open": [120.0], "high": [121.0], "low": [119.0], "close": [120.0], "volume": [5]},
                            index=pd.DatetimeIndex([_m(9, 17)]).tz_convert("UTC"))
    got = store.merged(official, "1", _m(9, 0), _m(10, 0))
    assert list(got["close"]) == [100.0, 111.0, 120.0]
    assert list(got["source"]) == ["ws", "intraday_fetch", "official"]
    assert list(got["provisional"]) == [True, True, False]


def test_handover_supersedes_and_measures_agreement(store, tmp_path):
    store.write_bars([_bar(15, 100.0, 10), _bar(16, 101.0, 20), _bar(17, 102.0, 30)])
    official = pd.DataFrame({"open": [100.0, 101.0], "high": [101.0, 102.0], "low": [99.0, 100.0],
                             "close": [100.05, 109.0], "volume": [12, 18]},
                            index=pd.DatetimeIndex([_m(9, 15), _m(9, 16)]))
    BarStore(tmp_path).save("AAA", official, "1m", raw=False)
    task = {"tf": "1m", "security_id": "1", "symbol": "AAA", "window_start": "2026-12-08", "window_end": "2026-12-09"}
    rep = store.after_official(task, "done", tmp_path)
    assert rep["2026-12-09"] == {"live_bars": 3, "official_bars": 2, "both_bars": 2, "close_within_tick": 1,
                                 "live_volume": 60, "official_volume": 30}
    assert store.read("1", _m(9, 0), _m(10, 0)).empty  # superseded
    assert len(store.read("1", _m(9, 0), _m(10, 0), include_superseded=True)) == 3
    assert store.agreement("2026-12-09")[0]["both_bars"] == 2
    assert store.after_official({**task, "tf": "daily"}, "done", tmp_path) is None


def test_a_failed_official_fetch_keeps_the_provisional_bars_flagged(store, tmp_path):
    store.write_bars([_bar(15), _bar(16)])
    task = {"tf": "1m", "security_id": "1", "symbol": "AAA", "window_start": "2026-12-09", "window_end": "2026-12-09"}
    assert store.after_official(task, "failed", tmp_path) == {"flagged": 2}
    live = store.read("1", _m(9, 0), _m(10, 0))
    assert len(live) == 2 and live["official_failed"].all()


def test_retention_keeps_ten_trading_days(store):
    days = [date(2026, 11, 20) + timedelta(days=i) for i in range(25)]
    trading = [d for d in days if store.calendar.is_trading_day(d)]
    for d in trading:
        store.write_bars([_bar(15, day=d)])
    removed = store.prune(trading[-1])
    assert removed == len(trading) - 10
    import sqlite3

    left = sorted(r[0] for r in sqlite3.connect(store.path).execute("SELECT DISTINCT day FROM live_bars"))
    assert left == [d.isoformat() for d in trading[-10:]]


def test_concurrent_minute_writes_and_reads(store):
    errors = []
    stop = threading.Event()

    def writer():
        try:
            for mm in range(60):
                store.write_bars([_bar(mm % 60, sid=str(s), hh=10 + mm // 60) for s in range(1, 521)])
        except Exception as e:  # noqa: BLE001
            errors.append(e)
        finally:
            stop.set()

    def reader():
        try:
            while not stop.is_set():
                store.read("7", _m(9, 0), _m(12, 0))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=writer)] + [threading.Thread(target=reader) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert errors == []
    assert len(store.read("7", _m(9, 0), _m(12, 0))) == 60


def test_the_worker_hands_over_after_a_1m_task(tmp_path):
    from algo_dashboard.clock import ReplayClock
    from algo_dashboard.db import Database
    from algo_dashboard.services import data_sync as ds

    (tmp_path / "instruments").mkdir()
    (tmp_path / "instruments" / "NSE_EQ.csv").write_text(
        "exch_id,segment,security_id,underlying_symbol,series\nNSE,E,1,AAA,EQ\n")
    db = Database(tmp_path / "algo.db")
    LiveStore(DataLayout(tmp_path)).write_bars([_bar(15), _bar(16)])
    ds.enqueue(db, [ds.PlannedTask(30, 2, "AAA", "1", "NSE_EQ", "1m", "2026-12-09", "2026-12-09", "backfill")])

    class Client:
        def intraday_minute(self, *a, **k):
            idx = pd.DatetimeIndex([_m(9, 15), _m(9, 16)])
            return pd.DataFrame({"open": [100.0, 100], "high": [101.0, 101], "low": [99.0, 99], "close": [100.0, 100],
                                 "volume": [10, 10]}, index=idx)

    w = ds.SyncWorker(db, tmp_path, client_factory=Client, clock=ReplayClock(datetime(2026, 12, 9, 12, tzinfo=timezone.utc)),
                      after_task=ds.live_handover(tmp_path))
    assert w.run_once() == "done"
    store = LiveStore(DataLayout(tmp_path))
    assert store.read("1", _m(9, 0), _m(10, 0)).empty and store.agreement("2026-12-09")[0]["close_within_tick"] == 2
