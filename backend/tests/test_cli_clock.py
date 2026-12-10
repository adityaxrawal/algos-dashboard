"""Fix plan P1-1: CLI date windows use the IST date from the injected clock, and `--as-of` replays a given day."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from algo_dashboard import cli
from algo_dashboard.clock import ReplayClock


class _Archive:
    def __init__(self) -> None:
        self.ranges: list[tuple[date, date]] = []

    def ingest_range(self, dataset, start, end, force=False, recheck_missing=False):
        self.ranges.append((start, end))
        return []


@pytest.fixture()
def archive(tmp_path, monkeypatch):
    arc = _Archive()
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_nse_archive", lambda s: arc)
    # 23:30 UTC on 10 Dec is 05:00 IST on 11 Dec: a UTC-dated machine would say "10 Dec".
    monkeypatch.setattr(cli, "_clock", lambda: ReplayClock(datetime(2026, 12, 10, 23, 30, tzinfo=timezone.utc)))
    return arc


def test_nse_fetch_days_window_uses_the_ist_date(archive):
    cli.main(["nse-fetch", "bhavcopy", "--days", "7"])
    assert archive.ranges == [(date(2026, 12, 4), date(2026, 12, 12))]


def test_nse_fetch_as_of_replays_a_given_day(archive):
    cli.main(["nse-fetch", "bhavcopy", "--days", "7", "--as-of", "2026-11-20"])
    assert archive.ranges == [(date(2026, 11, 13), date(2026, 11, 21))]


def test_nse_fetch_open_ended_range_ends_on_the_ist_date(archive):
    cli.main(["nse-fetch", "bhavcopy", "--from", "2026-12-01"])
    assert archive.ranges == [(date(2026, 12, 1), date(2026, 12, 11))]
