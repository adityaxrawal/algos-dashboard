"""Background alert delivery: flush the outbox and send the daily summary at the configured time."""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from ..config import Settings
from ..db import Database
from ..execution.email_outbox import AlertOutbox
from . import alerts as alerts_svc

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")


def compose_daily_summary(db: Database, day: date) -> tuple[str, str]:
    """Plain-text end-of-day summary built from the local DB (paper/live deployments)."""
    d = day.isoformat()
    lo = datetime.combine(day, datetime.min.time(), tzinfo=IST).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    hi = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=IST).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.connection() as conn:
        deps = conn.execute("SELECT strategy_id, mode, state FROM deployments ORDER BY created_at").fetchall()
        pnl = conn.execute(
            "SELECT run_id, COUNT(*) AS n, COALESCE(SUM(net_pnl), 0) AS p FROM trades WHERE exit_ts >= ? AND exit_ts < ? GROUP BY run_id",
            (lo, hi),
        ).fetchall()
        orders = conn.execute(
            "SELECT state, COUNT(*) AS n FROM orders WHERE created_at >= ? AND created_at < ? GROUP BY state", (lo, hi)
        ).fetchall()
        kills = conn.execute("SELECT COUNT(*) AS n FROM kill_switch_events WHERE ts_utc >= ? AND ts_utc < ?", (lo, hi)).fetchone()["n"]
    lines = [f"Daily summary {d}", ""]
    lines.append("Deployments: " + (", ".join(f"{r['strategy_id']}/{r['mode']}={r['state']}" for r in deps) or "none"))
    lines.append("Orders: " + (", ".join(f"{r['state']}={r['n']}" for r in orders) or "none"))
    total = sum(r["p"] for r in pnl)
    lines.append(f"Realized P&L (closed trades): {total:.2f} across {sum(r['n'] for r in pnl)} trades")
    for r in pnl:
        lines.append(f"  {r['run_id']}: {r['p']:.2f} ({r['n']} trades)")
    lines.append(f"Kill-switch events: {kills}")
    return f"Daily summary {d}", "\n".join(lines)


class AlertsWorker:
    def __init__(self, db: Database, *, interval_s: float = 30.0) -> None:
        self.db = db
        self.interval_s = interval_s
        self._halt = threading.Event()
        self._thread: threading.Thread | None = None
        self._summary_sent_for: date | None = None

    def run_once(self, now: datetime | None = None) -> dict[str, object]:
        now = (now or datetime.now(IST)).astimezone(IST)
        outbox = AlertOutbox(self.db, Settings.load())
        result: dict[str, object] = {}
        cfg = alerts_svc.get_config(self.db)
        hh, mm = (int(x) for x in cfg["daily_summary_time"].split(":"))
        due = now.time() >= now.time().replace(hour=hh, minute=mm, second=0, microsecond=0)
        if cfg["events"].get("daily_summary") and due and self._summary_sent_for != now.date():
            subject, body = compose_daily_summary(self.db, now.date())
            outbox.enqueue(severity="info", subject=subject, body=body, dedupe_key=f"daily-{now.date()}", event="daily_summary")
            self._summary_sent_for = now.date()
            result["summary"] = True
        result["flush"] = outbox.flush()
        return result

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, daemon=True, name="alerts-worker")
        self._thread.start()

    def _loop(self) -> None:
        while not self._halt.wait(self.interval_s):
            try:
                self.run_once()
            except Exception:
                logger.exception("alerts worker iteration failed")

    def stop(self) -> None:
        self._halt.set()
