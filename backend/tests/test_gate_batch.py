"""M29.2/M29.3 — the batch gate job: one row per strategy x underlying from each approved prereg's gate-spec, run one
at a time; cancellable between grid points and resumable; a prereg/underlying that already has a §6.2 gate row is
refused; the batch keeps the exact Settings it ran with. A fake gate stands in for the real one (no market data)."""

from __future__ import annotations

import json
import shutil
import threading
from pathlib import Path

import pytest

from algo_dashboard import jobs
from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.research.binding import GATE_MARK
from algo_dashboard.research.ledger import ResearchLedger
from algo_dashboard.services import app_settings, gate_batch

REPO_PREREG = Path(__file__).resolve().parents[2] / "docs" / "research" / "prereg"


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr(gate_batch, "data_gaps", lambda spec, settings: None)  # data checks: test_gate_estimate
    research = tmp_path / "research"
    (research / "prereg").mkdir(parents=True)
    for pid in ("idx-orb", "stk-vwap-rev"):
        shutil.copy(REPO_PREREG / f"{pid}.md", research / "prereg" / f"{pid}.md")
    (research / "prereg" / "registry.json").write_text(json.dumps({
        "default_holdout_start": "2025-12-01",
        "strategies": {"idx-orb": {"prereg": "idx-orb"}, "stk-vwap-rev": {"prereg": "stk-vwap-rev"}}}), encoding="utf-8")
    return {"research": research, "db": Database(tmp_path / "algo.db")}


class FakeGate:
    """Writes the verdict row the real gate writes; optionally waits for a cancel inside the first run."""

    def __init__(self, research: Path, stop_in: str | None = None):
        self.research, self.stop_in, self.calls = research, stop_in, []
        self.entered, self.release = threading.Event(), threading.Event()

    def __call__(self, job, settings):
        self.calls.append((job.spec.strategy, job.spec.underlying))
        if self.stop_in == job.spec.strategy:
            self.entered.set()
            self.release.wait(5)
            job.cancel_check()  # the real gate calls it before each batch of grid points
        cfg = {"strategy": job.spec.strategy, **({"underlying": job.spec.underlying} if job.spec.underlying else {})}
        ResearchLedger(self.research / "ledger.md").record(job.prereg, cfg, f"{GATE_MARK}: fake", "w", "r", "fail")
        return {"verdict": "FAIL", "selected": {"x": 1}, "trials": 9, "checks": {"oos_sharpe": {"value": 0.1, "passed": False}},
                "missing_symbols": 0, "report": str(self.research / "reports" / f"{job.prereg}.md"), "data_hash": "d" * 12}


def _rows(db, batch_id):
    with db.connection() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM gate_runs WHERE batch_id = ? ORDER BY id", (batch_id,))]


def _batch(db, batch_id):
    with db.connection() as conn:
        return dict(conn.execute("SELECT * FROM gate_batches WHERE id = ?", (batch_id,)).fetchone())


def _log(msg, progress=None):
    pass


def test_a_batch_has_one_run_per_strategy_and_underlying_and_records_the_settings(lab):
    bid = gate_batch.create_batch(lab["db"], lab["research"], ["idx-orb", "stk-vwap-rev"], requested_by="test")
    rows = _rows(lab["db"], bid)
    assert [(r["strategy_id"], r["underlying"], r["status"]) for r in rows] == [
        ("idx-orb", "NIFTY", "queued"), ("idx-orb", "BANKNIFTY", "queued"), ("stk-vwap-rev", "", "queued")]
    b = _batch(lab["db"], bid)
    snap, digest = app_settings.gate_settings_snapshot(lab["db"])
    assert json.loads(b["settings_json"]) == snap and b["settings_hash"] == digest and b["status"] == "queued"
    assert snap["capital"]["fno"] == "250000" and "cost_model" in snap and snap["margins"]["equity_intraday_leverage_cap"] == 2.0


def test_unknown_or_unapproved_strategy_is_refused_before_anything_is_written(lab):
    with pytest.raises(AppError, match="not-a-plugin"):
        gate_batch.create_batch(lab["db"], lab["research"], ["idx-orb", "not-a-plugin"], requested_by="test")
    with pytest.raises(AppError, match="idx-pdhl"):  # a plugin, but no approved prereg in this registry
        gate_batch.create_batch(lab["db"], lab["research"], ["idx-pdhl"], requested_by="test")
    with lab["db"].connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM gate_batches").fetchone()[0] == 0


def test_runs_one_at_a_time_and_stores_the_results(lab):
    bid = gate_batch.create_batch(lab["db"], lab["research"], ["idx-orb", "stk-vwap-rev"], requested_by="test")
    gate = FakeGate(lab["research"])
    out = gate_batch.run_batch(_log, db=lab["db"], research_dir=lab["research"], batch_id=bid, gate_fn=gate, settings=None)
    assert gate.calls == [("idx-orb", "NIFTY"), ("idx-orb", "BANKNIFTY"), ("stk-vwap-rev", None)]
    rows = _rows(lab["db"], bid)
    assert {r["status"] for r in rows} == {"done"} and {r["verdict"] for r in rows} == {"FAIL"}
    r0 = rows[0]
    assert json.loads(r0["checks"])["oos_sharpe"]["passed"] is False and json.loads(r0["metrics"])["trials"] == 9
    assert r0["prereg_hash"] and r0["plugin_version"] == "1.0.0" and r0["data_hash"] == "d" * 12 and r0["finished_at"]
    assert _batch(lab["db"], bid)["status"] == "done" and out["done"] == 3


def test_a_gated_prereg_and_underlying_is_refused_the_other_underlying_is_not(lab):
    ResearchLedger(lab["research"] / "ledger.md").record("idx-orb", {"strategy": "idx-orb", "underlying": "NIFTY"},
                                                          f"{GATE_MARK}: earlier", "w", "r", "fail")
    bid = gate_batch.create_batch(lab["db"], lab["research"], ["idx-orb"], requested_by="test")
    gate = FakeGate(lab["research"])
    gate_batch.run_batch(_log, db=lab["db"], research_dir=lab["research"], batch_id=bid, gate_fn=gate, settings=None)
    rows = _rows(lab["db"], bid)
    assert [(r["underlying"], r["status"]) for r in rows] == [("NIFTY", "refused"), ("BANKNIFTY", "done")]
    assert "already has a §6.2 gate row" in rows[0]["error"] and gate.calls == [("idx-orb", "BANKNIFTY")]


def test_cancel_mid_run_then_resume_skips_what_finished(lab):
    runner = jobs.JobRunner(max_workers=1)
    bid = gate_batch.create_batch(lab["db"], lab["research"], ["stk-vwap-rev", "idx-orb"], requested_by="test")
    gate = FakeGate(lab["research"], stop_in="idx-orb")
    rec = runner.submit("gate_batch", lambda log: gate_batch.run_batch(
        log, db=lab["db"], research_dir=lab["research"], batch_id=bid, gate_fn=gate, settings=None))
    assert gate.entered.wait(5)  # stk-vwap-rev is done; idx-orb (NIFTY) is inside its gate
    runner.request_cancel(rec["job_id"])
    gate.release.set()
    for _ in range(200):
        if runner.get(rec["job_id"])["status"] in ("cancelled", "completed", "failed"):
            break
        threading.Event().wait(0.02)
    rows = _rows(lab["db"], bid)
    assert _batch(lab["db"], bid)["status"] == "cancelled"
    assert rows[0]["status"] == "done"            # stk-vwap-rev finished before the cancel
    assert "done" not in {r["status"] for r in rows[1:]}

    again = FakeGate(lab["research"])
    gate_batch.run_batch(_log, db=lab["db"], research_dir=lab["research"], batch_id=bid, gate_fn=again, settings=None)
    assert again.calls == [("idx-orb", "NIFTY"), ("idx-orb", "BANKNIFTY")]  # the finished run is skipped
    assert {r["status"] for r in _rows(lab["db"], bid)} == {"done"} and _batch(lab["db"], bid)["status"] == "done"


def test_a_failing_gate_marks_its_run_failed_and_the_batch_carries_on(lab):
    bid = gate_batch.create_batch(lab["db"], lab["research"], ["stk-vwap-rev", "idx-orb"], requested_by="test")
    ok = FakeGate(lab["research"])

    def gate(job, settings):
        if job.spec.strategy == "stk-vwap-rev":
            raise ValueError("no 5m bars for the universe")
        return ok(job, settings)

    out = gate_batch.run_batch(_log, db=lab["db"], research_dir=lab["research"], batch_id=bid, gate_fn=gate, settings=None)
    rows = _rows(lab["db"], bid)
    assert rows[0]["status"] == "failed" and "no 5m bars" in rows[0]["error"]
    assert [r["status"] for r in rows[1:]] == ["done", "done"] and out == {"done": 2, "failed": 1, "refused": 0}


def test_default_workers_are_half_the_cores():
    assert gate_batch.default_workers(12) == 6 and gate_batch.default_workers(1) == 1


def test_only_one_batch_at_a_time_so_a_prereg_cannot_be_gated_twice(lab):
    first = gate_batch.create_batch(lab["db"], lab["research"], ["stk-vwap-rev"], requested_by="test")
    with pytest.raises(AppError, match=f"batch {first}") as exc:
        gate_batch.create_batch(lab["db"], lab["research"], ["idx-orb"], requested_by="test")
    assert exc.value.http_status == 409
    gate_batch.run_batch(_log, db=lab["db"], research_dir=lab["research"], batch_id=first, gate_fn=FakeGate(lab["research"]))
    gate_batch.create_batch(lab["db"], lab["research"], ["idx-orb"], requested_by="test")  # free again


def test_boot_recovery_leaves_api_batches_resumable_and_cli_batches_alone(lab):
    api = gate_batch.create_batch(lab["db"], lab["research"], ["stk-vwap-rev"], requested_by="api")
    with lab["db"].transaction() as conn:
        conn.execute("UPDATE gate_batches SET status = 'running'")
        conn.execute("UPDATE gate_runs SET status = 'running'")
    assert gate_batch.recover_interrupted(lab["db"]) == 1
    assert _batch(lab["db"], api)["status"] == "cancelled" and _rows(lab["db"], api)[0]["status"] == "cancelled"
    with lab["db"].transaction() as conn:
        conn.execute("UPDATE gate_batches SET status = 'running', requested_by = 'cli'")
    assert gate_batch.recover_interrupted(lab["db"]) == 0  # a foreground CLI run may still be alive
