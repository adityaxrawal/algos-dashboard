"""Deployment lifecycle service (DEP-*, docs/API_SPEC.md §4.4).

Each deployment is an isolated unit: its own row, its own worker (one thread
running its own loop/broker/risk/journal), and failures are contained to it.
The state lives in SQLite; transitions are conditional UPDATEs so concurrent
requests can never both win. Workers are created by an injected factory so the
service is testable without a market feed.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from ..db import Database
from ..errors import AppError, sanitize_text
from ..strategies import registry as strategy_registry

logger = logging.getLogger(__name__)

ACTIVE_STATES = ("preflight", "running", "pausing", "paused", "stopping")


class Worker(Protocol):
    def preflight(self) -> list[dict[str, Any]]: ...
    def start(self) -> None: ...
    def pause(self) -> None: ...
    def resume(self) -> None: ...
    def stop(self, square_off: bool = True) -> None: ...
    def alive(self) -> bool: ...


WorkerFactory = Any  # Callable[[dict], Worker]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{datetime.now(timezone.utc).microsecond // 1000:03d}Z"


def _risk_fields() -> frozenset[str]:
    from .backtest import RISK_FIELDS

    return RISK_FIELDS


class DeploymentService:
    def __init__(self, db: Database, worker_factory: WorkerFactory, *, heartbeat_s: float = 2.0) -> None:
        self.db = db
        self._factory = worker_factory
        self._heartbeat_s = heartbeat_s
        self._workers: dict[str, Worker] = {}
        self._monitors: dict[str, threading.Thread] = {}
        self._halt = threading.Event()
        self._lock = threading.RLock()

    # ---- helpers ----------------------------------------------------------

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        cfg = json.loads(row["config_json"] or "{}")
        return {
            "deployment_id": row["deployment_id"],
            "strategy_id": row["strategy_id"],
            "mode": row["mode"],
            "state": row["state"],
            "params": json.loads(row["params_json"] or "{}"),
            "instrument_ids": cfg.get("instrument_ids", []),
            "session": cfg.get("session", {}),
            "risk": cfg.get("risk", {}),
            "capital": row["capital"],
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "stopped_at": row["stopped_at"],
            "last_heartbeat_at": row["last_heartbeat_at"],
            "error": row["error"],
        }

    def _audit(self, conn: sqlite3.Connection, action: str, target: str, details: dict[str, Any], actor: str = "api") -> None:
        conn.execute(
            "INSERT INTO audit_log (actor, action, target, details_json, ts_utc) VALUES (?, ?, ?, ?, ?)",
            (actor, action, target, json.dumps(details, default=str), _now()),
        )

    def get(self, deployment_id: str) -> dict[str, Any]:
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM deployments WHERE deployment_id = ?", (deployment_id,)).fetchone()
        if row is None:
            raise AppError(f"Unknown deployment {deployment_id!r}", error_code="NOT_FOUND", http_status=404)
        return self._row(row)

    def list(
        self, *, mode: str | None = None, state: str | None = None, limit: int = 50, after: tuple[str, str] | None = None
    ) -> tuple[list[dict[str, Any]], bool]:
        where, args = [], []
        if mode:
            where.append("mode = ?")
            args.append(mode)
        if state:
            where.append("state = ?")
            args.append(state)
        if after:
            where.append("(created_at < ? OR (created_at = ? AND deployment_id < ?))")
            args += [after[0], after[0], after[1]]
        sql = "SELECT * FROM deployments" + (" WHERE " + " AND ".join(where) if where else "")
        sql += " ORDER BY created_at DESC, deployment_id DESC LIMIT ?"
        with self.db.connection() as conn:
            rows = conn.execute(sql, [*args, limit + 1]).fetchall()
        return [self._row(r) for r in rows[:limit]], len(rows) > limit

    def _transition(
        self,
        deployment_id: str,
        allowed_from: tuple[str, ...],
        to: str,
        *,
        action: str,
        details: dict[str, Any] | None = None,
        actor: str = "api",
        **fields: Any,
    ) -> dict[str, Any]:
        sets = ["state = ?", "updated_at = ?"] + [f"{k} = ?" for k in fields]
        args = [to, _now(), *fields.values()]
        marks = ",".join("?" for _ in allowed_from)
        changed = False
        try:
            with self.db.transaction() as conn:
                cur = conn.execute(
                    f"UPDATE deployments SET {', '.join(sets)} WHERE deployment_id = ? AND state IN ({marks})",
                    [*args, deployment_id, *allowed_from],
                )
                if cur.rowcount == 1:
                    self._audit(conn, f"deployment.{action}", deployment_id, {"to": to, **(details or {})}, actor)
                    changed = True
        except sqlite3.IntegrityError as exc:
            raise AppError(
                "another deployment of this strategy and mode is already active",
                error_code="CONFLICT",
                http_status=409,
            ) from exc
        if changed:  # read after commit (a separate connection must see the new state)
            return self.get(deployment_id)
        current = self.get(deployment_id)  # raises NOT_FOUND when missing
        raise AppError(
            f"cannot {action} a deployment in state {current['state']!r}",
            error_code="CONFLICT",
            http_status=409,
            details={"state": current["state"]},
        )

    # ---- DEP-01 -----------------------------------------------------------

    def create(self, body: dict[str, Any]) -> dict[str, Any]:
        strategy_id = str(body.get("strategy_id") or "").strip()
        cls = strategy_registry.require(strategy_id)
        mode = str(body.get("mode") or "paper")
        if mode == "live":
            raise AppError(
                "live deployments are not available until the live-trading milestone (M6)",
                error_code="PRECONDITION_FAILED",
                http_status=412,
            )
        if mode != "paper":
            raise AppError("mode must be 'paper'", error_code="INVALID_PARAMS", http_status=400)

        params = body.get("params") or {}
        if not isinstance(params, dict):
            raise AppError("params must be an object", error_code="INVALID_PARAMS", http_status=400)
        model = getattr(cls, "params_model", None)
        if model is not None:
            try:
                params = model.model_validate(params).model_dump()
            except Exception as exc:  # pydantic ValidationError
                raise AppError(f"Invalid strategy params: {exc}", error_code="INVALID_PARAMS", http_status=400) from exc

        ids = body.get("instrument_ids")
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i for i in ids):
            raise AppError("instrument_ids must be a non-empty list of ids", error_code="INVALID_PARAMS", http_status=400)

        try:
            capital = Decimal(str(body.get("capital") or ""))
        except InvalidOperation as exc:
            raise AppError("capital must be a decimal string", error_code="INVALID_PARAMS", http_status=400) from exc
        if capital <= 0:
            raise AppError("capital must be > 0", error_code="INVALID_PARAMS", http_status=400)

        risk = body.get("risk") or {}
        session = body.get("session") or {}
        if not isinstance(risk, dict) or not isinstance(session, dict):
            raise AppError("risk and session must be objects", error_code="INVALID_PARAMS", http_status=400)
        unknown = sorted(set(risk) - _risk_fields())
        if unknown:
            raise AppError(f"Unknown risk field {unknown[0]!r}", error_code="INVALID_PARAMS", http_status=400)
        for k, v in risk.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)) or float(v) < 0:
                raise AppError("risk values must be numbers >= 0", error_code="INVALID_PARAMS", http_status=400, details={k: "invalid"})

        deployment_id = f"dep-{uuid.uuid4().hex[:12]}"
        now = _now()
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, "
                "created_at, updated_at) VALUES (?, ?, ?, 'created', ?, ?, ?, ?, ?)",
                (
                    deployment_id,
                    strategy_id,
                    mode,
                    json.dumps({"instrument_ids": ids, "session": session, "risk": risk}),
                    json.dumps(params),
                    str(capital),
                    now,
                    now,
                ),
            )
            self._audit(conn, "deployment.create", deployment_id, {"strategy_id": strategy_id, "mode": mode})
        return self.get(deployment_id)

    # ---- DEP-04 start (also resumes a paused deployment) -------------------

    def start(self, deployment_id: str) -> dict[str, Any]:
        dep = self.get(deployment_id)
        if dep["state"] == "paused":
            self._transition(deployment_id, ("paused",), "running", action="resume")
            self._workers[deployment_id].resume()
            return self.get(deployment_id)

        self._transition(
            deployment_id, ("created", "stopped"), "preflight", action="start", error=None, stopped_at=None
        )
        try:
            worker = self._factory(self.get(deployment_id))
            checks = worker.preflight()
            failed = [c for c in checks if not c.get("passed")]
            if failed:
                msg = "; ".join(f"{c.get('id')}: {c.get('detail')}" for c in failed)
                self._transition(
                    deployment_id, ("preflight",), "failed", action="preflight_failed",
                    details={"checks": checks}, error=sanitize_text(msg),
                )
                raise AppError(
                    f"pre-flight failed: {sanitize_text(msg)}",
                    error_code="PRECONDITION_FAILED",
                    http_status=412,
                    details={"checks": checks},
                )
            worker.start()
        except AppError:
            raise
        except Exception as exc:
            msg = sanitize_text(f"worker failed to start: {exc}")
            self._transition(deployment_id, ("preflight",), "failed", action="start_failed", error=msg)
            raise AppError(msg, error_code="PRECONDITION_FAILED", http_status=412) from exc

        now = _now()
        out = self._transition(
            deployment_id, ("preflight",), "running", action="running", started_at=now, last_heartbeat_at=now
        )
        with self._lock:
            self._workers[deployment_id] = worker
            mon = threading.Thread(target=self._monitor, args=(deployment_id,), daemon=True, name=f"dep-mon-{deployment_id}")
            self._monitors[deployment_id] = mon
        mon.start()
        return out

    # ---- DEP-05 / DEP-06 ----------------------------------------------------

    def pause(self, deployment_id: str) -> dict[str, Any]:
        self._transition(deployment_id, ("running",), "pausing", action="pause")
        try:
            self._workers[deployment_id].pause()
        except Exception as exc:
            self._transition(deployment_id, ("pausing",), "errored", action="pause_failed", error=sanitize_text(str(exc)))
            raise AppError("worker failed to pause", error_code="INTERNAL_ERROR", http_status=500) from exc
        return self._transition(deployment_id, ("pausing",), "paused", action="paused")

    def stop(self, deployment_id: str, square_off: bool = True) -> dict[str, Any]:
        dep = self.get(deployment_id)
        if dep["state"] in ("created", "errored"):
            worker = self._workers.pop(deployment_id, None)
            if worker is not None:
                self._best_effort_stop(worker, square_off)
            return self._transition(
                deployment_id, ("created", "errored"), "stopped", action="stop", stopped_at=_now(),
                details={"square_off": square_off, "from": dep["state"]},
            )
        self._transition(deployment_id, ("running", "paused"), "stopping", action="stop", details={"square_off": square_off})
        worker = self._workers.pop(deployment_id, None)
        err = None
        if worker is not None:
            err = self._best_effort_stop(worker, square_off)
        if err:
            return self._transition(deployment_id, ("stopping",), "errored", action="stop_failed", error=err)
        return self._transition(deployment_id, ("stopping",), "stopped", action="stopped", stopped_at=_now())

    @staticmethod
    def _best_effort_stop(worker: Worker, square_off: bool) -> str | None:
        try:
            worker.stop(square_off)
            return None
        except Exception as exc:
            logger.exception("worker stop failed")
            return sanitize_text(f"worker stop failed: {exc}")

    # ---- heartbeat / liveness -----------------------------------------------

    def _monitor(self, deployment_id: str) -> None:
        while not self._halt.wait(self._heartbeat_s):
            try:
                dep = self.get(deployment_id)
                if dep["state"] not in ("running", "pausing", "paused"):
                    return
                worker = self._workers.get(deployment_id)
                if worker is not None and worker.alive():
                    with self.db.transaction() as conn:
                        conn.execute(
                            "UPDATE deployments SET last_heartbeat_at = ? WHERE deployment_id = ? "
                            "AND state IN ('running','pausing','paused')",
                            (_now(), deployment_id),
                        )
                    continue
                # worker thread is gone
                clean = bool(getattr(worker, "exited_normally", False))
                if clean:
                    self._transition(
                        deployment_id, ("running", "pausing", "paused"), "stopped", action="session_ended",
                        actor="system", stopped_at=_now(),
                    )
                else:
                    self._transition(
                        deployment_id, ("running", "pausing", "paused"), "errored", action="worker_died",
                        actor="system", error="worker exited unexpectedly",
                    )
                self._workers.pop(deployment_id, None)
                return
            except AppError:
                return  # state changed under us (stop/recovery) — nothing to do
            except Exception:
                logger.exception("deployment monitor error for %s", deployment_id)

    # ---- recovery / shutdown --------------------------------------------------

    def recover_on_boot(self) -> int:
        """No worker survives a restart: active rows become `stopped` (interrupted)."""
        marks = ",".join("?" for _ in ACTIVE_STATES)
        with self.db.transaction() as conn:
            rows = conn.execute(f"SELECT deployment_id FROM deployments WHERE state IN ({marks})", ACTIVE_STATES).fetchall()
            now = _now()
            for r in rows:
                conn.execute(
                    "UPDATE deployments SET state='stopped', error='interrupted by restart', stopped_at=?, updated_at=? "
                    "WHERE deployment_id=?",
                    (now, now, r["deployment_id"]),
                )
                self._audit(conn, "deployment.interrupted", r["deployment_id"], {"to": "stopped"}, actor="system")
        return len(rows)

    def shutdown(self) -> None:
        self._halt.set()
        with self._lock:
            workers = dict(self._workers)
            self._workers.clear()
        for dep_id, worker in workers.items():
            self._best_effort_stop(worker, True)
            try:
                with self.db.transaction() as conn:
                    marks = ",".join("?" for _ in ACTIVE_STATES)
                    conn.execute(
                        f"UPDATE deployments SET state='stopped', error='interrupted by shutdown', stopped_at=?, updated_at=? "
                        f"WHERE deployment_id=? AND state IN ({marks})",
                        [_now(), _now(), dep_id, *ACTIVE_STATES],
                    )
            except Exception:
                logger.exception("could not mark %s stopped on shutdown", dep_id)
        for mon in list(self._monitors.values()):
            mon.join(timeout=2)
