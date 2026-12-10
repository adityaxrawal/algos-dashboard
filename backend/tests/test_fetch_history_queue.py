"""fetch-history enqueues sync_tasks and works them with the standard worker (fix plan P3-2)."""

from __future__ import annotations

import pytest

from algo_dashboard import cli
from algo_dashboard.db import Database
from algo_dashboard.testing.fake_sources import FakeDhan

DAILY = ["fetch-history", "--symbols", "ABC:123", "--from", "2025-01-01", "--to", "2025-03-31"]


@pytest.fixture()
def dhan_cli(tmp_path, monkeypatch):
    client = FakeDhan()
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_client", lambda settings: client)
    return tmp_path, client


def _tasks(data_dir):
    with Database(data_dir / "algo.db").connection() as conn:
        return [dict(r) for r in conn.execute("SELECT symbol, tf, window_start, window_end, state FROM sync_tasks")]


def test_a_run_leaves_a_done_task_in_the_queue(dhan_cli):
    data_dir, client = dhan_cli
    cli.main(DAILY)
    assert _tasks(data_dir) == [{"symbol": "ABC", "tf": "daily", "window_start": "2025-01-01",
                                 "window_end": "2025-03-31", "state": "done"}]
    assert client.calls == [("daily", "2025-01-01", "2025-03-31")]


def test_a_later_end_fetches_only_from_the_last_stored_session(dhan_cli):
    _, client = dhan_cli
    cli.main(DAILY)
    cli.main([*DAILY[:-1], "2025-04-30"])
    assert client.calls[-1] == ("daily", "2025-03-31", "2025-04-30")


def test_refetch_asks_for_the_whole_window_again(dhan_cli):
    _, client = dhan_cli
    cli.main(DAILY)
    cli.main([*DAILY, "--refetch"])
    assert client.calls == [("daily", "2025-01-01", "2025-03-31")] * 2


def test_refetch_of_a_late_window_keeps_the_earlier_history(dhan_cli):
    data_dir, client = dhan_cli
    from algo_dashboard.data.store import BarStore

    cli.main(DAILY)
    before = len(BarStore(data_dir).load("ABC", "daily"))
    cli.main(["fetch-history", "--symbols", "ABC:123", "--from", "2025-03-01", "--to", "2025-03-31", "--refetch"])
    cli.main(["fetch-history", "--symbols", "ABC:123", "--from", "2025-03-01", "--to", "2025-03-31", "--refetch"])
    assert client.calls[1:] == [("daily", "2025-03-01", "2025-03-31")] * 2  # each refetch asks again
    assert len(BarStore(data_dir).load("ABC", "daily")) == before
