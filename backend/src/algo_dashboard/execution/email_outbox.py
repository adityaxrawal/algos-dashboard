"""Durable SQLite alert outbox with Gmail SMTP STARTTLS delivery and exponential backoff."""

from __future__ import annotations

import logging
import smtplib
import threading
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from ..config import Settings
from ..db import Database

logger = logging.getLogger(__name__)

_OUTBOX_LOCKS_GUARD = threading.Lock()
_OUTBOX_LOCKS: dict[Path, threading.Lock] = {}


def _outbox_lock(db_path: Path) -> threading.Lock:
    resolved = db_path.resolve()
    with _OUTBOX_LOCKS_GUARD:
        lock = _OUTBOX_LOCKS.get(resolved)
        if lock is None:
            lock = threading.Lock()
            _OUTBOX_LOCKS[resolved] = lock
        return lock

SmtpTransport = Callable[[Settings, EmailMessage], None]


def _default_smtp_transport(settings: Settings, msg: EmailMessage) -> None:
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as server:
        server.ehlo()
        server.starttls()
        server.ehlo()
        server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)


class AlertOutbox:
    """SQLite-backed `alerts_outbox` worker with deduplication and retry backoff."""

    def __init__(
        self,
        db: Database,
        settings: Settings | None = None,
        *,
        max_attempts: int = 5,
        base_backoff_s: int = 30,
    ) -> None:
        self.db = db
        self.settings = settings or Settings.load()
        self.max_attempts = max_attempts
        self.base_backoff_s = base_backoff_s

    def enqueue(
        self,
        *,
        severity: str,
        subject: str,
        body: str,
        dedupe_key: str | None = None,
        now: datetime | None = None,
        event: str | None = None,
    ) -> str | None:
        """Queue an alert. `event` (fill, order_reject, error, kill_switch, token_expiry, daily_summary)
        is checked against the operator's alert settings (SET-06); unknown/None always enqueues."""
        if event is not None:
            from ..services.alerts import event_enabled

            if not event_enabled(self.db, event):
                return None
        now_utc = now.astimezone(timezone.utc) if now else datetime.now(timezone.utc)
        iso = now_utc.isoformat()
        with self.db.transaction() as conn:
            if dedupe_key:
                existing = conn.execute(
                    "SELECT alert_id FROM alerts_outbox WHERE dedupe_key = ? AND status = 'PENDING'",
                    (dedupe_key,),
                ).fetchone()
                if existing is not None:
                    return None
            alert_id = f"al-{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO alerts_outbox (
                    alert_id, dedupe_key, severity, subject, body, status, attempts, next_retry_at, created_at
                ) VALUES (?, ?, ?, ?, ?, 'PENDING', 0, ?, ?)
                """,
                (alert_id, dedupe_key, severity.lower(), subject, body, iso, iso),
            )
            return alert_id

    def flush(
        self,
        *,
        transport: SmtpTransport | None = None,
        now: datetime | None = None,
        settings_override: Settings | None = None,
        recipients: list[str] | None = None,
    ) -> dict[str, int]:
        """Deliver due PENDING alerts via Gmail SMTP STARTTLS (serialized & lease-claimed).

        Recipients: explicit argument, else the operator's SET-06 list, else SMTP_TO from the environment."""
        cfg = settings_override or self.settings
        if recipients is None:
            from ..services.alerts import recipients as configured_recipients

            recipients = configured_recipients(self.db)
        if not (cfg.smtp_user and cfg.smtp_password and recipients) and transport is None:
            return {"sent": 0, "retried": 0, "failed": 0, "skipped_no_smtp": 1}

        now_utc = now.astimezone(timezone.utc) if now else datetime.now(timezone.utc)
        iso = now_utc.isoformat()
        lease_until = (now_utc + timedelta(seconds=60)).isoformat()
        send_fn = transport or _default_smtp_transport
        sent = retried = failed = 0

        with _outbox_lock(self.db.path):
            with self.db.transaction() as conn:
                due = [
                    dict(r)
                    for r in conn.execute(
                        """
                        SELECT * FROM alerts_outbox
                        WHERE status = 'PENDING' AND (next_retry_at IS NULL OR next_retry_at <= ?)
                        ORDER BY created_at ASC LIMIT 25
                        """,
                        (iso,),
                    ).fetchall()
                ]
                if due:
                    ids = [r["alert_id"] for r in due]
                    placeholders = ",".join("?" for _ in ids)
                    conn.execute(
                        f"UPDATE alerts_outbox SET next_retry_at = ? WHERE alert_id IN ({placeholders}) AND status = 'PENDING'",  # nosec B608 - placeholders / constant identifiers only
                        [lease_until, *ids],
                    )

            for row in due:
                msg = EmailMessage()
                msg["Subject"] = f"[ALGOD:{str(row['severity']).upper()}] {row['subject']}"
                msg["From"] = cfg.smtp_user or "algo-dashboard@localhost"
                msg["To"] = ", ".join(recipients)
                body = str(row["body"])
                if "\n<!--html-->\n" in body:  # reports: plain text first, HTML alternative after the marker
                    plain, html_part = body.split("\n<!--html-->\n", 1)
                    msg.set_content(plain)
                    msg.add_alternative(html_part, subtype="html")
                else:
                    from .alert_email import render_alert

                    plain, html_part = render_alert(str(row["severity"]), str(row["subject"]), body)
                    msg.set_content(plain)
                    msg.add_alternative(html_part, subtype="html")

                try:
                    send_fn(cfg, msg)
                    with self.db.transaction() as conn:
                        conn.execute(
                            "UPDATE alerts_outbox SET status = 'SENT', sent_at = ?, next_retry_at = NULL, last_error = NULL WHERE alert_id = ?",
                            (iso, row["alert_id"]),
                        )
                    sent += 1
                except Exception as exc:  # noqa: BLE001
                    attempts = int(row["attempts"]) + 1
                    if attempts >= self.max_attempts:
                        status = "FAILED"
                        next_retry = None
                        failed += 1
                    else:
                        status = "PENDING"
                        delay = self.base_backoff_s * (2 ** (attempts - 1))
                        next_retry = (now_utc + timedelta(seconds=delay)).isoformat()
                        retried += 1
                    with self.db.transaction() as conn:
                        conn.execute(
                            """
                            UPDATE alerts_outbox
                            SET status = ?, attempts = ?, next_retry_at = ?, last_error = ?
                            WHERE alert_id = ?
                            """,
                            (status, attempts, next_retry, str(exc)[:300], row["alert_id"]),
                        )
                    logger.warning("Alert %s delivery failed (attempt %d): %s", row["alert_id"], attempts, exc)

        return {"sent": sent, "retried": retried, "failed": failed}

    def list_alerts(self, *, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM alerts_outbox WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status.upper(), limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM alerts_outbox ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    def pending_count(self) -> int:
        with self.db.connection() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM alerts_outbox WHERE status = 'PENDING'").fetchone()
            return int(row["cnt"]) if row else 0

    def send_test_email(
        self,
        *,
        recipient: str | None = None,
        transport: SmtpTransport | None = None,
    ) -> dict[str, Any]:
        from ..services.alerts import recipients as configured_recipients

        settings = self.settings
        recips = [recipient] if recipient else configured_recipients(self.db)
        if not (settings.smtp_user and settings.smtp_password and recips) and transport is None:
            return {
                "ok": False,
                "message": "SMTP credentials incomplete; configure SMTP_USER, SMTP_PASSWORD and at least one recipient",
            }
        aid = self.enqueue(
            severity="info",
            subject="SMTP Alert Verification",
            body="algo-dashboard test alert email via Gmail STARTTLS.",
            dedupe_key=None,
        )
        stats = self.flush(transport=transport, settings_override=settings, recipients=recips)
        ok = stats.get("sent", 0) >= 1
        out: dict[str, Any] = {"ok": ok, "alert_id": aid, "recipients": recips, **stats}
        if not ok:
            with self.db.connection() as conn:
                row = conn.execute("SELECT last_error FROM alerts_outbox WHERE alert_id = ?", (aid,)).fetchone()
            if row and row["last_error"]:
                out["error"] = str(row["last_error"])
        return out
