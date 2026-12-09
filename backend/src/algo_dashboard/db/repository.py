"""Repository helpers over the SQLite state tables."""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from ..clock import utc_now
from .connection import Database


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return utc_now()
    return now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)


class StateRepository:
    """High-level atomic operations for run locks, commands, events, and audit logs."""

    def __init__(self, db: Database) -> None:
        self.db = db

    # ---- Run locks (single-live-engine guarantee) -------------------------

    def acquire_lock(
        self,
        lock_key: str,
        run_id: str,
        *,
        lease_ttl_s: int = 30,
        pid: int | None = None,
        now: datetime | None = None,
    ) -> bool:
        """Acquire or renew a leased lock; fails if held by another unexpired run_id."""
        ts = _utc_now(now)
        exp = ts + timedelta(seconds=lease_ttl_s)
        pid_val = pid if pid is not None else os.getpid()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT run_id, expires_at FROM run_locks WHERE lock_key = ?",
                (lock_key,),
            ).fetchone()
            if row is not None and row["run_id"] != run_id:
                existing_exp = datetime.fromisoformat(row["expires_at"])
                if existing_exp > ts:
                    return False
            conn.execute(
                """
                INSERT INTO run_locks (lock_key, run_id, pid, acquired_at, heartbeat_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(lock_key) DO UPDATE SET
                    run_id = excluded.run_id,
                    pid = excluded.pid,
                    heartbeat_at = excluded.heartbeat_at,
                    expires_at = excluded.expires_at
                """,
                (lock_key, run_id, pid_val, ts.isoformat(), ts.isoformat(), exp.isoformat()),
            )
            return True

    def renew_lock(
        self,
        lock_key: str,
        run_id: str,
        *,
        lease_ttl_s: int = 30,
        now: datetime | None = None,
    ) -> bool:
        ts = _utc_now(now)
        exp = ts + timedelta(seconds=lease_ttl_s)
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE run_locks SET heartbeat_at = ?, expires_at = ? WHERE lock_key = ? AND run_id = ?",
                (ts.isoformat(), exp.isoformat(), lock_key, run_id),
            )
            return cur.rowcount > 0

    def release_lock(self, lock_key: str, run_id: str) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM run_locks WHERE lock_key = ? AND run_id = ?",
                (lock_key, run_id),
            )
            return cur.rowcount > 0

    # ---- Idempotent commands ---------------------------------------------

    def enqueue_command(
        self,
        *,
        idempotency_key: str,
        action: str,
        payload: dict[str, Any] | None = None,
        run_id: str | None = None,
        now: datetime | None = None,
    ) -> tuple[str, bool]:
        """Insert a command idempotently. Returns (command_id, created_new)."""
        ts = _utc_now(now).isoformat()
        cmd_id = str(uuid.uuid4())
        payload_str = json.dumps(payload or {}, default=str)
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT command_id FROM commands WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                return str(existing["command_id"]), False
            conn.execute(
                """
                INSERT INTO commands (command_id, idempotency_key, run_id, action, payload_json, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'PENDING', ?)
                """,
                (cmd_id, idempotency_key, run_id, action, payload_str, ts),
            )
            return cmd_id, True

    def claim_next_command(self, run_id: str | None = None) -> dict[str, Any] | None:
        with self.db.transaction() as conn:
            if run_id is None:
                row = conn.execute(
                    "SELECT * FROM commands WHERE status = 'PENDING' ORDER BY created_at ASC LIMIT 1"
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM commands WHERE status = 'PENDING' AND (run_id = ? OR run_id IS NULL) ORDER BY created_at ASC LIMIT 1",
                    (run_id,),
                ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE commands SET status = 'PROCESSING' WHERE command_id = ?",
                (row["command_id"],),
            )
            out = dict(row)
            out["status"] = "PROCESSING"
            out["payload"] = json.loads(out["payload_json"])
            return out

    def complete_command(
        self,
        command_id: str,
        *,
        success: bool = True,
        result: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> None:
        ts = _utc_now(now).isoformat()
        status = "DONE" if success else "FAILED"
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE commands SET status = ?, result_json = ?, processed_at = ? WHERE command_id = ?",
                (status, json.dumps(result or {}, default=str), ts, command_id),
            )

    def get_command(self, command_id: str) -> dict[str, Any] | None:
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM commands WHERE command_id = ?", (command_id,)).fetchone()
            if row is None:
                return None
            out = dict(row)
            out["payload"] = json.loads(out["payload_json"])
            out["result"] = json.loads(out["result_json"]) if out["result_json"] else None
            return out

    # ---- Events stream (SSE / reconnect replay) --------------------------

    def append_event(
        self,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        run_id: str | None = None,
        severity: str = "info",
        now: datetime | None = None,
    ) -> int:
        ts = _utc_now(now).isoformat()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO events (run_id, event_type, severity, payload_json, ts_utc) VALUES (?, ?, ?, ?, ?)",
                (run_id, event_type, severity, json.dumps(payload or {}, default=str), ts),
            )
            return int(cur.lastrowid)

    def list_events(
        self,
        *,
        after_id: int = 0,
        run_id: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            if run_id is not None:
                rows = conn.execute(
                    "SELECT * FROM events WHERE event_id > ? AND run_id = ? ORDER BY event_id ASC LIMIT ?",
                    (after_id, run_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM events WHERE event_id > ? ORDER BY event_id ASC LIMIT ?",
                    (after_id, limit),
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["payload"] = json.loads(d["payload_json"])
                out.append(d)
            return out

    # ---- Audit log -------------------------------------------------------

    def record_audit(
        self,
        *,
        actor: str,
        action: str,
        target: str,
        details: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> int:
        ts = _utc_now(now).isoformat()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO audit_log (actor, action, target, details_json, ts_utc) VALUES (?, ?, ?, ?, ?)",
                (actor, action, target, json.dumps(details or {}, default=str), ts),
            )
            return int(cur.lastrowid)

    def list_audit(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["details"] = json.loads(d["details_json"]) if d["details_json"] else {}
                out.append(d)
            return out

    # ---- Backtest runs ---------------------------------------------------

    def record_backtest_run(
        self,
        *,
        run_id: str,
        strategy: str,
        config_id: str | None,
        config_hash: str,
        code_git_hash: str,
        data_version_hash: str,
        is_synthetic: bool,
        date_from: str,
        date_to: str,
        timeframe: str,
        status: str,
        metrics: dict[str, Any] | None = None,
        gate_passed: bool | None = None,
        gate_reasons: list[str] | None = None,
        created_at: str | None = None,
    ) -> None:
        ts = created_at or _utc_now().isoformat()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO backtest_runs (
                    run_id, strategy, config_id, config_hash, code_git_hash,
                    data_version_hash, is_synthetic, date_from, date_to, timeframe,
                    status, metrics_json, gate_passed, gate_reasons_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    strategy,
                    config_id,
                    config_hash,
                    code_git_hash,
                    data_version_hash,
                    1 if is_synthetic else 0,
                    date_from,
                    date_to,
                    timeframe,
                    status,
                    json.dumps(metrics or {}, default=str),
                    None if gate_passed is None else (1 if gate_passed else 0),
                    json.dumps(gate_reasons or []),
                    ts,
                ),
            )

    def get_backtest_run(self, run_id: str) -> dict[str, Any] | None:
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM backtest_runs WHERE run_id = ?", (run_id,)).fetchone()
            if row is None:
                return None
            d = dict(row)
            d["is_synthetic"] = bool(d["is_synthetic"])
            d["metrics"] = json.loads(d["metrics_json"]) if d["metrics_json"] else {}
            d["gate_reasons"] = json.loads(d["gate_reasons_json"]) if d["gate_reasons_json"] else []
            d["gate_passed"] = None if d["gate_passed"] is None else bool(d["gate_passed"])
            return d

    def list_backtest_runs(self, strategy: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            if strategy:
                rows = conn.execute(
                    "SELECT * FROM backtest_runs WHERE strategy = ? ORDER BY created_at DESC LIMIT ?",
                    (strategy, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM backtest_runs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["is_synthetic"] = bool(d["is_synthetic"])
                d["metrics"] = json.loads(d["metrics_json"]) if d["metrics_json"] else {}
                d["gate_reasons"] = json.loads(d["gate_reasons_json"]) if d["gate_reasons_json"] else []
                d["gate_passed"] = None if d["gate_passed"] is None else bool(d["gate_passed"])
                out.append(d)
            return out
