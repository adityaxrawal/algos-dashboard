"""`algod nightly --only a,b` and `make data-update` = `algod nightly` (fix plan P3-5): one step list in ops/nightly.py.
A partial run records to its own status file, so it never hides a failed or missed scheduled run."""

from __future__ import annotations

import json
import subprocess
from datetime import date, datetime, timezone

import pytest

from algo_dashboard import paths
from algo_dashboard.ops.nightly import run_nightly

TODAY = date(2026, 12, 4)
NOW = datetime(2026, 12, 4, 16, 30, tzinfo=timezone.utc)


class Runner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def run(self, argv, log, timeout_s=None):
        self.calls.append(argv)
        return 0


def test_only_runs_the_named_steps_in_the_nightly_order(tmp_path):
    r = Runner()
    st = run_nightly(tmp_path, "algod", r, now=lambda: NOW, today=TODAY, sleep=lambda s: None,
                     only=["data-sync", "nse-fetch"])
    assert [s["name"] for s in st["steps"]] == ["nse-fetch", "data-sync"] and st["only"] == ["nse-fetch", "data-sync"]
    assert [c[1] for c in r.calls] == ["nse-fetch", "data-sync"]


def test_a_partial_run_leaves_the_scheduled_runs_status_alone(tmp_path):
    run_nightly(tmp_path, "algod", Runner(), now=lambda: NOW, today=TODAY, sleep=lambda s: None)
    full = (tmp_path / "logs" / "nightly-status.json").read_text()
    run_nightly(tmp_path, "algod", Runner(), now=lambda: NOW, today=TODAY, sleep=lambda s: None, only=["nse-prices"])
    assert (tmp_path / "logs" / "nightly-status.json").read_text() == full
    partial = json.loads((tmp_path / "logs" / "nightly-partial-status.json").read_text())
    assert [s["name"] for s in partial["steps"]] == ["nse-prices"]


def test_an_unknown_step_is_refused_before_anything_runs(tmp_path):
    r = Runner()
    with pytest.raises(ValueError, match="nse-fetchh"):
        run_nightly(tmp_path, "algod", r, now=lambda: NOW, today=TODAY, sleep=lambda s: None, only=["nse-fetchh"])
    assert r.calls == []


def test_make_data_update_runs_the_nightly():
    out = subprocess.run(["make", "-n", "data-update", "ALGOD=algod", "AWAKE="], cwd=paths.REPO_ROOT,
                         capture_output=True, text=True, check=True).stdout
    assert "algod nightly" in out and "nse-fetch" not in out and "data-sync" not in out
