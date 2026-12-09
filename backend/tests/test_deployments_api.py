"""DEP-01..06 over HTTP incl. Idempotency-Key semantics."""

from __future__ import annotations

import uuid

import requests
import test_backtest_api as _api
from test_backtest_api import _LocalUvicorn
from test_deployments import FakeWorker, NullStrategy

from algo_dashboard.db import Database
from algo_dashboard.services.deployments import DeploymentService
from algo_dashboard.strategies import registry

env = _api.env


def _setup(env):
    import algo_dashboard.api as api_mod
    from algo_dashboard.api_v1 import deployments as dep_api

    registry.unregister("null-strat")
    registry.register("null-strat", NullStrategy)
    svc = DeploymentService(Database(env / "data" / "algo.db"), lambda d: FakeWorker(d, {}), heartbeat_s=0.05)
    dep_api.set_service(svc)
    return api_mod, dep_api, svc


def _body(**over):
    b = {
        "strategy_id": "null-strat",
        "mode": "paper",
        "params": {"qty": 2},
        "instrument_ids": ["NSE_EQ|GOLD|EQUITY|99|||"],
        "capital": "250000",
    }
    b.update(over)
    return b


def _idem() -> dict:
    return {"Idempotency-Key": str(uuid.uuid4())}


def test_deployment_http_lifecycle_and_idempotency(env):
    api_mod, dep_api, svc = _setup(env)
    try:
        with _LocalUvicorn(api_mod.app) as srv:
            base = f"{srv.base_url}/api/v1"
            r = requests.post(f"{base}/deployments", json=_body(), timeout=10)
            assert r.status_code == 201, r.text
            dep = r.json()
            did = dep["deployment_id"]
            assert dep["state"] == "created" and dep["capital"] == "250000"

            assert requests.get(f"{base}/deployments/{did}", timeout=10).json()["deployment_id"] == did
            lst = requests.get(f"{base}/deployments?mode=paper", timeout=10).json()
            assert did in [d["deployment_id"] for d in lst["items"]]
            assert requests.get(f"{base}/deployments/nope", timeout=10).status_code == 404

            # lifecycle mutations require an Idempotency-Key
            r = requests.post(f"{base}/deployments/{did}/start", json={}, timeout=10)
            assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_PARAMS"

            k = _idem()
            r1 = requests.post(f"{base}/deployments/{did}/start", json={}, headers=k, timeout=10)
            assert r1.status_code == 200 and r1.json()["state"] == "running"
            # replay: same key + same body -> original response, flagged, no second start
            r2 = requests.post(f"{base}/deployments/{did}/start", json={}, headers=k, timeout=10)
            assert r2.status_code == 200 and r2.headers.get("Idempotency-Replayed") == "true"
            assert r2.json() == r1.json()
            # same key, different body -> 409
            r3 = requests.post(f"{base}/deployments/{did}/start", json={"x": 1}, headers=k, timeout=10)
            assert r3.status_code == 409 and r3.json()["error"]["code"] == "CONFLICT"
            # a fresh key on an already running deployment -> 409 state conflict
            r4 = requests.post(f"{base}/deployments/{did}/start", json={}, headers=_idem(), timeout=10)
            assert r4.status_code == 409

            # M23.3: a manual pause / stop needs a written reason
            assert requests.post(f"{base}/deployments/{did}/pause", json={}, headers=_idem(), timeout=10).status_code == 400
            assert requests.post(f"{base}/deployments/{did}/pause", json={"reason": "testing a pause"}, headers=_idem(),
                                 timeout=10).json()["state"] == "paused"
            stop = requests.post(f"{base}/deployments/{did}/stop", json={"square_off": True, "reason": "end of the test"},
                                 headers=_idem(), timeout=10)
            assert stop.status_code == 200 and stop.json()["state"] == "stopped"
    finally:
        svc.shutdown()
        dep_api.set_service(None)
        registry.unregister("null-strat")


def test_create_errors_over_http(env):
    api_mod, dep_api, svc = _setup(env)
    try:
        with _LocalUvicorn(api_mod.app) as srv:
            base = f"{srv.base_url}/api/v1"
            assert requests.post(f"{base}/deployments", json=_body(mode="live"), timeout=10).status_code == 412
            assert requests.post(f"{base}/deployments", json=_body(params={"qty": 0}), timeout=10).status_code == 400
            assert requests.post(f"{base}/deployments", json=_body(strategy_id="zzz"), timeout=10).status_code in (404, 412)
    finally:
        svc.shutdown()
        dep_api.set_service(None)
        registry.unregister("null-strat")
