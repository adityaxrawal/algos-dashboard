"""Fix plan P2-1 (audit A4, finding 4): `data-sync --once` and the bulk commands never write bar files at the same time.
The lock is re-entrant in one thread, so data-sync's own F&O step (which takes it too) is not blocked by data-sync."""

from __future__ import annotations

import threading

import pytest

from algo_dashboard import cli
from algo_dashboard.data.layout import DataLayout
from algo_dashboard.data.locks import BulkFetchBusy, bulk_fetch_lock
from algo_dashboard.testing.fake_sources import held_elsewhere


def test_another_holder_makes_the_lock_busy_naming_it(tmp_path):
    with (held_elsewhere(tmp_path, "fno-backfill NIFTY"), pytest.raises(BulkFetchBusy, match="fno-backfill NIFTY"),
          bulk_fetch_lock(tmp_path, "bars-backfill")):
        pass


def test_the_lock_is_reentrant_in_one_thread_and_released_after(tmp_path):
    with bulk_fetch_lock(tmp_path, "data-sync"), bulk_fetch_lock(tmp_path, "fno step"):
        pass
    with held_elsewhere(tmp_path):  # fully released: another holder can take it
        pass


def test_data_sync_once_exits_3_while_a_bulk_fetch_runs(tmp_path, monkeypatch):
    from algo_dashboard.services import data_sync

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(data_sync, "sync_once", lambda *a, **kw: pytest.fail("must not sync while busy"))
    with held_elsewhere(DataLayout(tmp_path).logs(), "bars-backfill 5m"), pytest.raises(SystemExit) as exc:
        cli.main(["data-sync", "--once"])
    assert exc.value.code == 3


def test_data_sync_once_holds_the_lock_while_it_runs(tmp_path, monkeypatch):
    from algo_dashboard.services import data_sync

    seen = {}

    def fake_sync(*a, **kw):
        def other_process():
            try:
                with bulk_fetch_lock(DataLayout(tmp_path).logs(), "bars-backfill"):
                    seen["other"] = "got it"
            except BulkFetchBusy as exc:
                seen["other"] = str(exc)

        t = threading.Thread(target=other_process)
        t.start()
        t.join(5)
        return 0, {}

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(data_sync, "sync_once", fake_sync)
    cli.main(["data-sync", "--once"])
    assert "data-sync --once" in seen["other"]


def test_data_sync_dry_run_does_not_need_the_lock(tmp_path, monkeypatch):
    from algo_dashboard.services import data_sync

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(data_sync, "sync_once", lambda *a, **kw: (0, {"state": "dry_run"}))
    with held_elsewhere(DataLayout(tmp_path).logs()):
        cli.main(["data-sync", "--once", "--dry-run"])
