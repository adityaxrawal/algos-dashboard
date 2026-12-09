"""M32.25 — SYN-* endpoints: status, run / pause / resume (Idempotency-Key), task list + retry, live bars merged."""

from __future__ import annotations

from datetime import datetime, time

import pandas as pd
import pytest
import requests
from test_m1_data_layer import _LocalUvicorn, v1_env  # noqa: F401 - fixture

from algo_dashboard.clock import IST, utc_iso, utc_now
from algo_dashboard.data.live_store import LiveStore
from algo_dashboard.data.store import BarStore
from algo_dashboard.db import Database
from algo_dashboard.services import data_sync


@pytest.fixture
def api(v1_env):  # noqa: F811
    from algo_dashboard.api import app

    with _LocalUvicorn(app) as srv:
        yield srv.base_url + "/api/v1", v1_env, Database(v1_env / "algo.db")


def _task(db, state, sym="AAA", sid="1", end="2026-12-09"):
    now = utc_iso()
    with db.transaction() as conn:
        cur = conn.execute("INSERT INTO sync_tasks (security_id, symbol, segment, tf, window_start, window_end, kind, "
                           "priority, state, last_error, created_at, updated_at) VALUES (?, ?, 'NSE_EQ', 'daily', "
                           "'2026-12-01', ?, 'increment', 40, ?, ?, ?, ?)",
                           (sid, sym, end, state, "boom" if state == "failed" else None, now, now))
        return cur.lastrowid


def test_status_shape(api):
    base, _, db = api
    _task(db, "queued")
    body = requests.get(f"{base}/data/sync", timeout=10).json()
    assert body["state"] == "syncing" and body["tasks"]["queued"] == 1 and body["progress"]["open"] == 1
    assert {"used", "allotment", "left"} <= set(body["budget"]) and body["enabled"] is False
    assert body["live"] == {"running": False, "last_refresh": None} or body["live"]["running"] is False


def test_pause_resume_need_a_key_and_replay(api):
    base, _, db = api
    assert requests.post(f"{base}/data/sync/pause", timeout=10).status_code == 400
    r = requests.post(f"{base}/data/sync/pause", headers={"Idempotency-Key": "k1"}, timeout=10)
    assert r.json() == {"paused": True}
    assert requests.get(f"{base}/data/sync", timeout=10).json()["state"] == "paused"
    again = requests.post(f"{base}/data/sync/pause", headers={"Idempotency-Key": "k1"}, timeout=10)
    assert again.headers.get("Idempotency-Replayed") == "true"
    assert requests.post(f"{base}/data/sync/run", headers={"Idempotency-Key": "r1"}, timeout=10).status_code == 409
    requests.post(f"{base}/data/sync/resume", headers={"Idempotency-Key": "k2"}, timeout=10)
    assert data_sync.get_state(db).get("paused") is False


def test_run_starts_a_one_shot_when_nobody_leads(api, monkeypatch):
    base, _, _ = api
    started = []
    monkeypatch.setattr(data_sync, "sync_once", lambda *a, **k: started.append(k["owner"]) or (0, {}))
    r = requests.post(f"{base}/data/sync/run", headers={"Idempotency-Key": "r2"}, timeout=10)
    assert r.status_code == 200 and r.json()["mode"] in ("started", "planned")


def test_tasks_filter_and_retry(api):
    base, _, db = api
    failed = _task(db, "failed")
    done = _task(db, "done", sym="BBB", sid="2")
    items = requests.get(f"{base}/data/sync/tasks", params={"state": "failed"}, timeout=10).json()["items"]
    assert [t["id"] for t in items] == [failed] and items[0]["last_error"] == "boom"
    assert requests.get(f"{base}/data/sync/tasks", params={"state": "nope"}, timeout=10).status_code == 400
    assert requests.post(f"{base}/data/sync/tasks/{failed}/retry", timeout=10).json() == {"id": failed, "state": "queued"}
    assert requests.post(f"{base}/data/sync/tasks/{done}/retry", timeout=10).status_code == 409
    assert requests.post(f"{base}/data/sync/tasks/99999/retry", timeout=10).status_code == 404


def test_live_bars_merge_official_and_provisional(api):
    base, data_dir, _ = api
    (data_dir / "instruments").mkdir(exist_ok=True)
    (data_dir / "instruments" / "NSE_EQ.csv").write_text(
        "exch_id,segment,security_id,underlying_symbol,series\nNSE,E,1,AAA,EQ\n")
    day = utc_now().astimezone(IST).date()
    m = [datetime.combine(day, time(9, 15 + i), tzinfo=IST) for i in range(3)]
    LiveStore(data_dir / "state" / "live.db").write_bars(
        [{"security_id": "1", "segment": "NSE_EQ", "minute": t, "open": 1, "high": 2, "low": 1, "close": 2, "volume": 5,
          "ticks": 1} for t in m], source="ws")
    off = pd.DataFrame({"open": 9.0, "high": 9.0, "low": 9.0, "close": 9.0, "volume": 50},
                       index=pd.DatetimeIndex([pd.Timestamp(m[0]).tz_convert("Asia/Kolkata")]))
    BarStore(data_dir).save("AAA", off, "1m", raw=False)
    items = requests.get(f"{base}/data/live/bars", params={"symbol": "AAA"}, timeout=10).json()["items"]
    assert [(i["source"], i["provisional"]) for i in items] == [("official", False), ("ws", True), ("ws", True)]
    assert items[0]["close"] == 9.0 and items[0]["time"].endswith("Z")
    assert requests.get(f"{base}/data/live/bars", params={"symbol": "ZZZ"}, timeout=10).status_code == 404
    assert requests.get(f"{base}/data/live/bars", params={"symbol": "AAA", "from": "x"}, timeout=10).status_code == 400
