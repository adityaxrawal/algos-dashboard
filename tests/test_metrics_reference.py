"""CR-08 / CR-09 independent reference tests for metrics and costs.

Reference values come from the mathematical definitions written out literally
below (or the audit's published numbers) — never from calling the module under
test's own helpers twice.
"""

import math

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.metrics import compute_metrics, sortino_ratio
from algo_dashboard.types import ProductType, Segment

# ---- reference formulas (independent re-statements of the definitions) ------

def _ref_sortino(r: list[float], mar_per_period: float = 0.0) -> float:
    excess = [x - mar_per_period for x in r]
    n = len(excess)
    mean = sum(excess) / n
    semi = math.sqrt(sum(min(0.0, x) ** 2 for x in excess) / n)
    return mean / semi * math.sqrt(252)


def _ref_sharpe(r: list[float], mar_per_period: float = 0.0) -> float:
    excess = [x - mar_per_period for x in r]
    n = len(excess)
    mean = sum(excess) / n
    var = sum((x - mean) ** 2 for x in excess) / (n - 1)
    return mean / math.sqrt(var) * math.sqrt(252)


# ---- CR-08: Sortino is full-sample semi-deviation, not std of negatives -----

def test_sortino_matches_audit_reference_value():
    """Audit: [0.02]*5 + [-0.01, -0.0101] -> true 33.73 (old code: 2562.50)."""
    r = [0.02] * 5 + [-0.01, -0.0101]
    expected = 33.73
    got = sortino_ratio(pd.Series(r))
    assert got == pytest.approx(expected, rel=1e-3)
    assert got == pytest.approx(_ref_sortino(r), rel=1e-12)

    # the old (wrong) formula for contrast
    negs = pd.Series([-0.01, -0.0101])
    old = float(np.mean(r) / negs.std() * np.sqrt(252))
    assert old == pytest.approx(2562.5, rel=0.05)  # what the bug produced
    assert not math.isclose(got, old, rel_tol=0.1)


def test_sortino_includes_zero_downside_periods_in_denominator():
    # many up-periods must dilute the semi-deviation's N (full-sample definition)
    r = [0.01] * 99 + [-0.05]
    assert sortino_ratio(pd.Series(r)) == pytest.approx(_ref_sortino(r), rel=1e-12)


def test_sortino_mar_parameter():
    r = [0.01, 0.02, -0.01, 0.015, -0.02, 0.01, 0.0]
    assert sortino_ratio(pd.Series(r), mar=0.0002) == pytest.approx(_ref_sortino(r, 0.0002), rel=1e-12)


# ---- CR-08: intraday Sharpe standardized via daily resampling --------------

def _daily_equity() -> pd.Series:
    rets = [0.01, -0.02, 0.015, 0.005, -0.01, 0.02, -0.005, 0.01, 0.0, -0.015,
            0.012, -0.008, 0.006, 0.0, -0.01, 0.018, -0.002, 0.009, -0.012, 0.01]
    idx = pd.bdate_range("2024-01-01", periods=len(rets) + 1)
    values = [100_000.0]
    for r in rets:
        values.append(values[-1] * (1 + r))
    return pd.Series(values, index=idx)


def _intraday_of(eod: pd.Series, per_day: int = 10) -> pd.Series:
    """Build a per_day-bar 5m series whose resample('1D').last() == eod.

    Day 0 stays flat at eod[0]; day i (i>=1) runs from eod[i-1] to eod[i].
    """
    out = {}
    for i in range(len(eod)):
        day = eod.index[i]
        ts = pd.date_range(day + pd.Timedelta(hours=9, minutes=15), periods=per_day, freq="5min")
        end = float(eod.iloc[i])
        start = float(eod.iloc[i - 1]) if i > 0 else end
        out.update(zip(ts, np.linspace(start, end, per_day)))
    return pd.Series(out)


def test_intraday_sharpe_equals_daily_sharpe_reference():
    eod = _daily_equity()
    daily_r = eod.pct_change().dropna().tolist()
    expected = _ref_sharpe(daily_r)

    m_daily = compute_metrics(eod, pd.DataFrame(), starting_capital=100_000, risk_free_annual=0.0)
    intraday = _intraday_of(eod)
    m_intraday = compute_metrics(intraday, pd.DataFrame(), starting_capital=100_000, risk_free_annual=0.0)

    assert m_daily.sharpe == pytest.approx(expected, rel=1e-9)
    assert m_intraday.sharpe == pytest.approx(expected, rel=1e-9)

    # default risk_free_annual (0.065) matches independent MAR-adjusted Sharpe reference
    m_default = compute_metrics(eod, pd.DataFrame(), starting_capital=100_000)
    assert m_default.sharpe == pytest.approx(_ref_sharpe(daily_r, mar_per_period=0.065 / 252), rel=1e-9)

    # the pre-fix behaviour annualized 5m returns by sqrt(252): very different
    bar_level = float(intraday.pct_change().dropna().mean() / intraday.pct_change().dropna().std() * np.sqrt(252))
    assert not math.isclose(m_intraday.sharpe, bar_level, rel_tol=0.05)


def test_extended_metrics_match_independent_reference():
    idx = pd.bdate_range("2024-01-01", periods=10)
    equity = pd.Series([100_000, 102_000, 101_000, 105_000, 103_000, 106_000, 104_000, 108_000, 110_000, 112_000], index=idx, dtype=float)
    bench = pd.Series([100, 101, 100.5, 102, 101, 103, 102, 104, 105, 106], index=idx, dtype=float)
    trades = pd.DataFrame([
        {"net_pnl": 2000.0, "costs": 50.0, "entry_ts": idx[0], "exit_ts": idx[2]},
        {"net_pnl": -1000.0, "costs": 50.0, "entry_ts": idx[2], "exit_ts": idx[4]},
        {"net_pnl": -500.0, "costs": 50.0, "entry_ts": idx[4], "exit_ts": idx[6]},
        {"net_pnl": 5000.0, "costs": 50.0, "entry_ts": idx[6], "exit_ts": idx[9]},
    ])
    invested = pd.Series([50_000.0] * 5 + [0.0] * 5, index=idx)
    m = compute_metrics(equity, trades, starting_capital=100_000, risk_free_annual=0.0, invested=invested, benchmark_equity=bench)

    # Independent checks
    assert m.avg_win_inr == pytest.approx(3500.0)
    assert m.avg_loss_inr == pytest.approx(-750.0)
    assert m.payoff_ratio == pytest.approx(3500.0 / 750.0)
    assert m.max_consec_wins == 1
    assert m.max_consec_losses == 2
    assert m.total_costs_inr == pytest.approx(200.0)
    assert m.calmar_ratio == pytest.approx(m.cagr_pct / abs(m.max_drawdown_pct), rel=1e-9)
    assert m.recovery_factor == pytest.approx(12_000.0 / abs(m.max_drawdown_inr), rel=1e-9)
    assert m.annualized_vol_pct == pytest.approx(float(equity.pct_change().dropna().std() * math.sqrt(252) * 100), rel=1e-9)
    expected_exp = sum(50_000.0 / float(equity.iloc[i]) for i in range(5)) / 10.0 * 100.0
    assert m.exposure_pct == pytest.approx(expected_exp, rel=1e-9)
    assert m.beta is not None and m.beta > 0
    assert m.alpha_annual_pct is not None


def test_risk_free_rate_lowers_sharpe_and_sortino():
    eod = _daily_equity()
    m0 = compute_metrics(eod, pd.DataFrame(), starting_capital=100_000, risk_free_annual=0.0)
    m1 = compute_metrics(eod, pd.DataFrame(), starting_capital=100_000, risk_free_annual=0.07)
    assert m1.sharpe < m0.sharpe
    assert m1.sortino < m0.sortino


# ---- CR-08: CAGR guard -----------------------------------------------------

def test_cagr_no_overflow_on_sub_day_curve():
    idx = pd.DatetimeIndex(["2024-01-01 09:15", "2024-01-01 15:00"])
    equity = pd.Series([100_000.0, 101_000.0], index=idx)
    m = compute_metrics(equity, pd.DataFrame(), starting_capital=100_000)
    assert math.isfinite(m.cagr_pct)
    assert m.cagr_pct == 0.0  # sub-day span: CAGR not meaningful


# ---- CR-09: options transaction charge is 0.0355299% of premium (NSE/FA/73061) --

def test_options_txn_charge_matches_published_rate():
    costs = CostModel()
    assert costs.txn_nse_options_pct == pytest.approx(0.000355299, rel=1e-9)

    breakdown = costs.fill_cost(
        price=100.0, quantity=75, side="SELL",
        product=ProductType.INTRADAY, segment=Segment.NSE_FNO, instrument_type="OPTIDX",
    )
    turnover = 100.0 * 75.0
    # independent reference: NSE option transaction charge = ₹3,552.99/crore of premium (NSE/FA/73061)
    # (fill_cost rounds the breakdown to 4 decimals)
    assert breakdown["transaction"] == pytest.approx(turnover * 0.000355299, rel=1e-4)


def test_slippage_ticks_use_provided_tick_size():
    costs = CostModel(slippage_pct=0.0, slippage_ticks=1.0)
    # 1 tick at 0.05 default
    assert costs.slippage_price(100.0, "BUY") == pytest.approx(100.05)
    # 1 tick at 0.5 (e.g. BANKNIFTY) — pre-fix hardcoded 0.05
    assert costs.slippage_price(100.0, "BUY", tick_size=0.5) == pytest.approx(100.5)


# ---- HIGH-06: negative equity CAGR, short-span guard, Day-0 return, tz-safe benchmark ----

def test_cagr_negative_equity_clamped_and_short_span_guarded():
    import warnings

    # 1. Negative final equity over >30 days must clamp cagr_pct=-100 and emit no RuntimeWarning
    idx_long = pd.bdate_range("2024-01-01", periods=40)
    eq_blowup = pd.Series(np.linspace(100_000.0, -5_000.0, 40), index=idx_long)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        m_blow = compute_metrics(eq_blowup, pd.DataFrame(), starting_capital=100_000.0)
    assert not any(issubclass(w.category, RuntimeWarning) for w in caught)
    assert m_blow.cagr_pct == pytest.approx(-100.0)
    assert math.isfinite(m_blow.calmar_ratio)

    # 2. 2-day +2% span (<30 calendar days) must NOT explode to 3620.54%
    idx_2d = pd.DatetimeIndex(["2024-01-01", "2024-01-03"])
    m_2d = compute_metrics(pd.Series([100_000.0, 102_000.0], index=idx_2d), pd.DataFrame(), starting_capital=100_000.0)
    assert m_2d.cagr_pct == 0.0

    # 3. 180-day curve matches exact independent compound CAGR formula
    idx_180 = pd.date_range("2024-01-01", periods=181, freq="D")
    eq_180 = pd.Series(np.linspace(100_000.0, 120_000.0, 181), index=idx_180)
    m_180 = compute_metrics(eq_180, pd.DataFrame(), starting_capital=100_000.0)
    years = 180.0 / 365.25
    expected_cagr = ((120_000.0 / 100_000.0) ** (1.0 / years) - 1.0) * 100.0
    assert m_180.cagr_pct == pytest.approx(expected_cagr, rel=1e-9)


def test_day0_return_included_and_mixed_tz_benchmark_works():
    from algo_dashboard.backtest.metrics import daily_returns

    # Day 0 already gained +2% from starting_capital=100_000 -> must be included
    idx_ist = pd.date_range("2024-01-01", periods=5, freq="B", tz="Asia/Kolkata")
    eq = pd.Series([102_000.0, 103_020.0, 101_989.8, 104_029.596, 105_069.89196], index=idx_ist)
    dr = daily_returns(eq, starting_capital=100_000.0)
    assert len(dr) == 5
    assert dr.iloc[0] == pytest.approx(0.02, rel=1e-12)

    # Naive benchmark vs IST equity -> alpha & beta compute cleanly without TypeError
    idx_naive = pd.bdate_range("2024-01-01", periods=5)
    bench = pd.Series([100.0, 101.0, 100.5, 102.0, 103.0], index=idx_naive)
    m = compute_metrics(eq, pd.DataFrame(), starting_capital=100_000.0, benchmark_equity=bench)
    assert m.beta is not None and math.isfinite(m.beta)
    assert m.alpha_annual_pct is not None and math.isfinite(m.alpha_annual_pct)
