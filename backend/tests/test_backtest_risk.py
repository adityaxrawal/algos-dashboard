"""Backtests route every order through RiskManager (AGENTS rule 4)."""

from __future__ import annotations

import pytest
import requests
import test_backtest_api as _api
from test_backtest_api import ApiFlipStrategy, _body, _LocalUvicorn, _plant_bars, _poll

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.strategies import registry

env = _api.env  # reuse the fixture

ZERO = {f: 0.0 for f in CostModel.__dataclass_fields__}


def _run(base: str, **over) -> tuple[str, dict]:
    res = requests.post(f"{base}/api/v1/backtests", json=_body(cost_overrides=ZERO, **over), timeout=10)
    assert res.status_code == 202, res.text
    job = _poll(base, res.json()["job_id"])
    return res.json()["run_id"], job


def _setup(env):
    import algo_dashboard.api as api_mod

    _plant_bars(env / "data")
    registry.unregister("api-flip")
    registry.register("api-flip", ApiFlipStrategy)
    return api_mod


def test_default_risk_limits_leave_results_unchanged(env):
    api_mod = _setup(env)
    with _LocalUvicorn(api_mod.app) as srv:
        base = srv.base_url
        _, job = _run(base)
        _, loose = _run(base, risk={"max_positions": 50, "max_orders_per_day": 10_000})
        assert job["status"] == loose["status"] == "completed", (job, loose)
        assert job["result"]["metrics"] == loose["result"]["metrics"]
        assert job["result"]["trades"] == loose["result"]["trades"] == 1


def test_risk_reject_blocks_trade_and_lands_in_skip_log(env):
    api_mod = _setup(env)
    with _LocalUvicorn(api_mod.app) as srv:
        base = srv.base_url
        run_id, job = _run(base, risk={"max_positions": 0}, allow_overnight=True)
        assert job["status"] == "completed", job
        assert job["result"]["trades"] == 0
        diag = requests.get(f"{base}/api/v1/backtests/{run_id}/metrics", timeout=10).json()
        assert "rejected_risk" in str(diag), diag


def test_unknown_risk_field_is_400(env):
    api_mod = _setup(env)
    with _LocalUvicorn(api_mod.app) as srv:
        res = requests.post(
            f"{srv.base_url}/api/v1/backtests",
            json=_body(risk={"nope": 1}),
            timeout=10,
        )
        assert res.status_code == 400, res.text


# ---- IS / OOS split --------------------------------------------------------


def test_is_oos_breakdown_by_exit_date(env):
    from algo_dashboard.services.backtest import trade_breakdowns

    trades = [
        {"exit_ts": "2025-02-05T00:00:00+00:00", "net_pnl": 10.0},
        {"exit_ts": "2025-02-10T00:00:00+00:00", "net_pnl": -4.0},  # == split -> OOS
        {"exit_ts": "2025-02-12T00:00:00+00:00", "net_pnl": 6.0},
    ]
    out = trade_breakdowns(trades, oos_split_date="2025-02-10")["in_vs_out_of_sample"]
    assert out["split_date"] == "2025-02-10"
    assert out["in_sample"]["trades"] == 1 and out["in_sample"]["net_pnl"] == "10.00"
    assert out["out_of_sample"]["trades"] == 2 and out["out_of_sample"]["net_pnl"] == "2.00"
    assert trade_breakdowns(trades)["in_vs_out_of_sample"] is None


def test_oos_split_validation_and_endpoint(env):
    api_mod = _setup(env)
    with _LocalUvicorn(api_mod.app) as srv:
        base = srv.base_url
        for bad in ("2025-02-03", "2025-03-01", "garbage"):  # <= from, > to, not a date
            res = requests.post(f"{base}/api/v1/backtests", json=_body(oos_split_date=bad), timeout=10)
            assert res.status_code == 400, (bad, res.text)
        run_id, job = _run(base, oos_split_date="2025-02-10")
        assert job["status"] == "completed", job
        m = requests.get(f"{base}/api/v1/backtests/{run_id}/metrics", timeout=10).json()
        assert m["breakdowns"]["in_vs_out_of_sample"]["split_date"] == "2025-02-10"


# ---- backtest concurrency limit -------------------------------------------


def test_max_concurrent_backtests_setting(monkeypatch):
    from algo_dashboard.config import Settings

    monkeypatch.delenv("MAX_CONCURRENT_BACKTESTS", raising=False)
    assert Settings.load("/nonexistent.env").max_concurrent_backtests == 2
    monkeypatch.setenv("MAX_CONCURRENT_BACKTESTS", "1")
    assert Settings.load("/nonexistent.env").max_concurrent_backtests == 1
    monkeypatch.setenv("MAX_CONCURRENT_BACKTESTS", "0")
    with pytest.raises(ValueError):
        Settings.load("/nonexistent.env")


def test_backtest_slot_limits_parallelism(monkeypatch):
    import threading
    import time

    from algo_dashboard.services import backtest as bt

    monkeypatch.setattr(bt, "_slots", None)
    monkeypatch.setattr(bt, "_slot_limit", 1)
    active = peak = 0
    lock = threading.Lock()

    def work():
        nonlocal active, peak
        with bt.backtest_slot():
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.05)
            with lock:
                active -= 1

    ts = [threading.Thread(target=work) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert peak == 1
