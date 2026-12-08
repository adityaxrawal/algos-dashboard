"""M29.6 — before a batch runs: how many engine runs each gate makes (and their size in full-window runs), the time
that takes from earlier runs of the same strategy, and a refusal when the data it needs is not on disk (so a gate
never spends its one ledger trial on missing data)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pandas as pd
import pytest

from algo_dashboard.config import Settings
from algo_dashboard.data.store import BarStore
from algo_dashboard.db import Database
from algo_dashboard.paths import REPO_ROOT
from algo_dashboard.research.gate_spec import load_prereg
from algo_dashboard.research.stress import SHOCKS
from algo_dashboard.research.walkforward import walk_forward_windows
from algo_dashboard.services import gate_batch

PREREG = REPO_ROOT / "docs" / "research" / "prereg"


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    research = tmp_path / "research"
    (research / "prereg").mkdir(parents=True)
    for pid in ("idx-orb", "stk-vwap-rev"):
        shutil.copy(PREREG / f"{pid}.md", research / "prereg" / f"{pid}.md")
    (research / "prereg" / "registry.json").write_text(json.dumps({
        "default_holdout_start": "2025-12-01",
        "strategies": {"idx-orb": {"prereg": "idx-orb"}, "stk-vwap-rev": {"prereg": "stk-vwap-rev"}}}), encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("ALGO_DATA_DIR", str(data))
    return {"research": research, "data": data, "db": Database(data / "algo.db"), "settings": Settings.load()}


def test_engine_runs_and_full_window_equivalents_follow_the_spec():
    spec, _ = load_prereg(REPO_ROOT / "docs" / "research", "stk-vwap-rev")
    g = 1
    for v in spec.grid.values():
        g *= len(v)
    est = gate_batch.estimate_runs(spec)
    assert est["engine_runs"] == g + spec.folds * g + spec.folds + 1 + len(SHOCKS)
    n = len(pd.bdate_range(spec.from_, spec.to))
    wins = walk_forward_windows(n, spec.folds, spec.train_ratio, "rolling", spec.purge_bars)
    train = sum(w.train_end - w.train_start + 1 for w in wins) / n
    test = sum(min(w.test_end, n - 1) - w.train_start + 1 for w in wins) / n
    assert est["full_window_runs"] == pytest.approx(g + g * train + test + 1 + len(SHOCKS), rel=1e-6)
    assert g < est["full_window_runs"] < est["engine_runs"]


def test_time_comes_from_earlier_runs_of_the_same_strategy(lab):
    assert gate_batch.seconds_per_full_run(lab["db"], "stk-vwap-rev") is None  # never run: no estimate
    bid = gate_batch.create_batch(lab["db"], lab["research"], ["stk-vwap-rev"], requested_by="t")
    with lab["db"].transaction() as conn:
        conn.execute("UPDATE gate_runs SET status='done', started_at='2026-12-08T10:00:00Z', finished_at='2026-12-08T10:50:00Z',"
                     " metrics=? WHERE batch_id=?", (json.dumps({"full_window_runs": 100.0}), bid))
    assert gate_batch.seconds_per_full_run(lab["db"], "stk-vwap-rev") == pytest.approx(30.0)
    rows = gate_batch.estimate_batch(lab["db"], lab["research"], ["stk-vwap-rev", "idx-orb"], lab["settings"])
    vw = rows[0]
    assert vw["strategy_id"] == "stk-vwap-rev" and vw["est_seconds"] == pytest.approx(30.0 * vw["full_window_runs"], rel=1e-3)
    assert [r["underlying"] for r in rows[1:]] == ["NIFTY", "BANKNIFTY"] and rows[1]["est_seconds"] is None


def test_missing_data_is_named(lab):
    spec, _ = load_prereg(lab["research"], "idx-orb")
    gap = gate_batch.data_gaps(spec.for_underlying("NIFTY"), lab["settings"])
    assert "NIFTY" in gap and "coverage report" in gap  # options gate without a coverage report
    eq, _ = load_prereg(lab["research"], "stk-vwap-rev")
    assert "nifty50-pit" in gate_batch.data_gaps(eq, lab["settings"])  # no universe file, so no bars either


def test_equity_gate_with_most_members_on_disk_is_runnable(lab, monkeypatch):
    eq, _ = load_prereg(lab["research"], "stk-vwap-rev")

    class Uni:
        def members_over(self, a, b):
            return [f"S{i}" for i in range(20)]

    monkeypatch.setattr("algo_dashboard.services.universes.load_point_in_time", lambda d, name: Uni())
    store = BarStore(lab["data"])
    idx = pd.date_range("2024-01-01 09:15", periods=3, freq="5min", tz="Asia/Kolkata")
    frame = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1}, index=idx)
    for i in range(19):
        store.save(f"S{i}", frame, eq.timeframe)
    assert gate_batch.data_gaps(eq, lab["settings"]) is None  # 19 of 20 = 95 %
    (Path(store._path("S18", eq.timeframe))).unlink()
    (Path(store._path("S17", eq.timeframe))).unlink()
    assert "17 of 20" in gate_batch.data_gaps(eq, lab["settings"])


def test_a_run_without_its_data_is_refused_before_the_gate(lab, monkeypatch):
    called = []
    bid = gate_batch.create_batch(lab["db"], lab["research"], ["idx-orb"], requested_by="t")
    monkeypatch.setattr(gate_batch, "data_gaps", lambda spec, settings: f"{spec.underlying}: no data")
    gate_batch.run_batch(lambda *a, **k: None, db=lab["db"], research_dir=lab["research"], batch_id=bid,
                         gate_fn=lambda job, s: called.append(job), settings=lab["settings"])
    with lab["db"].connection() as conn:
        rows = conn.execute("SELECT status, error FROM gate_runs ORDER BY id").fetchall()
    assert called == [] and [r[0] for r in rows] == ["refused", "refused"] and "NIFTY: no data" in rows[0][1]
