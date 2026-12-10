"""Fix plan P5-3: the data-run ledger (`data_runs`, migration 34). `cli.main` writes one row per data command; the
nightly, `data-health` and the dashboard read it. Never raises into a command: the caller guards every call."""

from __future__ import annotations

import hashlib
import os
import socket
from datetime import datetime
from typing import Any

from ..clock import utc_iso
from ..db import Database

_COLS = "id, command, args_hash, started_at, ended_at, exit_code, requests, written, skipped, failed, holes, error, host, pid"


def args_hash(argv: list[str]) -> str:
    return hashlib.sha256("\x1f".join(argv).encode()).hexdigest()[:16]


def start(db: Database, command: str, argv: list[str], *, now: str | None = None) -> int:
    with db.transaction() as conn:
        cur = conn.execute(
            "INSERT INTO data_runs (command, args_hash, started_at, host, pid) VALUES (?, ?, ?, ?, ?)",
            (command, args_hash(argv), now or utc_iso(), socket.gethostname(), os.getpid()))
        return int(cur.lastrowid)


def finish(db: Database, run_id: int, exit_code: int, summary: dict[str, int], *, error: str | None = None,
           now: str | None = None) -> None:
    with db.transaction() as conn:
        conn.execute(
            "UPDATE data_runs SET ended_at = ?, exit_code = ?, requests = ?, written = ?, skipped = ?, failed = ?, "
            "holes = ?, error = ? WHERE id = ?",
            (now or utc_iso(), exit_code, summary.get("requests", 0), summary.get("written", 0),
             summary.get("skipped", 0), summary.get("failed", 0), summary.get("holes", 0), error, run_id))


def recent(db: Database, command: str | None = None, *, limit: int = 20) -> list[dict[str, Any]]:
    sql = f"SELECT {_COLS} FROM data_runs"  # nosec B608 - constant column list
    params: list[Any] = []
    if command:
        sql += " WHERE command = ?"
        params.append(command)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with db.connection() as conn:
        return [dict(r) for r in conn.execute(sql, params)]


def last_success(db: Database, command: str) -> dict[str, Any] | None:
    with db.connection() as conn:
        row = conn.execute(f"SELECT {_COLS} FROM data_runs WHERE command = ? AND exit_code = 0 "  # nosec B608
                           "ORDER BY id DESC LIMIT 1", (command,)).fetchone()
    return dict(row) if row else None


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def close_orphans(db: Database, *, now: str | None = None, older_than_s: int = 12 * 3600) -> int:
    """Rows whose process never reported back (killed, power cut) become `interrupted`; returns how many."""
    stamp = now or utc_iso()
    limit = _parse(stamp)
    n = 0
    with db.transaction() as conn:
        for r in conn.execute("SELECT id, started_at FROM data_runs WHERE ended_at IS NULL").fetchall():
            if (limit - _parse(r["started_at"])).total_seconds() >= older_than_s:
                conn.execute("UPDATE data_runs SET ended_at = ?, error = 'interrupted' WHERE id = ?", (stamp, r["id"]))
                n += 1
    return n
