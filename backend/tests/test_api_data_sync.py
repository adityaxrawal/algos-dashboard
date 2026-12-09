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
    assert body["state"] == "off" and body["tasks"]["queued"] == 1 and body["progress"]["open"] == 1  # nobody works it
    from algo_dashboard.services import data_sync_config

    data_sync_config.put(db, {"enabled": True})
    assert requests.get(f"{base}/data/sync", timeout=10).json()["state"] == "syncing"
    data_sync_config.put(db, {"enabled": False})
    _task(db, "failed", sym="CCC", sid="3")
    assert requests.get(f"{base}/data/sync", timeout=10).json()["state"] == "error"  # failures show even when off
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


def test_status_detail_for_the_f6_panel(api):
    base, data_dir, db = api
    _task(db, "failed")
    _task(db, "queued", sym="BBB", sid="2")
    with db.transaction() as conn:
        conn.execute("UPDATE sync_tasks SET kind = 'rebase' WHERE symbol = 'BBB'")
        conn.execute("INSERT INTO bar_series (security_id, symbol, tf, last_official_ts, updated_at) VALUES "
                     "('1', 'AAA', 'daily', '2026-12-08T10:00:00Z', 'x')")
    store = LiveStore(data_dir / "state" / "live.db")
    store.write_bars([{"security_id": "1", "segment": "NSE_EQ", "minute": datetime(2026, 12, 9, 9, 15, tzinfo=IST),
                       "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1, "ticks": 1}], source="ws")
    body = requests.get(f"{base}/data/sync", timeout=10).json()
    assert body["timeframes"] == [{"tf": "daily", "series": 1, "last_official": "2026-12-08T10:00:00Z", "open": 1,
                                   "failed": 1, "done_today": 0}]
    assert [r["symbol"] for r in body["rebases"]] == ["BBB"]
    assert body["provisional_days"][0]["day"] == "2026-12-09" and body["provisional_days"][0]["bars"] == 1
    assert body["agreement"] == []


def test_live_store_summary_reports_agreement(tmp_path):
    store = LiveStore(tmp_path / "live.db")
    mins = [datetime(2026, 12, 9, 9, 15 + i, tzinfo=IST) for i in range(4)]
    store.write_bars([{"security_id": "1", "segment": "NSE_EQ", "minute": t, "open": 10, "high": 10, "low": 10,
                       "close": 10 + (i == 3), "volume": 5, "ticks": 1} for i, t in enumerate(mins)], source="ws")
    official = pd.DataFrame({"open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0, "volume": 10},
                            index=pd.DatetimeIndex([pd.Timestamp(t) for t in mins]).tz_convert("Asia/Kolkata"))
    store.official_done("1", ["2026-12-09"], official)
    s = store.summary()
    assert s["provisional_days"] == []  # superseded by the official bars
    (row,) = s["agreement"]
    assert (row["both_bars"], row["close_match_pct"], row["volume_ratio"]) == (4, 75.0, 0.5)


def test_settings_read_and_partial_update(api):
    base, _, _ = api
    got = requests.get(f"{base}/settings/data-sync", timeout=10).json()
    assert got["settings"]["enabled"] is False and got["defaults"]["eod_ready_time"] == "16:15"
    r = requests.put(f"{base}/settings/data-sync", json={"enabled": True, "backfill_cap": 10}, timeout=10)
    assert r.status_code == 200 and r.json()["settings"]["enabled"] is True and r.json()["settings"]["backfill_cap"] == 10
    assert r.json()["settings"]["live_capture"] is False  # untouched keys keep their values
    bad = requests.put(f"{base}/settings/data-sync", json={"background_rate": 9}, timeout=10)
    assert bad.status_code == 400 and "background_rate" in bad.json()["error"]["message"]
    assert requests.put(f"{base}/settings/data-sync", json={"nope": 1}, timeout=10).status_code == 400
    assert requests.get(f"{base}/settings/data-sync", timeout=10).json()["settings"]["backfill_cap"] == 10
