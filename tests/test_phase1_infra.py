"""Phase 1 tests: Clock, SQLite WAL & migrations, JSON logging, NSE calendar,
ban list, continuous futures, atomic/locked UTC BarStore, and InstrumentMaster."""

from __future__ import annotations

import json
import logging
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from algo_dashboard.clock import IST, UTC, RealClock, ReplayClock, SimulatedClock
from algo_dashboard.data.ban_list import FnOBanList
from algo_dashboard.data.calendar import NSECalendar
from algo_dashboard.data.continuous import (
    FuturesContractSeries,
    build_continuous_futures,
)
from algo_dashboard.data.instruments import (
    INDEX_SEEDS,
    InstrumentMaster,
    InstrumentResolutionError,
    normalize_tick_size,
)
from algo_dashboard.data.quality import analyze_frame_quality
from algo_dashboard.data.store import BarStore
from algo_dashboard.db import (
    Database,
    StateRepository,
    apply_migrations,
    current_schema_version,
)
from algo_dashboard.logging_setup import JsonLogFormatter, log_context


def test_clocks_utc_and_ist():
    rc = RealClock()
    assert rc.now_utc().tzinfo == UTC
    assert rc.now_ist().tzinfo == IST

    rep = ReplayClock(datetime(2026, 6, 1, 9, 15))
    assert rep.now_ist().hour == 9 and rep.now_ist().minute == 15
    assert rep.now_utc().hour == 3 and rep.now_utc().minute == 45
    rep.sleep(300)
    assert rep.now_ist().minute == 20

    sim = SimulatedClock(datetime(2026, 6, 1, 3, 45, tzinfo=timezone.utc))
    sim.advance(timedelta(minutes=15))
    assert sim.now_ist().hour == 9 and sim.now_ist().minute == 30
    assert sim.today_ist() == date(2026, 6, 1)


def test_sqlite_wal_migrations_locks_commands_and_events(tmp_path):
    db_path = tmp_path / "algo.db"
    db = Database(db_path)
    with db.connection() as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"
        assert current_schema_version(conn) >= 1
        assert apply_migrations(conn) == []  # idempotent

    repo = StateRepository(db)
    t0 = datetime(2026, 6, 1, 4, 0, tzinfo=UTC)
    assert repo.acquire_lock("LIVE_ACCOUNT", "run-1", lease_ttl_s=30, now=t0) is True
    assert repo.acquire_lock("LIVE_ACCOUNT", "run-2", lease_ttl_s=30, now=t0 + timedelta(seconds=10)) is False
    assert repo.acquire_lock("LIVE_ACCOUNT", "run-2", lease_ttl_s=30, now=t0 + timedelta(seconds=31)) is True
    assert repo.release_lock("LIVE_ACCOUNT", "run-2") is True

    cmd1, created1 = repo.enqueue_command(idempotency_key="start-key-1", action="START", payload={"mode": "paper"}, now=t0)
    cmd2, created2 = repo.enqueue_command(idempotency_key="start-key-1", action="START", payload={"mode": "paper"}, now=t0)
    assert created1 is True and created2 is False and cmd1 == cmd2

    claimed = repo.claim_next_command()
    assert claimed is not None and claimed["command_id"] == cmd1
    repo.complete_command(cmd1, success=True, result={"ok": True}, now=t0)
    assert repo.get_command(cmd1)["status"] == "DONE"

    eid1 = repo.append_event("order", {"seq": 1}, run_id="run-1", now=t0)
    eid2 = repo.append_event("fill", {"seq": 2}, run_id="run-1", now=t0)
    assert [e["event_id"] for e in repo.list_events(after_id=eid1, run_id="run-1")] == [eid2]

    aid = repo.record_audit(actor="owner", action="APPROVE", target="phase0", now=t0)
    assert aid >= 1


def test_concurrent_database_migrations_are_idempotent(tmp_path):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    db_path = tmp_path / "concurrent.db"
    barrier = threading.Barrier(8)

    def _open():
        barrier.wait()
        return Database(db_path)

    with ThreadPoolExecutor(max_workers=8) as pool:
        dbs = list(pool.map(lambda _: _open(), range(8)))

    assert len(dbs) == 8
    with dbs[0].connection() as conn:
        assert current_schema_version(conn) >= 1


def test_json_log_formatter_includes_correlation_context():
    fmt = JsonLogFormatter()
    rec = logging.LogRecord("algo", logging.INFO, __file__, 1, "placed order", (), None)
    with log_context(run_id="r-1", order_id="o-2", correlation_id="c-3"):
        parsed = json.loads(fmt.format(rec))
    assert parsed["run_id"] == "r-1"
    assert parsed["order_id"] == "o-2"
    assert parsed["correlation_id"] == "c-3"
    assert parsed["msg"] == "placed order"


def test_nse_calendar_holidays_muhurat_and_ban_list(tmp_path):
    cal = NSECalendar()
    assert cal.is_trading_day(date(2026, 1, 26)) is False  # Republic Day
    assert cal.is_trading_day(date(2026, 11, 8)) is True   # Muhurat Trading Sunday
    info = cal.session_info(date(2026, 11, 8))
    assert info.is_special and info.open_time.hour == 14 and info.open_time.minute == 20
    assert cal.is_trading_day(date(2026, 11, 27)) is True  # Friday
    assert cal.is_trading_day(date(2026, 11, 28)) is False  # Saturday

    ban = FnOBanList(tmp_path / "ban")
    ban.save_for_date(date(2026, 11, 27), "Securities in Ban For Trade Date 27-NOV-2026\n1,SAIL\n2,IDEA\n")
    assert ban.is_banned("sail", date(2026, 11, 27)) is True
    assert ban.is_banned("RELIANCE", date(2026, 11, 27)) is False


def test_continuous_futures_rolls_3_days_before_expiry():
    # Nov 2026 expiry = Tue Nov 24 is Guru Nanak Jayanti holiday -> Mon Nov 23?
    # Let's pick explicit Dec 2026: expiry Tue Dec 29; 3 trading days prior = Dec 24 (Dec 25 Christmas!) -> Dec 23!
    dates = pd.date_range("2026-12-18", "2026-12-30", freq="B", tz="Asia/Kolkata")
    dec_df = pd.DataFrame(
        {"open": 25500.0, "high": 25550.0, "low": 25480.0, "close": 25520.0, "volume": 1000.0},
        index=dates,
    )
    jan_df = pd.DataFrame(
        {"open": 25700.0, "high": 25750.0, "low": 25680.0, "close": 25720.0, "volume": 500.0},
        index=dates,
    )
    res = build_continuous_futures(
        [
            FuturesContractSeries("NIFTY-DEC26-FUT", date(2026, 12, 29), dec_df),
            FuturesContractSeries("NIFTY-JAN27-FUT", date(2027, 1, 25), jan_df),
        ],
        roll_days_before_expiry=3,
    )
    assert len(res.rolls) == 1
    assert res.rolls[0].from_contract == "NIFTY-DEC26-FUT"
    assert res.rolls[0].to_contract == "NIFTY-JAN27-FUT"
    # Dec 25 is Christmas holiday; 3 trading days before Dec 29 is Dec 23
    assert res.rolls[0].roll_date == date(2026, 12, 23)


def test_barstore_stores_utc_returns_ist_and_handles_concurrent_writes(tmp_path):
    store = BarStore(tmp_path)
    idx = pd.date_range("2026-11-26 09:15", periods=5, freq="5min", tz="Asia/Kolkata")
    frame = pd.DataFrame(
        {"open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "volume": 500.0},
        index=idx,
    )
    path = store.save("RELIANCE", frame, "5m", source="dhan")
    raw_parquet = pd.read_parquet(path)
    assert str(raw_parquet.index.tz) == "UTC"
    assert "source" in raw_parquet.columns and "fetched_at" in raw_parquet.columns

    loaded = store.load("RELIANCE", "5m")
    assert loaded is not None and str(loaded.index.tz) == "Asia/Kolkata"
    assert loaded.index[0].strftime("%H:%M") == "09:15"

    # Concurrent append safety
    errors: list[Exception] = []

    def _worker(offset_min: int):
        try:
            sub_idx = pd.date_range("2026-11-26 09:40", periods=3, freq="5min", tz="Asia/Kolkata") + pd.Timedelta(minutes=offset_min)
            df = pd.DataFrame({"open": 101.0, "high": 103.0, "low": 100.0, "close": 102.0, "volume": 100.0}, index=sub_idx)
            store.append("RELIANCE", df, "5m")
        except (OSError, ValueError, RuntimeError) as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i * 15,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert len(store.load("RELIANCE", "5m")) == 17
    assert len(store.data_version_hash(["RELIANCE"], "5m")) == 16


def test_quality_report_detects_gaps_and_outside_session():
    idx = pd.DatetimeIndex(
        [
            "2026-11-26 08:55",  # outside session
            "2026-11-26 09:15",
            "2026-11-26 09:20",
            "2026-11-26 09:20",  # duplicate
        ],
        tz="Asia/Kolkata",
    )
    df = pd.DataFrame(
        {"open": [100, 100, 101, 101], "high": [101, 101, 102, 102], "low": [99, 99, 100, 100], "close": [100, 100, 101, 101], "volume": [10, 0, 10, 10]},
        index=idx,
    )
    rep = analyze_frame_quality(df, symbol="NIFTY", timeframe="5m")
    assert rep.duplicate_timestamps == 1
    assert rep.outside_session_bars == 1
    assert rep.zero_volume_bars == 1
    assert rep.intraday_gaps > 0
    assert rep.passed is False


def test_instrument_master_paise_tick_and_lot_sizes(tmp_path):
    assert INDEX_SEEDS["NIFTY"].lot_size == 65
    assert INDEX_SEEDS["BANKNIFTY"].lot_size == 30
    assert normalize_tick_size(5.0, "FUTIDX") == 0.05
    assert normalize_tick_size(10.0, "FUTIDX") == 0.10
    assert normalize_tick_size(0.05, "FUTIDX") == 0.05
    assert normalize_tick_size(0.05, "EQUITY") == 0.05

    csv_path = Path(tmp_path) / "NSE_FNO.csv"
    pd.DataFrame(
        [
            {
                "security_id": "49081",
                "trading_symbol": "NIFTY-DEC2026-FUT",
                "underlying_symbol": "NIFTY",
                "instrument": "FUTIDX",
                "sm_expiry_date": "2026-12-29",
                "lot_size": 65,
                "tick_size": 5.0,
                "sm_freeze_qty": 1756,
                "asm_gsm_flag": "N",
            }
        ]
    ).to_csv(csv_path, index=False)

    master = InstrumentMaster(tmp_path)
    details = master.resolve_strict("NIFTY", "NSE_FNO", instrument_type="FUTIDX", as_of=date(2026, 11, 28))
    assert details.instrument.lot_size == 65
    assert details.instrument.tick_size == 0.05
    assert details.freeze_qty == 1755

    with pytest.raises(InstrumentResolutionError):
        master.resolve_strict("UNKNOWN_SYM", "NSE_FNO")
