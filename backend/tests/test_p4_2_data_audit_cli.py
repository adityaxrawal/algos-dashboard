"""Fix plan P4-2 — `algod data-audit [--fix] [--json]` (decisions D-19, D-24, D-25).

Holes per dataset: bars (P4-1), the NSE archive datasets (sessions inside a dataset's stored span never fetched or
stored as an error; final 404s are listed as missing at source) and the option cache (series never fetched, from
`fno-coverage`). Read-only unless `--fix`, which queues repairs for bars. Exit 0 when the audit ran, holes or not; the
last thing printed is a one-line totals object, which the nightly records as the step's summary."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

import pandas as pd
import pytest

from algo_dashboard import cli
from algo_dashboard.clock import ReplayClock
from algo_dashboard.data import fno_coverage
from algo_dashboard.data.calendar import NSECalendar
from algo_dashboard.data.layout import DataLayout
from algo_dashboard.data.nse_archives import IngestResult, NSEArchive
from algo_dashboard.db import Database
from algo_dashboard.ops.nightly import NSE_TIMEOUT_S, build_steps
from algo_dashboard.services import data_audit as da
from algo_dashboard.services import data_sync as ds

NOW = datetime(2026, 11, 27, 15, 0, tzinfo=timezone.utc)
DAYS = [d.isoformat() for d in NSECalendar().trading_days_between(date(2026, 11, 2), date(2026, 11, 20))]
HOLE = DAYS[5:8]


def _bars(days):
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in days]).tz_localize("Asia/Kolkata")
    n = len(idx)
    return pd.DataFrame({"open": [100.0] * n, "high": [101.0] * n, "low": [99.0] * n, "close": [100.5] * n,
                         "volume": [1000] * n}, index=idx)


class _Client:
    def __init__(self, frame):
        self.frame = frame

    def historical_daily(self, *a, **k):
        return self.frame


def _fake_fno(cache, ref, underlying, start, end, **kw):
    assert kw["probes"] == []  # probes are a gate concern, not holes
    missing = [{"day": "2026-11-03", "empty": [], "not_fetched": ["CE+1"]}] if underlying == "NIFTY" else []
    return {"underlying": underlying, "from": start.isoformat(), "to": end.isoformat(),
            "sessions": {"sessions": 10, "expected": 420, "written": 420 - len(missing), "empty": 3,
                         "not_fetched": len(missing), "incomplete_count": len(missing), "incomplete_sessions": missing}}


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    (tmp_path / "instruments").mkdir()
    (tmp_path / "instruments" / "NSE_EQ.csv").write_text(
        "exch_id,segment,security_id,underlying_symbol,series\nNSE,E,1,AAA,EQ\n")
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(fno_coverage, "coverage_report", _fake_fno)
    monkeypatch.setattr(cli, "_client", lambda s: (_ for _ in ()).throw(AssertionError("data-audit made a client")))
    return tmp_path


def _seed(data_dir):
    db = Database(data_dir / "algo.db")
    ds.enqueue(db, [ds.PlannedTask(40, 0, "AAA", "1", "NSE_EQ", "daily", DAYS[0], DAYS[-1], "backfill")])
    worker = ds.SyncWorker(db, data_dir, client_factory=lambda: _Client(_bars([d for d in DAYS if d not in HOLE])),
                           clock=ReplayClock(NOW), owner="t")
    assert worker.run_once() == "done"
    return db


def _repairs(db):
    with db.connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM sync_tasks WHERE kind = 'repair'").fetchone()[0]


def _last_json(out: str) -> dict:
    return json.loads(out.strip().splitlines()[-1])


def test_read_only_audit_reports_the_hole_and_exits_0(data_dir, capsys):
    db = _seed(data_dir)
    cli.main(["data-audit"])  # returns: exit 0
    out = capsys.readouterr().out
    totals = _last_json(out)
    assert totals["bars_holes"] == 1 and totals["bars_missing_days"] == 3
    assert totals["fno_not_fetched"] == 1 and totals["holes"] == 2
    assert "AAA daily" in out and "algod data-audit --fix" in out
    assert _repairs(db) == 0
    assert any(DataLayout(data_dir).reports().glob("data-audit-*.json"))


def test_fix_queues_the_repair_once(data_dir, capsys):
    db = _seed(data_dir)
    cli.main(["data-audit", "--fix"])
    assert _last_json(capsys.readouterr().out)["queued"] == 1
    cli.main(["data-audit", "--fix"])
    assert _last_json(capsys.readouterr().out)["queued"] == 0
    assert _repairs(db) == 1


def test_json_prints_the_whole_report(data_dir, capsys):
    _seed(data_dir)
    cli.main(["data-audit", "--json"])
    report = json.loads(capsys.readouterr().out)
    (series,) = report["bars"]["series"]
    assert series["holes"] == [{"from": HOLE[0], "to": HOLE[-1], "days": 3}]
    assert report["fno"]["NIFTY"]["fill"].startswith("algod fno-backfill --underlying NIFTY")
    assert report["summary"]["holes"] == 2


def test_an_empty_catalog_says_how_to_build_it(data_dir, capsys):
    Database(data_dir / "algo.db")
    cli.main(["data-audit"])
    out = capsys.readouterr().out
    assert "algod data-catalog --rebuild" in out
    assert _last_json(out)["catalog_empty"] is True


# ---- NSE datasets (D-24) --------------------------------------------------------------------------------------

def test_nse_holes_are_unfetched_or_failed_sessions_inside_the_stored_span(tmp_path):
    archive = NSEArchive(tmp_path, Database(tmp_path / "algo.db"), clock=ReplayClock(NOW))
    statuses = {DAYS[0]: "ok", DAYS[1]: "error", DAYS[3]: "not_published", DAYS[4]: "ok", DAYS[6]: "ok"}
    for d, s in statuses.items():  # DAYS[2] and DAYS[5] never attempted
        archive._record(IngestResult("bhavcopy", date.fromisoformat(d), s))
    rep = da.audit_nse(archive, da.session_state_fn(NSECalendar(), archive))["bhavcopy"]
    assert (rep["from"], rep["to"]) == (DAYS[0], DAYS[6])
    assert rep["holes"] == [{"from": DAYS[1], "to": DAYS[2], "days": 2}, {"from": DAYS[5], "to": DAYS[5], "days": 1}]
    assert rep["missing_at_source"] == [DAYS[3]]
    assert rep["fill"] == [f"algod nse-fetch bhavcopy --from {DAYS[1]} --to {DAYS[2]}",
                           f"algod nse-fetch bhavcopy --from {DAYS[5]} --to {DAYS[5]}"]


# ---- nightly (D-19, D-25) -----------------------------------------------------------------------------------

def test_the_nightly_ends_with_a_read_only_audit():
    step = build_steps("algod", date(2026, 12, 10))[-1]
    assert (step.name, step.argv, step.timeout_s) == ("data-audit", ["algod", "data-audit"], NSE_TIMEOUT_S)
