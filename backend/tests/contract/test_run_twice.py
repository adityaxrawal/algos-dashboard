"""Run-twice contract for every data fetcher (fix plan P0-2, audit E1): the second run over the same range sends zero
requests and changes no data file. `xfail(strict=True)` marks today's known gaps; each later phase removes one."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from algo_dashboard import cli
from algo_dashboard.clock import ReplayClock, SimulatedClock
from algo_dashboard.data import nse_archives as na
from algo_dashboard.data.bars_backfill import Target, run_bars_backfill
from algo_dashboard.data.constituents import scan_press_releases
from algo_dashboard.data.store import BarStore
from algo_dashboard.db import Database
from algo_dashboard.testing.fake_sources import FakeDhan
from algo_dashboard.testing.run_twice import assert_second_run_is_free, run_twice

NSE_FIX = Path(__file__).parent.parent / "fixtures" / "nse_samples"


@pytest.fixture()
def dhan_cli(tmp_path, monkeypatch):
    client = FakeDhan()
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_client", lambda settings: client)
    return tmp_path, client


@pytest.mark.xfail(strict=True, reason="audit finding 1: fetch-history re-requests the whole range (fixed in P3-2)")
def test_fetch_history_daily(dhan_cli):
    data_dir, client = dhan_cli
    argv = ["fetch-history", "--symbols", "ABC:123", "--from", "2025-01-01", "--to", "2025-03-31"]
    assert_second_run_is_free(lambda: cli.main(argv), lambda: len(client.calls), data_dir)


@pytest.mark.xfail(strict=True, reason="audit finding 1: fetch-history re-requests the whole range (fixed in P3-2)")
def test_fetch_history_intraday(dhan_cli):
    data_dir, client = dhan_cli
    argv = ["fetch-history", "--symbols", "ABC:123", "--timeframe", "5m", "--from", "2025-01-01", "--to", "2025-03-31"]
    assert_second_run_is_free(lambda: cli.main(argv), lambda: len(client.calls), data_dir)


@pytest.mark.xfail(strict=True, reason="audit O1: collect-bars re-requests its rolling window (removed in P3-1)")
def test_collect_bars(dhan_cli):
    data_dir, client = dhan_cli
    argv = ["collect-bars", "--symbols", "ABC:123"]
    assert_second_run_is_free(lambda: cli.main(argv), lambda: len(client.calls), data_dir)


def test_bars_backfill(tmp_path):
    client, store = FakeDhan(), BarStore(tmp_path)
    clock = ReplayClock(datetime(2026, 12, 8, 13, 0, tzinfo=timezone.utc))

    def run():
        run_bars_backfill(client, store, tmp_path, [Target("ABC", "101")], timeframe="5m", start=date(2025, 1, 1),
                          end=date(2025, 6, 30), clock=clock, log=lambda *_: None)

    assert_second_run_is_free(run, lambda: len(client.calls), tmp_path)


class FakeNSE:
    def __init__(self, responses: dict[str, tuple[int, bytes]]) -> None:
        self.responses, self.calls = responses, []

    def get(self, url: str) -> tuple[int, bytes]:
        self.calls.append(url)
        for key, resp in self.responses.items():
            if key in url:
                return resp
        return 404, (NSE_FIX / "not_found.html").read_bytes()


def test_nse_fetch(tmp_path, monkeypatch):
    fetcher = FakeNSE({"sec_bhavdata_full_02122026": (200, (NSE_FIX / "sec_bhavdata_full_02122026.csv").read_bytes())})
    clock = SimulatedClock(datetime(2026, 12, 3, 4, 0, tzinfo=timezone.utc))
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_nse_archive", lambda settings: na.NSEArchive(
        tmp_path, Database(tmp_path / "algo.db"), fetcher=fetcher, clock=clock, delay_s=0))
    argv = ["nse-fetch", "bhavcopy", "--from", "2026-12-02", "--to", "2026-12-02"]
    assert_second_run_is_free(lambda: cli.main(argv), lambda: len(fetcher.calls), tmp_path)


class FakeReleases:
    """A PDF for `published` days, the site's 200-with-HTML answer for the rest."""

    def __init__(self, published: set[str]) -> None:
        self.published, self.calls = published, []

    def get(self, url: str) -> tuple[int, bytes]:
        self.calls.append(url)
        name = url.rsplit("/", 1)[-1].removesuffix(".pdf")
        return 200, (b"%PDF-1.4 not a real pdf" if name in self.published else b"<html>not found</html>")


def test_constituents_scan_past_days(tmp_path):
    fetcher = FakeReleases({"ind_prs02122025"})
    run = lambda: scan_press_releases(tmp_path, date(2025, 12, 1), date(2025, 12, 3), fetcher=fetcher, delay_s=0)
    assert_second_run_is_free(run, lambda: len(fetcher.calls), tmp_path)


@pytest.mark.xfail(strict=True, reason="audit finding 3: a recent 'no PDF' day is marked final (fixed in P1-3)")
def test_constituents_scan_rechecks_a_recent_day_with_no_release(tmp_path):
    today = date(2026, 12, 10)
    clock = ReplayClock(datetime(2026, 12, 10, 16, 30, tzinfo=timezone.utc))
    fetcher = FakeReleases(set())
    result = run_twice(lambda: scan_press_releases(tmp_path, today, today, fetcher=fetcher, clock=clock, delay_s=0),
                       lambda: len(fetcher.calls), tmp_path)
    assert result.second_requests == 1
