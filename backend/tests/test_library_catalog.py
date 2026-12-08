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
