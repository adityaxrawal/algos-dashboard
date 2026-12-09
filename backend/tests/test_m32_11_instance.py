"""M32.11 — single-instance guard + sync leader lease.

* the backend takes `flock(data/state/server.lock)`; a second backend on the same data dir refuses to start and says
  which process holds it (two real processes);
* the sync leader lease (30 s TTL, heartbeat) is held by one owner at a time; a killed holder's lease expires and the
  CLI takes over; a graceful release frees it at once;
* the server takes the lease only when auto-sync is switched on (`data_sync.enabled`, default off — owner 2026-12-09).
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from datetime import datetime, timedelta, timezone

import pytest

from algo_dashboard.clock import ReplayClock as FakeClock
from algo_dashboard.data.layout import DataLayout
from algo_dashboard.db import Database
from algo_dashboard.services import data_sync_config, instance


def test_a_second_lock_on_the_same_data_dir_is_refused_across_processes(tmp_path):
    lock = instance.ServerLock(DataLayout(tmp_path).server_lock())
    lock.acquire()
    try:
        code = textwrap.dedent(f"""
            from algo_dashboard.services import instance
            from algo_dashboard.data.layout import DataLayout
            try:
                instance.ServerLock(DataLayout({str(tmp_path)!r}).server_lock()).acquire()
            except instance.AlreadyRunning as e:
                print("REFUSED", e)
            else:
                print("GOT IT")
        """)
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30, check=True).stdout
        assert out.startswith("REFUSED") and "pid" in out
    finally:
        lock.release()
    again = instance.ServerLock(DataLayout(tmp_path).server_lock())
    again.acquire()  # released -> free again
    again.release()


def test_the_lock_is_released_when_its_process_dies(tmp_path):
    path = DataLayout(tmp_path).server_lock()
    code = f"from algo_dashboard.services import instance; instance.ServerLock({str(path)!r}).acquire(); print('held')"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30, check=True).stdout.strip() == "held"
    lock = instance.ServerLock(path)  # the child exited without releasing: the OS dropped its flock
    lock.acquire()
    lock.release()


def test_leader_lease_one_owner_expiry_and_takeover(tmp_path):
    db = Database(tmp_path / "algo.db")
    clock = FakeClock(datetime(2026, 12, 10, 4, 0, tzinfo=timezone.utc))
    server = instance.SyncLeader(db, owner="server:1", clock=clock)
    cli = instance.SyncLeader(db, owner="cli:2", clock=clock)
    assert server.try_acquire() is True
    assert cli.try_acquire() is False
    assert cli.holder() == "server:1"
    clock.advance(timedelta(seconds=20))
    assert server.heartbeat() is True
    clock.advance(timedelta(seconds=20))
    assert cli.try_acquire() is False  # heartbeat kept it alive (40 s after the start, 20 s after the beat)
    clock.advance(timedelta(seconds=11))  # server killed: no beat for 31 s
    assert cli.try_acquire() is True
    assert server.heartbeat() is False  # the old holder learns it lost the lease
    cli.release()
    assert server.try_acquire() is True


def test_sync_is_off_by_default():
    cfg = data_sync_config.defaults()
    assert cfg["enabled"] is False and cfg["live_capture"] is False
    assert cfg["eod_ready_time"] == "16:15" and cfg["intraday_gap_fill"] is False and cfg["fno_same_day"] is False


def _lifespan(body=lambda: None):
    import asyncio

    from algo_dashboard import api

    async def go():
        async with api._lifespan(api.app):
            body()

    asyncio.run(go())


def test_server_startup_refuses_a_held_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ALGO_SERVER_LOCK", "1")
    holder = instance.ServerLock(DataLayout(tmp_path).server_lock())
    holder.acquire()
    try:
        with pytest.raises(instance.AlreadyRunning, match="already uses this data directory"):
            _lifespan()
    finally:
        holder.release()
    _lifespan()  # free -> starts, and releases on shutdown
    holder.acquire()
    holder.release()


def test_server_holds_the_leader_lease_only_when_sync_is_on(tmp_path, monkeypatch):
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    db = Database(tmp_path / "algo.db")
    seen = []
    _lifespan(lambda: seen.append(instance.SyncLeader(db, owner="cli").holder()))
    data_sync_config.put(db, {"enabled": True})
    _lifespan(lambda: seen.append(instance.SyncLeader(db, owner="cli").holder()))
    assert seen[0] is None and (seen[1] or "").startswith("server:")
    assert instance.SyncLeader(db, owner="cli").holder() is None  # released on shutdown
