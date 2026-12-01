"""Daily / weekly report: per-deployment P&L, costs, slippage, risk events — from the database only.

Days are UTC dates of `exit_ts` (the store keeps UTC). Money is summed from the stored trade rows; nothing is recomputed from
prices. HTML output escapes every value (strategy ids are user-supplied). Delivery goes through the SMTP outbox as one
multipart (plain + HTML) message; the same period is queued at most once while pending.
"""

from __future__ import annotations

import html
import json
from datetime import date, timedelta
from typing import Any

import numpy as np

from ..errors import AppError

PERIODS = {"daily": 1, "weekly": 7}
HTML_MARKER = "\n<!--html-->\n"


def build_report(db, day: date, period: str) -> dict[str, Any]:
    if period not in PERIODS:
        raise AppError("period must be 'daily' or 'weekly'", error_code="INVALID_PARAMS", http_status=400)
    start = day - timedelta(days=PERIODS[period] - 1)
    lo, hi = start.isoformat(), day.isoformat()
    deployments: list[dict[str, Any]] = []
    with db.connection() as conn:
        for d in conn.execute("SELECT deployment_id, strategy_id, mode, state FROM deployments ORDER BY created_at, deployment_id").fetchall():
            dep = d["deployment_id"]
            rows = conn.execute(
                "SELECT gross_pnl, costs, net_pnl FROM trades WHERE run_id = ? AND substr(exit_ts, 1, 10) BETWEEN ? AND ?", (dep, lo, hi)
            ).fetchall()
            slips: list[float] = []
            for f in conn.execute("SELECT side, price, costs_json FROM fills WHERE run_id = ? AND substr(ts_utc, 1, 10) BETWEEN ? AND ?", (dep, lo, hi)):
                try:
                    ref = json.loads(f["costs_json"] or "{}").get("_ref_price")
                except ValueError:
                    ref = None
                if ref and float(ref) > 0:
                    sign = 1.0 if str(f["side"]).upper().endswith("BUY") else -1.0
                    slips.append(sign * (float(f["price"]) - float(ref)) / float(ref) * 1e4)
            n = len(rows)
            deployments.append({
                "deployment_id": dep, "strategy_id": d["strategy_id"], "mode": d["mode"], "state": d["state"], "n_trades": n,
                "gross_pnl": sum(r["gross_pnl"] for r in rows), "costs": sum(r["costs"] for r in rows), "net_pnl": sum(r["net_pnl"] for r in rows),
                "win_rate_pct": (sum(1 for r in rows if r["net_pnl"] > 0) / n * 100) if n else None,
                "avg_slippage_bps": float(np.mean(slips)) if slips else None,
            })
        ks = [dict(r) for r in conn.execute(
            "SELECT layer, action, reason, actor, ts_utc, deployment_id FROM kill_switch_events WHERE substr(ts_utc, 1, 10) BETWEEN ? AND ? ORDER BY ts_utc", (lo, hi))]
        errs = conn.execute("SELECT COUNT(*) FROM deployment_logs WHERE level IN ('ERROR', 'CRITICAL') AND substr(ts, 1, 10) BETWEEN ? AND ?", (lo, hi)).fetchone()[0]
    return {
        "period": period, "window": {"from": lo, "to": hi}, "deployments": deployments,
        "totals": {"n_trades": sum(x["n_trades"] for x in deployments), "gross_pnl": sum(x["gross_pnl"] for x in deployments),
                   "costs": sum(x["costs"] for x in deployments), "net_pnl": sum(x["net_pnl"] for x in deployments)},
        "kill_switch_events": ks, "error_logs": int(errs),
    }


def _title(r: dict[str, Any]) -> str:
    w = r["window"]
    span = w["to"] if w["from"] == w["to"] else f"{w['from']} to {w['to']}"
    return f"{r['period'].capitalize()} report {span}"


def _money(x: float | None) -> str:
    return "—" if x is None else f"{x:+,.2f}"


def render_text(r: dict[str, Any]) -> str:
    lines = [_title(r), "", f"Net P&L {_money(r['totals']['net_pnl'])} over {r['totals']['n_trades']} trades (costs {r['totals']['costs']:,.2f})", ""]
    for d in r["deployments"]:
        slip = "—" if d["avg_slippage_bps"] is None else f"{d['avg_slippage_bps']:.1f} bps"
        lines.append(f"{d['strategy_id']} [{d['mode']}/{d['state']}] {d['deployment_id']}: {d['n_trades']} trades, net {_money(d['net_pnl'])}, slippage {slip}")
    lines += ["", f"Kill-switch events: {len(r['kill_switch_events'])}; error log lines: {r['error_logs']}"]
    lines += [f"  {e['ts_utc']} {e['action']} L{e['layer']}: {e['reason']}" for e in r["kill_switch_events"]]
    return "\n".join(lines)


def render_html(r: dict[str, Any]) -> str:
    e = html.escape
    def cell(v: float | None, fmt: str) -> str:
        return "—" if v is None else format(v, fmt)

    rows = "".join(
        f"<tr><td>{e(str(d['strategy_id']))}</td><td>{e(str(d['mode']))}/{e(str(d['state']))}</td><td>{d['n_trades']}</td>"
        f"<td style='text-align:right'>{_money(d['net_pnl'])}</td><td style='text-align:right'>{d['costs']:,.2f}</td>"
        f"<td style='text-align:right'>{cell(d['win_rate_pct'], '.0f')}%</td>"
        f"<td style='text-align:right'>{cell(d['avg_slippage_bps'], '.1f')}</td></tr>"
        for d in r["deployments"]
    )
    ks = "".join(f"<li>{e(str(k['ts_utc']))} {e(str(k['action']))} L{k['layer']}: {e(str(k['reason']))}</li>" for k in r["kill_switch_events"])
    t = r["totals"]
    return (
        f"<html><body style='font-family:monospace'><h2>{e(_title(r))}</h2>"
        f"<p>Net P&amp;L <b>{_money(t['net_pnl'])}</b> · {t['n_trades']} trades · costs {t['costs']:,.2f} (UTC days)</p>"
        "<table border='1' cellpadding='4' cellspacing='0'><tr><th>Strategy</th><th>Mode/State</th><th>Trades</th><th>Net</th><th>Costs</th><th>Win</th><th>Slip bps</th></tr>"
        f"{rows}</table><p>Kill-switch events: {len(r['kill_switch_events'])} · error log lines: {r['error_logs']}</p><ul>{ks}</ul></body></html>"
    )


def send_report(db, settings, day: date, period: str) -> dict[str, Any]:
    from ..execution.email_outbox import AlertOutbox

    r = build_report(db, day, period)
    body = render_text(r) + HTML_MARKER + render_html(r)
    aid = AlertOutbox(db, settings).enqueue(severity="info", subject=_title(r), body=body, dedupe_key=f"report:{period}:{day.isoformat()}")
    return {"queued": aid is not None, "alert_id": aid, "subject": _title(r)}
