"""M17 follow-up — nightly NSE archive fetch (launchd job + nse-fetch default window)."""

from __future__ import annotations

import plistlib
from datetime import date, timedelta
from pathlib import Path

from algo_dashboard.ops.launchd import NIGHTLY_NSE_DATASETS, build_launchd_plists


def test_nightly_nse_job_runs_weekdays_at_22_00_with_a_7_day_window(tmp_path):
    plists = build_launchd_plists(repo_dir=Path.cwd(), logs_dir=tmp_path)
    job = plistlib.loads(plists["com.algod.nse-nightly.plist"])
    args = job["ProgramArguments"]
    assert args[1:2] == ["nse-fetch"] and args[-2:] == ["--days", "7"]
    assert set(args[2:-2]) == set(NIGHTLY_NSE_DATASETS) and "bhavcopy_legacy" not in args
    assert job["StartCalendarInterval"] == [{"Weekday": wd, "Hour": 22, "Minute": 0} for wd in range(1, 6)]


def test_nse_fetch_days_window_runs_through_tomorrow(tmp_path, monkeypatch):
    from algo_dashboard import cli

    seen = {}

    class FakeArchive:
        def ingest_range(self, dataset, start, end, force=False):
            seen[dataset] = (start, end)
            return []

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_nse_archive", lambda s: FakeArchive())
    cli.main(["nse-fetch", "fo_ban", "--days", "7"])
    today = date.today()
    assert seen["fo_ban"] == (today - timedelta(days=7), today + timedelta(days=1))
