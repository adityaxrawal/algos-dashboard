"""M17 / QS-DATA-08 — versioned, point-in-time signal store."""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest

from algo_dashboard.clock import SimulatedClock
from algo_dashboard.data.signal_store import SignalStore
from algo_dashboard.db import Database


def _frame(values: dict[tuple[str, str], float]) -> pd.DataFrame:
    rows = [
        {
            "date": pd.Timestamp(d),
            "symbol": s,
            "value": v,
            "available_at": pd.Timestamp(d + " 15:30", tz="UTC"),  # 21:00 IST
        }
        for (d, s), v in values.items()
    ]
    return pd.DataFrame(rows)


@pytest.fixture
def store(tmp_path):
    clock = SimulatedClock(datetime(2026, 12, 3, tzinfo=timezone.utc))
    return SignalStore(tmp_path, Database(tmp_path / "algo.db"), clock=clock)


def _write(store, frame, version=1, code_hash="abc", params=None):
    return store.write("delivery-z", version, frame, code_hash=code_hash, params=params or {"lookback": 20}, description="d")


def test_write_then_read_round_trips_and_registers_the_version(store):
    _write(store, _frame({("2026-12-01", "TCS"): 0.5, ("2026-12-01", "INFY"): -0.2}))
    got = store.read("delivery-z", 1)
    assert sorted(zip(got["symbol"], got["value"], strict=True)) == [("INFY", -0.2), ("TCS", 0.5)]
    (meta,) = store.versions("delivery-z")
    assert meta["version"] == 1 and meta["code_hash"] == "abc" and meta["rows"] == 2


def test_read_as_of_hides_values_not_yet_available(store):
    _write(store, _frame({("2026-12-01", "TCS"): 0.5, ("2026-12-02", "TCS"): 0.7}))
    got = store.read("delivery-z", 1, as_of=datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc))
    assert list(got["value"]) == [0.5]


def test_same_version_with_different_code_is_refused(store):
    _write(store, _frame({("2026-12-01", "TCS"): 0.5}))
    with pytest.raises(ValueError, match="new version"):
        _write(store, _frame({("2026-12-02", "TCS"): 0.6}), code_hash="changed")


def test_same_version_with_different_params_is_refused(store):
    _write(store, _frame({("2026-12-01", "TCS"): 0.5}))
    with pytest.raises(ValueError, match="new version"):
        _write(store, _frame({("2026-12-02", "TCS"): 0.6}), params={"lookback": 10})


def test_same_version_can_append_new_dates(store):
    _write(store, _frame({("2026-12-01", "TCS"): 0.5}))
    _write(store, _frame({("2026-12-01", "TCS"): 0.5, ("2026-12-02", "TCS"): 0.6}))
    assert len(store.read("delivery-z", 1)) == 2 and store.versions("delivery-z")[0]["rows"] == 2


def test_recomputed_value_that_differs_is_refused(store):
    _write(store, _frame({("2026-12-01", "TCS"): 0.5}))
    with pytest.raises(ValueError, match="differ"):
        _write(store, _frame({("2026-12-01", "TCS"): 0.9}))


def test_new_version_is_stored_separately(store):
    _write(store, _frame({("2026-12-01", "TCS"): 0.5}))
    _write(store, _frame({("2026-12-01", "TCS"): 0.9}), version=2, code_hash="def")
    assert list(store.read("delivery-z", 1)["value"]) == [0.5] and list(store.read("delivery-z", 2)["value"]) == [0.9]


def test_value_available_before_its_date_is_refused(store):
    bad = _frame({("2026-12-01", "TCS"): 0.5})
    bad["available_at"] = pd.Timestamp("2026-11-30 10:00", tz="UTC")
    with pytest.raises(ValueError, match="available before"):
        _write(store, bad)


def test_duplicate_rows_and_missing_columns_are_refused(store):
    dup = pd.concat([_frame({("2026-12-01", "TCS"): 0.5})] * 2)
    with pytest.raises(ValueError, match="duplicate"):
        _write(store, dup)
    with pytest.raises(ValueError, match="columns"):
        _write(store, _frame({("2026-12-01", "TCS"): 0.5}).drop(columns="available_at"))


def test_signal_id_is_validated(store):
    with pytest.raises(ValueError):
        store.write("../x", 1, _frame({("2026-12-01", "TCS"): 0.5}), code_hash="a", params={}, description="")


def test_migration_v17_upgrades_a_v16_database():
    import sqlite3

    from algo_dashboard.db import migrations as m

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    m._ensure_migrations_table(conn)
    for version, name, sql in m.MIGRATIONS:
        if version <= 16:
            conn.executescript(sql)
            conn.execute("INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, 'x')", (version, name))
    conn.execute("INSERT INTO nse_ingests (dataset, trade_date, status, fetched_at) VALUES ('bhavcopy', '2026-12-02', 'ok', 'x')")
    conn.commit()
    assert 17 in m.apply_migrations(conn)
    assert conn.execute("SELECT COUNT(*) FROM nse_ingests").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM signal_versions").fetchone()[0] == 0
