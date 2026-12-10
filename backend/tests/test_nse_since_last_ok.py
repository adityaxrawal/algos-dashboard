"""Fix plan P2-5: the nightly NSE window reaches back to the last good day (at least 7 days, at most 60), so a Mac that
was off for 12 days catches up on its own; stored days in the window cost no request."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from algo_dashboard import cli
from algo_dashboard.clock import ReplayClock, SimulatedClock
from algo_dashboard.data import nse_archives as na
from algo_dashboard.db import Database

TODAY = date(2026, 12, 10)


@pytest.fixture()
def arc(tmp_path):
    return na.NSEArchive(tmp_path, Database(tmp_path / "algo.db"), fetcher=None,
                         clock=SimulatedClock(datetime(2026, 12, 10, 16, 0, tzinfo=timezone.utc)), delay_s=0)


def _ok(arc, d):
    arc._record(na.IngestResult("bhavcopy", d, "ok", 1, "x"))


def test_window_starts_the_day_after_the_newest_ok_day(arc):
    _ok(arc, TODAY - timedelta(days=12))
    assert arc.since_last_ok_start("bhavcopy", TODAY) == TODAY - timedelta(days=11)


def test_window_covers_at_least_the_last_7_days(arc):
    _ok(arc, TODAY - timedelta(days=1))
    assert arc.since_last_ok_start("bhavcopy", TODAY) == TODAY - timedelta(days=7)


def test_window_is_capped_at_60_days_and_used_when_nothing_is_stored(arc):
    assert arc.since_last_ok_start("bhavcopy", TODAY) == TODAY - timedelta(days=60)
    _ok(arc, TODAY - timedelta(days=200))
    assert arc.since_last_ok_start("bhavcopy", TODAY) == TODAY - timedelta(days=60)
    assert arc.since_last_ok_start("bhavcopy", TODAY, max_days=90) == TODAY - timedelta(days=90)


def test_nse_fetch_since_last_ok_uses_each_datasets_own_window(tmp_path, monkeypatch):
    calls = []

    class Arc:
        def since_last_ok_start(self, dataset, today, *, min_days=7, max_days=60):
            return today - timedelta(days={"bhavcopy": 12, "fo_ban": 7}[dataset])

        def ingest_range(self, dataset, start, end, force=False, recheck_missing=False):
            calls.append((dataset, start, end))
            return []

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_nse_archive", lambda s: Arc())
    monkeypatch.setattr(cli, "_clock", lambda: ReplayClock(datetime(2026, 12, 10, 16, 30, tzinfo=timezone.utc)))
    cli.main(["nse-fetch", "bhavcopy", "fo_ban", "--since-last-ok"])
    tomorrow = TODAY + timedelta(days=1)
    assert calls == [("bhavcopy", TODAY - timedelta(days=12), tomorrow), ("fo_ban", TODAY - timedelta(days=7), tomorrow)]


def test_nightly_uses_since_last_ok_and_a_60_day_press_release_window():
    from algo_dashboard.ops.nightly import build_steps

    steps = {s.name: s.argv for s in build_steps("algod", TODAY)}
    assert steps["nse-fetch"][-1] == "--since-last-ok" and "--days" not in steps["nse-fetch"]
    scan = steps["constituents-scan"]
    assert scan[scan.index("--from") + 1] == (TODAY - timedelta(days=60)).isoformat()
