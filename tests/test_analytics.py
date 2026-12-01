"""M10 — rolling / benchmark-relative / regime analytics, MAE-MFE, cost attribution (pure, hand-checkable)."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.backtest.analytics import (
    benchmark_relative,
    cost_attribution,
    excursion_summary,
    regime_breakdown,
    rolling_metrics,
    trade_excursions,
)


def _days(n, start="2024-01-01"):
    return pd.bdate_range(start, periods=n)


# ---- rolling ------------------------------------------------------------------


def test_rolling_sharpe_matches_hand_value_and_length():
    r = pd.Series([0.01, 0.02, 0.03], index=_days(3))
    pts = rolling_metrics(r, window=3, rf_daily=0.0)
    assert len(pts) == 1
    assert pts[0]["sharpe"] == pytest.approx(2.0 * math.sqrt(252), rel=1e-9)  # mean .02 / std .01
    assert pts[0]["vol_pct"] == pytest.approx(0.01 * math.sqrt(252) * 100, rel=1e-9)
    assert pts[0]["ts"].startswith("2024-01-03")


def test_rolling_handles_short_and_flat_series():
    assert rolling_metrics(pd.Series([0.01, 0.02], index=_days(2)), window=5) == []
    flat = rolling_metrics(pd.Series([0.0] * 6, index=_days(6)), window=3)
    assert all(p["sharpe"] == 0.0 for p in flat)  # zero variance is 0, never inf/NaN


# ---- benchmark-relative ----------------------------------------------------------


def test_beta_two_strategy_has_unit_correlation_and_double_capture():
    rng = np.random.default_rng(1)
    b = pd.Series(rng.normal(0.0005, 0.01, 120), index=_days(120))
    out = benchmark_relative(2 * b, b, rf_daily=0.0)
    assert out["beta"] == pytest.approx(2.0)
    assert out["correlation"] == pytest.approx(1.0)
    assert out["alpha_annual_pct"] == pytest.approx(0.0, abs=1e-9)
    assert out["up_capture"] == pytest.approx(2.0) and out["down_capture"] == pytest.approx(2.0)
    assert out["n_days"] == 120


def test_constant_outperformance_is_alpha_with_zero_tracking_error():
    rng = np.random.default_rng(2)
    b = pd.Series(rng.normal(0, 0.01, 100), index=_days(100))
    out = benchmark_relative(b + 0.001, b, rf_daily=0.0)
    assert out["beta"] == pytest.approx(1.0)
    assert out["alpha_annual_pct"] == pytest.approx(0.001 * 252 * 100)
    assert out["tracking_error_pct"] == pytest.approx(0.0, abs=1e-9)
    assert out["information_ratio"] is None  # zero tracking error -> undefined, not inf


def test_benchmark_relative_needs_overlap():
    a = pd.Series(np.zeros(10), index=_days(10))
    assert benchmark_relative(a, a, rf_daily=0.0) is None  # < 20 overlapping days
    b = pd.Series(np.zeros(30), index=_days(30, "2030-01-01"))
    assert benchmark_relative(pd.Series(np.zeros(30), index=_days(30)), b, rf_daily=0.0) is None  # no overlap


# ---- regimes -----------------------------------------------------------------------


def test_regime_breakdown_attributes_returns_to_trend_regimes():
    n = 40
    idx = _days(n)
    close = pd.Series(list(np.linspace(100, 140, 20)) + list(np.linspace(140, 100, 20)), index=idx)
    # +1 % on days the benchmark closes above its 5-day SMA, -1 % otherwise (the SMA lags, so the turn is a day late)
    strat = pd.Series(np.where(close > close.rolling(5).mean(), 0.01, -0.01), index=idx)
    rows = regime_breakdown(strat, close, vol_window=5, trend_window=5)
    trend = {r["regime"]: r for r in rows if r["dimension"] == "trend"}
    assert set(trend) == {"bull", "bear"}
    assert trend["bull"]["mean_daily_pct"] == pytest.approx(1.0)
    assert trend["bear"]["mean_daily_pct"] == pytest.approx(-1.0)
    assert trend["bull"]["win_day_pct"] == pytest.approx(100.0) and trend["bear"]["win_day_pct"] == pytest.approx(0.0)
    vol = [r for r in rows if r["dimension"] == "volatility"]
    assert {r["regime"] for r in vol} == {"high_vol", "low_vol"}
    assert sum(r["days"] for r in vol) == sum(r["days"] for r in rows if r["dimension"] == "trend")  # same classified days


def test_regime_breakdown_empty_when_history_too_short():
    idx = _days(5)
    assert regime_breakdown(pd.Series(0.01, index=idx), pd.Series(100.0, index=idx), vol_window=20, trend_window=100) == []


# ---- MAE / MFE ------------------------------------------------------------------------


def _bars():
    idx = _days(6)
    return pd.DataFrame(
        {"open": [100, 100, 101, 103, 102, 100], "high": [101, 102, 106, 104, 103, 101],
         "low": [99, 98, 100, 101, 99, 97], "close": [100, 101, 105, 102, 100, 98], "volume": 1000.0},
        index=idx,
    ), idx


def test_long_trade_excursions_use_bars_between_entry_and_exit_inclusive():
    bars, idx = _bars()
    trades = pd.DataFrame([{
        "symbol": "X", "side": "BUY", "quantity": 10, "entry_price": 100.0, "exit_price": 102.0,
        "entry_ts": idx[1], "exit_ts": idx[4], "net_pnl": 20.0, "gross_pnl": 20.0, "costs": 0.0,
    }])
    out = trade_excursions(trades, {"X": bars})
    row = out.iloc[0]
    assert row["mae_pct"] == pytest.approx(2.0)   # lowest low in bars 1..4 = 98 -> (100-98)/100
    assert row["mfe_pct"] == pytest.approx(6.0)   # highest high = 106
    assert row["capture_pct"] == pytest.approx(2.0 / 6.0 * 100)  # realised 2% of a 6% favourable move


def test_short_trade_flips_adverse_and_favourable():
    bars, idx = _bars()
    trades = pd.DataFrame([{
        "symbol": "X", "side": "SELL", "quantity": 5, "entry_price": 103.0, "exit_price": 100.0,
        "entry_ts": idx[3], "exit_ts": idx[5], "net_pnl": 15.0, "gross_pnl": 15.0, "costs": 0.0,
    }])
    row = trade_excursions(trades, {"X": bars}).iloc[0]
    assert row["mae_pct"] == pytest.approx((104 - 103) / 103 * 100)  # highest high 104
    assert row["mfe_pct"] == pytest.approx((103 - 97) / 103 * 100)   # lowest low 97


def test_excursions_skip_trades_without_bars_and_summarise():
    bars, idx = _bars()
    trades = pd.DataFrame([
        {"symbol": "X", "side": "BUY", "quantity": 1, "entry_price": 100.0, "exit_price": 101.0,
         "entry_ts": idx[0], "exit_ts": idx[2], "net_pnl": 1.0, "gross_pnl": 1.0, "costs": 0.0},
        {"symbol": "NOPE", "side": "BUY", "quantity": 1, "entry_price": 100.0, "exit_price": 99.0,
         "entry_ts": idx[0], "exit_ts": idx[2], "net_pnl": -1.0, "gross_pnl": -1.0, "costs": 0.0},
    ])
    ex = trade_excursions(trades, {"X": bars})
    assert len(ex) == 2 and math.isnan(ex.iloc[1]["mae_pct"])
    s = excursion_summary(ex)
    assert s["n_trades"] == 1 and s["median_mae_pct"] >= 0 and s["median_mfe_pct"] >= 0
    assert "median_capture_pct" in s and "mean_capture_pct" not in s
    assert excursion_summary(pd.DataFrame())["n_trades"] == 0


# ---- cost attribution ---------------------------------------------------------------------


def test_cost_attribution_walks_ideal_to_net():
    fills = pd.DataFrame([
        {"quantity": 10, "price": 100.2, "ref_price": 100.0, "side": "BUY", "costs": 5.0,
         "brokerage": 3.0, "stt": 0.0, "gst": 0.5, "transaction": 1.5},
        {"quantity": 10, "price": 109.7, "ref_price": 110.0, "side": "SELL", "costs": 7.0,
         "brokerage": 3.0, "stt": 2.0, "gst": 0.9, "transaction": 1.1},
    ])
    trades = pd.DataFrame([{"gross_pnl": 95.0, "costs": 12.0, "net_pnl": 83.0}])
    out = cost_attribution(fills, trades)
    assert out["slippage_cost"] == pytest.approx(10 * 0.2 + 10 * 0.3)
    assert out["gross_pnl"] == 95.0 and out["net_pnl"] == 83.0
    assert out["ideal_pnl"] == pytest.approx(95.0 + 5.0)
    assert out["charges_total"] == pytest.approx(12.0)
    assert out["charges_by_type"]["brokerage"] == pytest.approx(6.0) and out["charges_by_type"]["stt"] == pytest.approx(2.0)
    assert out["friction_pct_of_ideal"] == pytest.approx((5.0 + 12.0) / 100.0 * 100)


def test_cost_attribution_without_ref_price_reports_unknown_slippage():
    fills = pd.DataFrame([{"quantity": 1, "price": 100.0, "side": "BUY", "costs": 1.0, "brokerage": 1.0}])
    out = cost_attribution(fills, pd.DataFrame([{"gross_pnl": 5.0, "costs": 1.0, "net_pnl": 4.0}]))
    assert out["slippage_cost"] is None and out["ideal_pnl"] is None and out["friction_pct_of_ideal"] is None
    assert out["charges_total"] == pytest.approx(1.0)
