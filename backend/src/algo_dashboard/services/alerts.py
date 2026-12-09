"""Alert settings and history (SET-06..08, ALR-01) + per-event gating for the outbox."""

from __future__ import annotations

import re
from typing import Any

from ..config import Settings
from ..errors import AppError
from .kv import kv_get, kv_put

KEY = "alerts"
EVENTS = ("fill", "order_reject", "error", "kill_switch", "token_expiry", "data_health", "daily_summary")
DEFAULTS: dict[str, Any] = {
    "events": {"fill": False, "order_reject": True, "error": True, "kill_switch": True, "token_expiry": True, "data_health": True, "daily_summary": False},  # nosec B105 - alert-event toggle, not a secret
    "recipients": [],
    "daily_summary_time": "16:00",
}
_EMAIL = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")


def get_config(db) -> dict[str, Any]:
    stored, updated_at = kv_get(db, KEY)
    cfg = {
        "events": {**DEFAULTS["events"], **(stored.get("events") or {})},
        "recipients": list(stored.get("recipients", DEFAULTS["recipients"])),
        "daily_summary_time": stored.get("daily_summary_time", DEFAULTS["daily_summary_time"]),
    }
    s = Settings.load()
    with db.connection() as conn:
        last = conn.execute("SELECT MAX(sent_at) AS t FROM alerts_outbox WHERE status = 'SENT'").fetchone()["t"]
    return {
        **cfg,
        "effective_recipients": cfg["recipients"] or list(s.smtp_recipients),
        "smtp": {"configured": s.has_smtp_credentials, "host": s.smtp_host, "port": s.smtp_port},
        "last_sent_at": last,
        "updated_at": updated_at,
    }


def put_config(db, body: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(body) - set(DEFAULTS))
    if unknown:
        raise AppError(f"Unknown alert setting {unknown[0]!r}", error_code="INVALID_PARAMS", http_status=400)
    cur = get_config(db)
    new = {"events": dict(cur["events"]), "recipients": list(cur["recipients"]), "daily_summary_time": cur["daily_summary_time"]}
    if "events" in body:
        ev = body["events"]
        if not isinstance(ev, dict) or set(ev) - set(EVENTS) or not all(isinstance(v, bool) for v in ev.values()):
            raise AppError(f"events must map {', '.join(EVENTS)} to booleans", error_code="INVALID_PARAMS", http_status=400)
        new["events"].update(ev)
    if "recipients" in body:
        rec = body["recipients"]
        if not isinstance(rec, list) or len(rec) > 10 or not all(isinstance(r, str) and _EMAIL.match(r.strip()) for r in rec):
            raise AppError("recipients must be at most 10 valid email addresses", error_code="INVALID_PARAMS", http_status=400)
        new["recipients"] = [r.strip() for r in rec]
    if "daily_summary_time" in body:
        t = str(body["daily_summary_time"])
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
            raise AppError("daily_summary_time must be HH:MM", error_code="INVALID_PARAMS", http_status=400)
        new["daily_summary_time"] = t
    kv_put(db, KEY, new)
    return get_config(db)


def event_enabled(db, event: str) -> bool:
    stored, _ = kv_get(db, KEY)
    return bool({**DEFAULTS["events"], **(stored.get("events") or {})}.get(event, True))


def recipients(db) -> list[str]:
    stored, _ = kv_get(db, KEY)
    return list(stored.get("recipients") or Settings.load().smtp_recipients)


def list_alerts(
    db, *, status: str | None, severity: str | None, limit: int, after: tuple[str, str] | None
) -> tuple[list[dict[str, Any]], bool]:
    where, args = [], []
    if status:
        where.append("status = ?")
        args.append(status.upper())
    if severity:
        where.append("severity = ?")
        args.append(severity.lower())
    if after:
        where.append("(created_at < ? OR (created_at = ? AND alert_id < ?))")
        args += [after[0], after[0], after[1]]
    sql = "SELECT * FROM alerts_outbox" + (" WHERE " + " AND ".join(where) if where else "")  # nosec B608 - placeholders / constant identifiers only
    with db.connection() as conn:
        rows = conn.execute(sql + " ORDER BY created_at DESC, alert_id DESC LIMIT ?", [*args, limit + 1]).fetchall()
    return [dict(r) for r in rows[:limit]], len(rows) > limit
