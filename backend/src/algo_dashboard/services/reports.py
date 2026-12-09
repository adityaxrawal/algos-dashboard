"""Daily / weekly report: per-deployment P&L, costs, slippage, risk events — from the database only.

M23.2 (QS-MON-04): per-sleeve P&L (equity / F&O, by mode) with the live sleeves' drawdown against their stop (the M21
breakers' last state, read without re-evaluating), and each tested deployment's position in its edge-decay band (M23.1).

Days are UTC dates of `exit_ts` (the store keeps UTC). Money is summed from the stored trade rows; nothing is recomputed from
prices. HTML output escapes every value (strategy ids are user-supplied). Delivery goes through the SMTP outbox as one
multipart (plain + HTML) message; the same period is queued at most once while pending.
"""

from __future__ import annotations

import html
import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import numpy as np

from ..errors import AppError

PERIODS = {"daily": 1, "weekly": 7}
HTML_MARKER = "\n<!--html-->\n"


def _dec(x: float | Decimal | str) -> str:
    return f"{Decimal(str(x)):.2f}"


def build_report(db, day: date, period: str) -> dict[str, Any]:
    if period not in PERIODS:
        raise AppError("period must be 'daily' or 'weekly'", error_code="INVALID_PARAMS", http_status=400)
    start = day - timedelta(days=PERIODS[period] - 1)
    lo, hi = start.isoformat(), day.isoformat()
    deployments: list[dict[str, Any]] = []
    tot_gross = Decimal(0)
    tot_costs = Decimal(0)
    tot_net = Decimal(0)
    with db.connection() as conn:
        for d in conn.execute("SELECT deployment_id, strategy_id, mode, state, config_json FROM deployments ORDER BY created_at, deployment_id").fetchall():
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
            g = sum((Decimal(str(r["gross_pnl"])) for r in rows), Decimal(0))
            c = sum((Decimal(str(r["costs"])) for r in rows), Decimal(0))
            net = sum((Decimal(str(r["net_pnl"])) for r in rows), Decimal(0))
            tot_gross += g
            tot_costs += c
            tot_net += net
            deployments.append({
                "deployment_id": dep, "strategy_id": d["strategy_id"], "mode": d["mode"], "state": d["state"], "n_trades": n,
                "gross_pnl": _dec(g), "costs": _dec(c), "net_pnl": _dec(net),
                "win_rate_pct": (sum(1 for r in rows if Decimal(str(r["net_pnl"])) > 0) / n * 100) if n else None,
                "avg_slippage_bps": float(np.mean(slips)) if slips else None,
                "_cfg": d["config_json"],
            })
        ks = [dict(r) for r in conn.execute(
            "SELECT layer, action, reason, actor, ts_utc, deployment_id FROM kill_switch_events WHERE substr(ts_utc, 1, 10) BETWEEN ? AND ? ORDER BY ts_utc", (lo, hi))]
        errs = conn.execute("SELECT COUNT(*) FROM deployment_logs WHERE level IN ('ERROR', 'CRITICAL') AND substr(ts, 1, 10) BETWEEN ? AND ?", (lo, hi)).fetchone()[0]
        breakers = {r["scope"]: dict(r) for r in conn.execute("SELECT scope, drawdown_pct, limit_pct, tripped FROM drawdown_breakers")}
    sleeves, bands = _sleeves_and_bands(deployments, breakers, lo)
    return {
        "period": period, "window": {"from": lo, "to": hi}, "deployments": deployments,
        "totals": {"n_trades": sum(x["n_trades"] for x in deployments), "gross_pnl": _dec(tot_gross),
                   "costs": _dec(tot_costs), "net_pnl": _dec(tot_net)},
        "kill_switch_events": ks, "error_logs": int(errs),
        "sleeves": sleeves, "account": _dd(breakers.get("account")), "bands": bands,
    }


SLEEVE_LABELS = {"equity": "Equity sleeve", "fno": "F&O sleeve"}


def _dd(b: dict[str, Any] | None) -> dict[str, Any] | None:
    """A breaker's drawdown against its stop (`dd_used_pct` = share of the stop already used)."""
    if not b:
        return None
    dd, lim = float(b["drawdown_pct"]), float(b["limit_pct"])
    return {"drawdown_pct": round(dd, 2), "stop_pct": lim, "dd_used_pct": round(dd / lim * 100, 1) if lim else None,
            "tripped": bool(b["tripped"])}


def _sleeves_and_bands(deployments: list[dict[str, Any]], breakers: dict[str, dict[str, Any]], lo: str):
    from .drawdown_breaker import sleeve_for_config

    agg: dict[tuple[str, str], dict[str, Any]] = {}
    bands: list[dict[str, Any]] = []
    for d in deployments:
        try:
            cfg = json.loads(d.pop("_cfg") or "{}")
        except ValueError:
            cfg = {}
        sleeve = sleeve_for_config(cfg)
        a = agg.setdefault((sleeve, d["mode"]), {"n": 0, "g": Decimal(0), "c": Decimal(0), "net": Decimal(0), "deps": 0})
        a["n"] += d["n_trades"]
        a["g"] += Decimal(d["gross_pnl"])
        a["c"] += Decimal(d["costs"])
        a["net"] += Decimal(d["net_pnl"])
        a["deps"] += 1
        edge = cfg.get("edge") or {}
        recent = str(edge.get("judged_session") or "") >= lo
        if edge and (d["state"] != "stopped" or recent):
            bands.append({"deployment_id": d["deployment_id"], "strategy_id": d["strategy_id"], "mode": d["mode"],
                          "state": d["state"], "status": edge.get("status"), "sessions": edge.get("sessions"),
                          "cum_return": edge.get("cum_return"), "p5": edge.get("p5"), "p95": edge.get("p95"),
                          "size_factor": float(cfg.get("size_factor", 1.0)), "halved_on": edge.get("halved_on"),
                          "stopped_on": edge.get("stopped_on")})
    sleeves = []
    for (sleeve, mode), a in sorted(agg.items(), key=lambda kv: (kv[0][1] != "live", kv[0][0])):
        row = {"sleeve": sleeve, "label": SLEEVE_LABELS.get(sleeve, sleeve), "mode": mode, "deployments": a["deps"],
               "n_trades": a["n"], "gross_pnl": _dec(a["g"]), "costs": _dec(a["c"]), "net_pnl": _dec(a["net"])}
        if mode == "live":  # the M21 breakers cover the live account only
            row.update(_dd(breakers.get(sleeve)) or {})
        sleeves.append(row)
    return sleeves, bands


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{x * 100:+.2f}%"


def _sleeve_line(s: dict[str, Any]) -> str:
    dd = f", DD {s['drawdown_pct']:.2f}% of {s['stop_pct']:g}% stop" if s.get("drawdown_pct") is not None else ""
    return f"{s['label']} [{s['mode']}]: {s['deployments']} deployment(s), {s['n_trades']} trades, net {_money(s['net_pnl'])}{dd}"


def _band_line(b: dict[str, Any]) -> str:
    status = str(b["status"] or "?").upper()
    where = (f"{_pct(b['cum_return'])} vs band {_pct(b['p5'])}…{_pct(b['p95'])} after {b['sessions']} sessions"
             if b.get("p5") is not None else f"{b['sessions']} sessions")
    size = f", size ×{b['size_factor']:g}" if b["size_factor"] < 1 else ""
    return f"{b['strategy_id']} [{b['mode']}] {b['deployment_id']}: {status} band, {where}{size}"


def _title(r: dict[str, Any]) -> str:
    w = r["window"]
    span = w["to"] if w["from"] == w["to"] else f"{w['from']} to {w['to']}"
    return f"{r['period'].capitalize()} report {span}"


def _money(x: float | Decimal | str | None) -> str:
    return "—" if x is None else f"{Decimal(str(x)):+,.2f}"


def _plain_money(x: float | Decimal | str) -> str:
    return f"{Decimal(str(x)):,.2f}"


def render_text(r: dict[str, Any]) -> str:
    lines = [_title(r), "", f"Net P&L {_money(r['totals']['net_pnl'])} over {r['totals']['n_trades']} trades (costs {_plain_money(r['totals']['costs'])})", ""]
    for d in r["deployments"]:
        slip = "—" if d["avg_slippage_bps"] is None else f"{d['avg_slippage_bps']:.1f} bps"
        lines.append(f"{d['strategy_id']} [{d['mode']}/{d['state']}] {d['deployment_id']}: {d['n_trades']} trades, net {_money(d['net_pnl'])}, slippage {slip}")
    if r.get("sleeves"):
        lines += ["", "Sleeves"] + [f"  {_sleeve_line(s)}" for s in r["sleeves"]]
        if r.get("account"):
            a = r["account"]
            lines.append(f"  Account [live]: DD {a['drawdown_pct']:.2f}% of {a['stop_pct']:g}% stop{' — TRIPPED' if a['tripped'] else ''}")
    if r.get("bands"):
        lines += ["", "Strategy bands (edge decay)"] + [f"  {_band_line(b)}" for b in r["bands"]]
    lines += ["", f"Kill-switch events: {len(r['kill_switch_events'])}; error log lines: {r['error_logs']}"]
    lines += [f"  {e['ts_utc']} {e['action']} L{e['layer']}: {e['reason']}" for e in r["kill_switch_events"]]
    return "\n".join(lines)


def render_html(r: dict[str, Any]) -> str:
    e = html.escape
    def cell(v: float | None, fmt: str) -> str:
        return "—" if v is None else format(v, fmt)

    rows = "".join(
        f"<tr><td>{e(str(d['strategy_id']))}</td><td>{e(str(d['mode']))}/{e(str(d['state']))}</td><td>{d['n_trades']}</td>"
        f"<td style='text-align:right'>{_money(d['net_pnl'])}</td><td style='text-align:right'>{_plain_money(d['costs'])}</td>"
        f"<td style='text-align:right'>{cell(d['win_rate_pct'], '.0f')}%</td>"
        f"<td style='text-align:right'>{cell(d['avg_slippage_bps'], '.1f')}</td></tr>"
        for d in r["deployments"]
    )
    ks = "".join(f"<li>{e(str(k['ts_utc']))} {e(str(k['action']))} L{k['layer']}: {e(str(k['reason']))}</li>" for k in r["kill_switch_events"])
    t = r["totals"]
    sleeves = "".join(f"<li>{e(_sleeve_line(s))}</li>" for s in r.get("sleeves", []))
    if r.get("account"):
        a = r["account"]
        sleeves += f"<li>Account [live]: DD {a['drawdown_pct']:.2f}% of {a['stop_pct']:g}% stop{' — TRIPPED' if a['tripped'] else ''}</li>"
    bands = "".join(f"<li>{e(_band_line(b))}</li>" for b in r.get("bands", []))
    extra = (f"<h3>Sleeves</h3><ul>{sleeves}</ul>" if sleeves else "") + (f"<h3>Strategy bands</h3><ul>{bands}</ul>" if bands else "")
    return (
        f"<html><body style='font-family:monospace'><h2>{e(_title(r))}</h2>"
        f"<p>Net P&amp;L <b>{_money(t['net_pnl'])}</b> · {t['n_trades']} trades · costs {_plain_money(t['costs'])} (UTC days)</p>"
        "<table border='1' cellpadding='4' cellspacing='0'><tr><th>Strategy</th><th>Mode/State</th><th>Trades</th><th>Net</th><th>Costs</th><th>Win</th><th>Slip bps</th></tr>"
        f"{rows}</table>{extra}<p>Kill-switch events: {len(r['kill_switch_events'])} · error log lines: {r['error_logs']}</p><ul>{ks}</ul></body></html>"
    )


def send_report(db, settings, day: date, period: str) -> dict[str, Any]:
    from ..execution.email_outbox import AlertOutbox

    r = build_report(db, day, period)
    body = render_text(r) + HTML_MARKER + render_html(r)
    aid = AlertOutbox(db, settings).enqueue(severity="info", subject=_title(r), body=body, dedupe_key=f"report:{period}:{day.isoformat()}")
    return {"queued": aid is not None, "alert_id": aid, "subject": _title(r)}
