"""Structured JSON logging with correlation context and rotation."""

from __future__ import annotations

import contextlib
import contextvars
import json
import logging
from collections.abc import Iterator
from datetime import datetime, timezone
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from typing import Any

from .clock import utc_iso

run_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("run_id", default="")
order_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("order_id", default="")
correlation_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("correlation_id", default="")
worker_var: contextvars.ContextVar[str] = contextvars.ContextVar("worker", default="")


@contextlib.contextmanager
def log_context(
    *,
    run_id: str | None = None,
    order_id: str | None = None,
    correlation_id: str | None = None,
    worker: str | None = None,
) -> Iterator[None]:
    """Temporarily bind run_id, order_id, correlation_id, and/or worker to logs in this context."""
    tokens = []
    if run_id is not None:
        tokens.append((run_id_var, run_id_var.set(run_id)))
    if order_id is not None:
        tokens.append((order_id_var, order_id_var.set(order_id)))
    if correlation_id is not None:
        tokens.append((correlation_id_var, correlation_id_var.set(correlation_id)))
    if worker is not None:
        tokens.append((worker_var, worker_var.set(worker)))
    try:
        yield
    finally:
        for var, tok in reversed(tokens):
            var.reset(tok)


class JsonLogFormatter(logging.Formatter):
    """Formats records as single-line JSON with run/order/correlation identifiers."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts_utc": utc_iso(datetime.fromtimestamp(record.created, tz=timezone.utc)),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "run_id": getattr(record, "run_id", None) or run_id_var.get() or None,
            "order_id": getattr(record, "order_id", None) or order_id_var.get() or None,
            "correlation_id": getattr(record, "correlation_id", None) or correlation_id_var.get() or None,
            "worker": getattr(record, "worker", None) or worker_var.get() or None,
        }
        error_code = getattr(record, "error_code", None)
        if error_code:
            payload["error_code"] = error_code
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(
    log_dir: str | Path | None = None,
    *,
    level: int = logging.INFO,
    retention_days: int = 90,
    json_console: bool = False,
) -> None:
    """Configure root logger with optional rotating JSON file handler."""
    root = logging.getLogger()
    root.setLevel(level)

    if not root.handlers:
        console = logging.StreamHandler()
        console.setFormatter(
            JsonLogFormatter()
            if json_console
            else logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        root.addHandler(console)

    if log_dir is not None:
        path = Path(log_dir)
        path.mkdir(parents=True, exist_ok=True)
        log_file = (path / "algo-dashboard.jsonl").resolve()
        already = any(
            isinstance(h, TimedRotatingFileHandler) and Path(h.baseFilename).resolve() == log_file
            for h in root.handlers
        )
        if not already:
            fh = TimedRotatingFileHandler(
                log_file,
                when="midnight",
                interval=1,
                backupCount=retention_days,
                encoding="utf-8",
                utc=True,
            )
            fh.setFormatter(JsonLogFormatter())
            root.addHandler(fh)
