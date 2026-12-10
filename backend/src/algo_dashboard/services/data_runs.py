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


def metrics(db: Database, *, days: int = 7, now: str | None = None) -> dict[str, Any]:
    """Fix plan P7-2: the ledger over the last `days`: per command (runs, failed runs, requests, written, failed items, the
    last exit code, mean duration of finished runs) and totals. A run that has not finished counts as neither."""
    from datetime import timedelta

    since = (_parse(now or utc_iso()) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000000Z")
    with db.connection() as conn:
        rows = [dict(r) for r in conn.execute(
            f"SELECT {_COLS} FROM data_runs WHERE started_at >= ? ORDER BY id", (since,))]  # nosec B608 - constant columns
    by: dict[str, dict[str, Any]] = {}
    for r in rows:
        b = by.setdefault(r["command"], {"command": r["command"], "runs": 0, "failed_runs": 0, "requests": 0, "written": 0,
                                         "failed_items": 0, "last_exit_code": None, "last_started_at": None, "_secs": []})
        b["runs"] += 1
        b["failed_runs"] += int(r["exit_code"] not in (None, 0))
        b["requests"] += r["requests"]
        b["written"] += r["written"]
        b["failed_items"] += r["failed"]
        b["last_exit_code"], b["last_started_at"] = r["exit_code"], r["started_at"]
        if r["ended_at"]:
            b["_secs"].append((_parse(r["ended_at"]) - _parse(r["started_at"])).total_seconds())
    out = []
    for b in by.values():
        secs = b.pop("_secs")
        b["avg_seconds"] = round(sum(secs) / len(secs)) if secs else None
        out.append(b)
    totals = {"runs": sum(b["runs"] for b in out), "failed_runs": sum(b["failed_runs"] for b in out),
              "requests": sum(b["requests"] for b in out), "written": sum(b["written"] for b in out),
              "failed_items": sum(b["failed_items"] for b in out)}
    return {"window_days": days, "since": since, "by_command": sorted(out, key=lambda b: b["command"]), "totals": totals}
