"""Deployment lifecycle service (DEP-*, docs/api/reference.md §4.4).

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
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from ..clock import IST, Clock, RealClock
from ..db import Database
from ..db.money import from_db, to_db
from ..errors import AppError, sanitize_text
from ..sizing import SizingConfig, SizingError
from ..strategies import registry as strategy_registry
from .orders import split_fill_costs

logger = logging.getLogger(__name__)

ACTIVE_STATES = ("preflight", "running", "pausing", "paused", "stopping")
# States whose positions / P&L matter right now and so are streamed and shown. A superset of ACTIVE_STATES: an
# `errored` deployment can hold an orphaned position, but it must NOT count as active for restart recovery,
# shutdown or committed capital (those keep using ACTIVE_STATES). The UI reads this list from /system/status.
STREAM_STATES = (*ACTIVE_STATES, "errored")
SNAPSHOT_RECENT = 100  # same page size the UI loads for the fleet list


def _ist_day(ts: str) -> date | None:
    """IST calendar day of a stored timestamp (ISO-8601, `T` or space separated; naive values are IST)."""
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt.replace(tzinfo=IST) if dt.tzinfo is None else dt).astimezone(IST).date()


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


# RiskManager rejection reasons that mean a configured limit was hit (vs a validity/session reject)
_BREACH_PREFIXES = ("daily loss limit", "weekly loss limit", "daily order cap", "max positions", "rate limit",
                    "per-trade risk", "phase-1 live", "symbol concentration")


def _realized(conn: sqlite3.Connection, deployment_id: str) -> Decimal:
    """Σ net P&L of a deployment's closed trades, exact (M32.8: the column holds decimal strings)."""
    return sum((from_db(r[0]) or Decimal(0) for r in conn.execute("SELECT net_pnl FROM trades WHERE run_id = ?", (deployment_id,))),
               Decimal(0))


def _money(value: Any, places: int = 2) -> str:
    return f"{Decimal(str(value)):.{places}f}"


def _live_enabled() -> bool:
    from ..config import Settings

    return Settings.load().live_trading_enabled


_TIMEFRAMES = ("1m", "5m", "15m", "25m", "60m", "daily")


def default_timeframe(strategy_id: str) -> str:
    """M31.3: the plugin's only timeframe when it declares one, else 5m (what every deployment ran before the field)."""
    cls = strategy_registry.get(strategy_id)
    tfs = tuple(getattr(cls, "timeframes", ()) or ())
    return tfs[0] if len(tfs) == 1 else "5m"


def _timeframe(cls: Any, strategy_id: str, raw: Any) -> str:
    if raw in (None, ""):
        return default_timeframe(strategy_id)
    tfs = tuple(getattr(cls, "timeframes", ()) or ()) or _TIMEFRAMES
    if not isinstance(raw, str) or raw not in _TIMEFRAMES or raw not in tfs:
        raise AppError(f"timeframe must be one of {', '.join(tfs)} for {strategy_id}", error_code="INVALID_PARAMS",
                       http_status=400, details={"field": "timeframe"})
    return raw


def _risk_fields() -> frozenset[str]:
    from .backtest import RISK_FIELDS

    return RISK_FIELDS


class DeploymentService:
    def __init__(
        self, db: Database, worker_factory: WorkerFactory, *, heartbeat_s: float = 2.0, snapshot_every_s: float = 30.0,
        clock: Clock | None = None,
    ) -> None:
        self.db = db
        self._clock: Clock = clock or RealClock()
        self._factory = worker_factory
        self._heartbeat_s = heartbeat_s
        self._snapshot_every_s = snapshot_every_s
        self._workers: dict[str, Worker] = {}
        self._monitors: dict[str, threading.Thread] = {}
        self._halt = threading.Event()
        self._lock = threading.RLock()
        self._last_positions: dict[str, str] = {}
        self._last_pnl: dict[str, tuple[str, ...]] = {}
        self._last_pnl_row: dict[str, float] = {}
        self.live_reconcile_every_s = 15.0
        self.breaker_every_s = 15.0
        self._last_breaker_check = -1e9
        self.edge_every_s = 60.0  # M23.1: edge-decay check; each session is judged once, from 15:20 IST
        self._last_edge_check = -1e9

    # ---- helpers ----------------------------------------------------------

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        from .drawdown_breaker import sleeve_for_config
        from .promotion import passed_config_hash

        cfg = json.loads(row["config_json"] or "{}")
        row_keys = set(row.keys())
        src_run = row["source_run_id"] if "source_run_id" in row_keys else None
        cfg_hash = row["config_hash"] if "config_hash" in row_keys else None
        has_prereg, expected = passed_config_hash(row["strategy_id"])
        tested = bool(cfg_hash and cfg_hash in expected) if has_prereg else bool(src_run or cfg_hash)
        return {
            "deployment_id": row["deployment_id"],
            "strategy_id": row["strategy_id"],
            "mode": row["mode"],
            "state": row["state"],
            "params": json.loads(row["params_json"] or "{}"),
            "instrument_ids": cfg.get("instrument_ids", []),
            "session": cfg.get("session", {}),
            "risk": cfg.get("risk", {}),
            "sizing": cfg.get("sizing") or SizingConfig().to_dict(),
            "fno": cfg.get("fno") or {},
            "allow_overnight": bool(cfg.get("allow_overnight", False)),
            "timeframe": cfg.get("timeframe") or default_timeframe(row["strategy_id"]),
            "size_factor": float(cfg.get("size_factor", 1.0)),  # M23: scales new entries (edge monitor / owner)
            "edge": cfg.get("edge"),  # M23.1: last edge-decay judgement (status, sessions, band, halved_on / stopped_on)
            "gate": cfg.get("gate"),  # M31.3: {prereg, underlying} of a deployment created from a gated config
            "capital": row["capital"],
            "sleeve": sleeve_for_config(cfg),  # M21: which drawdown breaker (besides `account`) governs it
            "source_run_id": src_run,
            "config_hash": cfg_hash,
            "tested": tested,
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

    @staticmethod
    def _emit(kind: str, deployment_id: str, payload: dict[str, Any]) -> None:
        """RT-01 delta via the telemetry bus; never lets a listener break the service."""
        try:
            from ..data.ws_feed import TELEMETRY_BUS

            TELEMETRY_BUS.emit(kind, {"deployment_id": deployment_id, **payload}, worker=f"deployment:{deployment_id}")
        except Exception:
            logger.debug("telemetry emit failed", exc_info=True)

    def _alert(self, event: str, severity: str, subject: str, body: str, dedupe_key: str | None = None) -> None:
        """Queue an operator email (gated by SET-06 event toggles); never raises."""
        try:
            from ..config import Settings
            from ..execution.email_outbox import AlertOutbox

            AlertOutbox(self.db, Settings.load()).enqueue(
                severity=severity, subject=subject, body=body, dedupe_key=dedupe_key, event=event
            )
        except Exception:
            logger.debug("alert enqueue failed", exc_info=True)

    @staticmethod
    def _log(conn: sqlite3.Connection, deployment_id: str, level: str, message: str) -> None:
        conn.execute(
            "INSERT INTO deployment_logs (deployment_id, ts, level, message) VALUES (?, ?, ?, ?)",
            (deployment_id, _now(), level, message),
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
        sql = "SELECT * FROM deployments" + (" WHERE " + " AND ".join(where) if where else "")  # nosec B608 - placeholders / constant identifiers only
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
                    f"UPDATE deployments SET {', '.join(sets)} WHERE deployment_id = ? AND state IN ({marks})",  # nosec B608 - placeholders / constant identifiers only
                    [*args, deployment_id, *allowed_from],
                )
                if cur.rowcount == 1:
                    self._audit(conn, f"deployment.{action}", deployment_id, {"to": to, **(details or {})}, actor)
                    err = fields.get("error")
                    why = (details or {}).get("reason")  # M23.3: a manual intervention's reason goes into the journal
                    self._log(
                        conn, deployment_id, "ERROR" if to in ("errored", "failed") else "INFO",
                        f"state -> {to}" + (f": {err}" if err else "") + (f" — reason: {why}" if why else ""),
                    )
                    changed = True
        except sqlite3.IntegrityError as exc:
            raise AppError(
                "another deployment of this strategy, mode and config is active or errored — stop it (an errored one "
                "needs attention first) before starting this one",
                error_code="CONFLICT",
                http_status=409,
            ) from exc
        if changed:  # read after commit (a separate connection must see the new state)
            out = self.get(deployment_id)
            self._emit("deployment", deployment_id, {"deployment": out})
            return out
        current = self.get(deployment_id)  # raises NOT_FOUND when missing
        raise AppError(
            f"cannot {action} a deployment in state {current['state']!r}",
            error_code="CONFLICT",
            http_status=409,
            details={"state": current["state"]},
        )

    # ---- DEP-01 -----------------------------------------------------------

    def create(self, body: dict[str, Any], *, gate_hash: str | None = None, gate: dict[str, str] | None = None) -> dict[str, Any]:
        """DEP-01. `gate_hash`: only the gated path (M31.3, services/gated_paper.py) stamps a §6.2 config hash; a
        `config_hash` in the body is ignored — the hash comes from the backtest run `source_run_id` names, or nowhere."""
        strategy_id = str(body.get("strategy_id") or "").strip()
        cls = strategy_registry.require(strategy_id)
        mode = str(body.get("mode") or "paper")
        if mode == "live" and not _live_enabled():
            raise AppError(
                "live deployments are blocked: set LIVE_TRADING_ENABLED=true in .env",
                error_code="PRECONDITION_FAILED",
                http_status=412,
            )
        if mode not in ("paper", "live"):
            raise AppError("mode must be 'paper' or 'live'", error_code="INVALID_PARAMS", http_status=400)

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
        universe_name = str(body.get("universe") or "").strip() or None
        if (not ids) and universe_name:
            from ..config import Settings
            from .universes import load_point_in_time

            ddir = getattr(self._factory, "data_dir", None) or Settings().data_dir
            pit = load_point_in_time(ddir, universe_name)
            members = sorted(pit.members_at(self._clock.today_ist()))
            if members:
                marks = ",".join("?" for _ in members)
                with self.db.connection() as conn:
                    ids = [
                        r["instrument_id"]
                        for r in conn.execute(
                            # point-in-time universes are NSE cash members: one NSE_EQ instrument per symbol, never
                            # the BSE listing or a derivative that shares the symbol
                            f"SELECT instrument_id FROM instruments WHERE symbol IN ({marks}) AND upper(segment) = 'NSE_EQ' "  # nosec B608 - placeholders / constant identifiers only
                            "ORDER BY instrument_id",
                            members,
                        ).fetchall()
                    ]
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
        if session:
            from .app_settings import _hhmm

            if set(session) - {"entry_start", "entry_end", "square_off"}:
                raise AppError("session accepts entry_start, entry_end, square_off", error_code="INVALID_PARAMS", http_status=400)
            session = {k: _hhmm(v, k) for k, v in session.items()}
        unknown = sorted(set(risk) - _risk_fields())
        if unknown:
            raise AppError(f"Unknown risk field {unknown[0]!r}", error_code="INVALID_PARAMS", http_status=400)
        for k, v in risk.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)) or float(v) < 0:
                raise AppError("risk values must be numbers >= 0", error_code="INVALID_PARAMS", http_status=400, details={k: "invalid"})

        try:
            sizing = SizingConfig.from_dict(body.get("sizing")).to_dict()
        except SizingError as exc:
            raise AppError(str(exc), error_code="INVALID_PARAMS", http_status=400, details={"field": "sizing"}) from exc

        from .backtest import normalise_fno

        fno = normalise_fno(body.get("fno"))
        allow_overnight = body.get("allow_overnight", False)
        if not isinstance(allow_overnight, bool):
            raise AppError("allow_overnight must be true or false", error_code="INVALID_PARAMS", http_status=400)
        timeframe = _timeframe(cls, strategy_id, body.get("timeframe"))

        source_run_id = str(body.get("source_run_id") or "").strip() or None
        config_hash = gate_hash
        deployment_id = f"dep-{uuid.uuid4().hex[:12]}"
        now = _now()
        with self.db.transaction() as conn:
            if source_run_id and not config_hash:
                bt = conn.execute("SELECT config_hash FROM backtest_runs WHERE run_id = ?", (source_run_id,)).fetchone()
                if bt:
                    config_hash = bt["config_hash"]
            conn.execute(
                "INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, "
                "source_run_id, config_hash, created_at, updated_at) VALUES (?, ?, ?, 'created', ?, ?, ?, ?, ?, ?, ?)",
                (
                    deployment_id,
                    strategy_id,
                    mode,
                    json.dumps({"instrument_ids": ids, "session": session, "risk": risk, "sizing": sizing, "fno": fno,
                                "allow_overnight": allow_overnight, "timeframe": timeframe,
                                **({"gate": gate} if gate else {})}),
                    json.dumps(params),
                    str(capital),
                    source_run_id,
                    config_hash,
                    now,
                    now,
                ),
            )
            self._audit(conn, "deployment.create", deployment_id, {"strategy_id": strategy_id, "mode": mode, "source_run_id": source_run_id, "config_hash": config_hash})
        return self.get(deployment_id)

    # ---- DEP-04 start (also resumes a paused deployment) -------------------

    def start(self, deployment_id: str, confirm_token: str | None = None, actor: str = "api", reason: str | None = None) -> dict[str, Any]:
        from . import drawdown_breaker

        dep = self.get(deployment_id)
        ks = self.kill_switch_state()
        if ks["engaged"]:
            raise AppError(
                f"kill switch is engaged ({ks['reason']}); release it before starting or resuming",
                error_code="PRECONDITION_FAILED",
                http_status=412,
            )
        if dep["mode"] == "live":  # breakers cover the live account only
            drawdown_breaker.check_allowed(self.db, drawdown_breaker.sleeve_for_config(dep))
        if dep["mode"] == "live":
            self._live_start_gates(dep, confirm_token, resume=dep["state"] == "paused", actor=actor)
        if dep["state"] == "paused":
            self._transition(deployment_id, ("paused",), "running", action="resume", actor=actor,
                             details={"reason": reason} if reason else None)
            self._workers[deployment_id].resume()
            return self.get(deployment_id)

        cap = self.get_limits()["limits"]["max_total_capital"]
        if cap is not None:
            with self.db.connection() as conn:
                committed = self._committed_capital(conn, exclude=deployment_id)
            need = Decimal(str(dep["capital"]))
            if committed + need > Decimal(cap):
                raise AppError(
                    f"global capital cap exceeded: ₹{committed:,.0f} is already committed to active deployments and this one needs "
                    f"₹{need:,.0f}, above the ₹{Decimal(cap):,.0f} cap — stop another deployment, lower this one's capital, or raise the cap",
                    error_code="PRECONDITION_FAILED", http_status=412,
                )
        self._transition(
            deployment_id, ("created", "stopped", "failed"), "preflight", action="start", error=None, stopped_at=None
        )
        try:
            worker = self._factory({**self.get(deployment_id), "global_risk": self._global_risk(), "portfolio_limits": self._portfolio_limits()})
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

    def _live_start_gates(self, dep: dict[str, Any], confirm_token: str | None, *, resume: bool, actor: str) -> None:
        """Everything that must hold before a live deployment may trade. Raises before any state change."""
        from . import live

        if dep["state"] not in ("created", "stopped", "failed", "paused"):
            raise AppError(f"cannot start a deployment in state {dep['state']!r}", error_code="CONFLICT", http_status=409)
        if not _live_enabled():
            raise AppError("live trading is disabled (LIVE_TRADING_ENABLED is not set)", error_code="FORBIDDEN", http_status=403)
        checks = live.live_checks(self.db, dep, kill_state=self.kill_switch_state(), global_limits=self.get_limits())
        failed = [c for c in checks if c["blocking"] and not c["passed"]]
        if failed:
            raise AppError(
                "live pre-flight failed: " + "; ".join(f"{c['id']}: {c['detail']}" for c in failed),
                error_code="PRECONDITION_FAILED", http_status=412, details={"checks": checks},
            )
        if not resume:  # a paused deployment already holds an earlier confirmation
            live.consume_token(self.db, dep["deployment_id"], confirm_token)
            with self.db.transaction() as conn:
                self._audit(conn, "live.start_authorised", dep["deployment_id"], {"checks": [c["id"] for c in checks]}, actor)

    def issue_confirmation(self, deployment_id: str, typed: Any, actor: str = "api") -> dict[str, Any]:
        """Step 2 of the live start flow: after a clean pre-flight, a typed phrase buys a 60 s one-time token."""
        from . import live

        dep = self.get(deployment_id)
        if dep["mode"] != "live":
            raise AppError("confirmations are only for live deployments", error_code="INVALID_PARAMS", http_status=400)
        if not _live_enabled():
            raise AppError("live trading is disabled (LIVE_TRADING_ENABLED is not set)", error_code="FORBIDDEN", http_status=403)
        report = self.preflight(deployment_id)
        if not report["ready"]:
            failed = [c for c in report["checks"] if c["blocking"] and not c["passed"]]
            raise AppError(
                "pre-flight must be all-green before confirming: " + "; ".join(c["id"] for c in failed),
                error_code="PRECONDITION_FAILED", http_status=412, details={"checks": report["checks"]},
            )
        return live.issue_token(self.db, dep, typed, actor)

    # ---- DEP-05 / DEP-06 ----------------------------------------------------

    def pause(self, deployment_id: str, reason: str | None = None, actor: str = "api") -> dict[str, Any]:
        self._transition(deployment_id, ("running",), "pausing", action="pause", actor=actor,
                         details={"reason": reason} if reason else None)
        try:
            self._workers[deployment_id].pause()
        except Exception as exc:
            self._transition(deployment_id, ("pausing",), "errored", action="pause_failed", error=sanitize_text(str(exc)))
            raise AppError("worker failed to pause", error_code="INTERNAL_ERROR", http_status=500) from exc
        return self._transition(deployment_id, ("pausing",), "paused", action="paused")

    def stop(self, deployment_id: str, square_off: bool = True, reason: str | None = None, actor: str = "api") -> dict[str, Any]:
        dep = self.get(deployment_id)
        why = {"reason": reason} if reason else {}
        if dep["state"] in ("created", "errored"):
            worker = self._workers.pop(deployment_id, None)
            if worker is not None:
                self._best_effort_stop(worker, square_off)
            return self._transition(
                deployment_id, ("created", "errored"), "stopped", action="stop", stopped_at=_now(), actor=actor,
                details={"square_off": square_off, "from": dep["state"], **why},
            )
        self._transition(deployment_id, ("running", "paused"), "stopping", action="stop", actor=actor,
                         details={"square_off": square_off, **why})
        worker = self._workers.pop(deployment_id, None)
        err = None
        if worker is not None:
            err = self._best_effort_stop(worker, square_off)
        if err:
            return self._transition(deployment_id, ("stopping",), "errored", action="stop_failed", error=err)
        return self._transition(deployment_id, ("stopping",), "stopped", action="stopped", stopped_at=_now())

    def set_size_factor(self, deployment_id: str, factor: Any, reason: Any, actor: str = "api") -> dict[str, Any]:
        """M23: the factor (0, 1] new entries are scaled by; the running loop reads it per order. Needs a reason."""
        why = str(reason or "").strip()
        if len(why) < 5:
            raise AppError("a reason is required (≥ 5 characters)", error_code="INVALID_PARAMS", http_status=400,
                           details={"field": "reason"})
        try:
            f = float(factor)
        except (TypeError, ValueError) as exc:
            raise AppError("size_factor must be a number", error_code="INVALID_PARAMS", http_status=400) from exc
        if isinstance(factor, bool) or not 0.0 < f <= 1.0:
            raise AppError("size_factor must be above 0 and at most 1", error_code="INVALID_PARAMS", http_status=400)
        with self.db.transaction() as conn:
            row = conn.execute("SELECT config_json FROM deployments WHERE deployment_id = ?", (deployment_id,)).fetchone()
            if row is None:
                raise AppError(f"Unknown deployment {deployment_id!r}", error_code="NOT_FOUND", http_status=404)
            cfg = json.loads(row["config_json"] or "{}")
            old = float(cfg.get("size_factor", 1.0))
            cfg["size_factor"] = f
            edge = cfg.get("edge") or {}
            if f >= 1.0 and edge.get("halved_on"):  # M23.1: restored to full size: a later breach halves again
                edge["restored_from"] = edge.pop("halved_on")
                cfg["edge"] = edge
            conn.execute("UPDATE deployments SET config_json = ?, updated_at = ? WHERE deployment_id = ?",
                         (json.dumps(cfg), _now(), deployment_id))
            self._audit(conn, "deployment.size_factor", deployment_id, {"from": old, "to": f, "reason": why}, actor)
            self._log(conn, deployment_id, "WARNING" if f < old else "INFO", f"size factor {old:g} -> {f:g} ({actor}): {why}")
        return self.get(deployment_id)

    @staticmethod
    def _best_effort_stop(worker: Worker, square_off: bool) -> str | None:
        try:
            worker.stop(square_off)
            return None
        except Exception as exc:
            logger.exception("worker stop failed")
            return sanitize_text(f"worker stop failed: {exc}")

    # ---- heartbeat / liveness -----------------------------------------------

    def _live_reconcile_check(self, deployment_id: str) -> None:
        """Live workers re-check broker vs local state; a *new* mismatch pauses the deployment."""
        from . import broker as broker_svc
        from . import reconciliation

        client = broker_svc.live_client()
        state = reconciliation.reconcile(self.db, client.positions(), client.order_list())
        if state["status"] == "mismatch":
            worker = self._workers.get(deployment_id)
            if worker is not None:
                worker.pause()
            self._transition(deployment_id, ("running",), "pausing", action="reconcile_mismatch", actor="system")
            self._transition(deployment_id, ("pausing",), "paused", action="paused", actor="system",
                             error=f"reconciliation mismatch: {len(state['diffs'])} position diff(s) — review on F9")
            self._alert("error", "error", f"Deployment {deployment_id} paused: reconciliation mismatch",
                        json.dumps(state["diffs"]), dedupe_key=f"recon-{deployment_id}-{state['signature']}")

    def _monitor(self, deployment_id: str) -> None:
        last_snap = 0.0
        last_recon = time.monotonic()
        while not self._halt.wait(self._heartbeat_s):
            try:
                dep = self.get(deployment_id)
                if dep["state"] not in ("running", "pausing", "paused"):
                    return
                worker = self._workers.get(deployment_id)
                if worker is not None and worker.alive() and getattr(worker, "auth_failed", False) and dep["state"] == "running":
                    # Broker rejected our token: pause (never retry-loop, never trade) until renewed + resumed.
                    self._transition(deployment_id, ("running",), "pausing", action="auth_failed", actor="system")
                    self._transition(deployment_id, ("pausing",), "paused", action="paused", actor="system",
                                     error="broker auth failed: renew the token (F9) and resume")
                    self._alert("token_expiry", "error", f"Deployment {deployment_id} paused: broker auth failed",
                                "The broker rejected the access token. Orders are blocked until you renew it and resume.",
                                dedupe_key=f"authfail-{deployment_id}")
                    continue
                if worker is not None and worker.alive():
                    with self.db.transaction() as conn:
                        conn.execute(
                            "UPDATE deployments SET last_heartbeat_at = ? WHERE deployment_id = ? "
                            "AND state IN ('running','pausing','paused')",
                            (_now(), deployment_id),
                        )
                    if dep["mode"] == "paper":
                        from . import promotion

                        promotion.record_heartbeat(self.db, strategy_id=dep["strategy_id"], deployment_id=deployment_id)
                    self._drain_logs(deployment_id, worker)
                    if dep["mode"] == "live" and dep["state"] == "running" and time.monotonic() - last_recon >= self.live_reconcile_every_s:
                        last_recon = time.monotonic()
                        try:
                            self._live_reconcile_check(deployment_id)
                        except AppError:
                            raise
                        except Exception:
                            logger.exception("live reconciliation check failed for %s", deployment_id)
                    if time.monotonic() - last_snap >= self._snapshot_every_s:
                        last_snap = time.monotonic()
                        self._persist_snapshot(deployment_id, worker)
                    self._maybe_enforce_breakers()
                    self._maybe_check_edge()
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
                    if dep["mode"] == "paper":
                        from . import promotion

                        promotion.record_heartbeat(self.db, strategy_id=dep["strategy_id"], deployment_id=deployment_id, errored=True)
                    self._alert("error", "error", f"Deployment {deployment_id} errored",
                                "Worker exited unexpectedly; the deployment is `errored` and needs attention.",
                                dedupe_key=f"errored-{deployment_id}")
                self._workers.pop(deployment_id, None)
                return
            except AppError:
                return  # state changed under us (stop/recovery) — nothing to do
            except Exception:
                logger.exception("deployment monitor error for %s", deployment_id)

    def _maybe_enforce_breakers(self) -> None:
        """Run `enforce_breakers` at most every `breaker_every_s`, once for the whole service (not per monitor)."""
        with self._lock:
            if time.monotonic() - self._last_breaker_check < self.breaker_every_s:
                return
            self._last_breaker_check = time.monotonic()
        try:
            self.enforce_breakers()
        except Exception:
            logger.exception("drawdown breaker check failed")

    def _maybe_check_edge(self) -> None:
        """M23.1: run the edge-decay monitor at most every `edge_every_s`, once for the whole service."""
        with self._lock:
            if time.monotonic() - self._last_edge_check < self.edge_every_s:
                return
            self._last_edge_check = time.monotonic()
        try:
            from ..config import Settings
            from . import edge_monitor

            ddir = getattr(self._factory, "data_dir", None) or Settings().data_dir
            edge_monitor.enforce(self, ddir, self._clock.now_utc())
        except Exception:
            logger.exception("edge-decay check failed")

    def enforce_breakers(self) -> list[str]:
        """M21 / QS-RISK-03 — a tripped account or sleeve breaker pauses new entries: every running live deployment in its
        scope is paused (resume goes through `start`, which refuses while the breaker is tripped) and one alert is
        queued per trip. Returns the ids paused by this call."""
        from . import drawdown_breaker

        items, newly = drawdown_breaker.evaluate_trips(self.db)
        for scope in newly:
            b = next(x for x in items if x["scope"] == scope)
            self._alert("kill_switch", "error", f"{b['label']} DRAWDOWN BREAKER TRIPPED",
                        f"{b['label']} drawdown {b['drawdown_pct']:.2f}% from peak ₹{b['peak_equity']} reached the "
                        f"{b['limit_pct']:.0f}% limit. Running deployments in this scope are paused; release on F5 RISK "
                        f"by typing {b['release_phrase']} with a reason.",
                        dedupe_key=f"breaker-{scope}-{b['tripped_at']}")
        if not any(b["tripped"] for b in items):
            return []
        with self.db.connection() as conn:
            running = conn.execute("SELECT * FROM deployments WHERE state = 'running' AND mode = 'live'").fetchall()
        paused: list[str] = []
        for row in running:
            dep = self._row(row)
            b = drawdown_breaker.blocked_scope(items, drawdown_breaker.sleeve_for_config(dep))
            if b is None:
                continue
            did = dep["deployment_id"]
            worker = self._workers.get(did)
            try:
                if worker is not None:
                    worker.pause()
                self._transition(did, ("running",), "pausing", action="breaker_tripped", actor="system",
                                 details={"scope": b["scope"], "drawdown_pct": b["drawdown_pct"]})
                self._transition(did, ("pausing",), "paused", action="paused", actor="system",
                                 error=f"{b['scope']} drawdown breaker tripped ({b['drawdown_pct']:.2f}% >= "
                                       f"{b['limit_pct']:.0f}%): release on F5 RISK, then resume")
                paused.append(did)
            except AppError:
                continue  # its state changed under us (stopped / paused meanwhile)
        return paused

    def _drain_logs(self, deployment_id: str, worker: Worker) -> None:
        drain = getattr(worker, "drain_logs", None)
        if drain is None:
            return
        lines = drain()
        if lines:
            with self.db.transaction() as conn:
                for level, message in lines:
                    self._log(conn, deployment_id, level, message)

    def _persist_snapshot(self, deployment_id: str, worker: Worker) -> None:
        """Persist + publish positions/P&L. Positions are state-based deltas (the full list), so a
        replayed or duplicated frame can never corrupt a client's view."""
        snap_fn = getattr(worker, "snapshot", None)
        if snap_fn is None:
            return
        snap = snap_fn() or {}
        if not snap:
            return
        now = _now()
        positions = snap.get("positions", [])
        pos_key = json.dumps(positions, sort_keys=True, default=str)
        pos_changed = self._last_positions.get(deployment_id) != pos_key
        with self.db.transaction() as conn:
            realized = _realized(conn, deployment_id)
            today_realized = _money(self._today_realized(conn, deployment_id))
            if pos_changed:
                conn.execute("DELETE FROM positions WHERE run_id = ?", (deployment_id,))
                for p in positions:
                    lg = p.get("leg_group_id")
                    if not lg:
                        row_lg = conn.execute(
                            "SELECT leg_group_id FROM orders WHERE run_id = ? AND symbol = ? AND leg_group_id IS NOT NULL ORDER BY created_at DESC LIMIT 1",
                            (deployment_id, p["symbol"]),
                        ).fetchone()
                        lg = row_lg["leg_group_id"] if row_lg else None
                    conn.execute(
                        "INSERT INTO positions (run_id, symbol, security_id, product, qty, avg_price, realized_pnl, opened_at, updated_at, ltp, ltp_ts, spot, leg_group_id) "
                        "VALUES (?, ?, ?, ?, ?, ?, '0', ?, ?, ?, ?, ?, ?)",
                        (deployment_id, p["symbol"], p.get("security_id", ""), p.get("product", ""), int(p["qty"]),
                         to_db(p["avg_price"]), p.get("opened_at"), now, to_db(p.get("ltp")), p.get("ltp_ts"), to_db(p.get("spot")), lg),
                    )
            pnl = (_money(realized), _money(snap.get("unrealized", 0)), _money(snap.get("equity", 0)))
            if time.monotonic() - self._last_pnl_row.get(deployment_id, -1e9) >= self._snapshot_every_s:
                self._last_pnl_row[deployment_id] = time.monotonic()
                conn.execute(
                    "INSERT OR REPLACE INTO deployment_pnl (deployment_id, ts, realized, unrealized, equity) VALUES (?, ?, ?, ?, ?)",
                    (deployment_id, now, *pnl),
                )
        # publish after commit so a client that reacts by reading the REST API sees the same data
        if pos_changed:
            self._last_positions[deployment_id] = pos_key
            self._emit("positions", deployment_id, {"positions": self.positions(deployment_id)})
        pnl_key = (*pnl, today_realized)
        if self._last_pnl.get(deployment_id) != pnl_key:
            self._last_pnl[deployment_id] = pnl_key
            self._emit("pnl", deployment_id, {"realized": pnl[0], "unrealized": pnl[1], "equity": pnl[2],
                                              "today_realized": today_realized, "ts": now})

    # ---- RT-01 snapshot providers ----------------------------------------------------

    def stream_snapshot(self, channel: str) -> dict[str, Any]:
        """State as-of-now for a channel (sent on connect / resume-too-old)."""
        if channel == "deployment":
            # Every streamed-state deployment is always included; the rest is the most recent page. `complete` is
            # False when older rows were left out, so the client keeps (and refetches) what it already has.
            items, more = self.list(limit=SNAPSHOT_RECENT)
            have = {d["deployment_id"] for d in items}
            marks = ",".join("?" for _ in STREAM_STATES)
            with self.db.connection() as conn:
                extra = [r["deployment_id"] for r in conn.execute(
                    f"SELECT deployment_id FROM deployments WHERE state IN ({marks})", STREAM_STATES) if r["deployment_id"] not in have]  # nosec B608 - placeholders / constant identifiers only
            items.extend(self.get(i) for i in extra)
            return {"items": items, "complete": not more}
        marks = ",".join("?" for _ in STREAM_STATES)
        with self.db.connection() as conn:
            ids = [r["deployment_id"] for r in conn.execute(
                f"SELECT deployment_id FROM deployments WHERE state IN ({marks})", STREAM_STATES)]  # nosec B608 - placeholders / constant identifiers only
        if channel == "positions":
            return {"by_deployment": {i: self.positions(i) for i in ids}}
        if channel == "pnl":
            return {"by_deployment": {i: {k: v for k, v in self.pnl(i).items() if k != "series"} for i in ids}}
        if channel == "orders":
            with self.db.connection() as conn:
                rows = conn.execute(
                    "SELECT order_uid, run_id, symbol, side, qty, filled_qty, state, reject_reason, updated_at "
                    "FROM orders ORDER BY created_at DESC, order_uid DESC LIMIT 50").fetchall()
            return {"items": [{"deployment_id": r["run_id"], "order_id": r["order_uid"], "symbol": r["symbol"],
                               "side": r["side"], "qty": r["qty"], "filled_qty": r["filled_qty"], "state": r["state"],
                               "reject_reason": r["reject_reason"], "updated_at": r["updated_at"]} for r in rows]}
        return {}

    # ---- kill switch (RSK-03/04) ------------------------------------------------

    def kill_switch_state(self) -> dict[str, Any]:
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM kill_switch_events ORDER BY event_id DESC LIMIT 1").fetchone()
        if row is None or row["action"] != "engage":
            return {"engaged": False, "since": None, "reason": None, "actor": None}
        return {"engaged": True, "since": row["ts_utc"], "reason": row["reason"], "actor": row["actor"]}

    def _kill_event(self, action: str, reason: str, actor: str, layer: int = 1) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO kill_switch_events (layer, action, reason, actor, ts_utc, deployment_id) VALUES (?, ?, ?, ?, ?, NULL)",
                (layer, action, reason, actor, _now()),
            )
            self._audit(conn, f"risk.kill_switch.{action}", "global", {"reason": reason, "layer": layer}, actor)

    def engage_kill_switch(
        self, reason: str, actor: str = "api", layers: tuple[int, ...] = (1,), confirm: str | None = None
    ) -> dict[str, Any]:
        """Layer 1: engine (pause everything, flatten intraday). Layer 2: direct broker API cancel + close-all.
        Layer 3: Dhan account kill switch (disables the account for the day). Layers 2/3 need confirm == "KILL"."""
        reason = (reason or "").strip()
        if not reason:
            raise AppError("reason is required", error_code="INVALID_PARAMS", http_status=400)
        layers = tuple(sorted(set(layers) | {1}))
        if not set(layers) <= {1, 2, 3}:
            raise AppError("layers must be a subset of 1, 2, 3", error_code="INVALID_PARAMS", http_status=400)
        if len(layers) > 1 and confirm != "KILL":
            raise AppError('layers 2/3 require confirm == "KILL"', error_code="INVALID_PARAMS", http_status=400)
        if not self.kill_switch_state()["engaged"]:
            self._kill_event("engage", reason, actor)
            self._alert("kill_switch", "error", "KILL SWITCH ENGAGED", f"Global kill switch engaged by {actor}: {reason}")
        with self._lock:
            workers = dict(self._workers)
        for dep_id, worker in workers.items():
            try:
                state = self.get(dep_id)["state"]
                if state == "running":
                    self._transition(dep_id, ("running",), "pausing", action="kill_switch", actor=actor, details={"reason": reason})
                kill = getattr(worker, "kill", None)
                (kill or worker.pause)()
                if state == "running":
                    self._transition(dep_id, ("pausing",), "paused", action="paused", actor=actor)
            except Exception as exc:
                logger.exception("kill switch failed on %s", dep_id)
                try:
                    self._transition(dep_id, ("running", "pausing", "paused"), "errored", action="kill_failed",
                                     actor="system", error=sanitize_text(str(exc)))
                except AppError:
                    pass
        self._engage_broker_layers(layers, reason, actor)
        return self.kill_switch_state()

    def _engage_broker_layers(self, layers: tuple[int, ...], reason: str, actor: str) -> None:
        if 2 not in layers and 3 not in layers:
            return
        from ..execution.killswitch import KillSwitchCoordinator
        from . import broker as broker_svc

        client = broker_svc.live_client()
        coord = KillSwitchCoordinator()
        if 2 in layers:
            res = coord.trigger_layer2(dhan_client=client, ack_timeout_s=0.0)
            self._kill_event("engage", f"layer 2: {reason}", actor, layer=2)
            with self.db.transaction() as conn:
                self._audit(conn, "risk.kill_switch.layer2", "dhan_account", res, actor)
        if 3 in layers:
            res = coord.trigger_layer3(client, confirmed=True, verify_flat=True)
            self._kill_event("engage", f"layer 3: {reason}", actor, layer=3)
            with self.db.transaction() as conn:
                self._audit(conn, "risk.kill_switch.layer3", "dhan_account", res, actor)

    def _live_context_active(self) -> bool:
        marks = ",".join("?" for _ in ACTIVE_STATES)
        with self.db.connection() as conn:
            live_active = conn.execute(
                f"SELECT COUNT(*) AS n FROM deployments WHERE mode='live' AND state IN ({marks})", ACTIVE_STATES  # nosec B608 - placeholders / constant identifiers only
            ).fetchone()["n"]
            broker_layers = conn.execute(
                "SELECT COUNT(*) AS n FROM kill_switch_events WHERE layer > 1 AND action='engage' AND event_id > "
                "COALESCE((SELECT MAX(event_id) FROM kill_switch_events WHERE action='release'), 0)"
            ).fetchone()["n"]
        return bool(live_active or broker_layers)

    def release_kill_switch(self, reason: str, actor: str = "api", confirm: str | None = None) -> dict[str, Any]:
        reason = (reason or "").strip()
        if not reason:
            raise AppError("reason is required", error_code="INVALID_PARAMS", http_status=400)
        if self.kill_switch_state()["engaged"] and self._live_context_active():
            # live: never release blind — typed confirmation + a fresh broker reconciliation must be clean
            if confirm != "RELEASE":
                raise AppError('releasing with live exposure requires confirm == "RELEASE"', error_code="INVALID_PARAMS", http_status=400)
            from . import broker as broker_svc
            from . import reconciliation

            client = broker_svc.live_client()
            try:
                reconciliation.reconcile(self.db, client.positions(), client.order_list())
            except Exception as exc:
                raise AppError(f"cannot release: broker re-check failed: {sanitize_text(str(exc))}",
                               error_code="PRECONDITION_FAILED", http_status=412) from exc
            ok, why = reconciliation.is_clear(self.db)
            if not ok:
                raise AppError(f"cannot release: {why}", error_code="PRECONDITION_FAILED", http_status=412)
            with self.db.connection() as conn:
                l3 = conn.execute(
                    "SELECT COUNT(*) AS n FROM kill_switch_events WHERE layer = 3 AND action='engage' AND event_id > "
                    "COALESCE((SELECT MAX(event_id) FROM kill_switch_events WHERE action='release'), 0)"
                ).fetchone()["n"]
            if l3:
                client.set_kill_switch("DEACTIVATE")
        if self.kill_switch_state()["engaged"]:
            self._kill_event("release", reason, actor)
        with self._lock:
            workers = list(self._workers.values())
        for worker in workers:
            fn = getattr(worker, "release_kill", None)
            if fn is not None:
                try:
                    fn()
                except Exception:
                    logger.exception("release_kill failed")
        return self.kill_switch_state()

    # ---- global limits (RSK-01/02) ----------------------------------------------

    _LIMIT_FIELDS = ("max_daily_loss", "max_open_positions", "max_orders_per_day", "max_position_value",
                     "max_total_capital", "max_symbol_concentration_pct")

    def get_limits(self) -> dict[str, Any]:
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM risk_limits WHERE scope='global' AND scope_id=''").fetchone()
            active = conn.execute(
                f"SELECT COUNT(*) AS n FROM deployments WHERE state IN ({','.join('?' for _ in ACTIVE_STATES)})", ACTIVE_STATES  # nosec B608 - placeholders / constant identifiers only
            ).fetchone()["n"]
            committed = self._committed_capital(conn)
        limits = {k: (str(row[k]) if row is not None and row[k] is not None else None) for k in self._LIMIT_FIELDS}
        return {
            "limits": limits,
            "updated_at": row["updated_at"] if row else None,
            "usage": {"active_deployments": int(active), "committed_capital": _money(committed, 0)},
            "kill_switch": self.kill_switch_state(),
        }

    def put_limits(self, body: dict[str, Any], actor: str = "api") -> dict[str, Any]:
        unknown = sorted(set(body) - set(self._LIMIT_FIELDS))
        if unknown:
            raise AppError(f"Unknown limit {unknown[0]!r}", error_code="INVALID_PARAMS", http_status=400)
        cur = self.get_limits()["limits"]
        new = dict(cur)
        for k, v in body.items():
            if v is None:
                new[k] = None
                continue
            try:
                num = Decimal(str(v))
            except InvalidOperation as exc:
                raise AppError(f"{k} must be numeric", error_code="INVALID_PARAMS", http_status=400) from exc
            if k in ("max_total_capital", "max_symbol_concentration_pct") and num <= 0:
                raise AppError(f"{k} must be > 0 (clear it to remove the cap)", error_code="INVALID_PARAMS", http_status=400)
            if k == "max_symbol_concentration_pct" and num > 100:
                raise AppError("max_symbol_concentration_pct must be at most 100", error_code="INVALID_PARAMS", http_status=400)
            if num < 0 or (k in ("max_open_positions", "max_orders_per_day") and num != num.to_integral_value()):
                raise AppError(f"{k} must be a non-negative {'integer' if 'max_o' in k else 'number'}",
                               error_code="INVALID_PARAMS", http_status=400)
            new[k] = str(int(num)) if k in ("max_open_positions", "max_orders_per_day") else str(num)
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO risk_limits (scope, scope_id, max_daily_loss, max_open_positions, max_orders_per_day, "
                "max_position_value, max_total_capital, max_symbol_concentration_pct, updated_at, updated_by) "
                "VALUES ('global', '', ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(scope, scope_id) DO UPDATE SET max_daily_loss=excluded.max_daily_loss, "
                "max_open_positions=excluded.max_open_positions, max_orders_per_day=excluded.max_orders_per_day, "
                "max_position_value=excluded.max_position_value, max_total_capital=excluded.max_total_capital, "
                "max_symbol_concentration_pct=excluded.max_symbol_concentration_pct, "
                "updated_at=excluded.updated_at, updated_by=excluded.updated_by",
                (new["max_daily_loss"], new["max_open_positions"], new["max_orders_per_day"], new["max_position_value"],
                 new["max_total_capital"], new["max_symbol_concentration_pct"], _now(), actor),
            )
            self._audit(conn, "risk.limits.update", "global", {"before": cur, "after": new}, actor)
        return self.get_limits()

    @staticmethod
    def _committed_capital(conn: sqlite3.Connection, exclude: str | None = None) -> Decimal:
        rows = conn.execute(
            f"SELECT deployment_id, capital FROM deployments WHERE state IN ({','.join('?' for _ in ACTIVE_STATES)})", ACTIVE_STATES  # nosec B608 - placeholders / constant identifiers only
        ).fetchall()
        return sum((Decimal(str(r["capital"])) for r in rows if r["deployment_id"] != exclude), Decimal(0))

    def _portfolio_limits(self) -> dict[str, float]:
        """Cross-deployment caps a worker's RiskManager enforces through the DB (execution/portfolio_guard.py)."""
        pct = self.get_limits()["limits"]["max_symbol_concentration_pct"]
        return {"max_symbol_concentration_pct": float(pct)} if pct is not None else {}

    def _global_risk(self) -> dict[str, float]:
        lim = self.get_limits()["limits"]
        out: dict[str, float] = {}
        if lim["max_daily_loss"] is not None:
            out["max_loss_per_day_inr"] = float(lim["max_daily_loss"])
        if lim["max_open_positions"] is not None:
            out["max_positions"] = int(lim["max_open_positions"])
        if lim["max_orders_per_day"] is not None:
            out["max_orders_per_day"] = int(lim["max_orders_per_day"])
        if lim["max_position_value"] is not None:
            out["phase1_live_max_eq_notional"] = float(lim["max_position_value"])
        return out

    # ---- DEP-07 pre-flight ---------------------------------------------------------

    def preflight(self, deployment_id: str) -> dict[str, Any]:
        dep = self.get(deployment_id)
        checks: list[dict[str, Any]] = []
        try:
            worker = self._factory({**dep, "global_risk": self._global_risk(), "portfolio_limits": self._portfolio_limits()})
            checks.extend(dict(c, blocking=c.get("blocking", True)) for c in worker.preflight())
        except Exception as exc:  # noqa: BLE001
            checks.append({"id": "worker", "passed": False, "blocking": True, "detail": sanitize_text(str(exc))})
        if dep["mode"] == "live":
            from . import live

            checks.extend(live.live_checks(self.db, dep, kill_state=self.kill_switch_state(), global_limits=self.get_limits()))
            return {"deployment_id": deployment_id, "ready": all(c["passed"] for c in checks if c["blocking"]), "checks": checks}
        ks = self.kill_switch_state()
        checks.append({"id": "kill_switch", "passed": not ks["engaged"], "blocking": True,
                       "detail": "released" if not ks["engaged"] else f"engaged: {ks['reason']}"})
        checks.append({"id": "mode", "passed": True, "blocking": True, "detail": "paper (simulated fills)"})
        from ..data.calendar import NSECalendar  # lazy: calendar import is heavy

        try:
            import pandas as pd

            now = pd.Timestamp.now(tz="Asia/Kolkata")
            open_now = NSECalendar().is_trading_day(now.date()) and (9, 15) <= (now.hour, now.minute) < (15, 30)
        except Exception:  # noqa: BLE001
            open_now = False
        checks.append({"id": "market_open", "passed": bool(open_now), "blocking": False,
                       "detail": "market open" if open_now else "market closed (paper loop idles until open)"})
        return {
            "deployment_id": deployment_id,
            "ready": all(c["passed"] for c in checks if c["blocking"]),
            "checks": checks,
        }

    # ---- DEP-08..11 reads ------------------------------------------------------------

    def orders(self, deployment_id: str, limit: int = 50, after: tuple[str, str] | None = None) -> tuple[list[dict[str, Any]], bool]:
        self.get(deployment_id)
        where, args = ["run_id = ?"], [deployment_id]
        if after:
            where.append("(created_at < ? OR (created_at = ? AND order_uid < ?))")
            args += [after[0], after[0], after[1]]
        with self.db.connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM orders WHERE {' AND '.join(where)} ORDER BY created_at DESC, order_uid DESC LIMIT ?",  # nosec B608 - placeholders / constant identifiers only
                [*args, limit + 1],
            ).fetchall()
            out = []
            for r in rows[:limit]:
                fills = conn.execute(
                    "SELECT price, qty, costs_json, ts_utc FROM fills WHERE order_uid = ? ORDER BY ts_utc", (r["order_uid"],)
                ).fetchall()
                fill_rows = []
                for f in fills:
                    costs, slip = split_fill_costs(f["price"], r["side"], f["costs_json"])
                    fill_rows.append({"price": _money(f["price"], 4), "qty": f["qty"], "ts": f["ts_utc"], "costs": costs, **slip})
                out.append(
                    {
                        "order_id": r["order_uid"], "broker_order_id": r["broker_order_id"], "symbol": r["symbol"],
                        "side": r["side"], "order_type": r["order_type"], "qty": r["qty"], "filled_qty": r["filled_qty"],
                        "state": r["state"], "reject_reason": r["reject_reason"], "leg_group_id": r["leg_group_id"],
                        "created_at": r["created_at"], "updated_at": r["updated_at"],
                        "fills": fill_rows,
                    }
                )
        return out, len(rows) > limit

    def positions(self, deployment_id: str) -> list[dict[str, Any]]:
        self.get(deployment_id)
        with self.db.connection() as conn:
            rows = conn.execute("SELECT * FROM positions WHERE run_id = ? ORDER BY symbol", (deployment_id,)).fetchall()
        out = []
        for r in rows:
            qty = int(r["qty"])
            avg = from_db(r["avg_price"])
            ltp = from_db(r["ltp"])
            spot = from_db(r["spot"])
            unreal = (ltp - avg) * qty if ltp is not None else None
            notional = abs(qty) * spot if spot is not None else abs(qty) * (ltp if ltp is not None else avg)
            out.append({
                "symbol": r["symbol"], "security_id": r["security_id"], "product": r["product"], "qty": qty,
                "avg_price": _money(avg, 4), "opened_at": r["opened_at"], "updated_at": r["updated_at"],
                "ltp": _money(ltp, 4) if ltp is not None else None,
                "ltp_ts": r["ltp_ts"],
                "unrealized": _money(unreal) if unreal is not None else None,
                "notional": _money(notional),
                "leg_group_id": r["leg_group_id"],
            })
        return out

    def structures(self, deployment_id: str) -> list[dict[str, Any]]:
        from .structures import build_structures

        dep = self.get(deployment_id)
        with self.db.connection() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM positions WHERE run_id = ? ORDER BY symbol", (deployment_id,)).fetchall()]
        raw_cap = (dep.get("risk") or {}).get("max_loss_per_structure_inr")
        cap = Decimal(str(raw_cap)) if raw_cap not in (None, "") and Decimal(str(raw_cap)) > 0 else None
        out = build_structures(rows, self._clock.today_ist())
        for s in out:
            s["max_loss_cap"] = _money(cap) if cap is not None else None
            # unbounded max loss is over any cap; null when no cap is configured
            s["over_cap"] = None if cap is None else (s["max_loss"] is None or Decimal(s["max_loss"]) > cap)
        return out

    def flatten_structure(self, deployment_id: str, group_id: str, actor: str = "api") -> dict[str, Any]:
        """PAR-6 — close every leg of a leg group through the worker (risk gate, journal, costs like any order).

        Short legs are bought back before long hedges are sold, and if a short leg cannot be closed the hedges are
        left on: the structure never passes through a naked-short state on the way out."""
        self.get(deployment_id)
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT symbol, qty FROM positions WHERE run_id = ? AND leg_group_id = ? AND qty != 0",
                (deployment_id, group_id),
            ).fetchall()
        if not rows:
            raise AppError(f"structure {group_id} has no open legs", error_code="NOT_FOUND", http_status=404)
        worker = self._workers.get(deployment_id)
        fn = getattr(worker, "flatten", None)
        if fn is None:
            raise AppError(f"deployment {deployment_id!r} is not running", error_code="CONFLICT", http_status=409)
        legs = sorted(((r["symbol"], int(r["qty"])) for r in rows), key=lambda x: (x[1] > 0, x[0]))
        results: list[dict[str, Any]] = []
        short_failed = False
        for symbol, qty in legs:
            if short_failed and qty > 0:
                results.append({"symbol": symbol, "ok": False, "message": "kept: a short leg could not be closed"})
                continue
            try:
                res = fn(symbol)
            except Exception as exc:  # noqa: BLE001 — report per leg, decide on the rest below
                res = {"symbol": symbol, "ok": False, "message": sanitize_text(str(exc))}
            results.append(res)
            if qty < 0 and not res.get("ok"):
                short_failed = True
        with self.db.transaction() as conn:
            self._audit(conn, "structure.flatten", f"{deployment_id}:{group_id}", {"results": results}, actor)
        if not all(r.get("ok") for r in results):
            raise AppError("some legs could not be flattened", error_code="UPSTREAM_ERROR", http_status=502, details={"results": results})
        return {"group_id": group_id, "symbols": [s for s, _ in legs], "results": results}

    def pnl(self, deployment_id: str, since: str | None = None, series: bool = True) -> dict[str, Any]:
        self.get(deployment_id)
        with self.db.connection() as conn:
            if series:
                rows = conn.execute(
                    "SELECT ts, realized, unrealized, equity FROM deployment_pnl WHERE deployment_id = ? "  # nosec B608 - placeholders / constant identifiers only
                    + ("AND ts > ? " if since else "") + "ORDER BY ts",
                    [deployment_id, since] if since else [deployment_id],
                ).fetchall()
                series_out = [dict(r) for r in rows]
                last = series_out[-1] if series_out else None
            else:
                last_row = conn.execute(
                    "SELECT ts, realized, unrealized, equity FROM deployment_pnl WHERE deployment_id = ? ORDER BY ts DESC LIMIT 1",
                    (deployment_id,),
                ).fetchone()
                series_out = []
                last = dict(last_row) if last_row else None
            realized = _realized(conn, deployment_id)
            today_realized = self._today_realized(conn, deployment_id)
        return {
            "deployment_id": deployment_id,
            "realized": _money(realized),
            "unrealized": last["unrealized"] if last else "0.00",
            "equity": last["equity"] if last else None,
            "today_realized": _money(today_realized),
            "trading_day": self._clock.today_ist().isoformat(),
            "series": series_out,
        }

    def _today_realized(self, conn: sqlite3.Connection, deployment_id: str) -> Decimal:
        """Σ net P&L of the deployment's trades closed on today's IST trading day (same day the engine rolls on)."""
        today = self._clock.today_ist()
        # Narrow in SQL by a UTC-date window wide enough for any IST/UTC offset, then decide the day in Python.
        floor = (today - timedelta(days=1)).isoformat()
        total = Decimal(0)
        for r in conn.execute(
            "SELECT exit_ts, net_pnl FROM trades WHERE run_id = ? AND substr(exit_ts, 1, 10) >= ?", (deployment_id, floor)
        ):
            if _ist_day(r["exit_ts"]) == today:
                total += from_db(r["net_pnl"]) or Decimal(0)
        return total

    def daily_risk(self) -> dict[str, Any]:
        """Today's P&L per streamed-state deployment and the worst single loss.

        The engine enforces `max_daily_loss`, `max_positions`, and `max_orders_per_day` inside each deployment's
        own RiskManager, so the comparable figure is the worst single deployment, not a sum across deployments.
        """
        from .orders import _ist_bounds

        today_str = self._clock.today_ist().isoformat()
        lo_utc, hi_utc = _ist_bounds(today_str, today_str)
        marks = ",".join("?" for _ in STREAM_STATES)
        with self.db.connection() as conn:
            rows = conn.execute(
                f"SELECT deployment_id, mode, state FROM deployments WHERE state IN ({marks}) ORDER BY deployment_id", STREAM_STATES  # nosec B608 - placeholders / constant identifiers only
            ).fetchall()
            out: list[dict[str, Any]] = []
            worst_pos = 0
            worst_ord = 0
            for r in rows:
                did = r["deployment_id"]
                today_real = self._today_realized(conn, did)
                last = conn.execute(
                    "SELECT unrealized FROM deployment_pnl WHERE deployment_id = ? ORDER BY ts DESC LIMIT 1", (did,)
                ).fetchone()
                unreal = Decimal(str(last["unrealized"])) if last else Decimal(0)
                n_pos = int(conn.execute("SELECT COUNT(*) FROM positions WHERE run_id = ?", (did,)).fetchone()[0])
                n_ord = int(conn.execute(
                    "SELECT COUNT(*) FROM orders WHERE run_id = ? AND state != 'rejected' AND created_at >= ? AND created_at < ?",
                    (did, lo_utc, hi_utc),
                ).fetchone()[0])
                worst_pos = max(worst_pos, n_pos)
                worst_ord = max(worst_ord, n_ord)
                out.append({"deployment_id": did, "mode": r["mode"], "state": r["state"],
                            "today_realized": _money(today_real), "today_unrealized": _money(unreal),
                            "today_total": _money(today_real + unreal),
                            "open_positions": n_pos, "orders_today": n_ord})
        worst, worst_id = Decimal(0), None
        for d in out:
            loss = -Decimal(d["today_total"])
            if loss > worst:
                worst, worst_id = loss, d["deployment_id"]
        return {"trading_day": today_str, "worst_loss": _money(worst),
                "worst_deployment_id": worst_id,
                "worst_positions": worst_pos, "worst_orders_today": worst_ord,
                "deployments": out}

    def logs(self, deployment_id: str, level: str | None = None, limit: int = 100, after_id: int | None = None) -> tuple[list[dict[str, Any]], bool]:
        self.get(deployment_id)
        where, args = ["deployment_id = ?"], [deployment_id]
        if level:
            where.append("level = ?")
            args.append(level.upper())
        if after_id:
            where.append("id < ?")
            args.append(after_id)
        with self.db.connection() as conn:
            rows = conn.execute(
                f"SELECT id, ts, level, message FROM deployment_logs WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?",  # nosec B608 - placeholders / constant identifiers only
                [*args, limit + 1],
            ).fetchall()
        return [dict(r) for r in rows[:limit]], len(rows) > limit

    # ---- ORD-03 / ORD-04 operator actions --------------------------------------------

    def cancel_order(self, order_id: str, actor: str = "api") -> dict[str, Any]:
        from .orders import TERMINAL, get_order

        order = get_order(self.db, order_id)
        if order["state"] in TERMINAL:
            raise AppError(f"order is already {order['state']}", error_code="CONFLICT", http_status=409)
        worker = self._workers.get(order["deployment_id"])
        cancel = getattr(worker, "cancel_order", None)
        if worker is None or cancel is None:
            raise AppError("the deployment that owns this order is not running", error_code="CONFLICT", http_status=409)
        try:
            ok = bool(cancel(order["broker_order_id"] or ""))
        except Exception as exc:
            raise AppError(f"broker cancel failed: {sanitize_text(str(exc))}", error_code="UPSTREAM_ERROR", http_status=502) from exc
        if not ok:
            raise AppError("the venue did not accept the cancel (order may have just filled)", error_code="CONFLICT", http_status=409)
        now = _now()
        with self.db.transaction() as conn:
            conn.execute("UPDATE orders SET state='cancelled', updated_at=? WHERE order_uid=?", (now, order_id))
            conn.execute(
                "INSERT INTO order_transitions (order_uid, from_state, to_state, reason, ts_utc) VALUES (?, ?, 'cancelled', ?, ?)",
                (order_id, order["state"], f"cancelled by {actor}", now),
            )
            self._audit(conn, "order.cancel", order_id, {"deployment_id": order["deployment_id"]}, actor)
        out = get_order(self.db, order_id)
        self._emit("orders", order["deployment_id"], {"order": {k: out[k] for k in ("order_id", "symbol", "side", "qty", "filled_qty", "state", "reject_reason", "updated_at")}})
        return out

    def flatten_plan(self, position_ids: Any, confirm: Any) -> list[tuple[str, str]]:
        """Validate ORD-04 input and return [(deployment_id, symbol)]; raises 400/409 before any job is queued."""
        if not isinstance(position_ids, list) or not position_ids or not all(isinstance(p, str) and ":" in p for p in position_ids):
            raise AppError("position_ids must be a non-empty list of '<deployment_id>:<symbol>'", error_code="INVALID_PARAMS", http_status=400)
        plan: list[tuple[str, str]] = []
        for pid in position_ids:
            dep_id, symbol = pid.split(":", 1)
            with self.db.connection() as conn:
                row = conn.execute("SELECT qty FROM positions WHERE run_id = ? AND symbol = ?", (dep_id, symbol)).fetchone()
            if row is None or int(row["qty"]) == 0:
                raise AppError(f"no open position {pid!r}", error_code="INVALID_PARAMS", http_status=400)
            if dep_id not in self._workers:
                raise AppError(f"deployment {dep_id!r} is not running", error_code="CONFLICT", http_status=409)
            plan.append((dep_id, symbol))
        want = plan[0][1] if len(plan) == 1 else "ALL"
        if str(confirm) != want:
            raise AppError(f"confirm must be {want!r}", error_code="INVALID_PARAMS", http_status=400)
        return plan

    def flatten_positions(self, plan: list[tuple[str, str]], actor: str = "api") -> dict[str, Any]:
        results = []
        for dep_id, symbol in plan:
            worker = self._workers.get(dep_id)
            fn = getattr(worker, "flatten", None)
            if fn is None:
                results.append({"deployment_id": dep_id, "symbol": symbol, "ok": False, "message": "worker cannot flatten"})
                continue
            try:
                res = fn(symbol)
            except Exception as exc:  # noqa: BLE001 — one failure must not skip the other positions
                res = {"symbol": symbol, "ok": False, "message": sanitize_text(str(exc))}
            results.append({"deployment_id": dep_id, **res})
            with self.db.transaction() as conn:
                self._audit(conn, "position.flatten", f"{dep_id}:{symbol}", res, actor)
        if not all(r.get("ok") for r in results):
            raise AppError("some positions could not be flattened", error_code="UPSTREAM_ERROR", http_status=502, details={"results": results})
        return {"results": results}

    # ---- RSK-05 ---------------------------------------------------------------------------

    def risk_events(self, type_: str | None = None, limit: int = 50, after: tuple[str, str] | None = None) -> tuple[list[dict[str, Any]], bool]:
        events: list[dict[str, Any]] = []
        with self.db.connection() as conn:
            if type_ in (None, "kill_switch"):
                for r in conn.execute("SELECT * FROM kill_switch_events ORDER BY event_id DESC LIMIT ?", (limit + 50,)):
                    events.append({"event_id": f"ks-{r['event_id']:012d}", "type": "kill_switch", "ts": r["ts_utc"],
                                   "action": r["action"], "reason": r["reason"], "actor": r["actor"],
                                   "deployment_id": r["deployment_id"]})
            if type_ in (None, "risk_reject", "limit_breach"):
                for r in conn.execute(
                    "SELECT order_uid, run_id, symbol, reject_reason, created_at FROM orders "
                    "WHERE state = 'rejected' AND reject_reason IS NOT NULL ORDER BY created_at DESC LIMIT ?", (limit + 50,)
                ):
                    kind = "limit_breach" if str(r["reject_reason"]).lower().startswith(_BREACH_PREFIXES) else "risk_reject"
                    if type_ not in (None, kind):
                        continue
                    events.append({"event_id": f"rj-{r['order_uid']}", "type": kind, "ts": r["created_at"],
                                   "action": "breach" if kind == "limit_breach" else "reject", "reason": r["reject_reason"],
                                   "actor": "risk", "deployment_id": r["run_id"], "symbol": r["symbol"]})
        events.sort(key=lambda e: (e["ts"], e["event_id"]), reverse=True)
        if after:
            events = [e for e in events if (e["ts"], e["event_id"]) < after]
        return events[:limit], len(events) > limit

    # ---- recovery / shutdown --------------------------------------------------

    def recover_on_boot(self) -> int:
        """No worker survives a restart: active rows become `stopped` (interrupted)."""
        marks = ",".join("?" for _ in ACTIVE_STATES)
        with self.db.transaction() as conn:
            rows = conn.execute(f"SELECT deployment_id FROM deployments WHERE state IN ({marks})", ACTIVE_STATES).fetchall()  # nosec B608 - placeholders / constant identifiers only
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
                        f"UPDATE deployments SET state='stopped', error='interrupted by shutdown', stopped_at=?, updated_at=? "  # nosec B608 - placeholders / constant identifiers only
                        f"WHERE deployment_id=? AND state IN ({marks})",
                        [_now(), _now(), dep_id, *ACTIVE_STATES],
                    )
            except Exception:
                logger.exception("could not mark %s stopped on shutdown", dep_id)
        for mon in list(self._monitors.values()):
            mon.join(timeout=2)
