"""`data-sync --once --backfill-cap N --timeframes ...` (fix plan P3-4): one run's planning overrides, never stored, so
`make data-dhan` can start the whole NIFTY 500 history in one run (D-13) while the nightly keeps its own cap."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone

import pytest

from algo_dashboard import cli, paths
from algo_dashboard.clock import ReplayClock
from algo_dashboard.db import Database
from algo_dashboard.services import data_sync as ds
from algo_dashboard.services import data_sync_config

CLOCK = ReplayClock(datetime(2026, 12, 9, 13, 0, tzinfo=timezone.utc))


@pytest.fixture()
def db(tmp_path):
    db = Database(tmp_path / "algo.db")
    data_sync_config.put(db, {"live_universe": "", "backfill_cap": 0})  # only the index seeds are targets
    return db


def test_overrides_plan_a_bigger_cap_and_fewer_timeframes_without_storing_them(tmp_path, db):
    rc, rep = ds.sync_once(db, tmp_path, client_factory=lambda: None, owner="t", clock=CLOCK, dry_run=True,
                           overrides={"backfill_cap": 3, "timeframes": ["daily"]})
    assert rc == 0 and rep["planned"] == 3 and {t["tf"] for t in rep["tasks"]} == {"daily"}
    assert data_sync_config.get(db)["backfill_cap"] == 0 and data_sync_config.get(db)["timeframes"] == ["daily", "5m", "1m"]


def test_a_bad_override_is_refused_before_anything_runs(tmp_path, db):
    with pytest.raises(ValueError, match="backfill_cap"):
        ds.sync_once(db, tmp_path, client_factory=lambda: None, owner="t", clock=CLOCK, dry_run=True,
                     overrides={"backfill_cap": -1})


def test_the_cli_flags_reach_the_plan(tmp_path, db, monkeypatch, capsys):
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    cli.main(["data-sync", "--once", "--dry-run", "--backfill-cap", "2", "--timeframes", "daily"])
    rep = json.loads(capsys.readouterr().out)
    assert rep["planned"] == 2 and {t["tf"] for t in rep["tasks"]} == {"daily"}


def _make_n(target: str) -> str:
    return subprocess.run(["make", "-n", target, "ALGOD=algod", "AWAKE="], cwd=paths.REPO_ROOT, capture_output=True,
                          text=True, check=True).stdout


def test_make_data_dhan_is_instruments_then_one_capped_sync_then_nse_prices():
    out = _make_n("data-dhan")
    steps = [s for s in ("instruments --segment NSE_EQ", "data-sync --once --backfill-cap 1100 --timeframes daily,5m",
                         "nse-prices") if s in out]
    assert len(steps) == 3 and out.index(steps[0]) < out.index(steps[1]) < out.index(steps[2])
    assert "fetch-history" not in out
