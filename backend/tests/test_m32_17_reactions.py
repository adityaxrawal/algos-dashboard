"""M32.17 — token and settings reactions.

An expired token parks the queue after ONE request (no retry storm) and the worker resumes once new credentials are
stored; settings (enabled, budget share, rate) apply at the next tick without a restart; bad settings are refused."""

from __future__ import annotations

import threading

import pytest
from test_m32_13_worker import FakeClient, _bars, _states, _task, env  # noqa: F401  (fixture)

from algo_dashboard.data.dhan_budget import DhanBudget
from algo_dashboard.data.dhan_client import DhanAuthError
from algo_dashboard.db import Database
from algo_dashboard.services import broker, data_sync, data_sync_config, instance


def test_an_expired_token_costs_one_request_then_resumes_on_new_credentials(env):  # noqa: F811
    tmp, db, clock = env
    data_sync.enqueue(db, [_task(), data_sync.PlannedTask(**{**_task().__dict__, "security_id": "2", "symbol": "BBB"}),
                           data_sync.PlannedTask(**{**_task().__dict__, "security_id": "3", "symbol": "CCC"})])
    gen = {"n": 1}
    client = FakeClient(error=DhanAuthError("token expired"))
    w = data_sync.SyncWorker(db, tmp, client_factory=lambda: client, clock=clock, owner="w",
                             credentials_generation=lambda: gen["n"])
    assert w.run_once() == "waiting_token"
    for _ in range(5):
        assert w.run_once() == "waiting_token"
    assert len(client.calls) == 1 and _states(db) == ["waiting_token", "queued", "queued"]
    gen["n"] = 2
    client.error, client.frame = None, _bars(["2026-12-01"])
    assert w.run_once() == "done"
    assert _states(db)[0] == "done"


def test_storing_credentials_bumps_the_generation_and_emits(tmp_path, monkeypatch):
    from algo_dashboard.data.ws_feed import TELEMETRY_BUS

    seen = []
    monkeypatch.setattr(TELEMETRY_BUS, "emit", lambda t, p, **k: seen.append((t, p)))
    monkeypatch.setenv("DHAN_CLIENT_ID", "x")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "y")
    before = broker.credentials_generation()
    broker.store_credentials("1100000001", "a" * 40, env_file=tmp_path / ".env")
    assert broker.credentials_generation() == before + 1
    assert [t for t, _ in seen] == ["credentials_changed"]
    assert "a" * 40 not in repr(seen)


def test_leader_follows_the_enabled_switch(tmp_path):
    db = Database(tmp_path / "algo.db")
    wanted = {"on": False}
    hb = instance.LeaderHeartbeat(instance.SyncLeader(db, owner="server:x"), every_s=0.01, wanted=lambda: wanted["on"])
    probe = instance.SyncLeader(db, owner="cli")
    hb.start()
    try:
        stop = threading.Event()
        stop.wait(0.05)
        assert probe.holder() is None
        wanted["on"] = True
        for _ in range(200):
            if probe.holder() == "server:x":
                break
            stop.wait(0.01)
        assert probe.holder() == "server:x"
        wanted["on"] = False
        for _ in range(200):
            if probe.holder() is None:
                break
            stop.wait(0.01)
        assert probe.holder() is None
    finally:
        hb.stop()


def test_budget_settings_apply_to_the_live_budget(tmp_path):
    b = DhanBudget(tmp_path / "b.db")
    data_sync.apply_budget({**data_sync_config.defaults(), "daily_allotment": 9000, "background_rate": 1.5}, budget=b)
    assert b.allotments["sync"] == 9000 and b.background_rate == 1.5
    assert b._rates("data", "sync")["data:background"] == 1.5


@pytest.mark.parametrize("bad", [
    {"enabled": "yes"}, {"eod_ready_time": "25:00"}, {"eod_ready_time": "15:00"}, {"background_rate": 4},
    {"background_rate": 0}, {"daily_allotment": 99000}, {"daily_allotment": -1}, {"timeframes": ["2h"]},
    {"timeframes": []}, {"backfill_cap": 5000}, {"ltt_epoch": "local"}, {"live_universe": "../x"}, {"nope": 1},
])
def test_bad_settings_are_refused(tmp_path, bad):
    db = Database(tmp_path / "algo.db")
    with pytest.raises(ValueError):
        data_sync_config.put(db, bad)
    assert data_sync_config.get(db) == data_sync_config.defaults()


def test_good_settings_are_stored(tmp_path):
    db = Database(tmp_path / "algo.db")
    data_sync_config.put(db, {"enabled": True, "eod_ready_time": "17:30", "background_rate": 2, "timeframes": ["daily"]})
    cfg = data_sync_config.get(db)
    assert cfg["enabled"] is True and cfg["eod_ready_time"] == "17:30" and cfg["timeframes"] == ["daily"]
