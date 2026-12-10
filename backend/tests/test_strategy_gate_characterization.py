"""Characterization of research/strategy_gate.run_gate (python-doctor refactor safety net): the full GateReport —
every check, the folds, the grid, the stitched OOS returns, refusals, the stress report and the markdown — for equity
and F&O scenarios. Regenerate only for an intended change:

    UPDATE_SNAPSHOTS=1 .venv/bin/pytest backend/tests/test_strategy_gate_characterization.py
"""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

import pandas as pd
from test_backtest_snapshots import _norm
from test_strategy_gate import DAYS, GRID, _fake_run, _graded, _split

from algo_dashboard.research import strategy_gate as sgate
from algo_dashboard.research.stress import StressInputs

SNAP = Path(__file__).parent / "fixtures" / "snapshots" / "strategy_gate.json"
UPDATE = os.environ.get("UPDATE_SNAPSHOTS") == "1"
EQ = {"capital": 300_000, "folds": 3, "train_ratio": 0.5, "purge_bars": 5, "prior_trials": 5, "dd_limit_pct": 10.0,
      "min_bets": 200, "bet_days": 21}
FNO = {"capital": 300_000, "folds": 3, "train_ratio": 0.5, "purge_bars": 5, "prior_trials": 5, "dd_limit_pct": 50.0,
       "sleeve": "fno", "min_trades": 50, "regime_start": date(2016, 6, 1)}


def _gate(run, **opts):
    """run_gate with its options spelled as the callers spell them (the refactor may regroup them)."""
    return sgate.run_gate(run, GRID, DAYS, **_split(opts))


def _report(pcts, strategy="toy-strangle"):
    return {"underlying": "NIFTY", "threshold_pct": 95.0, "probes": [
        {"id": f"p {k}", "strategy": strategy, "grid_points": [k], "covered_pct": v} for k, v in pcts.items()]}


def _bleeding(run):
    def out(params, start, end, trade_start, cost_mult=1.0):
        o = run(params, start, end, trade_start, cost_mult)
        r = o.returns.copy()
        r[r.index >= pd.Timestamp(date(2016, 6, 1), tz="Asia/Kolkata")] = -0.002
        return sgate.RunOutcome(returns=r, equity=300_000 * (1 + r).cumprod(), trades=o.trades)
    return out


def _snap(rep: sgate.GateReport) -> dict:
    return _norm({"checks": {k: vars(c) for k, c in rep.checks.items()}, "verdict": rep.verdict, "n_trials": rep.n_trials,
                  "selected": rep.selected, "best_full": rep.best_full, "grid_results": rep.grid_results,
                  "folds": rep.folds, "oos_returns": rep.oos_returns, "refused": rep.refused,
                  "stress": rep.stress.to_markdown() if rep.stress is not None else None,
                  "markdown": rep.to_markdown()})


def _cases() -> dict[str, dict]:
    graded = _fake_run(_graded)
    spike = _fake_run(lambda p: 0.002 if p == {"n": 10, "b": 1.5} else 0.0)
    calls: list[int] = []

    def run_many(batch):
        calls.append(len(batch))
        return [graded(*c) for c in batch]

    stress = StressInputs(shock_run=lambda p, shock: graded(p, None, None, None, 1.0), gaps=[(date(2014, 3, 3), -0.04)],
                          sleeve_stop_pct=20.0)
    out = {
        "eq_graded": _gate(graded, **{**EQ, "min_bets": 50, "dd_limit_pct": 50.0}),
        "eq_no_edge": _gate(_fake_run(lambda p: 0.0), **EQ),
        "eq_drawdown": _gate(_fake_run(_graded, dd_day=700, crash=0.3), **{**EQ, "dd_limit_pct": 15.0}),
        "eq_spike": _gate(spike, **EQ),
        "eq_stress_run_many": _gate(graded, **{**EQ, "min_bets": 50}, run_many=run_many, stress=stress),
        "fno_graded": _gate(graded, **FNO),
        "fno_coverage": _gate(graded, **FNO, coverage=sgate.CoverageInputs(
            strategy="toy-strangle", reports=[_report({"n=12 b=2.0": 60.0, "n=12 b=1.5": 96.0, "n=8 b=1.0": None})])),
        "fno_missing_report": _gate(graded, **FNO, coverage=sgate.CoverageInputs(strategy="toy-strangle", reports=[],
                                                                                 missing_reports=["NIFTY"])),
        "fno_other_probes": _gate(graded, **FNO, coverage=sgate.CoverageInputs(
            strategy="toy-strangle", reports=[_report({"n=12 b=2.0": 10.0}, strategy="other")])),
        "fno_bleeding_after_regime": _gate(_bleeding(graded), **{**FNO, "min_trades": 80}),
        "fno_before_regime": _gate(graded, **{**FNO, "regime_start": date(2030, 1, 1), "min_trades": None}),
    }
    snaps = {k: _snap(v) for k, v in out.items()}
    snaps["eq_stress_run_many"]["run_many_batches"] = calls
    return snaps


def test_gate_reports_match_snapshot():
    got = json.loads(json.dumps(_cases()))
    if UPDATE:
        SNAP.parent.mkdir(parents=True, exist_ok=True)
        SNAP.write_text(json.dumps(got, indent=1, sort_keys=True) + "\n")
        return
    want = json.loads(SNAP.read_text())
    for case in want:
        for key in want[case]:
            assert got[case][key] == want[case][key], f"{case}: '{key}' changed"
    assert got.keys() == want.keys()


def test_snapshot_cases_cover_every_verdict_and_branch():
    want = json.loads(SNAP.read_text())
    verdicts = {c["verdict"] for c in want.values()}
    assert {"FAIL", "NOT TESTABLE YET"} <= verdicts
    assert want["fno_coverage"]["refused"] and want["eq_stress_run_many"]["stress"]
    assert want["eq_stress_run_many"]["run_many_batches"]
    assert want["fno_missing_report"]["checks"]["data_coverage"]["passed"] is None
