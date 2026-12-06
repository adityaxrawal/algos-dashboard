"""F4 tests for PAR-4 (decimal money strings) and PAR-9 (incremental P&L series=false)."""

from __future__ import annotations

from datetime import date

import pandas as pd

from algo_dashboard.backtest.analytics import cost_attribution
from algo_dashboard.config import Settings
from algo_dashboard.db import Database
from algo_dashboard.services import backtest as bt_svc
from algo_dashboard.services import reports
from algo_dashboard.services.deployments import DeploymentService
from algo_dashboard.services.drift import side_metrics


def test_par4_reports_money_fields_are_decimal_strings(tmp_path):
    db = Database(tmp_path / "test.db")
    now = "2026-12-01T00:00:00Z"
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, created_at, updated_at) "
            "VALUES ('d1', 'reference-sma', 'paper', 'running', '{}', '{}', '100000', ?, ?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO trades (trade_id, run_id, symbol, side, qty, entry_price, exit_price, entry_ts, exit_ts, gross_pnl, costs, net_pnl) "
            "VALUES ('t1', 'd1', 'INFY', 'BUY', 10, 100.0, 110.0, '2026-12-01T04:00:00Z', '2026-12-01T09:00:00Z', 100.0, 12.34, 87.66)"
        )
    r = reports.build_report(db, date(2026, 12, 1), "daily")
    dep = r["deployments"][0]
    assert dep["gross_pnl"] == "100.00"
    assert dep["costs"] == "12.34"
    assert dep["net_pnl"] == "87.66"
    assert r["totals"]["gross_pnl"] == "100.00"
    assert r["totals"]["costs"] == "12.34"
    assert r["totals"]["net_pnl"] == "87.66"


def test_par4_cost_attribution_returns_decimal_strings():
    fills = pd.DataFrame([
        {"side": "BUY", "price": 100.5, "ref_price": 100.0, "quantity": 10, "costs": 5.25, "brokerage": 5.25},
    ])
    trades = pd.DataFrame([{"gross_pnl": 50.0, "costs": 5.25, "net_pnl": 44.75}])
    out = cost_attribution(fills, trades)
    assert out["gross_pnl"] == "50.00"
    assert out["net_pnl"] == "44.75"
    assert out["charges_total"] == "5.25"
    assert out["charges_by_type"]["brokerage"] == "5.25"
    assert out["slippage_cost"] == "5.00"
    assert out["ideal_pnl"] == "55.00"


def test_par4_segment_stats_returns_decimal_strings():
    trades = [
        {"exit_ts": "2026-11-15T09:00:00Z", "net_pnl": 100.5},
        {"exit_ts": "2026-12-02T09:00:00Z", "net_pnl": -25.25},
    ]
    bd = bt_svc.trade_breakdowns(trades, oos_split_date="2026-12-01")
    ios = bd["in_vs_out_of_sample"]
    assert ios["in_sample"]["net_pnl"] == "100.50"
    assert ios["in_sample"]["avg_pnl"] == "100.50"
    assert ios["out_of_sample"]["net_pnl"] == "-25.25"
    assert ios["out_of_sample"]["avg_pnl"] == "-25.25"


def test_par4_drift_side_metrics_returns_decimal_strings():
    trades = pd.DataFrame([
        {"exit_ts": "2026-12-01T09:00:00Z", "net_pnl": 10.0, "gross_pnl": 12.0, "costs": 2.0},
        {"exit_ts": "2026-12-01T10:00:00Z", "net_pnl": 20.0, "gross_pnl": 24.0, "costs": 4.0},
    ])
    m = side_metrics(trades, pd.DataFrame())
    assert m["avg_net_pnl"] == "15.00"
    assert m["avg_gross_pnl"] == "18.00"
    assert m["avg_cost"] == "3.00"


def test_par4_openapi_has_no_float_money_fields():
    import re

    from algo_dashboard.api import app

    schema = app.openapi()
    money_re = re.compile(r"(^.*_pnl$|cost|charges|capital$|equity$)")
    offenders: list[str] = []
    for name, model in (schema.get("components", {}).get("schemas", {}) or {}).items():
        for prop, spec in (model.get("properties", {}) or {}).items():
            if prop.endswith("_pct") or prop.startswith("n_"):
                continue
            if money_re.search(prop):
                t = spec.get("type")
                any_of = [x.get("type") for x in spec.get("anyOf", [])]
                if t in ("number", "integer") or any(x in ("number", "integer") for x in any_of):
                    offenders.append(f"{name}.{prop}:{t or any_of}")
    assert offenders == []


def test_par9_deployment_pnl_series_false_skips_history(tmp_path):
    db = Database(tmp_path / "test.db")
    now = "2026-12-01T00:00:00Z"
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, created_at, updated_at) "
            "VALUES ('d1', 'reference-sma', 'paper', 'running', '{}', '{}', '100000', ?, ?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO deployment_pnl (deployment_id, ts, realized, unrealized, equity) VALUES "
            "('d1', '2026-12-01T04:00:00Z', '0.00', '10.00', '100010.00'),"
            "('d1', '2026-12-01T05:00:00Z', '5.00', '20.00', '100025.00')"
        )
    svc = DeploymentService(db, Settings(data_dir=tmp_path))
    full = svc.pnl("d1")
    assert len(full["series"]) == 2
    totals = svc.pnl("d1", series=False)
    assert totals["series"] == []
    assert totals["unrealized"] == "20.00"
    assert totals["equity"] == "100025.00"
    inc = svc.pnl("d1", since="2026-12-01T04:00:00Z")
    assert [p["ts"] for p in inc["series"]] == ["2026-12-01T05:00:00Z"]
