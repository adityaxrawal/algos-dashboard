"""M31.2 — the §6.3 hold-out run: once per prereg and underlying, only after a §6.2 pass, the gate's selected parameters
over the locked window (warmed up on earlier bars, judged from `holdout_start`): pass = Sharpe > 0 and drawdown within
the §6.2 limit. It writes the ledger's `final` row, a report and a `gate_runs` row in a "holdout" batch."""

from __future__ import annotations

import json
from datetime import date

import numpy as np
import pandas as pd
import pytest
from test_fno_backtest import fno_env  # noqa: F401
from test_gate_runner import SPEC, toy  # noqa: F401
from test_research_service import env  # noqa: F401

from algo_dashboard.errors import AppError
from algo_dashboard.research.binding import gate_status
from algo_dashboard.research.ledger import ResearchLedger
from algo_dashboard.services import holdout_run

HOLD = {**SPEC, "from": "2025-03-03", "to": "2025-03-14", "holdout_start": "2025-03-17", "min_trades": 1}
GATE = "§6.2 gate: 2-fold walk-forward, selected = folds' mode"


def _lab(tmp_path, gate: str | None = "pass", spec: dict | None = None, data_dir=None):
    if data_dir is not None:  # the §6.2 data check wants an option coverage report for the underlying
        (data_dir / "reports").mkdir(parents=True, exist_ok=True)
        (data_dir / "reports" / "fno-coverage-TESTIDX-2025-03-28.json").write_text(json.dumps({"probes": []}))
    research = tmp_path / "research"
    (research / "prereg").mkdir(parents=True)
    (research / "prereg" / "toy-hold.md").write_text(f"# toy\n\n```gate-spec\n{json.dumps(spec or HOLD)}\n```\n")
    (research / "prereg" / "registry.json").write_text(json.dumps({
        "default_holdout_start": "2025-03-17", "strategies": {"toy-index-call": {"prereg": "toy-hold"}}}))
    if gate:
        ResearchLedger(research / "ledger.md").record(
            "toy-hold", {"strategy": "toy-index-call", "capital": "250000", "params": {"threshold": 0.0}}, GATE,
            "2025-03-03..2025-03-14", "oos_sharpe pass", gate)
    return research


def test_no_hold_out_run_before_a_gate_pass(toy, tmp_path):  # noqa: F811
    with pytest.raises(AppError) as e:
        holdout_run.preflight(_lab(tmp_path, gate=None), "toy-index-call", "")
    assert e.value.http_status == 409 and "§6.2" in e.value.message
    with pytest.raises(AppError) as e:
        holdout_run.preflight(_lab(tmp_path / "f", gate="fail"), "toy-index-call", "")
    assert "failed §6.2" in e.value.message


def test_the_plan_takes_the_gate_rows_selected_parameters_and_capital(toy, tmp_path):  # noqa: F811
    plan = holdout_run.preflight(_lab(tmp_path), "toy-index-call", "")
    assert plan.selected == {"threshold": 0.0} and plan.capital == "250000" and plan.key == ""
    assert plan.spec.holdout_start == date(2025, 3, 17)


def test_judge_needs_positive_sharpe_and_drawdown_within_the_limit():
    idx = pd.date_range("2025-01-01", periods=60, freq="B", tz="Asia/Kolkata")
    up = pd.Series(100_000 * np.cumprod([1.002 + 0.004 * np.sin(i) for i in range(60)]), index=idx)
    start = idx[20]
    out = holdout_run.judge(up, start, capital=100_000.0, dd_limit_pct=10.0)
    assert out["verdict"] == "PASS" and out["checks"]["holdout_sharpe"]["passed"] is True
    crash = up.copy()
    crash.iloc[40:] = crash.iloc[40:] * 0.8
    out = holdout_run.judge(crash, start, capital=100_000.0, dd_limit_pct=10.0)
    assert out["verdict"] == "FAIL" and out["checks"]["holdout_drawdown"]["passed"] is False
    # bars before the hold-out (the warm-up) are not judged: a fall there does not count
    early = up.copy()
    early.iloc[:10] = early.iloc[:10] * 0.5
    assert holdout_run.judge(early, start, capital=100_000.0, dd_limit_pct=10.0)["verdict"] == "PASS"


def test_a_hold_out_run_end_to_end_is_recorded_once(toy, tmp_path):  # noqa: F811
    research = _lab(tmp_path, data_dir=toy["settings"].data_dir)
    out = holdout_run.run_holdout(toy["db"], research, "toy-index-call", "", toy["settings"], today=date(2025, 3, 31))
    assert out["verdict"] in ("PASS", "FAIL") and out["window"].startswith("2025-03-17..")
    assert set(out["checks"]) == {"holdout_sharpe", "holdout_drawdown"}
    rows = ResearchLedger(research / "ledger.md").rows("toy-hold")
    final = [r for r in rows if r["run"] == "final"]
    assert len(final) == 1 and final[0]["what_changed"].startswith("§6.3 hold-out run")
    assert gate_status(ResearchLedger(research / "ledger.md"), "toy-hold") == "spent"
    assert (research / "reports").glob("toy-hold-holdout*.md")
    with toy["db"].connection() as conn:
        r = conn.execute("SELECT r.status, r.verdict, r.metrics, b.requested_by FROM gate_runs r "
                         "JOIN gate_batches b ON b.id = r.batch_id").fetchone()
    assert r["status"] == "done" and r["verdict"] == out["verdict"] and r["requested_by"] == "holdout-cli"  # run from the CLI path (no queued row)
    assert json.loads(r["metrics"])["selected"] == {"threshold": 0.0}
    with pytest.raises(AppError) as e:
        holdout_run.preflight(research, "toy-index-call", "")
    assert "already had its hold-out run" in e.value.message


def test_stale_data_refuses_the_run_before_it_spends_the_hold_out(toy, tmp_path):  # noqa: F811
    research = _lab(tmp_path, data_dir=toy["settings"].data_dir)
    with pytest.raises(AppError) as e:
        holdout_run.run_holdout(toy["db"], research, "toy-index-call", "", toy["settings"], today=date(2025, 6, 30))
    assert "TESTIDX" in e.value.message and "2025-03-28" in e.value.message
    assert not [r for r in ResearchLedger(research / "ledger.md").rows("toy-hold") if r["run"] == "final"]
