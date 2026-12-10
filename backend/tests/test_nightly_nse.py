"""M17 follow-up — nightly NSE archive fetch (nse-fetch default window; the launchd job is covered by test_nightly.py)."""

from __future__ import annotations

from datetime import date, timedelta


def test_nse_fetch_days_window_runs_through_tomorrow(tmp_path, monkeypatch):
    from algo_dashboard import cli

    seen = {}

    class FakeArchive:
        def ingest_range(self, dataset, start, end, force=False, recheck_missing=False):
            seen[dataset] = (start, end)
            return []

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_nse_archive", lambda s: FakeArchive())
    cli.main(["nse-fetch", "fo_ban", "--days", "7"])
    today = date.today()
    assert seen["fo_ban"] == (today - timedelta(days=7), today + timedelta(days=1))
