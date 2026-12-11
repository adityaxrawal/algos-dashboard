"""The bulk-fetch lock (fix plan P2-1): one process at a time writes bar files from Dhan.

Request rate and daily budget are already shared across processes (`dhan_budget`, M32.2); this lock keeps two bulk
writers (`data-sync --once`, `fetch-history`, `bars-backfill`, `fno-backfill`) off the same files at once. It is
re-entrant within a thread, so `data-sync`'s own F&O step (which takes it too) runs inside `data-sync`'s hold. The OS
drops the lock if the process dies."""

from __future__ import annotations

import contextlib
import fcntl
import os
import threading
from collections.abc import Iterator
from pathlib import Path

BULK_LOCK_FILE = "dhan-bulk-fetch.lock"

_held = threading.local()  # resolved lock path -> depth, per thread


class BulkFetchBusy(Exception):
    """Another bulk Dhan fetch holds the lock (not a RuntimeError: callers treat those as the limiter's daily cap)."""


@contextlib.contextmanager
def bulk_fetch_lock(logs: Path, what: str) -> Iterator[None]:
    logs = Path(logs)
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / BULK_LOCK_FILE
    key = str(path.resolve())
    depth: dict[str, int] = _held.__dict__.setdefault("depth", {})
    if depth.get(key):
        depth[key] += 1
        try:
            yield
        finally:
            depth[key] -= 1
        return
    with path.open("a+") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fh.seek(0)
            holder = fh.read().strip() or "another bulk fetch"
            raise BulkFetchBusy(f"{holder} is already fetching from Dhan; wait for it to finish (or stop it), "
                                f"then run this again") from None
        depth[key] = 1
        try:
            fh.seek(0)
            fh.truncate()
            fh.write(f"{what} (pid {os.getpid()})")
            fh.flush()
            yield
        finally:
            depth.pop(key, None)
            fh.seek(0)
            fh.truncate()
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def bulk_lock_holder(logs: Path) -> str | None:
    """M33.3: who holds the bulk-fetch lock right now ("fetch-history daily (pid 123)"), or None when it is free.
    Probes with a non-blocking lock that is released at once; never waits."""
    path = Path(logs) / BULK_LOCK_FILE
    if not path.exists():
        return None
    with path.open("a+") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fh.seek(0)
            return fh.read().strip() or "another bulk fetch"
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return None
