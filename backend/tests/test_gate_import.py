"""M30 (owner 2026-12-09): CLI gate runs are recorded in gate_runs; earlier CLI verdicts are imported once from their
markdown report (numbers) + the ledger's §6.2 row (check keys, underlying)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from algo_dashboard.db import Database
from algo_dashboard.research.ledger import ResearchLedger
from algo_dashboard.services import gate_batch
from algo_dashboard.services.gate_import import import_gate_reports, parse_gate_report

FIXTURE = Path(__file__).parent / "fixtures" / "gate_reports" / "fut-trend-strategy-fut-trend-009.md"
KEYS = ("oos_sharpe FAIL; deflated_sharpe FAIL; pbo FAIL; cost_2x FAIL; plateau FAIL; sub_periods pass; max_drawdown FAIL; "
        "stress_replay FAIL; min_trades pass; post_regime FAIL; data_coverage pass")


def test_the_report_parses_into_checks_folds_and_grid():
    r = parse_gate_report(FIXTURE.read_text(encoding="utf-8"))
    assert r["verdict"] == "FAIL" and r["selected"] == {"ema_n": 50, "atr_mult": 2} and r["trials"] == 9
    assert r["prereg_hash"] == "f2cb667e4c2c" and len(r["checks"]) == 11
    first, last = r["checks"][0], r["checks"][-1]
    assert first == {"label": "OOS net Sharpe (walk-forward, stitched)", "value": 0.4699, "threshold": "≥ 0.8", "passed": False,
                     "note": "5 folds"}
    assert last["value"] is None and last["passed"] is True and last["threshold"] == "≥ 95 % per grid point"
    assert r["checks"][6]["value"] == 55.28 and r["checks"][6]["threshold"] == "≤ 13.3333 %"
    assert len(r["folds"]) == 5 and r["folds"][0] == {"index": 0, "train_start": "2011-03-01", "train_end": "2021-06-01",
                                                      "test_start": "2021-06-30", "test_end": "2022-05-19",
                                                      "params": {"ema_n": 200, "atr_mult": 3}, "is_sharpe": 0.2903, "oos_sharpe": 1.076}
    assert len(r["grid"]) == 9 and r["grid"][0] == {"params": {"ema_n": 50, "atr_mult": 2}, "sharpe": 0.1455, "return_pct": 173.1,
                                                    "max_dd_pct": -48.07, "trades": 361}


@pytest.fixture()
def research(tmp_path):
    root = tmp_path / "research"
    (root / "prereg").mkdir(parents=True)
    (root / "reports").mkdir()
    (root / "prereg" / "registry.json").write_text(json.dumps(
        {"default_holdout_start": "2025-12-01", "strategies": {"fut-trend": {"prereg": "fut-trend"}}}))
    shutil.copy(FIXTURE, root / "reports" / FIXTURE.name)
    led = ResearchLedger(root / "ledger.md")
    led.record("fut-trend", {"params": {"ema_n": 50, "atr_mult": 2}}, "grid point (full window)", "w", "Sharpe 0.1", "trial")
    led.record("fut-trend", {"params": {"atr_mult": 2, "ema_n": 50}}, "§6.2 gate: 5-fold walk-forward, selected = folds' mode",
               "2011-03-01..2025-11-30", KEYS, "fail")
    return root, Database(tmp_path / "algo.db")


def test_import_adds_one_run_with_ledger_keys_and_is_idempotent(research):
    root, db = research
    dry = import_gate_reports(db, root, dry_run=True)
    assert [p["action"] for p in dry] == ["import"]
    with db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM gate_runs").fetchone()[0] == 0  # dry run writes nothing
    plan = import_gate_reports(db, root)
    assert plan[0]["action"] == "import"
    with db.connection() as conn:
        b = dict(conn.execute("SELECT * FROM gate_batches").fetchone())
        r = dict(conn.execute("SELECT * FROM gate_runs").fetchone())
    assert b["requested_by"] == "import" and b["status"] == "done"
    assert r["strategy_id"] == "fut-trend" and r["underlying"] == "" and r["status"] == "done" and r["verdict"] == "FAIL"
    checks = json.loads(r["checks"])
    assert list(checks)[:3] == ["oos_sharpe", "deflated_sharpe", "pbo"] and checks["min_trades"]["value"] == 361
    assert checks["max_drawdown"]["threshold"] == "≤ 13.3333 %" and checks["post_regime"]["passed"] is False
    m = json.loads(r["metrics"])
    assert m["imported_from"] == FIXTURE.name and m["oos_equity"] == [] and len(m["folds"]) == 5 and m["trials"] == 9
    assert gate_batch.get_run(db, r["id"], root)["checks"]["oos_sharpe"]["value"] == 0.4699
    again = import_gate_reports(db, root)
    assert again[0] == {"strategy_id": "fut-trend", "prereg": "fut-trend", "underlying": "", "action": "skip",
                        "why": "already in gate_runs"}


def test_a_report_that_does_not_match_the_ledger_row_is_skipped_with_a_reason(research):
    root, db = research
    text = FIXTURE.read_text(encoding="utf-8").replace("`{'ema_n': 50, 'atr_mult': 2}`; trials", "`{'ema_n': 100, 'atr_mult': 2}`; trials")
    (root / "reports" / FIXTURE.name).write_text(text, encoding="utf-8")
    plan = import_gate_reports(db, root)
    assert plan[0]["action"] == "skip" and "selected parameters" in plan[0]["why"]


def test_a_cli_gate_run_is_recorded_like_a_batch_run(tmp_path):
    from algo_dashboard.research.gate_spec import GateSpec

    db = Database(tmp_path / "algo.db")
    spec = GateSpec.model_validate({"strategy": "reference-sma", "version": "1", "sleeve": "equity", "universe": "u", "timeframe": "daily",
                                    "from": "2021-01-01", "to": "2025-11-30", "holdout_start": "2025-12-01", "fixed_params": {},
                                    "grid": {"fast": [5, 10]}, "folds": 3, "train_ratio": 0.7, "purge_bars": 5, "min_bets": 10,
                                    "capital_source": "sleeve"})
    out = {"verdict": "FAIL", "selected": {"fast": 5}, "trials": 2, "checks": {"oos_sharpe": {"value": 0.1, "passed": False}},
           "report": "r.md", "data_hash": "d", "folds": [], "grid": [], "oos_equity": [], "warnings": ["w"],
           "costs": {"trades": 0}, "trades_path": "t.csv"}
    rid = gate_batch.record_cli_run(db, strategy_id="reference-sma", prereg="p", underlying="", out=out, spec=spec,
                                    spec_hash="abc", started_at="2026-12-09T10:00:00Z", data_dir=tmp_path)
    run = gate_batch.get_run(db, rid, tmp_path)
    assert run["status"] == "done" and run["verdict"] == "FAIL" and run["metrics"]["warnings"] == ["w"]
    with db.connection() as conn:
        assert conn.execute("SELECT requested_by FROM gate_batches WHERE id = ?", (run["batch_id"],)).fetchone()[0] == "cli"
