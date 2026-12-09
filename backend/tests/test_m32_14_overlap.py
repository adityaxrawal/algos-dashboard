"""M32.14 — the overlap session tells a late revision from a corporate action / re-adjustment.

A constant OHLC ratio != 1 across the overlap -> adjustment -> the task becomes a full `rebase` (event logged); any
other difference -> revision -> the later fetch replaces it; within 1 tick / 0.01 % -> match."""

from __future__ import annotations

import pandas as pd
import pytest
from test_m32_13_worker import FakeClient, _bars, _task, _worker, env  # noqa: F401  (fixture)

from algo_dashboard.data.curate import classify_overlap
from algo_dashboard.data.store import BarStore
from algo_dashboard.db import StateRepository
from algo_dashboard.services import data_sync as ds


def _frame(rows, start="2026-12-07"):
    idx = pd.date_range(start, periods=len(rows), freq="D", tz="Asia/Kolkata")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"], index=idx)


OLD = _frame([[1000.0, 1010.0, 990.0, 1005.0, 5000], [1005.0, 1020.0, 1000.0, 1015.0, 6000]])


@pytest.mark.parametrize(("new", "kind", "ratio"), [
    (OLD.assign(open=OLD.open / 2, high=OLD.high / 2, low=OLD.low / 2, close=OLD.close / 2), "adjustment", 0.5),  # 1:2 split
    (OLD.assign(open=OLD.open / 1.5, high=OLD.high / 1.5, low=OLD.low / 1.5, close=OLD.close / 1.5),
     "adjustment", 0.6667),                                                                                       # 1:2 bonus
    (OLD.assign(volume=OLD.volume + 250), "revision", None),                                                     # late volume
    (OLD.assign(close=[1005.0, 1011.0]), "revision", None),                                                      # Dhan break
    (OLD.assign(close=OLD.close + 0.05), "match", None),                                                         # one tick
    (OLD, "match", None),
    (_frame([[1.0, 1.0, 1.0, 1.0, 1]], start="2026-12-20"), "none", None),
])
def test_classify_overlap(new, kind, ratio):
    got = classify_overlap(OLD, new)
    assert got["kind"] == kind
    if ratio is not None:
        assert got["ratio"] == pytest.approx(ratio, abs=1e-4)


def _frozen(tmp, frame):
    BarStore(tmp).save("AAA", frame, "daily", raw=False)
    legacy = tmp / "raw" / "legacy" / "bars_daily"
    legacy.mkdir(parents=True)
    BarStore(tmp).load("AAA", "daily").to_parquet(legacy / "AAA.parquet")


def test_an_adjusted_overlap_turns_the_task_into_a_rebase(env):  # noqa: F811
    tmp, db, _ = env
    old = _bars([f"2026-11-{d:02d}" for d in range(2, 28)])
    _frozen(tmp, old)
    ds.enqueue(db, [_task(kind="increment", start="2026-11-27")])
    halved = _bars(["2026-11-27", "2026-12-08"])
    halved[["open", "high", "low", "close"]] /= 2
    client = FakeClient(halved)
    assert _worker(env, client).run_once() == "rebase"
    assert len(BarStore(tmp).load("AAA", "daily")) == 26  # nothing mixed in
    with db.connection() as conn:
        row = dict(conn.execute("SELECT kind, state, window_start, window_end FROM sync_tasks").fetchone())
    assert row == {"kind": "rebase", "state": "queued", "window_start": ds.DAILY_HISTORY_START.isoformat(),
                   "window_end": "2026-12-09"}
    ev = [e for e in StateRepository(db).list_events(limit=10) if e["event_type"] == "data_sync.rebase"]
    assert len(ev) == 1
    full = _bars([f"2026-11-{d:02d}" for d in range(2, 28)] + ["2026-12-08"])
    full[["open", "high", "low", "close"]] /= 2
    client.frame = full
    assert _worker(env, client).run_once() == "done"
    assert len(client.calls) == 2 and client.calls[1][4] == ds.DAILY_HISTORY_START.isoformat()
    cur = BarStore(tmp).load("AAA", "daily")
    assert len(cur) == 27 and float(cur["close"].iloc[0]) == pytest.approx(50.25)


def test_a_revised_overlap_is_replaced(env):  # noqa: F811
    tmp, db, _ = env
    _frozen(tmp, _bars([f"2026-11-{d:02d}" for d in range(2, 28)]))
    ds.enqueue(db, [_task(kind="increment", start="2026-11-27")])
    new = _bars(["2026-11-27", "2026-12-08"])
    new.loc[new.index[0], "volume"] = 4321
    assert _worker(env, FakeClient(new)).run_once() == "done"
    cur = BarStore(tmp).load("AAA", "daily")
    assert len(cur) == 27 and int(cur["volume"].iloc[-2]) == 4321
