"""M26.2 — v24 (+ v25/v26 re-keying equity_leverage for the real sheet) adds the margin-sheet tables: equity_leverage and surveillance, one set of rows per snapshot date.
Leverage values are decimal strings (NULL = not allowed for that product)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from algo_dashboard.db import migrations as m


def _db_at(version: int) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    m._ensure_migrations_table(conn)
    for v, name, sql in m.MIGRATIONS:
        if v <= version:
            conn.executescript(sql)
            conn.execute("INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, 'x')", (v, name))
    conn.commit()
    return conn


def _cols(conn, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def test_upgrade_from_v23_adds_both_tables_keyed_for_the_real_sheet_and_keeps_data():
    conn = _db_at(23)
    conn.execute("INSERT INTO audit_log (actor, action, target, details_json, ts_utc) VALUES ('t', 'a', 'x', '{}', 'now')")
    conn.commit()
    assert m.apply_migrations(conn)[:3] == [24, 25, 26]
    assert _cols(conn, "equity_leverage") == ["snapshot_date", "symbol", "isin", "intraday", "mtf", "t5"]
    assert _cols(conn, "surveillance") == ["snapshot_date", "exchange", "list", "symbol", "isin", "stage", "name"]
    assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 1
    conn.execute("INSERT INTO equity_leverage VALUES ('2026-12-08', 'ARE&M', 'INE885A01032', '5', '3.35', NULL)")
    with pytest.raises(sqlite3.IntegrityError):  # one row per (symbol, ISIN) per snapshot (v26)
        conn.execute("INSERT INTO equity_leverage VALUES ('2026-12-08', 'ARE&M', 'INE885A01032', '2', NULL, NULL)")
    # one ISIN, two symbols (real sheet 2026-12-08)
    conn.execute("INSERT INTO equity_leverage VALUES ('2026-12-08', 'SKP', 'INE0KZA01016', '1', NULL, NULL)")
    conn.execute("INSERT INTO equity_leverage VALUES ('2026-12-08', 'SKP$', 'INE0KZA01016', '1', NULL, NULL)")
    # one symbol, two companies (real sheet 2026-12-08)
    conn.execute("INSERT INTO equity_leverage VALUES ('2026-12-08', 'ZEAL', 'INE0PPS01018', '1', NULL, NULL)")
    conn.execute("INSERT INTO equity_leverage VALUES ('2026-12-08', 'ZEAL', 'INE819S01025', '1', NULL, NULL)")
    conn.execute("INSERT INTO surveillance VALUES ('2026-12-08', 'NSE', 'ASM', 'A2ZINFRA', 'INE619I01012', 'LTASM - I (13)', 'A2Z')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO surveillance VALUES ('2026-12-08', 'NSE', 'ASM', 'A2ZINFRA', '', '', '')")


def test_migration_applies_on_a_copy_of_the_real_database(tmp_path):
    real = Path(__file__).resolve().parents[2] / "data" / "algo.db"
    if not real.exists():
        pytest.skip("no data/algo.db on this machine")
    copy = tmp_path / "algo.db"
    src = sqlite3.connect(real)
    dst = sqlite3.connect(copy)
    src.backup(dst)  # online backup: safe while the dashboard has the file open
    src.close()
    dst.row_factory = sqlite3.Row
    m.apply_migrations(dst)
    assert m.current_schema_version(dst) >= 24
    assert {"equity_leverage", "surveillance"} <= {r[0] for r in dst.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_the_real_sheet_snapshot_loads_into_a_copy_of_the_real_database(tmp_path):
    """Run before touching data/algo.db: v24 and v25 each failed on the real sheet (repeated symbols, repeated ISINs)."""
    root = Path(__file__).resolve().parents[2] / "data"
    if not (root / "algo.db").exists() or not (root / "reference" / "margins").exists():
        pytest.skip("no real database or margin snapshot on this machine")
    from algo_dashboard.data.broker_margins import load_snapshot, save_snapshot_to_db
    from algo_dashboard.db import Database

    copy = tmp_path / "algo.db"
    src, dst = sqlite3.connect(root / "algo.db"), sqlite3.connect(copy)
    src.backup(dst)
    src.close()
    dst.close()
    lev, surv, day = load_snapshot(root)
    db = Database(copy)
    save_snapshot_to_db(db, day, lev, surv)
    with db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM equity_leverage WHERE snapshot_date = ?", (day.isoformat(),)).fetchone()[0] == len(lev)
