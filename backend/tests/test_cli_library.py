"""M29.5 — `algod library list | run | show`: the same batches as the API, run in the foreground."""

from __future__ import annotations

import json
import shutil

import pytest

from algo_dashboard import cli
from algo_dashboard.db import Database
from algo_dashboard.paths import REPO_ROOT
from algo_dashboard.research.binding import GATE_MARK
from algo_dashboard.research.ledger import ResearchLedger
from algo_dashboard.services import gate_runner

PREREG = REPO_ROOT / "docs" / "research" / "prereg"


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr("algo_dashboard.services.gate_batch.data_gaps", lambda spec, settings: None)
    research = tmp_path / "research"
    (research / "prereg").mkdir(parents=True)
    for pid in ("idx-orb", "stk-vwap-rev"):
        shutil.copy(PREREG / f"{pid}.md", research / "prereg" / f"{pid}.md")
    (research / "prereg" / "registry.json").write_text(json.dumps({
        "default_holdout_start": "2025-12-01",
        "strategies": {"idx-orb": {"prereg": "idx-orb"}, "stk-vwap-rev": {"prereg": "stk-vwap-rev"}}}), encoding="utf-8")
    (tmp_path / "data").mkdir()
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path / "data"))
    calls = []

    def fake_gate(job, settings):
        calls.append((job.spec.strategy, job.spec.underlying, job.workers))
        cfg = {"strategy": job.spec.strategy, **({"underlying": job.spec.underlying} if job.spec.underlying else {})}
        ResearchLedger(research / "ledger.md").record(job.prereg, cfg, f"{GATE_MARK}: fake", "w", "r", "fail")
        return {"verdict": "FAIL", "selected": {}, "trials": 9, "checks": {"oos_sharpe": {"value": -1.5, "passed": False}},
                "missing_symbols": 0, "report": str(research / "reports" / "x.md"), "data_hash": "d"}

    monkeypatch.setattr(gate_runner, "run_strategy_gate", fake_gate)
    return {"research": research, "calls": calls, "db": Database(tmp_path / "data" / "algo.db")}


def test_list_shows_each_strategy_and_its_stage(lab, capsys):
    cli.main(["library", "list", "--research-dir", str(lab["research"])])
    out = capsys.readouterr().out
    assert "idx-orb" in out and "registered" in out and "stk-vwap-rev" in out and "idx-pdhl" in out


def test_run_named_strategies_in_the_foreground(lab, capsys):
    cli.main(["library", "run", "stk-vwap-rev", "idx-orb", "--workers", "2", "--research-dir", str(lab["research"])])
    assert lab["calls"] == [("stk-vwap-rev", None, 2), ("idx-orb", "NIFTY", 2), ("idx-orb", "BANKNIFTY", 2)]
    out = capsys.readouterr().out
    assert "batch 1" in out and out.count("FAIL") == 3


def test_run_all_approved_and_show_a_run(lab, capsys):
    cli.main(["library", "run", "--all-approved", "--research-dir", str(lab["research"])])
    assert {c[0] for c in lab["calls"]} == {"idx-orb", "stk-vwap-rev"}
    capsys.readouterr()
    cli.main(["library", "show", "1", "--research-dir", str(lab["research"])])
    out = capsys.readouterr().out
    assert "FAIL" in out and "oos_sharpe" in out and "-1.5" in out


def test_run_needs_ids_or_all_approved_not_both(lab):
    with pytest.raises(SystemExit):
        cli.main(["library", "run", "--research-dir", str(lab["research"])])
    with pytest.raises(SystemExit):
        cli.main(["library", "run", "idx-orb", "--all-approved", "--research-dir", str(lab["research"])])


def test_resume_a_cancelled_batch(lab, capsys):
    cli.main(["library", "run", "stk-vwap-rev", "--research-dir", str(lab["research"])])
    with lab["db"].transaction() as conn:
        conn.execute("UPDATE gate_runs SET status = 'cancelled', verdict = NULL")
        conn.execute("UPDATE gate_batches SET status = 'cancelled'")
    lab["calls"].clear()
    cli.main(["library", "run", "--resume", "1", "--research-dir", str(lab["research"])])
    assert lab["calls"] == []  # the ledger already holds its gate row: refused, not re-run
    assert "refused" in capsys.readouterr().out


def test_ctrl_c_leaves_the_batch_cancelled_and_resumable(lab, monkeypatch):
    def interrupted(job, settings):
        raise KeyboardInterrupt

    monkeypatch.setattr(gate_runner, "run_strategy_gate", interrupted)
    with pytest.raises(SystemExit) as exc:
        cli.main(["library", "run", "stk-vwap-rev", "--research-dir", str(lab["research"])])
    assert exc.value.code == 130
    with lab["db"].connection() as conn:
        assert conn.execute("SELECT status FROM gate_runs").fetchone()[0] == "cancelled"
        assert conn.execute("SELECT status FROM gate_batches").fetchone()[0] == "cancelled"


def test_estimate_prints_and_runs_nothing(lab, capsys):
    cli.main(["library", "run", "idx-orb", "--estimate", "--research-dir", str(lab["research"])])
    out = capsys.readouterr().out
    assert lab["calls"] == [] and "engine runs" in out and "no calibration yet" in out and "batch" not in out
    with lab["db"].connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM gate_batches").fetchone()[0] == 0
