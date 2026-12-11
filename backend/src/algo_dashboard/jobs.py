"""Async background job runner for data ingestion and system jobs."""

from __future__ import annotations

import calendar
import json
import logging
import sqlite3
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from .clock import RealClock, ist_now, utc_iso
from .config import Settings
from .data.dhan_client import DhanAuthError, DhanClient
from .data.instruments import InstrumentMaster
from .data.store import BarStore
from .data.ws_feed import TELEMETRY_BUS
from .errors import AppError, classify_exception, report_critical_error
from .logging_setup import log_context

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return utc_iso()

# Cooperative cancellation: JobRunner binds the current job's event here so
# long-running job functions can poll `cancel_requested()` between chunks.
_CANCEL_EVENT: ContextVar[threading.Event | None] = ContextVar("job_cancel_event", default=None)


class JobCancelled(Exception):
    """Raised inside a job function when a cancel has been requested."""


def cancel_requested() -> bool:
    ev = _CANCEL_EVENT.get()
    return bool(ev is not None and ev.is_set())


def check_cancelled() -> None:
    if cancel_requested():
        raise JobCancelled()


@dataclass
class JobRecord:
    job_id: str
    kind: str
    status: str = "queued"  # queued | running | completed | failed | cancelled
    progress: int = 0
    params: dict[str, Any] | None = None
    ingest_fingerprint: str | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    created_at: str = field(default_factory=_utc_now_iso)
    finished_at: str | None = None
    logs: list[str] = field(default_factory=list)
    result: dict[str, Any] | None = None
    error: str | None = None
    error_code: str | None = None
    dedupe_key: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "kind": self.kind,
            "status": self.status,
            "progress": self.progress,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "logs": list(self.logs[-100:]),
            "result": self.result,
            "error": self.error,
            "error_code": self.error_code,
            "cancel_requested": self.cancel_event.is_set(),
        }


_RANGE_PRESET_MONTHS: dict[str, int] = {
    "1m": 1,
    "3m": 3,
    "6m": 6,
    "1y": 12,
    "5y": 60,
    "10y": 120,
}


def _shift_months(anchor: date, months_back: int) -> date:
    """Subtract `months_back` calendar months with month-end / leap-day clamping."""
    total_months = anchor.year * 12 + (anchor.month - 1) - months_back
    target_year, target_month_zero = divmod(total_months, 12)
    target_month = target_month_zero + 1
    last_day = calendar.monthrange(target_year, target_month)[1]
    return date(target_year, target_month, min(anchor.day, last_day))


def _resolve_date_range(
    params: dict[str, Any],
    *,
    default_days: int | None = None,
    max_years: int | None = None,
) -> tuple[str | None, str | None, str | None]:
    """Resolve `(from_date, to_date, warning)` from `from_date`/`to_date`/`range` params."""
    raw_from = params.get("from_date")
    raw_to = params.get("to_date")
    raw_range = str(params.get("range") or "").strip().lower()

    to_d_obj: date | None = None
    if raw_to is not None and str(raw_to).strip():
        to_d_obj = date.fromisoformat(str(raw_to).strip()[:10])
    elif default_days is not None or raw_range:
        to_d_obj = RealClock().today_ist()

    from_d_obj: date | None = None
    if raw_from is not None and str(raw_from).strip():
        from_d_obj = date.fromisoformat(str(raw_from).strip()[:10])
    elif raw_range:
        if raw_range == "all":
            from_d_obj = None
        elif raw_range == "7d":
            anchor = to_d_obj or RealClock().today_ist()
            from_d_obj = anchor - timedelta(days=7)
        elif raw_range in _RANGE_PRESET_MONTHS:
            anchor = to_d_obj or RealClock().today_ist()
            from_d_obj = _shift_months(anchor, _RANGE_PRESET_MONTHS[raw_range])
        else:
            raise ValueError(f"Unsupported range preset '{raw_range}' (expected 7d, 1m, 3m, 6m, 1y, 5y, 10y, or all)")
    elif default_days is not None:
        anchor = to_d_obj or RealClock().today_ist()
        from_d_obj = anchor - timedelta(days=default_days)

    if from_d_obj and to_d_obj and from_d_obj > to_d_obj:
        raise ValueError(f"from_date ({from_d_obj.isoformat()}) must be <= to_date ({to_d_obj.isoformat()})")

    warning: str | None = None
    if max_years is not None and from_d_obj is not None:
        min_allowed = _shift_months(RealClock().today_ist(), max_years * 12)
        if from_d_obj < min_allowed:
            warning = (
                f"Requested from_date {from_d_obj.isoformat()} exceeds {max_years}Y intraday limit; "
                f"clamped to {min_allowed.isoformat()}."
            )
            from_d_obj = min_allowed
            if to_d_obj is not None and from_d_obj > to_d_obj:
                raise ValueError(
                    f"to_date ({to_d_obj.isoformat()}) is older than {max_years}Y intraday limit ({min_allowed.isoformat()})"
                )

    return (
        from_d_obj.isoformat() if from_d_obj else None,
        to_d_obj.isoformat() if to_d_obj else None,
        warning,
    )


class JobRunner:
    """Thread-pool job executor with live status & TelemetryBus updates.

    When ``db_factory`` is provided every state transition is persisted to the
    ``jobs`` table (crash recovery + cross-restart duplicate detection).
    """

    def __init__(self, max_workers: int = 2, db_factory=None) -> None:
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="algod-job")
        self._jobs: dict[str, JobRecord] = {}
        self._lock = threading.Lock()
        self._db_factory = db_factory

    # ---- persistence -----------------------------------------------------

    def _persist(self, rec: JobRecord) -> None:
        if self._db_factory is None:
            return
        try:
            db = self._db_factory()
            with db.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO jobs
                        (job_id, job_type, status, progress_pct, params_json,
                         result_json, error, created_at, updated_at, dedupe_key, ingest_fingerprint)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(job_id) DO UPDATE SET
                        status = excluded.status,
                        progress_pct = excluded.progress_pct,
                        result_json = excluded.result_json,
                        error = excluded.error,
                        updated_at = excluded.updated_at
                    """,
                    (
                        rec.job_id,
                        rec.kind,
                        rec.status,
                        float(rec.progress),
                        json.dumps(rec.params or {}),
                        json.dumps(rec.result) if rec.result is not None else None,
                        rec.error,
                        rec.created_at,
                        _utc_now_iso(),
                        rec.dedupe_key,
                        rec.ingest_fingerprint,
                    ),
                )
        except Exception:
            logger.debug("failed to persist job %s", rec.job_id, exc_info=True)

    def get_record(self, job_id: str) -> JobRecord | None:
        with self._lock:
            return self._jobs.get(job_id)

    def request_cancel(self, job_id: str) -> dict[str, Any] | None:
        """Request cooperative cancellation. Returns the job dict or None."""
        with self._lock:
            rec = self._jobs.get(job_id)
            if rec is None:
                return None
            if rec.status in ("completed", "failed", "cancelled"):
                return rec.to_dict()
            rec.cancel_event.set()
            if rec.status == "queued":
                # _run() checks the event before flipping to running; flip now
                # so the API can report cancelled immediately.
                rec.status = "cancelled"
                rec.finished_at = _utc_now_iso()
                payload = rec.to_dict()
            else:
                payload = rec.to_dict()
        self._persist(rec)
        TELEMETRY_BUS.emit("job", payload, worker=f"job:{rec.kind}")
        return payload

    @staticmethod
    def recover_stale_jobs(db) -> int:
        """Mark jobs left `queued/running` by a crash as failed (boot recovery). `command` jobs (M33.3) run in their own
        process and outlive the server: `CommandRunner.reattach` handles those."""
        with db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE jobs
                   SET status = 'failed',
                       error = 'interrupted by restart',
                       updated_at = ?
                 WHERE status IN ('queued', 'running') AND job_type != 'command'
                """,
                (_utc_now_iso(),),
            )
            return cur.rowcount

    # ---- external jobs (M33.3: an `algod` process the server started or re-attached to) -----------------------

    MAX_LOG_LINES = 500

    def track(self, kind: str, params: dict[str, Any], *, job_id: str | None = None, created_at: str | None = None,
              status: str = "running") -> JobRecord:
        """Register a job whose work happens outside the pool (another process); the caller drives its log and end."""
        rec = JobRecord(job_id=job_id or uuid.uuid4().hex[:10], kind=kind, status=status, params=params)
        if created_at:
            rec.created_at = created_at
        with self._lock:
            self._jobs[rec.job_id] = rec
            payload = rec.to_dict()
        self._persist(rec)
        TELEMETRY_BUS.emit("job", payload, worker=f"job:{kind}")
        return rec

    def append_log(self, rec: JobRecord, lines: list[str], progress: int | None = None) -> None:
        if not lines and progress is None:
            return
        stamp = ist_now().strftime("%H:%M:%S")
        with self._lock:
            rec.logs.extend(f"[{stamp}] {line}" for line in lines)
            del rec.logs[: max(0, len(rec.logs) - self.MAX_LOG_LINES)]
            if progress is not None:
                rec.progress = progress
            payload = rec.to_dict()
        TELEMETRY_BUS.emit("job", payload, worker=f"job:{rec.kind}")

    def finish(self, rec: JobRecord, status: str, *, result: dict[str, Any] | None = None,
               error: str | None = None) -> None:
        with self._lock:
            rec.status = status
            rec.result = result
            rec.error = error
            rec.finished_at = _utc_now_iso()
            if status == "completed":
                rec.progress = 100
            payload = rec.to_dict()
        self._persist(rec)
        TELEMETRY_BUS.emit("job", payload, worker=f"job:{rec.kind}")

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._jobs.get(job_id)
            return rec.to_dict() if rec else None

    def list_jobs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            items = sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)
            return [j.to_dict() for j in items[:limit]]

    def submit(
        self,
        kind: str,
        fn,
        *args,
        dedupe_key: str | None = None,
        params: dict[str, Any] | None = None,
        ingest_fingerprint: str | None = None,
        **kwargs,
    ) -> dict[str, Any]:
        with self._lock:
            if dedupe_key:
                for existing in self._jobs.values():
                    if existing.dedupe_key == dedupe_key and existing.status in ("queued", "running"):
                        return existing.to_dict()
            job_id = uuid.uuid4().hex[:10]
            rec = JobRecord(
                job_id=job_id,
                kind=kind,
                dedupe_key=dedupe_key,
                params=params,
                ingest_fingerprint=ingest_fingerprint,
            )
            if len(self._jobs) >= 100:
                finished = sorted(
                    (j for j in self._jobs.values() if j.status in ("completed", "failed", "cancelled")),
                    key=lambda j: j.created_at,
                )
                for old in finished[: len(self._jobs) - 99]:
                    self._jobs.pop(old.job_id, None)
            self._jobs[job_id] = rec
            snapshot = rec.to_dict()

        if ingest_fingerprint is not None:
            # Cross-restart duplicate guard: the partial unique index on
            # jobs(ingest_fingerprint) rejects a second active ingest; surface
            # it as 409 CONFLICT with the existing job id.
            self._insert_or_conflict(rec)
        else:
            self._persist(rec)

        def _log(msg: str, progress: int | None = None) -> None:
            with self._lock:
                rec.logs.append(f"[{ist_now().strftime('%H:%M:%S')}] {msg}")
                if progress is not None:
                    rec.progress = progress
                payload = rec.to_dict()
            TELEMETRY_BUS.emit("job", payload, worker=f"job:{kind}")

        def _run() -> None:
            token = _CANCEL_EVENT.set(rec.cancel_event)
            try:
                with log_context(correlation_id=job_id, worker=f"job:{kind}"):
                    with self._lock:
                        if rec.cancel_event.is_set():
                            rec.status = "cancelled"
                            rec.finished_at = _utc_now_iso()
                            early = rec.to_dict()
                        else:
                            rec.status = "running"
                            early = None
                    if early is not None:
                        self._persist(rec)
                        TELEMETRY_BUS.emit("job", early, worker=f"job:{kind}")
                        return
                    _log(f"Started {kind}", 5)
                    try:
                        res = fn(_log, *args, **kwargs)
                        with self._lock:
                            rec.result = res
                            rec.progress = 100
                            rec.status = "completed"
                            rec.finished_at = _utc_now_iso()
                        _log(f"Completed {kind}", 100)
                        self._persist(rec)
                    except JobCancelled:
                        with self._lock:
                            rec.status = "cancelled"
                            rec.finished_at = _utc_now_iso()
                        _log(f"Cancelled {kind}", rec.progress)
                        self._persist(rec)
                    except Exception as exc:
                        app_err = classify_exception(exc)
                        logger.exception("Job %s (%s) failed [%s]", job_id, kind, app_err.error_code)
                        with self._lock:
                            rec.status = "failed"
                            rec.error = app_err.message
                            rec.error_code = app_err.error_code
                            rec.finished_at = _utc_now_iso()
                        _log(f"Failed [{app_err.error_code}]: {app_err.message}")
                        self._persist(rec)
                        if isinstance(exc, DhanAuthError) or app_err.http_status >= 500:
                            try:
                                data_dir = Settings.load().data_dir
                            except Exception:  # noqa: BLE001
                                data_dir = None
                            report_critical_error(
                                source=f"job:{kind}:{job_id}",
                                exc=app_err,
                                data_dir=data_dir,
                                worker=f"job:{kind}",
                                dedupe_key=f"job-{kind}-{app_err.error_code}",
                                # A failed test email is already shown on the job; emailing about it is circular noise.
                                enqueue_outbox=kind != "alert_test",
                            )
            finally:
                _CANCEL_EVENT.reset(token)

        self._pool.submit(_run)
        return snapshot

    def _insert_or_conflict(self, rec: JobRecord) -> None:
        assert self._db_factory is not None
        db = self._db_factory()
        try:
            with db.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO jobs
                        (job_id, job_type, status, progress_pct, params_json,
                         result_json, error, created_at, updated_at, dedupe_key, ingest_fingerprint)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rec.job_id,
                        rec.kind,
                        rec.status,
                        0.0,
                        json.dumps(rec.params or {}),
                        None,
                        None,
                        rec.created_at,
                        _utc_now_iso(),
                        rec.dedupe_key,
                        rec.ingest_fingerprint,
                    ),
                )
        except sqlite3.IntegrityError:
            with db.connection() as conn:
                row = conn.execute(
                    "SELECT job_id FROM jobs WHERE ingest_fingerprint = ? "
                    "AND status IN ('queued', 'running') LIMIT 1",
                    (rec.ingest_fingerprint,),
                ).fetchone()
            with self._lock:
                self._jobs.pop(rec.job_id, None)
            raise AppError(
                "An ingest job for this instrument/timeframe/range is already active",
                error_code="CONFLICT",
                http_status=409,
                details={"existing_job_id": row[0] if row else None},
            ) from None

    # ---- job implementations ----------------------------------------------

    def run_data_fetch(self, params: dict[str, Any]) -> dict[str, Any]:
        key = (
            f"data_fetch:{params.get('kind', 'daily')}:{params.get('symbol', '')}:"
            f"{params.get('from_date') or params.get('range') or ''}:{params.get('to_date') or ''}"
        )
        return self.submit("data_fetch", self._do_data_fetch, params, dedupe_key=key)

    def run_instruments_refresh(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.submit("instruments", self._do_instruments_refresh, params)

    @staticmethod
    def _do_data_fetch(log, params: dict[str, Any]) -> dict[str, Any]:
        settings = Settings.load()
        if not settings.has_dhan_credentials:
            raise ValueError("Dhan credentials not configured in .env")
        client = DhanClient(settings.dhan_client_id, settings.dhan_access_token, settings.api_base)
        store = BarStore(settings.data_dir)
        kind = params.get("kind", "daily")  # daily | intraday
        symbol = params["symbol"]
        security_id = str(params["security_id"])
        segment = params.get("segment", "NSE_EQ")
        instrument = params.get("instrument", "EQUITY")
        interval = int(params.get("interval", 5))
        from_d, to_d, range_warn = _resolve_date_range(
            params,
            default_days=7 if kind == "intraday" else 365,
            max_years=5 if kind == "intraday" else None,
        )
        if range_warn:
            log(range_warn, 15)
        assert from_d is not None and to_d is not None

        log(f"Fetching {kind} bars for {symbol} ({segment}:{security_id}) {from_d}..{to_d}", 30)
        if kind == "intraday":
            frame = client.intraday_minute(security_id, segment, instrument, from_d, to_d, interval=interval)
            if frame.empty:
                log(f"Dhan returned 0 {interval}m bars for {symbol} ({from_d}..{to_d})", 90)
                return {"symbol": symbol, "timeframe": f"{interval}m", "bars": 0, "from_date": from_d, "to_date": to_d}
            merged = store.append(symbol, frame, f"{interval}m", security_id=str(security_id))
            return {"symbol": symbol, "timeframe": f"{interval}m", "bars": len(merged), "from_date": from_d, "to_date": to_d}
        frame = client.historical_daily(security_id, segment, instrument, from_d, to_d)
        if frame.empty:
            log(f"Dhan returned 0 daily bars for {symbol} ({from_d}..{to_d})", 90)
            return {"symbol": symbol, "timeframe": "daily", "bars": 0, "from_date": from_d, "to_date": to_d}
        merged = store.append(symbol, frame, "daily", security_id=str(security_id))
        return {"symbol": symbol, "timeframe": "daily", "bars": len(merged), "from_date": from_d, "to_date": to_d}

    @staticmethod
    def _do_instruments_refresh(log, params: dict[str, Any]) -> dict[str, Any]:
        settings = Settings.load()
        if not settings.has_dhan_credentials:
            raise ValueError("Dhan credentials not configured in .env")
        segment = params.get("segment", "NSE_EQ")
        log(f"Downloading instrument master for {segment}", 40)
        master = InstrumentMaster(settings.data_dir / "instruments")
        frame = master.refresh(segment, settings.dhan_access_token, settings.dhan_client_id)
        log(f"Cached {len(frame)} rows for {segment}", 95)
        return {"segment": segment, "rows": len(frame)}


