"""SQLite connection management with WAL mode and busy-retry handling."""

from __future__ import annotations

import contextlib
import random
import sqlite3
import threading
import time
from collections.abc import Iterator
from pathlib import Path

from .migrations import apply_migrations


def _is_transient_sqlite_error(exc: sqlite3.OperationalError) -> bool:
    low = str(exc).lower()
    return "locked" in low or "busy" in low


class Database:
    """Thread-safe SQLite WAL database wrapper with automatic migrations."""

    def __init__(self, path: str | Path, *, busy_timeout_ms: int = 5000, auto_migrate: bool = True) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.busy_timeout_ms = busy_timeout_ms
        self._lock = threading.RLock()
        if auto_migrate:
            with self.connection() as conn:
                apply_migrations(conn)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.path),
            timeout=self.busy_timeout_ms / 1000.0,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout={int(self.busy_timeout_ms)}")
        # Switching a fresh file to WAL needs an exclusive lock and can return
        # SQLITE_BUSY without honouring busy_timeout; retry briefly.
        for attempt in range(20):
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                break
            except sqlite3.OperationalError as exc:
                if _is_transient_sqlite_error(exc) and attempt < 19:
                    time.sleep(0.01 * (attempt + 1) + random.uniform(0.0, 0.01))  # nosec B311 - lock-retry jitter, not security
                    continue
                conn.close()
                raise
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextlib.contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextlib.contextmanager
    def transaction(self, max_retries: int = 5) -> Iterator[sqlite3.Connection]:
        """Execute an IMMEDIATE write transaction with transient lock/busy retry."""
        conn = self.connect()
        try:
            for attempt in range(max_retries):
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    break
                except sqlite3.OperationalError as exc:
                    if _is_transient_sqlite_error(exc) and attempt < max_retries - 1:
                        time.sleep(0.05 * (attempt + 1) + random.uniform(0.005, 0.03))  # nosec B311 - lock-retry jitter, not security
                        continue
                    raise
            try:
                yield conn
            except Exception:
                try:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            else:
                for attempt in range(max_retries):
                    try:
                        conn.execute("COMMIT")
                        break
                    except sqlite3.OperationalError as exc:
                        if _is_transient_sqlite_error(exc) and attempt < max_retries - 1:
                            time.sleep(0.05 * (attempt + 1) + random.uniform(0.005, 0.03))  # nosec B311 - lock-retry jitter, not security
                            continue
                        raise
        finally:
            conn.close()
