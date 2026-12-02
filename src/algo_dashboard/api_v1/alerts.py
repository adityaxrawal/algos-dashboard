"""SET-06..08 (alert settings, test email) and ALR-01 (alert history)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body

from ..config import Settings
from ..db import Database
from ..errors import AppError
from ..services import alerts as alerts_svc
from .common import db, decode_cursor, encode_cursor, now_iso, page, runner

router = APIRouter(prefix="/api/v1")
_BODY_REQ = Body(...)
_BODY_NONE = Body(default=None)


def send_test_alert(log, params: dict[str, Any]) -> dict[str, Any]:
    """Job fn (SET-08): queue + deliver one test email; failure surfaces as UPSTREAM_ERROR."""
    from ..execution.email_outbox import AlertOutbox

    database = Database(Settings.load().data_dir / "algo.db")
    log("Sending test email…", 20)
    res = AlertOutbox(database, Settings.load()).send_test_email(recipient=(params.get("recipient") or None))
    if not res.get("ok"):
        reason = res.get("error")
        raise AppError(
            res.get("message") or f"SMTP delivery failed: {reason or 'unknown error'} (check SMTP_HOST / app password / network)",
            error_code="UPSTREAM_ERROR",
            http_status=502,
            details={"smtp_error": reason, "recipients": res.get("recipients", [])},
        )
    log("Delivered", 100)
    return {"sent_at": now_iso(), "recipients": res.get("recipients", [])}


@router.get("/settings/alerts")
def get_alert_settings() -> dict[str, Any]:
    """SET-06"""
    return alerts_svc.get_config(db())


@router.put("/settings/alerts")
def put_alert_settings(body: dict[str, Any] = _BODY_REQ) -> dict[str, Any]:
    """SET-07"""
    return alerts_svc.put_config(db(), body)


@router.post("/settings/alerts/test", status_code=202)
def test_alert(body: dict[str, Any] | None = _BODY_NONE) -> dict[str, Any]:
    """SET-08 — async job; disabled (412) without SMTP credentials."""
    cfg = alerts_svc.get_config(db())
    recipient = str((body or {}).get("recipient") or "").strip() or None
    if not cfg["smtp"]["configured"] and not (Settings.load().smtp_user and Settings.load().smtp_password):
        raise AppError("SMTP credentials are not configured", error_code="PRECONDITION_FAILED", http_status=412)
    job = runner().submit("alert_test", send_test_alert, {"recipient": recipient}, params={"recipient": recipient})
    return {"job_id": job["job_id"], "status": "queued", "submitted_at": now_iso()}


@router.get("/alerts")
def list_alerts(status: str | None = None, severity: str | None = None, limit: int = 50, cursor: str | None = None) -> dict[str, Any]:
    """ALR-01"""
    limit = max(1, min(limit, 200))
    cur = decode_cursor(cursor)
    after = (str(cur["c"]), str(cur["i"])) if cur.get("c") and cur.get("i") else None
    items, more = alerts_svc.list_alerts(db(), status=status, severity=severity, limit=limit, after=after)
    nxt = encode_cursor({"c": items[-1]["created_at"], "i": items[-1]["alert_id"]}) if more and items else None
    return page(items, nxt, more)
