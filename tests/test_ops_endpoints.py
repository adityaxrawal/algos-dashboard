"""Presets (STR-04..07), settings (SET-01/02), alerts (SET-06..08, ALR-01), orders (ORD-01..04)."""

from __future__ import annotations

import time
import uuid

import pytest
import requests
import test_backtest_api as _api
from test_backtest_api import _LocalUvicorn

from algo_dashboard.db import Database
from algo_dashboard.strategies import registry

env = _api.env


@pytest.fixture()
def srv(env):
    import algo_dashboard.api as api_mod

    registry.discover()
    with _LocalUvicorn(api_mod.app) as s:
        yield f"{s.base_url}/api/v1", env


def _k() -> dict:
    return {"Idempotency-Key": str(uuid.uuid4())}


# ---- presets ------------------------------------------------------------------


def test_presets_crud_validation_and_conflict(srv):
    base, _ = srv
    sid = "reference-sma"
    assert requests.get(f"{base}/strategies/{sid}/presets", timeout=10).json()["items"] == []
    r = requests.post(f"{base}/strategies/{sid}/presets", json={"name": "fast", "params": {"fast": 3, "slow": 9, "qty": 2}}, timeout=10)
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["params"]["fast"] == 3 and p["params"]["qty"] == 2 and p["params"]["slow"] == 9
    # invalid params / duplicate name (case-insensitive) / unknown strategy
    assert requests.post(f"{base}/strategies/{sid}/presets", json={"name": "bad", "params": {"fast": 9, "slow": 3}}, timeout=10).status_code == 400
    assert requests.post(f"{base}/strategies/{sid}/presets", json={"name": "FAST", "params": {}}, timeout=10).status_code == 409
    assert requests.get(f"{base}/strategies/ghost/presets", timeout=10).status_code == 404
    u = requests.put(f"{base}/strategies/{sid}/presets/{p['preset_id']}", json={"name": "fast2", "params": {"fast": 4, "slow": 10}}, timeout=10)
    assert u.status_code == 200 and u.json()["name"] == "fast2" and u.json()["params"]["fast"] == 4
    assert requests.delete(f"{base}/strategies/{sid}/presets/{p['preset_id']}", timeout=10).status_code == 204
    assert requests.delete(f"{base}/strategies/{sid}/presets/{p['preset_id']}", timeout=10).status_code == 404


# ---- settings (SET-01/02) -------------------------------------------------------


def test_settings_defaults_roundtrip_and_sanitized(srv, monkeypatch):
    base, _ = srv
    monkeypatch.setenv("SMTP_PASSWORD", "hunter2-secret")
    s = requests.get(f"{base}/settings", timeout=10).json()
    assert s["defaults"]["timezone_display"] == "IST" and s["defaults"]["default_capital"] == "1000000"
    assert "hunter2" not in str(s) and "access_token" not in str(s)
    assert s["calendar"]["timezone"] == "Asia/Kolkata" and isinstance(s["calendar"]["upcoming_holidays"], list)
    ok = requests.put(f"{base}/settings", json={"default_capital": "250000", "default_slippage_bps": 7, "session": {"square_off": "15:10"}}, timeout=10)
    assert ok.status_code == 200
    d = ok.json()["defaults"]
    assert d["default_capital"] == "250000" and d["default_slippage_bps"] == 7.0 and d["session"]["square_off"] == "15:10"
    for bad in ({"default_capital": "-1"}, {"timezone_display": "UTC"}, {"default_slippage_bps": 5000}, {"nope": 1},
                {"session": {"entry_start": "15:00", "entry_end": "09:30"}}, {"session": {"entry_start": "9am"}}):
        assert requests.put(f"{base}/settings", json=bad, timeout=10).status_code == 400, bad


# ---- alerts (SET-06..08, ALR-01) -------------------------------------------------


def test_alert_settings_validation_gating_history_and_test_email(srv, monkeypatch):
    base, env = srv
    cfg = requests.get(f"{base}/settings/alerts", timeout=10).json()
    assert cfg["events"]["kill_switch"] is True and cfg["events"]["fill"] is False
    for bad in ({"recipients": ["not-an-email"]}, {"recipients": [f"a{i}@x.io" for i in range(11)]},
                {"daily_summary_time": "25:00"}, {"events": {"bogus": True}}, {"events": {"fill": "yes"}}, {"nope": 1}):
        assert requests.put(f"{base}/settings/alerts", json=bad, timeout=10).status_code == 400, bad
    ok = requests.put(f"{base}/settings/alerts", json={"recipients": ["me@example.com"], "events": {"fill": True, "error": False}}, timeout=10)
    assert ok.status_code == 200 and ok.json()["recipients"] == ["me@example.com"]

    # per-event gating at enqueue time
    from algo_dashboard.config import Settings
    from algo_dashboard.execution.email_outbox import AlertOutbox

    db = Database(env / "data" / "algo.db")
    ob = AlertOutbox(db, Settings.load())
    assert ob.enqueue(severity="error", subject="e", body="b", event="error") is None  # disabled above
    assert ob.enqueue(severity="info", subject="fill", body="b", event="fill")
    assert ob.enqueue(severity="error", subject="ks", body="b", event="kill_switch")

    # history: filters + keyset pagination
    allp = requests.get(f"{base}/alerts?limit=1", timeout=10).json()
    assert len(allp["items"]) == 1 and allp["has_more"] and allp["next_cursor"]
    nxt = requests.get(f"{base}/alerts?limit=1&cursor={allp['next_cursor']}", timeout=10).json()
    assert nxt["items"][0]["alert_id"] != allp["items"][0]["alert_id"]
    assert [a["subject"] for a in requests.get(f"{base}/alerts?severity=error", timeout=10).json()["items"]] == ["ks"]
    assert len(requests.get(f"{base}/alerts?status=PENDING", timeout=10).json()["items"]) == 2

    # SET-08: disabled without SMTP creds; with creds a job delivers to the configured recipients
    assert requests.post(f"{base}/settings/alerts/test", json={}, timeout=10).status_code == 412
    monkeypatch.setenv("SMTP_USER", "u@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "app-password")
    sent: list = []
    import algo_dashboard.execution.email_outbox as eo

    monkeypatch.setattr(eo, "_default_smtp_transport", lambda cfg, msg: sent.append(msg))
    r = requests.post(f"{base}/settings/alerts/test", json={}, timeout=10)
    assert r.status_code == 202
    deadline = time.monotonic() + 10
    job = {}
    while time.monotonic() < deadline:
        job = requests.get(f"{base}/system/jobs/{r.json()['job_id']}", timeout=5).json()
        if job["status"] in ("completed", "failed"):
            break
        time.sleep(0.1)
    assert job["status"] == "completed", job
    assert sent and sent[-1]["To"] == "me@example.com" and "SMTP Alert Verification" in sent[-1]["Subject"]


def test_daily_summary_and_event_emitters(tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from algo_dashboard.services import alerts as alerts_svc
    from algo_dashboard.services.alert_worker import AlertsWorker
    from algo_dashboard.services.deployments import DeploymentService

    db = Database(tmp_path / "algo.db")
    alerts_svc.put_config(db, {"events": {"daily_summary": True}, "daily_summary_time": "16:00"})
    w = AlertsWorker(db)
    ist = ZoneInfo("Asia/Kolkata")
    assert "summary" not in w.run_once(datetime(2026, 12, 1, 15, 59, tzinfo=ist))  # before the configured time
    assert w.run_once(datetime(2026, 12, 1, 16, 1, tzinfo=ist)).get("summary") is True
    assert "summary" not in w.run_once(datetime(2026, 12, 1, 17, 0, tzinfo=ist))  # once per day
    items, _ = alerts_svc.list_alerts(db, status=None, severity=None, limit=10, after=None)
    assert [i["subject"] for i in items] == ["Daily summary 2026-12-01"]
    assert "Realized P&L" in items[0]["body"]

    svc = DeploymentService(db, lambda d: None)
    svc.engage_kill_switch("drill")
    items, _ = alerts_svc.list_alerts(db, status=None, severity="error", limit=10, after=None)
    assert [i["subject"] for i in items] == ["KILL SWITCH ENGAGED"]
    svc.shutdown()


# ---- orders (ORD-01..04) -----------------------------------------------------------


class _OrdWorker:
    """Minimal worker with cancel/flatten hooks for the order endpoints."""

    def __init__(self, d, calls):
        self.d, self.calls = d, calls

    def preflight(self):
        return [{"id": "feed", "passed": True, "detail": "ok"}]

    def start(self):
        pass

    def pause(self):
        pass

    def resume(self):
        pass

    def stop(self, square_off=True):
        pass

    def alive(self):
        return True

    def cancel_order(self, broker_order_id):
        self.calls.append(("cancel", broker_order_id))
        return True

    def flatten(self, symbol):
        self.calls.append(("flatten", symbol))
        return {"symbol": symbol, "ok": True}


def _ord_stack(env):
    from test_deployments import NullStrategy, _create

    from algo_dashboard.api_v1 import deployments as dep_api
    from algo_dashboard.execution.db_journal import DbJournal
    from algo_dashboard.services.deployments import DeploymentService
    from algo_dashboard.strategies import registry

    registry.unregister("null-strat")
    registry.register("null-strat", NullStrategy)
    db = Database(env / "data" / "algo.db")
    calls: list = []
    svc = DeploymentService(db, lambda d: _OrdWorker(d, calls), heartbeat_s=60, snapshot_every_s=3600)
    dep_api.set_service(svc)
    did = _create(svc)["deployment_id"]
    svc.start(did)
    j = DbJournal(env / "j", db=db, deployment_id=did, instruments={})
    base = {"symbol": "GOLD", "side": "BUY", "quantity": 5, "order_type": "MARKET"}
    j.log_order("x", "paper", {**base, "status": "pending", "order_id": "paper-1"})     # working order
    j.log_order("x", "paper", {**base, "status": "filled", "order_id": "paper-2"})      # terminal
    j.log_order("x", "paper", {**base, "status": "rejected", "reason": "max positions 3 reached"})
    with db.transaction() as conn:
        conn.execute("INSERT INTO positions (run_id, symbol, security_id, product, qty, avg_price, realized_pnl, opened_at, updated_at) "
                     "VALUES (?, 'GOLD', '99', 'INTRADAY', 5, 100.0, 0.0, NULL, '2026-12-01T00:00:00Z')", (did,))
    return svc, did, calls, dep_api


def test_orders_list_detail_cancel_flatten(srv):
    base, env = srv
    svc, did, calls, dep_api = _ord_stack(env)
    try:
        allo = requests.get(f"{base}/orders", timeout=10).json()
        assert len(allo["items"]) == 3 and all(o["mode"] == "paper" and o["deployment_id"] == did for o in allo["items"])
        assert len(requests.get(f"{base}/orders?status=rejected", timeout=10).json()["items"]) == 1
        assert len(requests.get(f"{base}/orders?symbol=GOLD&mode=paper&deployment_id={did}", timeout=10).json()["items"]) == 3
        assert requests.get(f"{base}/orders?mode=live", timeout=10).json()["items"] == []
        assert len(requests.get(f"{base}/orders?reason=max%20positions", timeout=10).json()["items"]) == 1
        p1 = requests.get(f"{base}/orders?limit=2", timeout=10).json()
        assert p1["has_more"] and len(requests.get(f"{base}/orders?limit=2&cursor={p1['next_cursor']}", timeout=10).json()["items"]) == 1
        assert requests.get(f"{base}/orders?from=2020-01-01&to=2022-01-02", timeout=10).status_code == 400  # > 1 year range? (see below)

        working = f"{did}:paper-1"
        det = requests.get(f"{base}/orders/{working}", timeout=10).json()
        assert det["state"] == "submitted" and [t["to_state"] for t in det["transitions"]] == ["submitted"]
        assert requests.get(f"{base}/orders/nope", timeout=10).status_code == 404

        # cancel: idempotency key required; terminal -> 409; working -> cancelled via the worker
        assert requests.post(f"{base}/orders/{working}/cancel", json={}, timeout=10).status_code == 400
        assert requests.post(f"{base}/orders/{did}:paper-2/cancel", json={}, headers=_k(), timeout=10).status_code == 409
        r = requests.post(f"{base}/orders/{working}/cancel", json={}, headers=_k(), timeout=10)
        assert r.status_code == 200 and r.json()["state"] == "cancelled" and ("cancel", "paper-1") in calls
        assert [t["to_state"] for t in requests.get(f"{base}/orders/{working}", timeout=10).json()["transitions"]] == ["submitted", "cancelled"]

        # flatten: confirm must equal the symbol; async job
        pid = f"{did}:GOLD"
        assert requests.post(f"{base}/positions/flatten", json={"position_ids": [pid], "confirm": "WRONG"}, headers=_k(), timeout=10).status_code == 400
        assert requests.post(f"{base}/positions/flatten", json={"position_ids": ["x:NOPE"], "confirm": "NOPE"}, headers=_k(), timeout=10).status_code == 400
        r = requests.post(f"{base}/positions/flatten", json={"position_ids": [pid], "confirm": "GOLD"}, headers=_k(), timeout=10)
        assert r.status_code == 202
        deadline = time.monotonic() + 10
        job = {}
        while time.monotonic() < deadline:
            job = requests.get(f"{base}/system/jobs/{r.json()['job_id']}", timeout=5).json()
            if job["status"] in ("completed", "failed"):
                break
            time.sleep(0.1)
        assert job["status"] == "completed" and ("flatten", "GOLD") in calls
    finally:
        svc.shutdown()
        dep_api.set_service(None)
