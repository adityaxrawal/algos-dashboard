"""Unified error domain, sanitization, atomic persistence, and incident reporting."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger(__name__)

_SECRET_PATTERNS = (
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]*\b"),
    re.compile(r"((?:access[_-]?token|password|api[_-]?token|secret)\s*[=:]\s*)([^\s,;\"']+)", re.IGNORECASE),
)


def sanitize_text(text: str, max_len: int = 400) -> str:
    """Redact JWTs, bearer tokens, and secret assignments from error messages."""
    cleaned = str(text or "")
    cleaned = _SECRET_PATTERNS[0].sub(r"\1[REDACTED]", cleaned)
    cleaned = _SECRET_PATTERNS[1].sub("[REDACTED_JWT]", cleaned)
    cleaned = _SECRET_PATTERNS[2].sub(r"\1[REDACTED]", cleaned)
    if len(cleaned) > max_len:
        cleaned = f"{cleaned[: max_len - 3]}..."
    return cleaned


def sanitize_details(obj: Any) -> Any:
    """Recursively sanitize strings inside error detail payloads."""
    if isinstance(obj, str):
        return sanitize_text(obj)
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            ks = str(k)
            if any(tok in ks.lower() for tok in ("token", "password", "secret", "authorization")):
                out[ks] = "[REDACTED]"
            else:
                out[ks] = sanitize_details(v)
        return out
    if isinstance(obj, list):
        return [sanitize_details(v) for v in obj]
    return obj


class AppError(RuntimeError):
    """Base structured application error across API, jobs, workers, and CLI."""

    default_code = "INTERNAL_ERROR"
    default_status = 500
    default_category = "internal"
    default_retryable = False

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = None,
        http_status: int | None = None,
        retryable: bool | None = None,
        category: str | None = None,
        details: dict[str, Any] | None = None,
        cause: BaseException | None = None,
    ) -> None:
        safe_msg = sanitize_text(message)
        super().__init__(safe_msg)
        self.message = safe_msg
        self.error_code = error_code or self.default_code
        self.http_status = http_status if http_status is not None else self.default_status
        self.retryable = self.default_retryable if retryable is None else bool(retryable)
        self.category = category or self.default_category
        self.details = sanitize_details(details or {})
        self.cause = cause

    def to_payload(
        self,
        *,
        request_id: str | None = None,
        public_message: str | None = None,
    ) -> dict[str, Any]:
        msg = sanitize_text(public_message) if public_message is not None else self.message
        payload: dict[str, Any] = {
            "error_code": self.error_code,
            "message": msg,
            "detail": msg,
            "details": dict(self.details),
        }
        if request_id:
            payload["request_id"] = request_id
        return payload


class ConfigError(AppError):
    default_code = "CONFIG_ERROR"
    default_status = 500
    default_category = "config"
    default_retryable = False


class AuthError(AppError):
    default_code = "AUTH_ERROR"
    default_status = 401
    default_category = "auth"
    default_retryable = False


class ValidationError(AppError):
    default_code = "VALIDATION_ERROR"
    default_status = 400
    default_category = "validation"
    default_retryable = False


class NotFoundError(AppError):
    default_code = "NOT_FOUND"
    default_status = 404
    default_category = "not_found"
    default_retryable = False


class ConflictError(AppError):
    default_code = "CONFLICT"
    default_status = 409
    default_category = "conflict"
    default_retryable = False


class RateLimitError(AppError):
    default_code = "RATE_LIMITED"
    default_status = 429
    default_category = "rate_limit"
    default_retryable = True


class ExternalAPIError(AppError):
    default_code = "EXTERNAL_API_ERROR"
    default_status = 502
    default_category = "external_api"
    default_retryable = True


class ExecutionError(AppError):
    default_code = "EXECUTION_ERROR"
    default_status = 500
    default_category = "execution"
    default_retryable = False


class PersistenceError(AppError):
    default_code = "PERSISTENCE_ERROR"
    default_status = 503
    default_category = "persistence"
    default_retryable = True


def is_retryable_error(exc: BaseException) -> bool:
    """Split Policy classification (Option C): True only for transient I/O/DB/rate errors."""
    if isinstance(exc, AppError):
        return exc.retryable
    if isinstance(exc, (requests.Timeout, requests.ConnectionError, TimeoutError, ConnectionError)):
        return True
    if isinstance(exc, sqlite3.OperationalError):
        low = str(exc).lower()
        return "locked" in low or "busy" in low
    return False


def classify_exception(exc: BaseException) -> AppError:
    """Normalize arbitrary exceptions into an `AppError` with safe HTTP status & error code."""
    if isinstance(exc, AppError):
        return exc
    if isinstance(exc, FileNotFoundError):
        return NotFoundError(str(exc), cause=exc)
    if isinstance(exc, PermissionError):
        return AppError(str(exc), error_code="FORBIDDEN", http_status=403, category="auth", retryable=False, cause=exc)
    if isinstance(exc, (ValueError, LookupError)):
        return ValidationError(str(exc), cause=exc)
    if isinstance(exc, json.JSONDecodeError):
        return PersistenceError(f"Malformed JSON artifact: {exc}", error_code="CORRUPT_JSON", retryable=False, cause=exc)
    if isinstance(exc, sqlite3.OperationalError):
        return PersistenceError(str(exc), error_code="DB_BUSY" if is_retryable_error(exc) else "DB_ERROR", retryable=is_retryable_error(exc), cause=exc)
    if isinstance(exc, sqlite3.Error):
        return PersistenceError(str(exc), error_code="DB_ERROR", retryable=False, cause=exc)
    if isinstance(exc, requests.RequestException):
        return ExternalAPIError(str(exc), retryable=is_retryable_error(exc), cause=exc)
    return AppError(
        f"Unexpected internal error ({type(exc).__name__}: {exc})",
        error_code="INTERNAL_ERROR",
        http_status=500,
        retryable=False,
        details={"exception_type": type(exc).__name__},
        cause=exc,
    )


def atomic_write_bytes(path: Path, content: bytes) -> None:
    """Write bytes atomically using a unique temp file, fsync, and os.replace: a killed write leaves the old file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}")
    try:
        with tmp.open("wb") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def atomic_write_text(path: Path, content: str, *, encoding: str = "utf-8") -> None:
    """Write text atomically using a unique temp file, fsync, and os.replace."""
    atomic_write_bytes(path, content.encode(encoding))


def atomic_write_json(path: Path, payload: Any) -> None:
    """Serialize `payload` as formatted JSON and atomically replace `path`."""
    atomic_write_text(path, json.dumps(payload, indent=2, default=str))


def report_critical_error(
    *,
    source: str,
    exc: BaseException,
    data_dir: Path | None = None,
    run_id: str | None = None,
    worker: str = "system",
    dedupe_key: str | None = None,
    enqueue_outbox: bool = True,
    details: dict[str, Any] | None = None,
) -> AppError:
    """Best-effort incident recorder: logs, emits to TelemetryBus, persists to SQLite events + AlertOutbox."""
    app_err = classify_exception(exc)
    event_payload = {
        "source": source,
        "error_code": app_err.error_code,
        "message": app_err.message,
        "retryable": app_err.retryable,
        "details": sanitize_details(details or app_err.details),
    }

    try:
        from .data.ws_feed import TELEMETRY_BUS

        TELEMETRY_BUS.emit("alert", {"msg": f"[{app_err.error_code}] {source}: {app_err.message}", **event_payload}, worker=worker, level="error")
    except Exception:
        logger.debug("TelemetryBus emit failed while reporting %s", source, exc_info=True)

    if data_dir is not None:
        try:
            from .config import Settings
            from .db import Database, StateRepository
            from .execution.email_outbox import AlertOutbox

            db = Database(Path(data_dir) / "algo.db")
            repo = StateRepository(db)
            repo.append_event("runtime_error", event_payload, run_id=run_id, severity="critical")
            if enqueue_outbox:
                settings = Settings.load()
                outbox = AlertOutbox(db, settings)
                outbox.enqueue(
                    severity="critical",
                    subject=f"{app_err.error_code} in {source}",
                    body=f"Source: {source}\nWorker: {worker}\nCode: {app_err.error_code}\nMessage: {app_err.message}\nDetails: {json.dumps(event_payload['details'], default=str)}",
                    dedupe_key=dedupe_key or f"err-{source}-{app_err.error_code}",
                )
        except Exception:
            logger.warning("Failed to persist critical error for %s to SQLite/outbox", source, exc_info=True)

    return app_err
