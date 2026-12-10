"""Characterization (fix plan P0-3): the exit codes data commands return TODAY when some items fail. P1-2 changes
these on purpose; each change must edit the matching test here, so the change is explicit in review."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
import requests

from algo_dashboard import cli
from algo_dashboard.clock import SimulatedClock
from algo_dashboard.data import nse_archives as na
from algo_dashboard.data.dhan_client import DhanAPIError, DhanAuthError
from algo_dashboard.db import Database
from algo_dashboard.testing.fake_sources import FakeDhan

NSE_FIX = Path(__file__).parent / "fixtures" / "nse_samples"


def _exit_code(argv: list[str]) -> int:
    try:
        cli.main(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1
    return 0


class _ErrorNSE:
    def get(self, url: str):
        raise requests.ConnectionError("down")


def test_nse_fetch_exits_0_when_a_day_errored(tmp_path, monkeypatch, capsys):
    clock = SimulatedClock(datetime(2026, 12, 3, 4, 0, tzinfo=timezone.utc))
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_nse_archive", lambda s: na.NSEArchive(
        tmp_path, Database(tmp_path / "algo.db"), fetcher=_ErrorNSE(), clock=clock, delay_s=0))
    assert _exit_code(["nse-fetch", "bhavcopy", "--from", "2026-12-02", "--to", "2026-12-02"]) == 0
    assert '"error": 1' in capsys.readouterr().out


def test_constituents_scan_exits_0_when_requests_errored(tmp_path, monkeypatch, capsys):
    from algo_dashboard.data import constituents

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(constituents, "HttpFetcher", lambda: _ErrorNSE())
    from algo_dashboard.clock import RealClock

    monkeypatch.setattr(RealClock, "sleep", lambda self, s: None)
    assert _exit_code(["constituents-scan", "--from", "2025-12-01", "--to", "2025-12-01"]) == 0
    assert '"errors": 1' in capsys.readouterr().out


class _FailingStock(FakeDhan):
    def intraday_minute(self, security_id, *a, **kw):
        if security_id == "101":
            self.calls.append(("intraday", "", ""))
            raise DhanAPIError("HTTP 400: DH-905 bad security id", http_status=400, retryable=False)
        return super().intraday_minute(security_id, *a, **kw)


def _write_universe_and_instruments(data_dir: Path) -> None:
    (data_dir / "universes").mkdir(exist_ok=True)
    (data_dir / "universes" / "u500.csv").write_text("symbol,valid_from,valid_to\nABC,2020-01-01,2026-12-04\n"
                                                    "TTT,2020-01-01,2026-12-04\n")
    (data_dir / "instruments").mkdir(exist_ok=True)
    (data_dir / "instruments" / "NSE_EQ.csv").write_text(
        "EXCH_ID,SEGMENT,SECURITY_ID,UNDERLYING_SYMBOL,SERIES\nNSE,E,101,ABC,EQ\nNSE,E,303,TTT,BE\n")


def _bars_backfill(tmp_path, monkeypatch, client) -> int:
    _write_universe_and_instruments(tmp_path)
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_client", lambda s: client)
    return _exit_code(["bars-backfill", "--universe", "u500", "--from", "2026-11-02", "--to", "2026-11-27"])


def test_bars_backfill_exits_0_when_a_stock_failed(tmp_path, monkeypatch):
    assert _bars_backfill(tmp_path, monkeypatch, _FailingStock()) == 0


def test_bars_backfill_exits_2_on_auth(tmp_path, monkeypatch):
    class Expired(FakeDhan):
        def intraday_minute(self, *a, **kw):
            raise DhanAuthError("token expired")

    assert _bars_backfill(tmp_path, monkeypatch, Expired()) == 2


def test_fetch_history_exits_non_zero_when_a_symbol_failed(tmp_path, monkeypatch):
    class Bad(FakeDhan):
        def historical_daily(self, **kw):
            raise DhanAPIError("HTTP 400: DH-905 bad security id")

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_client", lambda s: Bad())
    assert _exit_code(["fetch-history", "--symbols", "ABC:1", "--from", "2025-01-01", "--to", "2025-01-31"]) == 1


@pytest.mark.parametrize(("rc", "note"), [(0, "today's sync budget is used up; the next run continues"),
                                          (1, "failed tasks"), (2, "Dhan rejected the token")])
def test_data_sync_passes_through_sync_once_codes(tmp_path, monkeypatch, rc, note):
    """Budget used up is 0 today (sync_once's own contract, services/data_sync.py); D-5 makes it 4 in P1-2."""
    from algo_dashboard.services import data_sync

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(data_sync, "sync_once", lambda *a, **kw: (rc, {"note": note}))
    assert _exit_code(["data-sync", "--once"]) == rc
