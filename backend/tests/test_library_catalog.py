"""M27.8 — the library catalog joins plugin registry + registry.json + prereg gate-spec + ledger + promotion into one row
per strategy. Contract: a new plugin and its prereg appear without any platform code change."""

from __future__ import annotations

import json

import pytest
from pydantic import BaseModel, Field

from algo_dashboard.db import Database
from algo_dashboard.research.ledger import ResearchLedger
from algo_dashboard.services.library import library_catalog
from algo_dashboard.strategies import Strategy, registry


class _P(BaseModel):
    window: int = Field(20, ge=2)


class DummyBreakout(Strategy):
    name = "dummy-breakout"
    version = "1.2.0"
    summary = "fixture: a strategy the platform has never heard of"
    params_model = _P
    segments = ("IDX_I", "NSE_FNO")
    timeframes = ("5m",)

    def on_bar(self, ctx):
        return []


class DummyDraft(DummyBreakout):
    name = "dummy-draft"
    version = "0.1.0"


SPEC = {"strategy": "dummy-breakout", "version": "1.2.0", "sleeve": "fno", "signal_symbol": "NIFTY", "timeframe": "5m",
        "fno": {"underlyings": [{"symbol": "NIFTY", "security_id": "13"}], "offsets": 10, "interval": 5},
        "from": "2021-12-01", "to": "2025-11-30", "holdout_start": "2025-12-01", "fixed_params": {},
        "grid": {"window": [10, 20, 30], "sl": [0.5, 1.0]}, "folds": 5, "train_ratio": 0.7, "purge_bars": 75,
        "min_trades": 80, "capital_source": "sleeve"}


@pytest.fixture()
def repo(tmp_path):
    for cls in (DummyBreakout, DummyDraft):
        registry.unregister(cls.name)
        registry.register(cls.name, cls)
    research = tmp_path / "docs" / "research"
    (research / "prereg").mkdir(parents=True)
    (research / "prereg" / "lib-dummy.md").write_text(
        f"# lib-dummy\n\n## Hypothesis\n\nBreakouts persist.\n\n```gate-spec\n{json.dumps(SPEC)}\n```\n")
    (research / "prereg" / "registry.json").write_text(json.dumps(
        {"default_holdout_start": "2025-12-01", "strategies": {"dummy-breakout": {"prereg": "lib-dummy"}}}))
    led = ResearchLedger(research / "ledger.md")
    for w in (10, 20):
        led.record("lib-dummy", {"params": {"window": w}}, "grid point (full window)", "w", "Sharpe 1", "trial")
    led.record("lib-dummy", {"params": {"window": 20}}, "§6.2 gate: 5-fold walk-forward, selected = folds' mode", "w",
               "oos_sharpe FAIL", "fail")
    yield tmp_path, Database(tmp_path / "algo.db")
    for cls in (DummyBreakout, DummyDraft):
        registry.unregister(cls.name)


def _row(rows, sid):
    return next(r for r in rows if r["strategy_id"] == sid)


def test_a_new_plugin_with_a_prereg_appears_with_everything_joined(repo):
    root, db = repo
    row = _row(library_catalog(db, repo_root=root), "dummy-breakout")
    assert row["name"] == "dummy-breakout" and row["version"] == "1.2.0" and row["summary"].startswith("fixture")
    assert row["segments"] == ["IDX_I", "NSE_FNO"] and row["timeframes"] == ["5m"]
    assert row["params_schema"]["properties"]["window"]["minimum"] == 2
    assert row["prereg"]["id"] == "lib-dummy" and row["prereg"]["holdout_start"] == "2025-12-01"
    assert row["prereg"]["sleeve"] == "fno" and row["prereg"]["grid_points"] == 6 and row["prereg"]["hash"]
    assert row["prereg"]["version_matches"] is True and row["prereg"]["error"] is None
    assert row["trials"] == 2
    assert row["gate"]["status"] == "failed" and row["gate"]["latest"]["decision"] == "fail"
    assert row["promotion"]["passed"] is False and row["stage"] == "gate failed"


def test_a_plugin_without_a_prereg_is_a_draft(repo):
    root, db = repo
    row = _row(library_catalog(db, repo_root=root), "dummy-draft")
    assert row["prereg"] is None and row["trials"] == 0 and row["gate"] is None and row["stage"] == "draft"


def test_a_broken_spec_or_version_drift_is_shown_not_raised(repo):
    root, db = repo
    path = root / "docs" / "research" / "prereg" / "lib-dummy.md"
    path.write_text(path.read_text().replace('"version": "1.2.0"', '"version": "1.1.0"'))
    row = _row(library_catalog(db, repo_root=root), "dummy-breakout")
    assert row["prereg"]["version_matches"] is False
    path.write_text(path.read_text().replace('"folds": 5', '"folds": 1'))
    row = _row(library_catalog(db, repo_root=root), "dummy-breakout")
    assert "folds" in row["prereg"]["error"] and row["prereg"]["sleeve"] is None


def test_a_registry_entry_without_a_plugin_is_listed_as_missing(repo):
    root, db = repo
    reg = root / "docs" / "research" / "prereg" / "registry.json"
    body = json.loads(reg.read_text())
    body["strategies"]["gone-strategy"] = {"prereg": "lib-dummy"}
    reg.write_text(json.dumps(body))
    row = _row(library_catalog(db, repo_root=root), "gone-strategy")
    assert row["plugin_missing"] is True and row["stage"] == "plugin missing"


# ---- M30: per-underlying lines (latest gate run + data coverage), instrument, library-wide trials ------------------------

def _gate_run(db, sid, underlying, verdict, checks, requested_by="api"):
    with db.transaction() as conn:
        bid = conn.execute("INSERT INTO gate_batches (created_at, requested_by, strategy_ids, settings_json, settings_hash, status) "
                           "VALUES ('2026-12-09T00:00:00Z', ?, '[]', '{}', 'h', 'done')", (requested_by,)).lastrowid
        conn.execute("INSERT INTO gate_runs (batch_id, strategy_id, prereg, underlying, status, verdict, checks, metrics, finished_at) "
                     "VALUES (?, ?, 'lib-dummy', ?, 'done', ?, ?, ?, '2026-12-09T01:00:00Z')",
                     (bid, sid, underlying, verdict, json.dumps(checks), json.dumps({"selected": {"window": 20}, "trials": 2})))


def test_lines_carry_the_latest_gate_run_and_option_leg_coverage(repo):
    from algo_dashboard.services.library import trials_total

    root, db = repo
    data = root / "data"
    (data / "reports").mkdir(parents=True)
    (data / "reports" / "fno-coverage-NIFTY-2026-12-01.json").write_text(json.dumps({"probes": [
        {"id": "old", "strategy": "dummy-breakout", "covered_pct": 50.0}]}))
    (data / "reports" / "fno-coverage-NIFTY-2026-12-08.json").write_text(json.dumps({"probes": [
        {"id": "a", "strategy": "dummy-breakout", "covered_pct": 97.5}, {"id": "b", "strategy": "dummy-breakout", "covered_pct": 81.25},
        {"id": "c", "strategy": "someone-else", "covered_pct": 3.0}]}))
    _gate_run(db, "dummy-breakout", "", "FAIL", {"oos_sharpe": {"value": 0.4, "passed": False, "threshold": "≥ 0.8"}})
    rows = library_catalog(db, repo_root=root, data_dir=data)
    row = _row(rows, "dummy-breakout")
    assert row["instrument"] == "index options"
    [line] = row["lines"]
    assert line["key"] == "" and line["label"] == "NIFTY" and line["gated"] is True
    assert line["run"]["verdict"] == "FAIL" and line["run"]["checks"]["oos_sharpe"]["threshold"] == "≥ 0.8"
    assert line["run"]["source"] == "api" and line["run"]["selected"] == {"window": 20}
    assert line["coverage"] == {"kind": "option_legs", "pct": 81.25, "report": "fno-coverage-NIFTY-2026-12-08.json", "note": ""}
    assert _row(rows, "dummy-draft")["lines"] == [] and trials_total(rows) == 2


def test_coverage_says_why_when_there_is_no_report_or_no_probe(repo):
    root, db = repo
    data = root / "data"
    line = _row(library_catalog(db, repo_root=root, data_dir=data), "dummy-breakout")["lines"][0]
    assert line["coverage"]["pct"] is None and "no fno-coverage report" in line["coverage"]["note"] and line["run"] is None
    (data / "reports").mkdir(parents=True)
    (data / "reports" / "fno-coverage-NIFTY-2026-12-08.json").write_text(json.dumps({"probes": [{"strategy": "x", "covered_pct": 1}]}))
    line = _row(library_catalog(db, repo_root=root, data_dir=data), "dummy-breakout")["lines"][0]
    assert line["coverage"]["pct"] is None and "no coverage probe" in line["coverage"]["note"]


def test_a_two_underlying_spec_has_one_line_each(repo):
    root, db = repo
    path = root / "docs" / "research" / "prereg" / "lib-dummy.md"
    two = {**SPEC, "fno": {**SPEC["fno"], "underlyings": [{"symbol": "NIFTY", "security_id": "13"}, {"symbol": "BANKNIFTY", "security_id": "25"}]}}
    two.pop("signal_symbol")
    path.write_text(f"# lib-dummy\n\n```gate-spec\n{json.dumps(two)}\n```\n")
    _gate_run(db, "dummy-breakout", "BANKNIFTY", "PASS", {}, requested_by="cli")
    lines = _row(library_catalog(db, repo_root=root, data_dir=root / "data"), "dummy-breakout")["lines"]
    assert [(ln["key"], ln["label"]) for ln in lines] == [("NIFTY", "NIFTY"), ("BANKNIFTY", "BANKNIFTY")]
    assert lines[0]["run"] is None and lines[1]["run"]["verdict"] == "PASS" and lines[1]["run"]["source"] == "cli"
    assert lines[0]["gated"] is False  # the fixture's ledger gate row has no underlying: it is not NIFTY's


def test_coverage_matches_report_probes_by_id_from_the_probe_file(repo, tmp_path, monkeypatch):
    """Reports written before probes carried `strategy` are still read: the probe file says which ids are whose."""
    from algo_dashboard.data import fno_coverage

    root, db = repo
    probes = tmp_path / "probes.json"
    probes.write_text(json.dumps({"probes": [{"id": "P1", "strategy": "dummy-breakout"}, {"id": "P2", "strategy": "dummy-breakout"},
                                             {"id": "Q1", "strategy": "other"}]}))
    monkeypatch.setattr(fno_coverage, "DEFAULT_PROBES", probes)
    data = root / "data"
    (data / "reports").mkdir(parents=True)
    (data / "reports" / "fno-coverage-NIFTY-2026-12-08.json").write_text(json.dumps({"probes": [
        {"id": "P1", "covered_pct": 96.0}, {"id": "P2", "covered_pct": 54.19}, {"id": "Q1", "covered_pct": 1.0}]}))
    line = _row(library_catalog(db, repo_root=root, data_dir=data), "dummy-breakout")["lines"][0]
    assert line["coverage"]["pct"] == 54.19


def test_a_prereg_without_a_gate_spec_still_shows_its_recorded_runs(repo):
    root, db = repo
    path = root / "docs" / "research" / "prereg" / "lib-dummy.md"
    path.write_text("# lib-dummy\n\nno gate-spec block\n")
    _gate_run(db, "dummy-breakout", "", "FAIL", {}, requested_by="import")
    row = _row(library_catalog(db, repo_root=root, data_dir=root / "data"), "dummy-breakout")
    assert row["prereg"]["error"] and row["instrument"] is None
    [line] = row["lines"]
    assert line["run"]["verdict"] == "FAIL" and line["run"]["source"] == "import"
    assert line["coverage"] == {"kind": "unknown", "pct": None, "note": "the prereg has no loadable gate-spec"}


def test_a_line_keeps_its_gate_run_and_shows_the_hold_out_run_and_whether_it_may_start(repo):
    """M31.2: hold-out runs are gate_runs rows in a 'holdout' batch; they never replace the line's §6.2 run."""
    root, db = repo
    ledger = ResearchLedger(root / "docs" / "research" / "ledger.md")
    ledger.record("lib-dummy", {"strategy": "dummy-breakout", "params": {"window": 20}}, "§6.2 gate: 5-fold", "w", "r", "pass")
    _gate_run(db, "dummy-breakout", "", "PASS", {})
    line = _row(library_catalog(db, repo_root=root, data_dir=root / "data"), "dummy-breakout")["lines"][0]
    assert line["run"]["verdict"] == "PASS" and line["holdout"] is None
    assert line["holdout_ready"] == {"ok": True, "why": ""}
    assert line["paper"]["ok"] is False and "hold-out" in line["paper"]["why"]  # M31.3: paper after the hold-out
    _gate_run(db, "dummy-breakout", "", "FAIL", {"holdout_sharpe": {"value": -0.2, "passed": False}}, requested_by="holdout")
    ledger.record("lib-dummy", {"strategy": "dummy-breakout", "params": {"window": 20}}, "§6.3 hold-out run", "w", "r",
                  "fail", final=True)
    line = _row(library_catalog(db, repo_root=root, data_dir=root / "data"), "dummy-breakout")["lines"][0]
    assert line["run"]["verdict"] == "PASS" and line["holdout"]["verdict"] == "FAIL"
    assert line["holdout_ready"]["ok"] is False and "already had its hold-out run" in line["holdout_ready"]["why"]
