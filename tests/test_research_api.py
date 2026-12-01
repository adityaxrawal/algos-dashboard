"""M9 — research + Monte Carlo HTTP surface (RES-01..04, BT-11)."""

from __future__ import annotations

import socket
import threading
import time

import pytest
import requests
import uvicorn

# fixture strategy + bars live in the service test module (same directory is on sys.path under pytest)
from test_research_service import BASE, RANGES, LookbackMom, _plant

from algo_dashboard.services import broker as broker_svc
from algo_dashboard.strategies import registry


class _Srv:
    def __init__(self, app) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            self.port = int(s.getsockname()[1])
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.base = f"http://127.0.0.1:{self.port}"

    def __enter__(self):
        self.thread.start()
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            try:
                if requests.get(f"{self.base}/api/v1/health", timeout=0.5).status_code == 200:
                    return self
            except requests.RequestException:
                time.sleep(0.05)
        raise RuntimeError("server did not start")

    def __exit__(self, *_):
        self.server.should_exit = True
        self.thread.join(timeout=5)


@pytest.fixture()
def srv(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("DHAN_CLIENT_ID", "1000000001")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "fake-jwt-token")
    monkeypatch.delenv("ALGO_API_TOKEN", raising=False)
    import algo_dashboard.api as api_mod

    monkeypatch.setattr(api_mod, "_JOBS", None)
    broker_svc.invalidate_cache()
    _plant(tmp_path / "data")
    registry.unregister("rs-mom")
    registry.register("rs-mom", LookbackMom)
    with _Srv(api_mod.app) as s:
        yield s
    registry.unregister("rs-mom")
    broker_svc.invalidate_cache()
    monkeypatch.setattr(api_mod, "_JOBS", None)


def _poll(base: str, job_id: str, timeout: float = 90.0) -> dict:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        j = requests.get(f"{base}/api/v1/system/jobs/{job_id}", timeout=5).json()
        if j["status"] in ("completed", "failed", "cancelled"):
            return j
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def test_research_lifecycle(srv):
    body = {"kind": "optimize", "base": BASE, "param_ranges": RANGES, "objective": "sharpe", "seed": 3}
    r = requests.post(f"{srv.base}/api/v1/research", json=body, timeout=10)
    assert r.status_code == 202, r.text
    run_id, job_id = r.json()["run_id"], r.json()["job_id"]
    job = _poll(srv.base, job_id)
    assert job["status"] == "completed", job

    got = requests.get(f"{srv.base}/api/v1/research/{run_id}", timeout=10)
    assert got.status_code == 200 and got.json()["kind"] == "optimize" and len(got.json()["trials"]) == 15
    rows = requests.get(f"{srv.base}/api/v1/research", timeout=10).json()["items"]
    assert [x["run_id"] for x in rows] == [run_id] and rows[0]["strategy_id"] == "rs-mom"

    assert requests.delete(f"{srv.base}/api/v1/research/{run_id}", timeout=10).status_code == 204
    assert requests.get(f"{srv.base}/api/v1/research/{run_id}", timeout=10).status_code == 404
    assert requests.delete(f"{srv.base}/api/v1/research/{run_id}", timeout=10).status_code == 404


def test_research_walk_forward_job(srv):
    body = {"kind": "walk_forward", "base": BASE, "param_ranges": RANGES, "n_windows": 3, "train_ratio": 0.6}
    r = requests.post(f"{srv.base}/api/v1/research", json=body, timeout=10)
    assert r.status_code == 202
    assert _poll(srv.base, r.json()["job_id"])["status"] == "completed"
    d = requests.get(f"{srv.base}/api/v1/research/{r.json()['run_id']}", timeout=10).json()
    assert len(d["folds"]) == 3 and "oos_equity" in d


def test_research_rejects_bad_requests_before_queueing(srv):
    base = f"{srv.base}/api/v1/research"
    bad = {"kind": "optimize", "base": BASE, "param_ranges": {"nope": {"min": 1, "max": 2, "step": 1}}}
    r = requests.post(base, json=bad, timeout=10)
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_PARAMS"
    assert requests.post(base, json={}, timeout=10).status_code in (400, 422)
    assert requests.get(f"{base}/..%2Fsecrets", timeout=10).status_code in (400, 404)


def _run_backtest(srv) -> str:
    body = {**BASE, "params": {"lookback": 5, "threshold": 0, "qty": 1500}}
    r = requests.post(f"{srv.base}/api/v1/backtests", json=body, timeout=10)
    assert r.status_code == 202, r.text
    assert _poll(srv.base, r.json()["job_id"])["status"] == "completed"
    return r.json()["run_id"]


def test_monte_carlo_on_a_finished_run(srv):
    run_id = _run_backtest(srv)
    url = f"{srv.base}/api/v1/backtests/{run_id}/monte-carlo"
    r = requests.post(url, json={"method": "bootstrap", "n_sims": 300, "seed": 4, "source": "daily"}, timeout=30)
    assert r.status_code == 200, r.text
    mc = r.json()
    assert mc["n_sims"] == 300 and mc["source"] == "daily" and mc["max_drawdown"]["p5"] <= mc["max_drawdown"]["p95"]
    again = requests.post(url, json={"method": "bootstrap", "n_sims": 300, "seed": 4, "source": "daily"}, timeout=30).json()
    assert again == mc  # seeded -> identical

    trades = requests.post(url, json={"method": "shuffle", "n_sims": 100, "source": "trades"}, timeout=30)
    assert trades.status_code in (200, 400)  # 400 only if the fixture produced < 2 trades
    assert requests.post(url, json={"method": "voodoo"}, timeout=30).status_code == 400
    assert requests.post(f"{srv.base}/api/v1/backtests/bt-nope/monte-carlo", json={}, timeout=30).status_code == 404
