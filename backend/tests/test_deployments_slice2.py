"""M5 slice 2: failed-retry, persistence, DEP-07..11, RSK-01..05 and the global kill switch."""

from __future__ import annotations

import time
import uuid

import pandas as pd
import pytest
import requests
import test_backtest_api as _api
from test_backtest_api import _LocalUvicorn
from test_deployments import FakeWorker, NullStrategy, _create

from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.execution.db_journal import DbJournal
from algo_dashboard.services.deployments import DeploymentService
from algo_dashboard.strategies import registry
from algo_dashboard.types import Fill, Instrument, Segment, Side

env = _api.env


class RichWorker(FakeWorker):
    """FakeWorker + the optional hooks the service uses (kill, snapshot, logs)."""

    def __init__(self, deployment, ctl):
        super().__init__(deployment, ctl)
        self.logs: list[tuple[str, str]] = [("INFO", "warmup done")]

    def kill(self):
        self.calls.append("kill")

    def release_kill(self):
        self.calls.append("release_kill")

    def snapshot(self):
        return {
            "equity": 100500.0,
            "unrealized": 500.0,
            "positions": [{"symbol": "GOLD", "security_id": "99", "product": "INTRADAY", "qty": 5, "avg_price": 100.0}],
        }

    def drain_logs(self):
        out, self.logs = self.logs, []
        return out


class NullStrategy2(NullStrategy):
    name = "null-strat-2"


@pytest.fixture()
def svc(tmp_path):
    registry.unregister("null-strat")
    registry.unregister("null-strat-2")
    registry.register("null-strat", NullStrategy)
    registry.register("null-strat-2", NullStrategy2)
    ctl: dict = {}
    seen: list[dict] = []
    workers: list[RichWorker] = []

    def factory(dep):
        seen.append(dep)
        w = RichWorker(dep, ctl)
        workers.append(w)
        return w

    db = Database(tmp_path / "algo.db")
    s = DeploymentService(db, factory, heartbeat_s=0.05, snapshot_every_s=0.0)
    s.ctl, s.workers, s.db, s.seen = ctl, workers, db, seen
    yield s
    s.shutdown()
    registry.unregister("null-strat")
    registry.unregister("null-strat-2")


# ---- failed -> preflight retry ------------------------------------------------


def test_failed_deployment_can_be_retried(svc):
    svc.ctl["fail_preflight"] = True
    did = _create(svc)["deployment_id"]
    with pytest.raises(AppError):
        svc.start(did)
    assert svc.get(did)["state"] == "failed"
    svc.ctl["fail_preflight"] = False
    assert svc.start(did)["state"] == "running"
    assert svc.get(did)["error"] is None


# ---- DbJournal persistence ----------------------------------------------------


def _journal(tmp_path, db):
    inst = {"GOLD": Instrument(security_id="99", symbol="GOLD", segment=Segment.NSE_EQ, instrument_type="EQUITY")}
    return DbJournal(tmp_path / "j", db=db, deployment_id="dep-1", instruments=inst)


def test_db_journal_mirrors_orders_fills_trades(tmp_path):
    db = Database(tmp_path / "algo.db")
    j = _journal(tmp_path, db)
    base = {"symbol": "GOLD", "side": "BUY", "quantity": 5, "order_type": "MARKET"}
    j.log_order("dep-1", "paper", {**base, "status": "pending", "order_id": "paper-1"})
    j.log_order("dep-1", "paper", {**base, "status": "filled", "order_id": "paper-1"})  # same order, new state
    j.log_order("dep-1", "paper", {**base, "status": "rejected", "reason": "max positions 3 reached"})  # no id
    fill = Fill(symbol="GOLD", side=Side.BUY, quantity=5, price=100.0, timestamp=pd.Timestamp("2026-12-01 10:00", tz="UTC"),
                costs={"brokerage": 1.0})
    j.log_fill("dep-1", "paper", fill, reason="entry")
    j.log_trade("dep-1", "paper", {"symbol": "GOLD", "side": "BUY", "quantity": 5, "entry_price": 100.0, "exit_price": 102.0,
                                    "entry_ts": "a", "exit_ts": "b", "gross_pnl": 10.0, "costs": 1.0, "net_pnl": 9.0})
    with db.connection() as conn:
        orders = conn.execute("SELECT * FROM orders WHERE run_id='dep-1' ORDER BY created_at, order_uid").fetchall()
        trans = conn.execute("SELECT to_state FROM order_transitions WHERE order_uid LIKE 'dep-1:paper-1' ORDER BY id").fetchall()
        fills = conn.execute("SELECT * FROM fills WHERE run_id='dep-1'").fetchall()
        trades = conn.execute("SELECT * FROM trades WHERE run_id='dep-1'").fetchall()
    assert len(orders) == 2
    states = {o["order_uid"]: (o["state"], o["reject_reason"], o["security_id"]) for o in orders}
    assert states["dep-1:paper-1"] == ("filled", None, "99")
    assert any(v[0] == "rejected" and "max positions" in (v[1] or "") for v in states.values())
    assert [t["to_state"] for t in trans] == ["submitted", "filled"]
    assert len(fills) == 1 and fills[0]["order_uid"] == "dep-1:paper-1" and fills[0]["qty"] == 5
    assert len(trades) == 1 and trades[0]["net_pnl"] == "9.0"  # M32.8: a decimal string


# ---- read endpoints + logs + pnl over HTTP -------------------------------------


def _http(env, svc):
    import algo_dashboard.api as api_mod
    from algo_dashboard.api_v1 import deployments as dep_api

    dep_api.set_service(svc)
    return api_mod, dep_api


def _k() -> dict:
    return {"Idempotency-Key": str(uuid.uuid4())}


def test_read_endpoints_preflight_logs_pnl(env, svc):
    # rebind the service onto the HTTP data dir so the API and service share one DB
    svc.shutdown()
    db = Database(env / "data" / "algo.db")
    s = DeploymentService(db, lambda d: RichWorker(d, {}), heartbeat_s=0.05, snapshot_every_s=0.0)
    api_mod, dep_api = _http(env, s)
    try:
        with _LocalUvicorn(api_mod.app) as srv:
            base = f"{srv.base_url}/api/v1"
            did = requests.post(f"{base}/deployments", json={
                "strategy_id": "null-strat", "mode": "paper", "params": {}, "instrument_ids": ["x"], "capital": "100000",
            }, timeout=10).json()["deployment_id"]

            pf = requests.get(f"{base}/deployments/{did}/preflight", timeout=10)
            assert pf.status_code == 200
            ids = {c["id"] for c in pf.json()["checks"]}
            assert {"feed", "kill_switch"} <= ids

            assert requests.post(f"{base}/deployments/{did}/start", json={}, headers=_k(), timeout=10).status_code == 200
            deadline = time.monotonic() + 3
            pnl = {}
            while time.monotonic() < deadline:
                pnl = requests.get(f"{base}/deployments/{did}/pnl", timeout=10).json()
                if pnl.get("series"):
                    break
                time.sleep(0.05)
            assert pnl["series"] and pnl["equity"] == "100500.00" and pnl["unrealized"] == "500.00"

            pos = requests.get(f"{base}/deployments/{did}/positions", timeout=10).json()
            assert pos["items"][0]["symbol"] == "GOLD" and pos["items"][0]["qty"] == 5

            # seed an order through the journal and read it back
            j = DbJournal(env / "j", db=db, deployment_id=did, instruments={})
            j.log_order(did, "paper", {"symbol": "GOLD", "side": "BUY", "quantity": 5, "status": "filled", "order_id": "paper-9"})
            orders = requests.get(f"{base}/deployments/{did}/orders", timeout=10).json()
            assert [o["state"] for o in orders["items"]] == ["filled"]

            logs = requests.get(f"{base}/deployments/{did}/logs", timeout=10).json()
            msgs = [x["message"] for x in logs["items"]]
            assert any("warmup done" in m for m in msgs) and any("running" in m for m in msgs)
            assert requests.get(f"{base}/deployments/{did}/logs?level=ERROR", timeout=10).json()["items"] == []
            for path in ("orders", "positions", "pnl", "logs", "preflight"):
                assert requests.get(f"{base}/deployments/nope/{path}", timeout=10).status_code == 404
    finally:
        s.shutdown()
        dep_api.set_service(None)


# ---- kill switch + limits -------------------------------------------------------


def test_kill_switch_pauses_all_blocks_start_and_persists(env, svc):
    svc.shutdown()
    db = Database(env / "data" / "algo.db")
    workers: list[RichWorker] = []

    def factory(d):
        w = RichWorker(d, {})
        workers.append(w)
        return w

    s = DeploymentService(db, factory, heartbeat_s=0.05, snapshot_every_s=0.0)
    api_mod, dep_api = _http(env, s)
    try:
        with _LocalUvicorn(api_mod.app) as srv:
            base = f"{srv.base_url}/api/v1"
            a = _create(s)["deployment_id"]
            b = _create(s, strategy_id="null-strat-2")["deployment_id"]
            s.start(a)
            s.start(b)

            assert requests.post(f"{base}/risk/kill-switch/engage", json={}, headers=_k(), timeout=10).status_code == 400
            r = requests.post(f"{base}/risk/kill-switch/engage", json={"reason": "test"}, headers=_k(), timeout=10)
            assert r.status_code == 200 and r.json()["kill_switch"]["engaged"] is True
            assert s.get(a)["state"] == "paused" and s.get(b)["state"] == "paused"
            assert all("kill" in w.calls for w in workers)

            with pytest.raises(AppError) as e:  # resume blocked while engaged
                s.start(a)
            assert e.value.error_code == "PRECONDITION_FAILED"
            c = _create(s, strategy_id="null-strat")  # creating is fine, starting is not
            with pytest.raises(AppError):
                s.start(c["deployment_id"])

            # engaged flag survives a "restart" (a fresh service reading the same DB)
            s2 = DeploymentService(Database(env / "data" / "algo.db"), lambda d: RichWorker(d, {}))
            assert s2.kill_switch_state()["engaged"] is True
            s2.shutdown()

            ev = requests.get(f"{base}/risk/events?type=kill_switch", timeout=10).json()["items"]
            assert [e["action"] for e in ev][:1] == ["engage"] and ev[0]["reason"] == "test"

            assert requests.post(f"{base}/risk/kill-switch/release", json={}, headers=_k(), timeout=10).status_code == 400
            r = requests.post(f"{base}/risk/kill-switch/release", json={"reason": "all clear"}, headers=_k(), timeout=10)
            assert r.status_code == 200 and r.json()["kill_switch"]["engaged"] is False
            assert s.get(a)["state"] == "paused"  # release does NOT auto-resume
            assert all("release_kill" in w.calls for w in workers if w.d["deployment_id"] in (a, b))
            assert s.start(a)["state"] == "running"  # manual resume works

            with db.connection() as conn:
                acts = [r["action"] for r in conn.execute("SELECT action FROM audit_log WHERE action LIKE 'risk.kill_switch%'")]
            assert "risk.kill_switch.engage" in acts and "risk.kill_switch.release" in acts
    finally:
        s.shutdown()
        dep_api.set_service(None)


def test_risk_limits_roundtrip_and_applied_at_start(env, svc):
    svc.shutdown()
    db = Database(env / "data" / "algo.db")
    seen: list[dict] = []

    def factory(d):
        seen.append(d)
        return RichWorker(d, {})

    s = DeploymentService(db, factory, heartbeat_s=0.05, snapshot_every_s=0.0)
    api_mod, dep_api = _http(env, s)
    try:
        with _LocalUvicorn(api_mod.app) as srv:
            base = f"{srv.base_url}/api/v1"
            cur = requests.get(f"{base}/risk/limits", timeout=10).json()
            assert "limits" in cur and "usage" in cur and cur["kill_switch"]["engaged"] is False
            bad = requests.put(f"{base}/risk/limits", json={"max_open_positions": -1}, timeout=10)
            assert bad.status_code == 400
            ok = requests.put(f"{base}/risk/limits", json={"max_daily_loss": "12000.50", "max_open_positions": 2}, timeout=10)
            assert ok.status_code == 200 and ok.json()["limits"]["max_daily_loss"] == "12000.50"
            did = _create(s)["deployment_id"]
            s.start(did)
            assert seen[-1]["global_risk"]["max_loss_per_day_inr"] == 12000.5
            assert seen[-1]["global_risk"]["max_positions"] == 2
            # per-deployment tighter limit wins when merged (min of caps)
            from algo_dashboard.execution.paper_worker import effective_limits

            lim = effective_limits({"risk": {"max_positions": 1}, "global_risk": seen[-1]["global_risk"]})
            assert lim.max_positions == 1 and lim.max_loss_per_day_inr == 12000.5
    finally:
        s.shutdown()
        dep_api.set_service(None)
