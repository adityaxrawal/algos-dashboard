"""Scheduled operational tasks: token expiry check, EOD report, outbox flush, and nightly backup."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from ..clock import ist_now
from ..config import Settings
from ..data.layout import DataLayout
from ..db import Database
from ..execution.email_outbox import AlertOutbox
from ..execution.journal import TradeJournal
from .backup import create_backup, rotate_old_logs
from .preflight import parse_dhan_token_validity

IST = ZoneInfo("Asia/Kolkata")


def check_token_expiry(
    dhan_client,
    outbox: AlertOutbox | None = None,
    *,
    warn_hours: float = 6.0,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Inspect Dhan profile `tokenValidity` and enqueue an alert if < `warn_hours` remain."""
    now_ist = now.astimezone(IST) if now and now.tzinfo else (now.replace(tzinfo=IST) if now else ist_now())
    prof = dhan_client.profile()
    exp = parse_dhan_token_validity(prof.tokenValidity)
    hours_left = ((exp - now_ist).total_seconds() / 3600.0) if exp is not None else None
    expiring_soon = hours_left is not None and hours_left < warn_hours
    if expiring_soon and outbox is not None:
        outbox.enqueue(
            severity="warning",
            subject=f"Dhan access token expires in {hours_left:.1f}h",
            body=f"Dhan tokenValidity={prof.tokenValidity} ({hours_left:.2f}h remaining). Refresh via /RenewToken or Dhan portal.",
            dedupe_key=f"token-expiry-{now_ist.date().isoformat()}",
        )
    return {
        "token_validity": prof.tokenValidity,
        "hours_left": round(hours_left, 2) if hours_left is not None else None,
        "expiring_soon": expiring_soon,
    }


def generate_eod_report(
    data_dir: Path,
    *,
    report_date: date | None = None,
    outbox: AlertOutbox | None = None,
) -> dict[str, Any]:
    """Generate EOD JSON & Markdown report summarizing paper and live trades, PnL, and rejects."""
    target_d = report_date or ist_now().date()
    journal = TradeJournal(Path(data_dir) / "journal")
    trades = journal.trades()
    orders = journal.orders()

    summary: dict[str, Any] = {"date": target_d.isoformat(), "modes": {}}
    lines = [f"# algo-dashboard EOD Report — {target_d.isoformat()}", ""]

    for mode in ("paper", "live"):
        if not trades.empty and {"mode", "exit_ts"}.issubset(trades.columns):
            ex_dates = pd.to_datetime(trades["exit_ts"], errors="coerce").dt.date
            m_tr = trades[(trades["mode"] == mode) & (ex_dates == target_d)]
        else:
            m_tr = pd.DataFrame()
        n_tr = len(m_tr)
        net = float(pd.to_numeric(m_tr["net_pnl"], errors="coerce").fillna(0.0).sum()) if n_tr else 0.0
        costs = float(pd.to_numeric(m_tr["costs"], errors="coerce").fillna(0.0).sum()) if n_tr and "costs" in m_tr else 0.0
        wins = int((pd.to_numeric(m_tr["net_pnl"], errors="coerce") > 0).sum()) if n_tr else 0

        if not orders.empty and {"mode", "ts", "status"}.issubset(orders.columns):
            o_dates = pd.to_datetime(orders["ts"], errors="coerce").dt.date
            m_rej = int(((orders["mode"] == mode) & (o_dates == target_d) & (orders["status"] == "rejected")).sum())
        else:
            m_rej = 0

        summary["modes"][mode] = {
            "n_trades": n_tr,
            "wins": wins,
            "net_pnl_inr": round(net, 2),
            "costs_inr": round(costs, 2),
            "rejected_orders": m_rej,
        }
        lines.append(f"- **{mode.upper()}**: {n_tr} trades ({wins} wins) | Net PnL: INR {net:,.2f} | Costs: INR {costs:,.2f} | Rejected orders: {m_rej}")

    reports_dir = DataLayout(data_dir).reports()
    reports_dir.mkdir(parents=True, exist_ok=True)
    json_path = reports_dir / f"eod-{target_d.isoformat()}.json"
    md_path = reports_dir / f"eod-{target_d.isoformat()}.md"
    json_path.write_text(json.dumps(summary, indent=2))
    md_text = "\n".join(lines) + "\n"
    md_path.write_text(md_text)

    if outbox is not None:
        outbox.enqueue(
            severity="info",
            subject=f"EOD Report {target_d.isoformat()}",
            body=md_text,
            dedupe_key=f"eod-{target_d.isoformat()}",
        )
    return {**summary, "json_path": str(json_path), "md_path": str(md_path)}


def run_daily_maintenance(
    settings: Settings,
    *,
    config_dir: Path = Path("config"),
    backup_root: Path | None = None,
    flush_alerts: bool = False,
) -> dict[str, Any]:
    """Run daily EOD report, outbox flush, log rotation (and dashboard run files after 90 days), and nightly SQLite
    backup."""
    db = Database(settings.data_dir / "algo.db")
    outbox = AlertOutbox(db, settings)
    eod = generate_eod_report(settings.data_dir, outbox=outbox)
    backup = create_backup(settings.data_dir, config_dir, backup_root=backup_root)
    logs = rotate_old_logs(DataLayout(settings.data_dir).logs())
    from ..services.command_runner import prune_run_files

    ui_logs = prune_run_files(DataLayout(settings.data_dir).logs() / "ui")  # M33: dashboard run files
    flush = outbox.flush() if flush_alerts else {"skipped": True}
    return {"eod": eod, "backup": backup, "logs": logs, "ui_logs": ui_logs, "outbox_flush": flush}
