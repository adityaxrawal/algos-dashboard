"""M32.6 — migration v29: the series catalog (`bar_series`, keyed by security id + timeframe so a rename keeps its
history), the durable sync queue (`sync_tasks`, one task per (series, window end)) and `sync_runs`. Append-only;
fresh, upgrade-from-v28 and copy-of-the-real-DB paths."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from test_migration_v27 import _db_at

from algo_dashboard.db import migrations as m


def test_upgrade_from_v28_adds_the_catalog_and_the_queue():
    conn = _db_at(28)
    assert m.apply_migrations(conn)[0] == 29
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"bar_series", "sync_tasks", "sync_runs", "candle_coverage"} <= names  # the old table is kept
    conn.execute("INSERT INTO bar_series (security_id, symbol, tf, updated_at) VALUES ('2885', 'RELIANCE', 'daily', 'x')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO bar_series (security_id, symbol, tf, updated_at) VALUES ('2885', 'RIL', 'daily', 'x')")
    row = "INSERT INTO sync_tasks (security_id, symbol, segment, tf, window_start, window_end, created_at, updated_at) VALUES ('2885','RELIANCE','NSE_EQ','daily','2026-12-01','2026-12-09','x','x')"
    conn.execute(row)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(row)  # a planner run twice never queues the same window twice
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE sync_tasks SET state = 'weird'")


def test_fresh_database_reaches_v29():
    assert 29 in m.apply_migrations(_db_at(0))


def test_migration_applies_on_a_copy_of_the_real_database(tmp_path):
    real = Path(__file__).resolve().parents[2] / "data" / "algo.db"
    if not real.exists():
        pytest.skip("no data/algo.db on this machine")
    src, dst = sqlite3.connect(real), sqlite3.connect(tmp_path / "algo.db")
    src.backup(dst)
    before = None
    if src.execute("SELECT 1 FROM sqlite_master WHERE name = 'bar_series'").fetchone():
        before = src.execute("SELECT COUNT(*) FROM bar_series").fetchone()[0]
    src.close()
    dst.row_factory = sqlite3.Row
    m.apply_migrations(dst)
    assert m.current_schema_version(dst) >= 29
    # the migration never touches catalog rows: empty before means empty after, a rebuilt catalog keeps its rows
    assert dst.execute("SELECT COUNT(*) FROM bar_series").fetchone()[0] == (before or 0)
