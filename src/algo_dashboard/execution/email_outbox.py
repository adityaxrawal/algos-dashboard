"""Durable SQLite alert outbox with Gmail SMTP STARTTLS delivery and exponential backoff."""

from __future__ import annotations

import logging
import smtplib
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any

from ..config import Settings
from ..db import Database

logger = logging.getLogger(__name__)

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
    ) -> str | None:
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
    ) -> dict[str, int]:
        """Deliver due PENDING alerts via Gmail SMTP STARTTLS."""
        if not self.settings.has_smtp_credentials and transport is None:
            return {"sent": 0, "retried": 0, "failed": 0, "skipped_no_smtp": 1}

        now_utc = now.astimezone(timezone.utc) if now else datetime.now(timezone.utc)
        iso = now_utc.isoformat()
        send_fn = transport or _default_smtp_transport
        sent = retried = failed = 0

        with self.db.connection() as conn:
            due = conn.execute(
                """
                SELECT * FROM alerts_outbox
                WHERE status = 'PENDING' AND (next_retry_at IS NULL OR next_retry_at <= ?)
                ORDER BY created_at ASC LIMIT 25
                """,
                (iso,),
            ).fetchall()

        for row in due:
            msg = EmailMessage()
            msg["Subject"] = f"[ALGOD:{str(row['severity']).upper()}] {row['subject']}"
            msg["From"] = self.settings.smtp_user or "algo-dashboard@localhost"
            msg["To"] = ", ".join(self.settings.smtp_recipients)
            msg.set_content(str(row["body"]))

            try:
                send_fn(self.settings, msg)
                with self.db.transaction() as conn:
                    conn.execute(
                        "UPDATE alerts_outbox SET status = 'SENT', sent_at = ?, last_error = NULL WHERE alert_id = ?",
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
        settings = self.settings
        if recipient:
            settings = Settings(
                dhan_client_id=settings.dhan_client_id,
                dhan_access_token=settings.dhan_access_token,
                paper_capital=settings.paper_capital,
                data_dir=settings.data_dir,
                api_base=settings.api_base,
                live_trading_enabled=settings.live_trading_enabled,
                smtp_host=settings.smtp_host,
                smtp_port=settings.smtp_port,
                smtp_user=settings.smtp_user,
                smtp_password=settings.smtp_password,
                smtp_recipients=[recipient],
                api_token=settings.api_token,
            )
        if not settings.has_smtp_credentials and transport is None:
            return {
                "ok": False,
                "message": "SMTP credentials incomplete; configure SMTP_USER, SMTP_PASSWORD, SMTP_TO in .env",
            }
        prev = self.settings
        self.settings = settings
        try:
            aid = self.enqueue(
                severity="info",
                subject="SMTP Alert Verification",
                body="algo-dashboard test alert email via Gmail STARTTLS.",
                dedupe_key=None,
            )
            stats = self.flush(transport=transport)
            ok = stats.get("sent", 0) >= 1
            return {"ok": ok, "alert_id": aid, "recipients": settings.smtp_recipients, **stats}
        finally:
            self.settings = prev
