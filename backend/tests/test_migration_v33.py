"""Fix plan P4-1 — migration v33: `sync_tasks.kind` allows 'repair' (D-15) and `series_no_data` records the days Dhan
answered a repair with no bar (D-16), so they are never asked again."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from test_migration_v27 import _db_at

from algo_dashboard.db import migrations as m

_TASK_COLS = ("id, security_id, symbol, segment, tf, window_start, window_end, kind, priority, state, attempts, lease_owner, "
              "lease_expires_at, last_error, run_id, created_at, updated_at, instrument")


def _seed_v32(conn):
    rows = [(7, "1594", "INFY", "NSE_EQ", "1d", "2025-01-01", "2025-01-10", "increment", 100, "done", 1, None, None, None, 3,
             "2025-01-10T00:00:00.000000Z", "2025-01-10T00:00:01.000000Z", None),
            (9, "13", "NIFTY", "IDX_I", "5m", "2024-01-01", "2024-03-31", "backfill", 50, "failed", 5, None, None, "boom", None,
             "2025-01-11T00:00:00.000000Z", "2025-01-11T00:00:01.000000Z", "INDEX")]
    conn.executemany(f"INSERT INTO sync_tasks ({_TASK_COLS}) VALUES ({', '.join('?' * 18)})", rows)  # nosec B608
    conn.commit()
    return rows


def _insert(conn, kind, window_end="2025-02-01"):
    conn.execute("INSERT INTO sync_tasks (security_id, symbol, segment, tf, window_start, window_end, kind, created_at, "
                 "updated_at) VALUES ('1', 'X', 'NSE_EQ', '1d', '2025-01-01', ?, ?, 't', 't')", (window_end, kind))


def test_upgrade_keeps_every_task_and_allows_repair():
    conn = _db_at(32)
    rows = _seed_v32(conn)
    assert m.apply_migrations(conn)[:1] == [33]
    assert [tuple(r) for r in conn.execute(f"SELECT {_TASK_COLS} FROM sync_tasks ORDER BY id")] == rows  # nosec B608
    _insert(conn, "repair")
    assert conn.execute("SELECT id FROM sync_tasks WHERE kind = 'repair'").fetchone()[0] == 10  # ids keep counting
    with pytest.raises(sqlite3.IntegrityError):
        _insert(conn, "nonsense", "2025-03-01")


def test_constraints_and_index_survive_the_rebuild():
    conn = _db_at(32)
    m.apply_migrations(conn)
    _insert(conn, "increment")
    with pytest.raises(sqlite3.IntegrityError):  # UNIQUE (security_id, tf, window_end)
        _insert(conn, "repair")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO sync_tasks (security_id, symbol, segment, tf, window_start, window_end, state, created_at, "
                     "updated_at) VALUES ('1', 'X', 'NSE_EQ', '1d', 'a', 'b', 'weird', 't', 't')")
    row = conn.execute("SELECT kind, priority, state, attempts FROM sync_tasks").fetchone()
    assert tuple(row) == ("increment", 100, "queued", 0)
    idx = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='sync_tasks'")}
    assert "ix_sync_tasks_state" in idx


def test_series_no_data_holds_one_row_per_series_and_day():
    conn = _db_at(0)
    m.apply_migrations(conn)
    conn.execute("INSERT INTO series_no_data (security_id, tf, day, reason, task_id, recorded_at) "
                 "VALUES ('1594', '1d', '2025-01-06', 'dhan_empty', 10, 't')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO series_no_data (security_id, tf, day, reason, task_id, recorded_at) "
                     "VALUES ('1594', '1d', '2025-01-06', 'dhan_empty', 11, 't')")


def test_migration_applies_on_a_copy_of_the_real_database(tmp_path):
    real = Path(__file__).resolve().parents[2] / "data" / "algo.db"
    if not real.exists():
        pytest.skip("no data/algo.db on this machine")
    src, dst = sqlite3.connect(real), sqlite3.connect(tmp_path / "algo.db")
    src.backup(dst)
    src.close()
    dst.row_factory = sqlite3.Row
    before = [tuple(r) for r in dst.execute("SELECT * FROM sync_tasks ORDER BY id")]
    m.apply_migrations(dst)
    assert m.current_schema_version(dst) >= 33
    assert [tuple(r) for r in dst.execute(f"SELECT {_TASK_COLS} FROM sync_tasks ORDER BY id")] == before  # nosec B608
