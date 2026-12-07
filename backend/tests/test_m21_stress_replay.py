"""M21 / QS-RISK-06: stress replay — named days, the largest gap opens in the data and ±5 % / ±10 % gap shocks — and
its place in the §6.2 gate (check 9): any scenario breaching the sleeve stop fails; no named day in the window = not
testable."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.backtest.options_model import bs_price
from algo_dashboard.research import strategy_gate as sgate
from algo_dashboard.research import stress

DAYS = pd.bdate_range("2019-06-03", "2021-06-30", tz="Asia/Kolkata") + pd.Timedelta(hours=15, minutes=30)


def _bars(close: pd.Series, spot: pd.Series | None = None) -> pd.DataFrame:
    df = pd.DataFrame({"open": close, "high": close, "low": close, "close": close, "volume": 1_000.0})
    if spot is not None:
        df["spot"] = spot
    return df


# ---- shocking the data ----------------------------------------------------------------------------------------------


def test_a_gap_shock_shifts_linear_series_from_the_shock_bar_on():
    px = pd.Series(100.0, index=DAYS)
    at = DAYS[100]
    out = stress.shock_data({"INFY": _bars(px)}, at, -0.10)["INFY"]
    assert (out.loc[out.index < at, "close"] == 100.0).all()
    assert np.allclose(out.loc[out.index >= at, ["open", "high", "low", "close"]].to_numpy(), 90.0)
    assert (out["volume"] == 1_000.0).all()


def test_a_gap_shock_reprices_options_off_the_shocked_spot_not_by_scaling_the_premium():
    idx = DAYS[:20]
    exp = idx[-1].date()
    sym = f"NIFTY-{exp.strftime('%d%b%Y').upper()}-24000-PE"
    t = np.array([max((exp - d.date()).days, 0) / 365.0 for d in idx])
    prem = pd.Series([bs_price(24_500.0, 24_000.0, x, 0.065, 0.15, "PE") for x in t], index=idx)
    df = _bars(prem, pd.Series(24_500.0, index=idx))
    at = idx[5]
    out = stress.shock_data({sym: df}, at, -0.10)[sym]
    assert out.loc[at, "spot"] == pytest.approx(22_050.0)
    want = bs_price(22_050.0, 24_000.0, t[5], 0.065, 0.15, "PE")
    assert out.loc[at, "close"] == pytest.approx(want, rel=1e-3)  # a −10 % gap makes the put far dearer
    assert out.loc[at, "close"] > 10 * prem.iloc[5]
    assert out.loc[idx[4], "close"] == pytest.approx(prem.iloc[4])


def test_largest_gap_opens_are_found_across_symbols():
    a = pd.Series(100.0, index=DAYS)
    df = _bars(a)
    df.loc[DAYS[50], "open"] = 92.0  # one −8 % gap open
    df.loc[DAYS[80], "open"] = 103.0
    gaps = stress.largest_gaps({"A": df, "B": df.copy()}, n=2)
    assert [g[0] for g in gaps] == [DAYS[50].date(), DAYS[80].date()]
    assert gaps[0][1] == pytest.approx(-0.08)


# ---- scenarios -------------------------------------------------------------------------------------------------------


def _outcome(r: pd.Series, capital=100_000.0, trades=None) -> sgate.RunOutcome:
    trades = trades if trades is not None else pd.DataFrame({"entry_ts": [DAYS[0]], "exit_ts": [DAYS[-1]]})
    return sgate.RunOutcome(returns=r, equity=capital * (1 + r).cumprod(), trades=trades)


def _crash_on(day: date, size: float) -> pd.Series:
    r = pd.Series(0.0002, index=DAYS)
    r[r.index.date == day] = -size
    return r


def test_named_days_inside_the_window_are_replayed_and_a_breach_fails():
    out = _outcome(_crash_on(date(2020, 3, 23), 0.20))
    rep = stress.stress_replay(lambda p, shock: out, {}, out, DAYS, capital=100_000.0, sleeve_stop_pct=15.0, gaps=[])
    covid = next(s for s in rep.scenarios if s.when == date(2020, 3, 23))
    assert covid.kind == "named" and covid.breach and covid.max_dd_pct == pytest.approx(20.0, abs=0.5)
    assert rep.passed is False
    assert not any(s.when == date(2024, 6, 4) for s in rep.scenarios)  # outside the window: not replayed


def test_a_strategy_that_survives_every_scenario_passes():
    out = _outcome(pd.Series(0.0002, index=DAYS))
    rep = stress.stress_replay(lambda p, shock: out, {}, out, DAYS, capital=100_000.0, sleeve_stop_pct=15.0, gaps=[])
    assert rep.passed is True
    assert {s.kind for s in rep.scenarios} == {"named", "shock"}
    assert {s.label for s in rep.scenarios if s.kind == "shock"} == {"gap −10 %", "gap −5 %", "gap +5 %", "gap +10 %"}


def test_gap_shocks_hit_the_day_with_the_most_open_trades_and_measure_the_shocked_run():
    calls = []
    trades = pd.DataFrame({"entry_ts": [DAYS[10], DAYS[300], DAYS[305]], "exit_ts": [DAYS[20], DAYS[320], DAYS[310]]})
    flat = _outcome(pd.Series(0.0, index=DAYS), trades=trades)

    def run(params, shock):
        calls.append(shock)
        at, pct = shock
        return _outcome(_crash_on(at.date(), 0.25) if pct == -0.10 else pd.Series(0.0, index=DAYS))

    rep = stress.stress_replay(run, {}, flat, DAYS, capital=100_000.0, sleeve_stop_pct=15.0, gaps=[])
    assert {c[0] for c in calls} == {DAYS[305]}  # three trades open on 305..309; the first such day
    worst = next(s for s in rep.scenarios if s.label == "gap −10 %")
    assert worst.breach and rep.passed is False


def test_no_named_day_in_the_window_is_not_testable():
    days = pd.bdate_range("2022-01-03", periods=200, tz="Asia/Kolkata")
    out = sgate.RunOutcome(returns=pd.Series(0.0, index=days), equity=pd.Series(1e5, index=days),
                           trades=pd.DataFrame({"entry_ts": [days[0]], "exit_ts": [days[5]]}))
    rep = stress.stress_replay(lambda p, shock: out, {}, out, days, capital=100_000.0, sleeve_stop_pct=15.0, gaps=[])
    assert rep.passed is None and "named" in rep.note


def test_largest_gap_days_become_scenarios():
    out = _outcome(_crash_on(date(2019, 9, 20), 0.05))
    rep = stress.stress_replay(lambda p, shock: out, {}, out, DAYS, capital=100_000.0, sleeve_stop_pct=15.0,
                               gaps=[(date(2019, 9, 20), 0.052)])
    gap = next(s for s in rep.scenarios if s.kind == "gap")
    assert gap.when == date(2019, 9, 20) and "+5.2 %" in gap.label and not gap.breach


# ---- the gate --------------------------------------------------------------------------------------------------------


def test_the_gate_takes_the_stress_verdict_into_check_9():
    from test_strategy_gate import _fake_run, _gate, _graded

    run = _fake_run(_graded)
    ok = stress.StressInputs(shock_run=lambda p, shock: run(p, None, None, None, 1.0), gaps=[], sleeve_stop_pct=75.0)
    rep = _gate(run, min_bets=50, dd_limit_pct=50.0, stress=ok)
    assert rep.checks["stress_replay"].passed is True and rep.verdict == "PASS"
    assert "## stress replay" in rep.to_markdown().lower()

    tight = stress.StressInputs(shock_run=ok.shock_run, gaps=[], sleeve_stop_pct=0.5)
    rep = _gate(run, min_bets=50, dd_limit_pct=50.0, stress=tight)
    assert rep.checks["stress_replay"].passed is False and rep.verdict == "FAIL"
