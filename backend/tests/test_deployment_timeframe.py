"""M31.3 (owner 2026-12-09): every deployment has a timeframe, checked against the plugin's `timeframes`; paper/live
used to run every strategy on 5-min bars, so a daily plugin was fed intraday bars."""

from __future__ import annotations

import json

import pytest

from algo_dashboard.config import Settings
from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.execution.paper_worker import loop_timing
from algo_dashboard.services.deployments import DeploymentService
from algo_dashboard.strategies import registry


@pytest.fixture
def svc(tmp_path):
    registry.discover()
    return DeploymentService(Database(tmp_path / "t.db"), Settings(data_dir=tmp_path))


def _make(svc, strategy, **extra):
    return svc.create({"strategy_id": strategy, "mode": "paper", "params": extra.pop("params", {}),
                       "instrument_ids": ["NSE_EQ:1333"], "capital": "100000", **extra})


def test_the_default_is_the_plugins_only_timeframe_else_5m(svc):
    assert _make(svc, "fut-trend")["timeframe"] == "daily"
    assert _make(svc, "reference-sma")["timeframe"] == "5m"
    assert _make(svc, "reference-sma", timeframe="15m")["timeframe"] == "15m"
    assert _make(svc, "reference-sma", timeframe="daily")["timeframe"] == "daily"


@pytest.mark.parametrize(("strategy", "tf"), [("stk-orb", "daily"), ("fut-trend", "5m"), ("reference-sma", "7m"),
                                               ("reference-sma", 5)])
def test_a_timeframe_the_plugin_does_not_support_is_refused(svc, strategy, tf):
    with pytest.raises(AppError) as e:
        _make(svc, strategy, timeframe=tf)
    assert e.value.http_status == 400 and "timeframe" in e.value.message


def test_a_row_from_before_the_field_reads_as_the_plugin_default(svc):
    with svc.db.transaction() as conn:
        conn.execute("INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, "
                     "created_at, updated_at) VALUES ('d-old', 'fut-trend', 'paper', 'stopped', ?, '{}', '100000', 'x', 'x')",
                     (json.dumps({"instrument_ids": ["NSE_EQ:1"]}),))
    assert svc.get("d-old")["timeframe"] == "daily"


def test_the_loop_runs_at_the_deployments_timeframe():
    assert loop_timing({"timeframe": "daily"}, ["NIFTY"]) == {"timeframe": "daily", "bar_interval_min": 5, "bar_intervals": None}
    assert loop_timing({"timeframe": "15m"}, ["INFY"]) == {"timeframe": "intraday", "bar_interval_min": 15, "bar_intervals": None}
    # M27.1: option contracts at 1 min while the index signal stays at the strategy's 5 min
    fno = {"timeframe": "5m", "fno": {"options": True, "interval": 1}}
    assert loop_timing(fno, ["NIFTY"]) == {"timeframe": "intraday", "bar_interval_min": 1, "bar_intervals": {"NIFTY": 5}}
    assert loop_timing({"timeframe": "5m", "fno": {"options": True, "interval": 5}}, ["NIFTY"])["bar_intervals"] is None


def test_dep01_passes_universe_run_link_and_timeframe_to_the_service():
    """DEP-01's body model dropped `universe` and `source_run_id` (extra="ignore"), so F1's universe choice and the F4
    run link never reached the service; and `instrument_ids` was required even with a universe."""
    from algo_dashboard.api_v1.deployments import DeploymentCreate

    body = DeploymentCreate.model_validate({"strategy_id": "eq-sleeve", "capital": "1", "universe": "nifty500",
                                            "source_run_id": "bt-1", "timeframe": "daily", "config_hash": "x"}).model_dump()
    assert body["universe"] == "nifty500" and body["source_run_id"] == "bt-1" and body["timeframe"] == "daily"
    assert body["instrument_ids"] == [] and "config_hash" not in body


def test_str01_lists_each_plugins_timeframes():
    from algo_dashboard.strategies.registry import summaries

    registry.discover()
    by_id = {s["strategy_id"]: s for s in summaries()}
    assert by_id["fut-trend"]["timeframes"] == ["daily"] and "5m" in by_id["reference-sma"]["timeframes"]
