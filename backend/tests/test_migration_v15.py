"""v15 drops the removed alt-data table; v14 stays in history (migrations are append-only)."""

from __future__ import annotations

import sqlite3

from algo_dashboard.db import migrations as m


def _tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_fresh_database_ends_without_the_table_and_history_is_contiguous():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    applied = m.apply_migrations(conn)
    versions = [v for v, _, _ in m.MIGRATIONS]
    assert applied == versions == list(range(1, len(versions) + 1)) and 15 in applied
    assert {v: n for v, n, _ in m.MIGRATIONS}[14] == "data_series"
    assert "data_series" not in _tables(conn)


def test_upgrade_from_v14_with_data_drops_it_and_keeps_everything_else():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    m._ensure_migrations_table(conn)
    for version, name, sql in m.MIGRATIONS:
        if version <= 14:
            conn.executescript(sql)
            conn.execute("INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, 'x')", (version, name))
    conn.commit()
    conn.execute("INSERT INTO data_series (name, date, value, updated_at) VALUES ('x', '2025-01-01', 1.0, 'x')")
    conn.commit()
    assert m.apply_migrations(conn)[0] == 15
    assert "data_series" not in _tables(conn) and {"orders", "fills", "lot_sizes"} <= _tables(conn)
