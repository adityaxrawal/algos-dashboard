"""M32.11 — one backend per data directory, and one sync leader at a time.

`ServerLock`: the backend holds `flock(data/state/server.lock)` for its whole life. The OS drops the lock when the
process dies, so a crash never leaves a stale lock; a second backend on the same data dir gets `AlreadyRunning` naming
the holder (pid and start time, written into the file).

`SyncLeader`: a 30-s lease on `run_locks` (key `data_sync_leader`). The server holds it while auto-sync is on and renews
it every 10 s; `algod data-sync --once` runs only when it can take it (a killed server's lease runs out after 30 s)."""

from __future__ import annotations

import fcntl
import json
import logging
import os
import socket
import threading
from pathlib import Path
from typing import Any

from ..clock import Clock, RealClock, utc_iso
from ..db import Database, StateRepository

LEADER_KEY = "data_sync_leader"
LEASE_TTL_S = 30
HEARTBEAT_S = 10


class AlreadyRunning(RuntimeError):
    pass


class ServerLock:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._fh: Any = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = self.path.open("a+")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fh.seek(0)
            try:
                who = json.loads(fh.read() or "{}")
            except json.JSONDecodeError:
                who = {}
            fh.close()
            raise AlreadyRunning(
                f"another algo-dashboard backend already uses this data directory ({self.path.parent.parent}): "
                f"pid {who.get('pid', '?')} on {who.get('host', '?')}, started {who.get('started_at', '?')}. "
                "Stop it first, or point this one at another data dir (ALGO_DATA_DIR)."
            ) from None
        fh.seek(0)
        fh.truncate()
        fh.write(json.dumps({"pid": os.getpid(), "host": socket.gethostname(), "started_at": utc_iso()}))
        fh.flush()
        self._fh = fh

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            self._fh.seek(0)
            self._fh.truncate()
            fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        finally:
            self._fh.close()
            self._fh = None


def enabled_by_env() -> bool:
    """The guard is on unless `ALGO_SERVER_LOCK=0` (the test suite runs many app instances in one process)."""
    return os.environ.get("ALGO_SERVER_LOCK", "1").strip() != "0"


class SyncLeader:
    def __init__(self, db: Database, owner: str, *, clock: Clock | None = None, ttl_s: int = LEASE_TTL_S) -> None:
        self.repo = StateRepository(db)
        self.db = db
        self.owner = owner
        self.clock = clock or RealClock()
        self.ttl_s = ttl_s

    def try_acquire(self) -> bool:
        return self.repo.acquire_lock(LEADER_KEY, self.owner, lease_ttl_s=self.ttl_s, now=self.clock.now_utc())

    def heartbeat(self) -> bool:
        return self.repo.renew_lock(LEADER_KEY, self.owner, lease_ttl_s=self.ttl_s, now=self.clock.now_utc())

    def release(self) -> None:
        self.repo.release_lock(LEADER_KEY, self.owner)

    def holder(self) -> str | None:
        """The owner of an unexpired lease, or None."""
        with self.db.connection() as conn:
            row = conn.execute("SELECT run_id, expires_at FROM run_locks WHERE lock_key = ?", (LEADER_KEY,)).fetchone()
        if row is None:
            return None
        from ..clock import parse_utc

        return row["run_id"] if parse_utc(row["expires_at"]) > self.clock.now_utc() else None


class LeaderHeartbeat:
    """Keeps a `SyncLeader` lease alive from a daemon thread; `is_leader` turns false if the lease was lost."""

    def __init__(self, leader: SyncLeader, every_s: float = HEARTBEAT_S, wanted=lambda: True) -> None:
        self.leader = leader
        self.wanted = wanted  # e.g. "is auto-sync on": the lease is let go as soon as it turns false
        self.every_s = every_s
        self.is_leader = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _step(self) -> None:
        if not self.wanted():
            if self.is_leader:
                self.leader.release()
            self.is_leader = False
            return
        self.is_leader = self.leader.heartbeat() if self.is_leader else self.leader.try_acquire()

    def start(self) -> bool:
        self._step()
        self._thread = threading.Thread(target=self._run, daemon=True, name="sync-leader")
        self._thread.start()
        return self.is_leader

    def _run(self) -> None:
        while not self._stop.wait(self.every_s):
            try:
                self._step()
            except Exception:  # a locked database or a bad settings read: try again next beat
                logging.getLogger(__name__).warning("sync leader heartbeat failed", exc_info=True)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        if self.is_leader:
            self.leader.release()
        self.is_leader = False


def server_owner() -> str:
    return f"server:{socket.gethostname()}:{os.getpid()}"
