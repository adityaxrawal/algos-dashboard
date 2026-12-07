"""M10 — backtest vs paper/live drift: side metrics, flags, and the DB-backed report."""

from __future__ import annotations

import json

import pandas as pd
import pytest

from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.services.drift import compare_sides, drift_report, side_metrics


def _trades(pnls, costs=2.0, start="2025-03-03"):
    idx = pd.bdate_range(start, periods=len(pnls))
    return pd.DataFrame({
        "symbol": "X", "side": "BUY", "quantity": 10, "entry_price": 100.0, "exit_price": 100.0,
        "entry_ts": idx, "exit_ts": idx, "gross_pnl": [p + costs for p in pnls], "costs": costs, "net_pnl": pnls,
    })


def _fills(slip_bps, n=10):
    price = 100.0 * (1 + slip_bps / 10_000)
    return pd.DataFrame({"side": "BUY", "quantity": 10, "price": price, "ref_price": 100.0, "costs": 1.0}, index=range(n))


# ---- side metrics ---------------------------------------------------------------------


def test_side_metrics_basic():
    m = side_metrics(_trades([10, -5, 20, -5]), _fills(4.0))
    assert m["n_trades"] == 4 and m["win_rate_pct"] == pytest.approx(50.0)
    assert m["avg_net_pnl"] == "5.00" and m["avg_cost"] == "2.00"
    assert m["avg_slippage_bps"] == pytest.approx(4.0)
    assert m["trading_days"] == 4 and m["trades_per_day"] == pytest.approx(1.0)


def test_side_metrics_without_trades_or_reference_prices():
    empty = side_metrics(pd.DataFrame(), pd.DataFrame())
    assert empty["n_trades"] == 0 and empty["win_rate_pct"] is None and empty["avg_slippage_bps"] is None
    no_ref = side_metrics(_trades([1.0]), pd.DataFrame({"side": ["BUY"], "quantity": [1], "price": [100.0], "costs": [1.0]}))
    assert no_ref["avg_slippage_bps"] is None


def test_sell_slippage_is_adverse_when_price_is_below_reference():
    fills = pd.DataFrame({"side": ["SELL"], "quantity": [10], "price": [99.9], "ref_price": [100.0], "costs": [1.0]})
    assert side_metrics(_trades([1.0]), fills)["avg_slippage_bps"] == pytest.approx(10.0)


# ---- flags ---------------------------------------------------------------------------------


def _ids(flags):
    return {f["id"]: f["level"] for f in flags}


def test_matching_behaviour_raises_no_warnings():
    bt = side_metrics(_trades([10, -5, 20, -5, 8, -4]), _fills(4.0))
    live = side_metrics(_trades([9, -5, 19, -6, 8, -4]), _fills(5.0))
    flags = compare_sides(live, bt)
    assert not [f for f in flags if f["level"] in ("warn", "bad")], flags


def test_each_failure_mode_is_flagged():
    bt = side_metrics(_trades([10, -5, 20, -5, 8, -4, 12, -3]), _fills(3.0))
    worse_fills = side_metrics(_trades([10, -5, 20, -5, 8, -4, 12, -3]), _fills(20.0))
    assert _ids(compare_sides(worse_fills, bt))["slippage"] in ("warn", "bad")

    costly = side_metrics(_trades([10, -5, 20, -5, 8, -4, 12, -3], costs=4.0), _fills(3.0))
    assert _ids(compare_sides(costly, bt))["costs"] == "warn"

    fewer = side_metrics(_trades([10, -5, 20, -5, 8]), _fills(3.0))  # 5 trades vs 8 in the same window
    assert _ids(compare_sides(fewer, bt))["trade_count"] == "warn"

    losing = side_metrics(_trades([-5, -5, -5, 4, -5, -5, -5, -5]), _fills(3.0))
    ids = _ids(compare_sides(losing, bt))
    assert ids["expectancy"] == "bad" and ids["win_rate"] == "warn"


def test_tiny_samples_are_reported_as_info_not_judged():
    bt = side_metrics(_trades([10, -5, 20, -5, 8, -4]), _fills(3.0))
    live = side_metrics(_trades([-9, -9]), _fills(50.0))
    flags = compare_sides(live, bt)
    assert [f["id"] for f in flags] == ["sample"] and flags[0]["level"] == "info"


# ---- DB-backed report --------------------------------------------------------------------------


def _seed(tmp_path, live_slip_bps=5.0, live_pnls=(10, -5, 20, -5, 8, -4)):
    data_dir = tmp_path / "data"
    (data_dir / "backtests").mkdir(parents=True)
    db = Database(data_dir / "algo.db")
    bt_trades = _trades([10, -5, 20, -5, 8, -4], start="2025-03-03")
    bt_trades.to_csv(data_dir / "backtests" / "bt-x-trades.csv", index=False)
    _fills(3.0).assign(ts=pd.bdate_range("2025-03-03", periods=10)).to_csv(data_dir / "backtests" / "bt-x-fills.csv", index=False)
    (data_dir / "backtests" / "bt-x-summary.json").write_text(json.dumps({
        "run_id": "bt-x", "config": {"strategy_id": "s", "initial_capital": "1000000"}, "metrics": {},
    }))
    now = "2025-03-03T09:20:00+00:00"
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, created_at, updated_at, started_at)"
            " VALUES ('dep-1','s','paper','stopped','{}','{}','1000000',?,?,?)", (now, now, now))
        for i, pnl in enumerate(live_pnls):
            ts = (pd.Timestamp("2025-03-03") + pd.offsets.BDay(i)).isoformat()
            conn.execute(
                "INSERT INTO trades (trade_id, run_id, symbol, side, qty, entry_price, exit_price, entry_ts, exit_ts, gross_pnl, costs, net_pnl, branch, tag, reason)"
                " VALUES (?, 'dep-1','X','BUY',10,100,100,?,?,?,2,?,NULL,'t','r')", (f"t{i}", ts, ts, pnl + 2, pnl))
            conn.execute(
                "INSERT INTO orders (order_uid, run_id, correlation_id, symbol, security_id, segment, side, order_type, product, qty, remaining_qty, state, created_at, updated_at)"
                " VALUES (?, 'dep-1', ?, 'X','1','NSE_EQ','BUY','MARKET','INTRADAY',10,0,'FILLED',?,?)", (f"o{i}", f"c{i}", now, now))
            conn.execute(
                "INSERT INTO fills (fill_id, order_uid, run_id, symbol, side, qty, price, costs_json, ts_utc) VALUES (?, ?, 'dep-1','X','BUY',10,?,?,?)",
                (f"f{i}", f"o{i}", 100 * (1 + live_slip_bps / 10_000), json.dumps({"brokerage": 1.0, "_ref_price": 100.0}), ts))
    return db, data_dir


def test_report_compares_a_deployment_to_a_backtest_over_the_same_window(tmp_path):
    db, data_dir = _seed(tmp_path)
    rep = drift_report(db, data_dir, "dep-1", "bt-x")
    assert rep["comparable"] is True
    assert rep["live"]["n_trades"] == 6 and rep["backtest"]["n_trades"] == 6
    assert rep["live"]["avg_slippage_bps"] == pytest.approx(5.0) and rep["backtest"]["avg_slippage_bps"] == pytest.approx(3.0)
    assert rep["window"]["from"] == "2025-03-03" and rep["window"]["to"] == "2025-03-10"
    assert not [f for f in rep["flags"] if f["level"] in ("warn", "bad")]


def test_report_flags_much_worse_live_slippage(tmp_path):
    db, data_dir = _seed(tmp_path, live_slip_bps=40.0)
    rep = drift_report(db, data_dir, "dep-1", "bt-x")
    assert {f["id"]: f["level"] for f in rep["flags"]}["slippage"] in ("warn", "bad")


def test_report_handles_missing_things(tmp_path):
    db, data_dir = _seed(tmp_path, live_pnls=())
    rep = drift_report(db, data_dir, "dep-1", "bt-x")
    assert rep["comparable"] is False and "no trades" in rep["reason"].lower()
    with pytest.raises(AppError) as e1:
        drift_report(db, data_dir, "dep-nope", "bt-x")
    assert e1.value.http_status == 404
    with pytest.raises(AppError) as e2:
        drift_report(db, data_dir, "dep-1", "bt-nope")
    assert e2.value.http_status == 404


def test_side_metrics_es_is_a_percent_of_that_sides_capital():
    """ES 95% is the mean worst-5%-day loss as a % of the side's own capital, never of a fixed ₹1 lakh."""
    t = _trades([-5000.0] + [100.0] * 19)
    t["exit_ts"] = pd.date_range("2026-11-02", periods=20, freq="D").astype(str)
    assert side_metrics(t, _fills(4.0), capital=500_000)["es_95_pct"] == pytest.approx(1.0)
    assert side_metrics(t, _fills(4.0), capital=1_000_000)["es_95_pct"] == pytest.approx(0.5)
    assert side_metrics(t, _fills(4.0))["es_95_pct"] is None
