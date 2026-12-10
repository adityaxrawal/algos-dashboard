"""M27.7 — F&O checks in the §6.2 gate: minimum trades, net positive after SEBI's new F&O regime, and the data-coverage
pre-check (a grid point whose legs the option cache covers < 95 % of the time is refused and recorded, not run)."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest
from test_strategy_gate import DAYS, GRID, _fake_run, _graded, _split

from algo_dashboard.research import strategy_gate as sgate

REGIME = date(2016, 6, 1)  # inside the fake runner's 2012-2017 days


def _fno(run, **kw):
    opts = {"capital": 300_000, "folds": 3, "train_ratio": 0.5, "purge_bars": 5, "prior_trials": 5,
            "dd_limit_pct": 50.0, "sleeve": "fno", "min_trades": 50, "regime_start": REGIME}
    opts.update(kw)
    return sgate.run_gate(run, GRID, DAYS, **_split(opts))


def test_an_fno_report_has_eleven_checks_and_no_equity_bets_check():
    rep = _fno(_fake_run(_graded))
    assert len(rep.checks) == 11
    assert {"min_trades", "post_regime", "data_coverage"} <= set(rep.checks) and "bets" not in rep.checks
    assert rep.checks["min_trades"].passed and rep.checks["post_regime"].passed  # 60 trades; a positive edge


def test_equity_reports_are_unchanged():
    cfg = sgate.GateConfig(capital=300_000, folds=3, train_ratio=0.5, purge_bars=5, dd_limit_pct=50.0, min_bets=50)
    rep = sgate.run_gate(_fake_run(_graded), GRID, DAYS, config=cfg)
    assert len(rep.checks) == 9 and "bets" in rep.checks and "min_trades" not in rep.checks


def test_too_few_trades_fails():
    rep = _fno(_fake_run(_graded), min_trades=80)  # the fake runner makes 60
    c = rep.checks["min_trades"]
    assert c.passed is False and c.value == 60 and rep.verdict == "FAIL"


def test_losing_after_the_regime_change_fails_even_with_a_good_history():
    def edge(p):
        return _graded(p)

    base = _fake_run(edge)

    def run(params, start, end, trade_start, cost_mult=1.0):
        out = base(params, start, end, trade_start, cost_mult)
        r = out.returns.copy()
        r[r.index >= pd.Timestamp(REGIME, tz="Asia/Kolkata")] = -0.002  # bleeds every day after the regime change
        return sgate.RunOutcome(returns=r, equity=300_000 * (1 + r).cumprod(), trades=out.trades)

    rep = _fno(run)
    c = rep.checks["post_regime"]
    assert c.passed is False and c.value < 0 and rep.verdict == "FAIL"


def test_a_window_ending_before_the_regime_is_not_testable():
    rep = _fno(_fake_run(_graded), regime_start=date(2030, 1, 1))
    assert rep.checks["post_regime"].passed is None


# ---- coverage pre-check ----------------------------------------------------------------------------------------------

def _report(pcts: dict[str, float | None], strategy="toy-strangle"):
    return {"underlying": "NIFTY", "threshold_pct": 95.0, "probes": [
        {"id": f"p {k}", "strategy": strategy, "grid_points": [k], "covered_pct": v} for k, v in pcts.items()]}


def test_points_below_coverage_are_refused_and_recorded_not_run():
    seen = []
    base = _fake_run(_graded)

    def run(params, *a, **k):
        seen.append(dict(params))
        return base(params, *a, **k)

    cov = sgate.CoverageInputs(strategy="toy-strangle", reports=[_report({"n=12 b=2.0": 60.0, "n=12 b=1.5": 96.0})])
    rep = _fno(run, coverage=cov)
    assert {"n": 12, "b": 2.0} not in seen  # never run
    assert len(rep.grid_results) == 8 and rep.n_trials == 8 + 5
    assert rep.refused == [{"params": {"n": 12, "b": 2.0}, "reason": "coverage 60.0 % < 95 % (NIFTY, probe p n=12 b=2.0)"}]
    c = rep.checks["data_coverage"]
    assert c.passed is True and "1 of 9" in c.note
    assert "Refused grid points" in rep.to_markdown()


def test_coverage_matching_is_by_value_not_by_spelling():
    cov = sgate.CoverageInputs(strategy="toy-strangle", reports=[_report({"b=2 n=12": 10.0})])
    rep = _fno(_fake_run(_graded), coverage=cov)
    assert rep.refused and rep.refused[0]["params"] == {"n": 12, "b": 2.0}


def test_probes_of_another_strategy_do_not_apply():
    cov = sgate.CoverageInputs(strategy="toy-strangle", reports=[_report({"n=12 b=2.0": 10.0}, strategy="other")])
    rep = _fno(_fake_run(_graded), coverage=cov)
    assert rep.refused == [] and rep.checks["data_coverage"].passed is True
    assert "no coverage probe" in rep.checks["data_coverage"].note


def test_probes_without_a_report_make_the_check_not_testable():
    cov = sgate.CoverageInputs(strategy="toy-strangle", reports=[], missing_reports=["NIFTY"])
    rep = _fno(_fake_run(_graded), coverage=cov)
    assert rep.checks["data_coverage"].passed is None and "algod fno-coverage --underlying NIFTY" in rep.checks["data_coverage"].note


def test_every_point_refused_stops_the_gate():
    cov = sgate.CoverageInputs(strategy="toy-strangle", reports=[_report({f"n={n} b={b}": 1.0 for n in GRID["n"] for b in GRID["b"]})])
    with pytest.raises(ValueError, match="every grid point"):
        _fno(_fake_run(_graded), coverage=cov)
