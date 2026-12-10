"""Fix plan P6-3 — scheduled reconciliation: `algod data-reconcile` (a read-only nightly step) compares Dhan's daily
closes with NSE's official ones: NIFTY and BANKNIFTY index closes (options settle on them) and a deterministic sample
of equities against the bhavcopy. Its report feeds a `reconciliation` row in data-health: red on an index mismatch,
amber on an equity mismatch or a stale report."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

import pandas as pd
import pytest

from algo_dashboard import cli
from algo_dashboard.clock import ReplayClock
from algo_dashboard.data.calendar import NSECalendar
from algo_dashboard.data.nse_archives import IngestResult, NSEArchive
from algo_dashboard.data.store import BarStore
from algo_dashboard.db import Database
from algo_dashboard.services import data_health, reconcile

NOW = datetime(2026, 12, 10, 17, 0, tzinfo=timezone.utc)  # 22:30 IST, Thursday
DAYS = [date(2026, 12, 8), date(2026, 12, 9), date(2026, 12, 10)]


def _bars(closes):
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in DAYS]).tz_localize("Asia/Kolkata")
    return pd.DataFrame({"open": closes, "high": closes, "low": closes, "close": closes, "volume": 1}, index=idx)


def _put(arch, dataset, day, frame):
    arch._write_parsed(dataset, day, frame)
    arch._record(IngestResult(dataset, day, "ok", rows=len(frame)))


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_clock", lambda: ReplayClock(NOW))
    store = BarStore(tmp_path)
    store.save("NIFTY", _bars([100.0, 101.0, 102.0]), "daily", raw=False)
    store.save("BANKNIFTY", _bars([200.0, 201.0, 202.0]), "daily", raw=False)
    store.save("AAA", _bars([10.0, 11.0, 12.0]), "daily", raw=False)
    arch = NSEArchive(tmp_path, Database(tmp_path / "algo.db"), clock=ReplayClock(NOW))
    for d, n, b, a in zip(DAYS, [100.0, 101.0, 102.0], [200.0, 201.0, 202.0], [10.0, 11.0, 12.0], strict=True):
        _put(arch, "index_close", d, pd.DataFrame({"index_name": ["Nifty 50", "Nifty Bank"], "open": [n, b],
                                                   "high": [n, b], "low": [n, b], "close": [n, b]}))
        _put(arch, "bhavcopy", d, pd.DataFrame({"symbol": ["AAA"], "series": ["EQ"], "close": [a]}))
    return tmp_path, arch


def test_clean_data_reconciles(world):
    root, arch = world
    rep = reconcile.run(root, arch, date(2026, 12, 10), window_days=10)
    assert rep["index_mismatches"] == 0 and rep["equity_mismatches"] == 0
    assert rep["index"]["NIFTY"]["compared"] == 3 and rep["equity"]["compared"] == 3


def test_index_and_equity_mismatches_are_listed(world):
    root, arch = world
    BarStore(root).save("NIFTY", _bars([100.0, 150.0, 102.0]), "daily", raw=False)
    BarStore(root).save("AAA", _bars([10.0, 11.0, 13.0]), "daily", raw=False)  # 8% off on the last day
    rep = reconcile.run(root, arch, date(2026, 12, 10), window_days=10)
    assert rep["index_mismatches"] == 1 and rep["equity_mismatches"] == 1
    assert rep["equity"]["mismatches"][0]["symbol"] == "AAA"


def test_cli_saves_the_report_and_exits_zero(world, capsys):
    root, _ = world
    cli.main(["data-reconcile"])
    last = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert last["index_mismatches"] == 0 and last["compared"] == 9
    assert (root / "reports" / "reconcile-2026-12-10.json").exists()


def _health(root):
    db = Database(root / "algo.db")
    rows = data_health.compute(root, db, NSECalendar(), NOW)["datasets"]
    return next(r for r in rows if r["id"] == "reconciliation")


def test_health_row_follows_the_report(world, capsys):
    root, _ = world
    row = _health(root)
    assert row["status"] == "missing" and row["monitored"] is False  # never run: nothing to alert on yet
    cli.main(["data-reconcile"])
    capsys.readouterr()
    row = _health(root)
    assert row["status"] == "green" and row["monitored"] is True and row["last_date"] == "2026-12-10"
    BarStore(root).save("NIFTY", _bars([100.0, 150.0, 102.0]), "daily", raw=False)
    cli.main(["data-reconcile"])
    assert _health(root)["status"] == "red"


def test_nightly_runs_it_before_the_audit():
    from algo_dashboard.ops.nightly import build_steps

    names = [s.name for s in build_steps("algod", date(2026, 12, 10))]
    assert names.index("data-reconcile") == names.index("data-audit") - 1
