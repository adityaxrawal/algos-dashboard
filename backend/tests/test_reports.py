"""M15 — daily/weekly report: numbers from the database, safe HTML, and delivery as an HTML email through the SMTP outbox."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage

import pytest
from test_research_api import srv  # noqa: F401

from algo_dashboard.config import Settings
from algo_dashboard.db import Database
from algo_dashboard.execution.email_outbox import AlertOutbox
from algo_dashboard.services import reports


@pytest.fixture()
def db(tmp_path):
    d = Database(tmp_path / "algo.db")
    now = "2026-12-01T09:00:00Z"
    with d.transaction() as conn:
        for dep, strat, mode, state in (("dep-a", "mean-rev", "paper", "running"), ("dep-b", "<script>alert(1)</script>", "live", "stopped")):
            conn.execute("INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, created_at, updated_at) "
                         "VALUES (?, ?, ?, ?, '{}', '{}', '500000', ?, ?)", (dep, strat, mode, state, now, now))

        def trade(i, dep, day, net, gross, cost):
            conn.execute("INSERT INTO trades (trade_id, run_id, symbol, side, qty, entry_price, exit_price, entry_ts, exit_ts, gross_pnl, costs, net_pnl, branch, tag, reason) "
                         "VALUES (?, ?, 'X', 'BUY', 10, 100, 101, ?, ?, ?, ?, ?, NULL, 't', 'r')", (f"t{i}", dep, f"{day}T04:00:00+00:00", f"{day}T09:00:00+00:00", gross, cost, net))

        trade(1, "dep-a", "2026-12-01", 80.0, 100.0, 20.0)
        trade(2, "dep-a", "2026-12-01", -30.0, -10.0, 20.0)
        trade(3, "dep-a", "2026-11-27", 50.0, 70.0, 20.0)       # earlier in the week
        trade(4, "dep-b", "2026-12-01", 10.0, 30.0, 20.0)
        trade(5, "dep-a", "2026-10-01", 999.0, 999.0, 0.0)      # far outside any window
        for i, bps in enumerate((2.0, 4.0)):
            conn.execute("INSERT INTO orders (order_uid, run_id, correlation_id, symbol, security_id, segment, side, order_type, product, qty, remaining_qty, state, created_at, updated_at) "
                         "VALUES (?, 'dep-a', ?, 'X','1','NSE_EQ','BUY','MARKET','INTRADAY',10,0,'FILLED',?,?)", (f"o{i}", f"c{i}", now, now))
            conn.execute("INSERT INTO fills (fill_id, order_uid, run_id, symbol, side, qty, price, costs_json, ts_utc) VALUES (?, ?, 'dep-a','X','BUY',10,?,?,?)",
                         (f"f{i}", f"o{i}", 100 * (1 + bps / 10_000), json.dumps({"_ref_price": 100.0}), "2026-12-01T05:00:00+00:00"))
        conn.execute("INSERT INTO kill_switch_events (layer, action, reason, actor, ts_utc, deployment_id) VALUES (1, 'engage', 'drill', 'api', '2026-12-01T06:00:00Z', NULL)")
        conn.execute("INSERT INTO deployment_logs (deployment_id, ts, level, message) VALUES ('dep-a', '2026-12-01T06:00:00Z', 'ERROR', 'boom')")
    return d


def test_daily_numbers_per_deployment_and_in_total(db):
    r = reports.build_report(db, date(2026, 12, 1), "daily")
    assert r["period"] == "daily" and r["window"] == {"from": "2026-12-01", "to": "2026-12-01"}
    by = {d["deployment_id"]: d for d in r["deployments"]}
    assert by["dep-a"]["n_trades"] == 2 and by["dep-a"]["net_pnl"] == "50.00" and by["dep-a"]["gross_pnl"] == "90.00"
    assert by["dep-a"]["costs"] == "40.00" and by["dep-a"]["win_rate_pct"] == pytest.approx(50.0)
    assert by["dep-a"]["avg_slippage_bps"] == pytest.approx(3.0)
    assert by["dep-b"]["n_trades"] == 1 and by["dep-b"]["avg_slippage_bps"] is None
    assert r["totals"]["n_trades"] == 3 and r["totals"]["net_pnl"] == "60.00"


def test_weekly_window_adds_the_earlier_days_but_not_old_history(db):
    r = reports.build_report(db, date(2026, 12, 1), "weekly")
    assert r["window"] == {"from": "2026-11-25", "to": "2026-12-01"}
    by = {d["deployment_id"]: d for d in r["deployments"]}
    assert by["dep-a"]["n_trades"] == 3 and by["dep-a"]["net_pnl"] == "100.00"  # the 999 trade from October is excluded


def test_risk_events_and_errors_are_listed_and_idle_days_are_quiet(db):
    r = reports.build_report(db, date(2026, 12, 1), "daily")
    assert r["kill_switch_events"][0]["action"] == "engage" and r["kill_switch_events"][0]["reason"] == "drill"
    assert r["error_logs"] == 1
    quiet = reports.build_report(db, date(2026, 12, 15), "daily")
    assert quiet["totals"]["n_trades"] == 0 and quiet["kill_switch_events"] == [] and quiet["error_logs"] == 0


def test_bad_period_is_rejected(db):
    with pytest.raises(Exception, match="period"):
        reports.build_report(db, date(2026, 12, 1), "monthly")


def test_html_escapes_everything_it_prints(db):
    html = reports.render_html(reports.build_report(db, date(2026, 12, 1), "daily"))
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "mean-rev" in html and "Daily report" in html and "+50.00" in html.replace(",", "")


def test_sending_queues_one_html_email_and_is_idempotent_per_day(db, tmp_path):
    settings = Settings(smtp_user="u@example.com", smtp_password="x", smtp_recipients=["me@example.com"], data_dir=tmp_path)
    first = reports.send_report(db, settings, date(2026, 12, 1), "daily")
    again = reports.send_report(db, settings, date(2026, 12, 1), "daily")
    assert first["queued"] is True and again["queued"] is False  # same report twice = one email
    sent: list[EmailMessage] = []
    out = AlertOutbox(db, settings).flush(transport=lambda cfg, msg: sent.append(msg), now=datetime.now(timezone.utc) + timedelta(days=1), recipients=["me@example.com"])  # send_report enqueues at the real clock; flush must be later than that, whatever today is
    assert out["sent"] == 1
    msg = sent[0]
    assert msg.is_multipart() and "Daily report" in msg["Subject"]
    kinds = {p.get_content_type() for p in msg.iter_parts()}
    assert kinds == {"text/plain", "text/html"}
    html = next(p for p in msg.iter_parts() if p.get_content_type() == "text/html").get_content()
    assert "<table" in html and "<!--html-->" not in html
    plain = next(p for p in msg.iter_parts() if p.get_content_type() == "text/plain").get_content()
    assert "<table" not in plain and "mean-rev" in plain


def test_plain_alerts_go_out_as_formatted_html_with_plain_twin(db, tmp_path):
    settings = Settings(smtp_user="u@example.com", smtp_password="x", data_dir=tmp_path)
    box = AlertOutbox(db, settings)
    box.enqueue(severity="info", subject="hello", body="just text")
    sent: list[EmailMessage] = []
    box.flush(transport=lambda cfg, msg: sent.append(msg), recipients=["me@example.com"])
    parts = {p.get_content_type(): p.get_content() for p in sent[0].iter_parts()}
    assert "just text" in parts["text/plain"] and "just text" in parts["text/html"] and "<table" not in parts["text/plain"]


def test_http_report_endpoints(srv):  # noqa: F811
    """RPT-01/02 over the real app: validation and the queued email."""
    import requests

    base = f"{srv.base}/api/v1/reports"
    ok = requests.get(base, params={"period": "weekly", "date": "2026-12-01"}, timeout=10)
    assert ok.status_code == 200 and ok.json()["window"] == {"from": "2026-11-25", "to": "2026-12-01"}
    assert requests.get(base, params={"period": "monthly"}, timeout=10).status_code == 400
    assert requests.get(base, params={"date": "01-12-2026"}, timeout=10).status_code == 400
    sent = requests.post(f"{base}/send", params={"date": "2026-12-01"}, timeout=10)
    assert sent.status_code == 200 and sent.json()["queued"] is True
    assert requests.post(f"{base}/send", params={"date": "2026-12-01"}, timeout=10).json()["queued"] is False


def _sleeve_setup(db):
    """dep-c: a live F&O deployment halved by the edge monitor; the live breakers' last state in drawdown_breakers."""
    now = "2026-12-01T09:00:00Z"
    cfg = {"instrument_ids": ["NSE_FNO:NIFTY"], "size_factor": 0.5,
           "edge": {"status": "below", "sessions": 14, "cum_return": -0.061, "p5": -0.04, "p95": 0.07, "halved_on": "2026-12-01"}}
    with db.transaction() as conn:
        conn.execute("INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, created_at, updated_at) "
                     "VALUES ('dep-c', 'opt-sell', 'live', 'running', ?, '{}', '250000', ?, ?)", (json.dumps(cfg), now, now))
        conn.execute("INSERT INTO trades (trade_id, run_id, symbol, side, qty, entry_price, exit_price, entry_ts, exit_ts, gross_pnl, costs, net_pnl, branch, tag, reason) "
                     "VALUES ('t9', 'dep-c', 'X', 'SELL', 75, 100, 110, '2026-12-01T04:00:00+00:00', '2026-12-01T09:00:00+00:00', -700, 50, -750, NULL, 't', 'r')")
        for scope, dd, lim, cur, peak in (("account", 4.2, 15.0, 239000.0, 249500.0), ("fno", 6.5, 20.0, 233750.0, 250000.0),
                                          ("equity", 0.0, 15.0, 0.0, 0.0)):
            conn.execute("INSERT INTO drawdown_breakers (scope, peak_equity, current_equity, drawdown_pct, limit_pct, tripped, updated_at) "
                         "VALUES (?, ?, ?, ?, ?, 0, ?)", (scope, peak, cur, dd, lim, now))


def test_sleeve_pnl_and_drawdown_against_the_stop(db):
    _sleeve_setup(db)
    r = reports.build_report(db, date(2026, 12, 1), "daily")
    by = {(s["sleeve"], s["mode"]): s for s in r["sleeves"]}
    assert by[("equity", "paper")]["net_pnl"] == "50.00" and by[("equity", "paper")]["n_trades"] == 2
    assert by[("equity", "live")]["net_pnl"] == "10.00"
    fno = by[("fno", "live")]
    assert fno["net_pnl"] == "-750.00" and fno["drawdown_pct"] == 6.5 and fno["stop_pct"] == 20.0
    assert fno["dd_used_pct"] == pytest.approx(32.5)  # 6.5 of the 20 % stop
    assert by[("equity", "paper")].get("drawdown_pct") is None  # breakers cover the live account only
    assert r["account"] == {"drawdown_pct": 4.2, "stop_pct": 15.0, "dd_used_pct": pytest.approx(28.0), "tripped": False}


def test_strategy_band_positions_from_the_edge_monitor(db):
    _sleeve_setup(db)
    r = reports.build_report(db, date(2026, 12, 1), "daily")
    [b] = r["bands"]
    assert b["strategy_id"] == "opt-sell" and b["status"] == "below" and b["size_factor"] == 0.5
    assert b["cum_return"] == -0.061 and b["p5"] == -0.04 and b["sessions"] == 14
    text = reports.render_text(r)
    assert "F&O sleeve [live]" in text and "DD 6.50% of 20% stop" in text
    assert "opt-sell" in text and "BELOW band" in text and "-6.10%" in text and "size ×0.5" in text
    html_out = reports.render_html(r)
    assert "Sleeves" in html_out and "Strategy bands" in html_out
