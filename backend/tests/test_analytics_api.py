"""M10 — analytics assembled for a finished run (service + HTTP): BT-12 and the deployment drift endpoint."""

from __future__ import annotations

import json
import time

import pytest
import requests
from test_research_api import _poll, _Srv, srv  # noqa: F401  (srv fixture)
from test_research_service import BASE, env  # noqa: F401  (env fixture, fixture strategy + bars)

from algo_dashboard.config import Settings
from algo_dashboard.errors import AppError
from algo_dashboard.services import analytics as an
from algo_dashboard.services import backtest as bt


def _finished_run(env, **over):  # noqa: F811
    body = {**BASE, "params": {"lookback": 5, "threshold": 0, "qty": 1500}, "run_id": "bt-an1", **over}
    bt.run_backtest(lambda *_: None, body)
    return Settings.load().data_dir, "bt-an1"


def test_analytics_has_every_section(env):  # noqa: F811
    data_dir, rid = _finished_run(env, benchmark="GOLD")
    out = an.run_analytics(data_dir, rid, window=30)
    assert out["run_id"] == rid and out["window"] == 30
    assert len(out["rolling"]) > 50 and {"ts", "sharpe", "vol_pct"} <= set(out["rolling"][0])
    assert out["benchmark"]["n_days"] > 20 and out["benchmark"]["beta"] is not None
    assert out["regime_source"] == "benchmark GOLD"
    assert {r["dimension"] for r in out["regimes"]} == {"trend", "volatility"}
    ex = out["excursions"]
    trades = json.loads(json.dumps(ex["trades"]))
    assert ex["summary"]["n_trades"] == len(trades) > 0
    assert all(t["mae_pct"] >= 0 and t["mfe_pct"] >= 0 for t in trades)
    from decimal import Decimal

    c = out["costs"]
    assert c["slippage_cost"] is not None and Decimal(c["ideal_pnl"]) == Decimal(c["gross_pnl"]) + Decimal(c["slippage_cost"])
    assert Decimal(c["charges_total"]) > 0 and "brokerage" in c["charges_by_type"] or "stt" in c["charges_by_type"]


def test_analytics_without_a_benchmark_falls_back_to_the_traded_symbol(env):  # noqa: F811
    data_dir, rid = _finished_run(env)
    out = an.run_analytics(data_dir, rid, window=30)
    assert out["benchmark"] is None
    assert out["regime_source"] == "first symbol GOLD" and out["regimes"]


def test_analytics_validates_inputs(env):  # noqa: F811
    data_dir, rid = _finished_run(env)
    with pytest.raises(AppError) as exc:
        an.run_analytics(data_dir, rid, window=1)
    assert exc.value.error_code == "INVALID_PARAMS"
    with pytest.raises(AppError) as exc2:
        an.run_analytics(data_dir, "bt-nope", window=30)
    assert exc2.value.http_status == 404


def test_http_endpoints(srv):  # noqa: F811
    body = {**BASE, "params": {"lookback": 5, "threshold": 0, "qty": 1500}}
    r = requests.post(f"{srv.base}/api/v1/backtests", json=body, timeout=10)
    assert _poll(srv.base, r.json()["job_id"])["status"] == "completed"
    run_id = r.json()["run_id"]
    a = requests.get(f"{srv.base}/api/v1/backtests/{run_id}/analytics?window=30", timeout=30)
    assert a.status_code == 200 and {"rolling", "regimes", "excursions", "costs"} <= set(a.json())
    assert requests.get(f"{srv.base}/api/v1/backtests/{run_id}/analytics?window=1", timeout=30).status_code == 400
    assert requests.get(f"{srv.base}/api/v1/backtests/bt-nope/analytics", timeout=30).status_code == 404

    # drift: unknown deployment -> 404; an existing, tradeless deployment -> comparable false
    assert requests.get(f"{srv.base}/api/v1/deployments/dep-nope/drift?run_id={run_id}", timeout=30).status_code == 404
    dep = requests.post(f"{srv.base}/api/v1/deployments", json={
        "strategy_id": "rs-mom", "mode": "paper", "params": {}, "instrument_ids": ["NSE_EQ|GOLD|EQUITY|99|||"], "capital": "100000",
    }, timeout=10)
    assert dep.status_code == 201, dep.text
    rep = requests.get(f"{srv.base}/api/v1/deployments/{dep.json()['deployment_id']}/drift?run_id={run_id}", timeout=30).json()
    assert rep["comparable"] is False and "no trades" in rep["reason"].lower()
    time.sleep(0)
