"""Frontend plan F2 — MIS-1/PAR-8/MIS-5: data health from the stores, the ingest log and the nightly status file.

Owner decisions (2026-12-05): the nightly job also fetches Dhan daily/5-min bars and writes a status file; a red
dataset or a failed nightly run queues one operator email per day through the alert outbox.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pandas as pd
import requests
import test_backtest_api as _api
from test_backtest_api import _LocalUvicorn

import algo_dashboard.api as api_mod
from algo_dashboard.data.calendar import NSECalendar
from algo_dashboard.db import Database
from algo_dashboard.services import data_health as dh

env = _api.env
CAL = NSECalendar()
# Sat 2026-12-05 11:00 IST. Last trading day = Fri 12-04.
NOW = datetime(2026, 12, 5, 5, 30, tzinfo=timezone.utc)


def _ingest(
    db: Database, dataset: str, day: str, status: str = "ok", error: str = ""
) -> None:
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO nse_ingests (dataset, trade_date, status, rows, sha256, raw_path, error, fetched_at) VALUES (?,?,?,?,?,?,?,?)",
            (dataset, day, status, 10, "", "", error, NOW.isoformat()),
        )


def _bars(root, tf: str, symbol: str, last_day: str, n: int = 3) -> None:
    (root / tf).mkdir(parents=True, exist_ok=True)
    idx = pd.date_range(
        end=pd.Timestamp(last_day, tz="Asia/Kolkata") + pd.Timedelta(hours=9),
        periods=n,
        freq="D",
    ).tz_convert("UTC")
    pd.DataFrame(
        {
            "open": 1.0,
            "high": 1.0,
            "low": 1.0,
            "close": 1.0,
            "volume": 1,
            "timestamp": idx,
        }
    ).to_parquet(root / tf / f"{symbol}.parquet")


def _ds(health: dict, ds_id: str) -> dict:
    return next(d for d in health["datasets"] if d["id"] == ds_id)


def test_current_dataset_is_green_and_one_day_behind_is_amber(tmp_path):
    db = Database(tmp_path / "algo.db")
    _ingest(db, "bhavcopy", "2026-12-04")
    _ingest(db, "index_close", "2026-12-03")  # a day behind
    h = dh.compute(tmp_path, db, CAL, NOW, home=tmp_path / "home")
    assert (
        _ds(h, "bhavcopy")["status"] == "green" and _ds(h, "bhavcopy")["lag_days"] == 0
    )
    assert _ds(h, "bhavcopy")["expected_date"] == "2026-12-04"
    assert (
        _ds(h, "index_close")["status"] == "amber"
        and _ds(h, "index_close")["lag_days"] == 1
    )


def test_two_trading_days_behind_is_red_and_a_holiday_is_not_lag(tmp_path):
    db = Database(tmp_path / "algo.db")
    _ingest(db, "bhavcopy", "2026-12-02")  # Wed; Thu+Fri missing -> 2 trading days
    h = dh.compute(tmp_path, db, CAL, NOW, home=tmp_path / "home")
    d = _ds(h, "bhavcopy")
    assert d["status"] == "red" and d["lag_days"] == 2
    assert h["summary"]["status"] == "red" and "bhavcopy" in h["summary"]["red"]
    # Mon 2026-01-26 is a holiday: on Tue 01-27 at 08:00 IST the newest published session is Fri 01-23, so no lag.
    morning = datetime(2026, 1, 27, 2, 30, tzinfo=timezone.utc)
    db2 = Database(tmp_path / "h.db")
    _ingest(db2, "bhavcopy", "2026-01-23")
    h2 = dh.compute(tmp_path, db2, CAL, morning, home=tmp_path / "home")
    assert (
        _ds(h2, "bhavcopy")["expected_date"] == "2026-01-23"
        and _ds(h2, "bhavcopy")["lag_days"] == 0
    )


def test_an_error_in_the_log_makes_it_red_even_when_current(tmp_path):
    db = Database(tmp_path / "algo.db")
    _ingest(db, "bhavcopy", "2026-12-04")
    _ingest(db, "bhavcopy", "2026-12-03", "error", "HTTP 500")
    h = dh.compute(tmp_path, db, CAL, NOW, home=tmp_path / "home")
    d = _ds(h, "bhavcopy")
    assert d["status"] == "red" and d["errors"] == 1 and "HTTP 500" in d["error_sample"]


def test_dataset_with_no_data_is_missing_not_red(tmp_path):
    h = dh.compute(
        tmp_path, Database(tmp_path / "algo.db"), CAL, NOW, home=tmp_path / "home"
    )
    assert _ds(h, "participant_oi")["status"] == "missing"
    # Missing never turns red; the only warning at NOW is the holiday list ending 2026-12-31 (M32.10).
    assert h["summary"]["red"] == [] and h["summary"]["amber"] == ["calendar"]


def test_unmonitored_datasets_never_turn_the_summary_red(tmp_path):
    db = Database(tmp_path / "algo.db")
    _ingest(
        db, "fo_bhavcopy", "2026-11-20"
    )  # long stale, but not part of the nightly job
    h = dh.compute(tmp_path, db, CAL, NOW, home=tmp_path / "home")
    d = _ds(h, "fo_bhavcopy")
    assert d["monitored"] is False and d["status"] == "red"
    assert "fo_bhavcopy" not in h["summary"]["red"]


def test_dhan_bars_use_the_median_symbol_so_a_partial_fetch_is_red(tmp_path):
    for s in ("NIFTY", "AAA", "BBB"):
        _bars(tmp_path, "daily", s, "2026-12-01")
    _bars(tmp_path, "daily", "FRESH", "2026-12-04")  # only one symbol was refreshed
    h = dh.compute(
        tmp_path, Database(tmp_path / "algo.db"), CAL, NOW, home=tmp_path / "home"
    )
    d = _ds(h, "dhan_daily")
    assert d["last_date"] == "2026-12-01" and d["status"] == "red" and d["symbols"] == 4
    assert d["newest_date"] == "2026-12-04" and d["behind"] == 3


def test_dhan_bars_current_is_green_and_inventory_has_rows(tmp_path):
    for s in ("NIFTY", "AAA"):
        _bars(tmp_path, "daily", s, "2026-12-04", n=5)
    h = dh.compute(
        tmp_path, Database(tmp_path / "algo.db"), CAL, NOW, home=tmp_path / "home"
    )
    d = _ds(h, "dhan_daily")
    assert (
        d["status"] == "green" and d["rows"] == 10 and d["first_date"] <= d["last_date"]
    )


def test_nightly_card_reads_the_status_file_and_log_tail(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "nightly-2026-12-04.log").write_text(
        "\n".join(f"line {i}" for i in range(40))
    )
    (logs / "nightly-status.json").write_text(
        json.dumps(
            {
                "state": "failed",
                "started_at": "2026-12-04T16:30:00+00:00",
                "ended_at": "2026-12-04T17:10:00+00:00",
                "exit_code": 1,
                "log": "nightly-2026-12-04.log",
                "steps": [
                    {"name": "nse-fetch", "rc": 0, "seconds": 60},
                    {"name": "fetch-history daily", "rc": 1, "seconds": 5},
                ],
            }
        )
    )
    h = dh.compute(
        tmp_path, Database(tmp_path / "algo.db"), CAL, NOW, home=tmp_path / "home"
    )
    n = h["nightly"]
    assert n["state"] == "failed" and n["exit_code"] == 1 and n["installed"] is False
    assert n["log_tail"][-1] == "line 39" and len(n["log_tail"]) == 20
    assert [s["name"] for s in n["steps"]] == ["nse-fetch", "fetch-history daily"]
    assert n["next_run"] == "2026-12-07T22:00:00+05:30"  # Mon: Sat/Sun skipped
    assert h["summary"]["status"] == "red" and "nightly" in h["summary"]["red"]


def test_nightly_installed_when_the_launch_agent_exists(tmp_path):
    agents = tmp_path / "home" / "Library" / "LaunchAgents"
    agents.mkdir(parents=True)
    (agents / "com.algod.nightly.plist").write_text("x")
    h = dh.compute(
        tmp_path, Database(tmp_path / "algo.db"), CAL, NOW, home=tmp_path / "home"
    )
    assert h["nightly"]["installed"] is True and h["nightly"]["state"] == "never"


def test_coverage_drilldown_marks_each_day(tmp_path):
    db = Database(tmp_path / "algo.db")
    for day, st in (
        ("2026-12-01", "ok"),
        ("2026-12-02", "ok"),
        ("2026-12-03", "error"),
    ):
        _ingest(db, "bhavcopy", day, st, "boom" if st == "error" else "")
    d = dh.dataset_detail(tmp_path, db, CAL, NOW, "bhavcopy", days=6)
    cov = {c["date"]: c["status"] for c in d["coverage"]}
    assert cov["2026-12-01"] == "ok" and cov["2026-12-03"] == "error"
    assert cov["2026-12-04"] == "missing"  # a trading day with no row
    assert cov["2026-12-05"] == "closed"  # Saturday
    assert d["errors"][0]["error"] == "boom"
    assert d["counts"]["ok"] == 2


def test_alerts_one_email_per_red_dataset_per_day(tmp_path):
    from algo_dashboard.execution.email_outbox import AlertOutbox

    db = Database(tmp_path / "algo.db")
    _ingest(db, "bhavcopy", "2026-12-01")
    h = dh.compute(tmp_path, db, CAL, NOW, home=tmp_path / "home")
    outbox = AlertOutbox(db)
    assert dh.queue_alerts(db, outbox, h, NOW) == 1
    assert dh.queue_alerts(db, outbox, h, NOW) == 0  # same day: deduped, even once sent
    with db.connection() as conn:
        conn.execute("UPDATE alerts_outbox SET status='SENT'")
    assert dh.queue_alerts(db, outbox, h, NOW) == 0
    tomorrow = datetime(2026, 12, 6, 5, 30, tzinfo=timezone.utc)
    assert dh.queue_alerts(db, outbox, h, tomorrow) == 1


def test_http_health_detail_and_report(env):
    reports = env / "data" / "reports"
    reports.mkdir(parents=True)
    (reports / "data-check-2026-12-04.txt").write_text("all good")
    with _LocalUvicorn(api_mod.app) as srv:
        base = srv.base_url + "/api/v1/data"
        h = requests.get(f"{base}/health", timeout=10).json()
        assert {"datasets", "nightly", "token", "report", "summary"} <= set(h)
        assert h["report"]["name"] == "data-check-2026-12-04.txt"
        assert (
            requests.get(f"{base}/reports/data-check-2026-12-04.txt", timeout=5).text
            == "all good"
        )
        assert (
            requests.get(f"{base}/reports/..%2Falgo.db", timeout=5).status_code == 404
        )
        assert requests.get(f"{base}/reports/notes.txt", timeout=5).status_code == 404
        d = requests.get(
            f"{base}/health/bhavcopy", params={"days": 14}, timeout=10
        ).json()
        assert d["dataset"] == "bhavcopy" and len(d["coverage"]) == 14
        assert requests.get(f"{base}/health/nope", timeout=5).status_code == 404


# ---- M26.6: Dhan margin sheet ------------------------------------------------------------------------------------------


def _margins(root, day: str, diff: dict | None = None) -> None:
    folder = root / "reference" / "margins" / day
    folder.mkdir(parents=True)
    (folder / "leverage.parquet").write_bytes(b"x")
    (folder / "surveillance.parquet").write_bytes(b"x")
    if diff is not None:
        (root / "reports").mkdir(exist_ok=True)
        (root / "reports" / f"margins-import-{day}.json").write_text(json.dumps(
            {"day": day, "previous": "2026-12-03", "leverage_rows": 4506, "surveillance_rows": 1460, "diff": diff}))


def test_margin_snapshot_from_the_last_session_is_green_with_its_diff_size(tmp_path):
    db = Database(tmp_path / "algo.db")
    _margins(tmp_path, "2026-12-04", {"leverage": {"added": ["A"], "removed": [], "changed": [{"symbol": "B"}]},
                                      "surveillance": {"added": ["NSE ASM C"], "removed": ["NSE GSM D"], "changed": []}})
    m = _ds(dh.compute(tmp_path, db, CAL, NOW, home=tmp_path / "home"), "margins")
    assert m["status"] == "green" and m["last_date"] == "2026-12-04" and m["monitored"] is True
    assert m["rows"] == 4506 and m["last_diff"] == {"leverage": 2, "surveillance": 2}


def test_a_stale_margin_snapshot_is_red_and_none_is_missing(tmp_path):
    db = Database(tmp_path / "algo.db")
    assert _ds(dh.compute(tmp_path, db, CAL, NOW, home=tmp_path / "home"), "margins")["status"] == "missing"
    _margins(tmp_path, "2026-12-01")
    m = _ds(dh.compute(tmp_path, db, CAL, NOW, home=tmp_path / "home"), "margins")
    assert m["status"] == "red" and m["lag_days"] == 3 and m["last_diff"] is None


# ---- M25.9: the M25 reference datasets (F&O margin sample, event calendar) -------------------------------------------


def test_fno_margin_sample_row_shows_the_newest_sample_and_none_is_missing(tmp_path):
    row = dh._fno_margin_sample(tmp_path)
    assert row["id"] == "fno_margin_sample" and row["status"] == "missing" and row["monitored"] is False
    folder = tmp_path / "reference" / "margins" / "fno"
    folder.mkdir(parents=True)
    for day, in_session in (("2026-12-03", True), ("2026-12-04", False)):
        (folder / f"{day}.json").write_text(json.dumps({"date": day, "in_session": in_session, "underlyings": {"NIFTY": {}, "BANKNIFTY": {}}}))
    (folder / "notes.txt").write_text("x")
    row = dh._fno_margin_sample(tmp_path)
    assert row["status"] == "info" and row["last_date"] == "2026-12-04" and row["rows"] == 2
    assert row["in_session"] is False  # taken outside market hours: shown, the operator decides


def _events(root, *days: str) -> None:
    cfg = root.parent / "config"
    cfg.mkdir(exist_ok=True)
    lines = ["date,type,label,source"] + [f"{d},rbi_policy,RBI MPC,https://rbi.org.in" for d in days]
    (cfg / "events.csv").write_text("\n".join(lines) + "\n")


def test_event_calendar_row_turns_amber_when_the_listed_events_run_out(tmp_path, monkeypatch):
    # With no config/ beside the data dir the row falls back to ./config (as the API does): run from tmp_path so the
    # repository's own config/events.csv is not found when pytest starts at the repo root.
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "data"
    root.mkdir()
    assert dh._events_calendar(root, NOW)["status"] == "missing"
    _events(root, "2026-02-01", "2027-06-04")
    row = dh._events_calendar(root, NOW)
    assert row["id"] == "events" and row["monitored"] is False
    assert row["status"] == "green" and row["last_date"] == "2027-06-04" and row["rows"] == 2 and row["days_left"] == 181
    _events(root, "2026-02-01", "2026-12-20")
    assert dh._events_calendar(root, NOW)["status"] == "amber"  # within 30 days
    _events(root, "2026-02-01")
    assert dh._events_calendar(root, NOW)["status"] == "red"  # nothing ahead: event-aware strategies skip nothing
    (root.parent / "config" / "events.csv").write_text("date,type,label,source\nnot-a-date,rbi_policy,x,https://x\n")
    bad = dh._events_calendar(root, NOW)
    assert bad["status"] == "red" and "row 1" in bad["error_sample"]
