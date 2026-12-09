"""M29.1 — v27 adds the batch gate tables: gate_batches (one row per requested batch, the Settings it ran with) and
gate_runs (one row per strategy and underlying gated in a batch). Append-only migration; fresh and upgrade paths."""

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
            pre = m._PRE_REPAIRS.get(v)
            if pre is not None and v >= 30:  # v30+: the migration's SQL calls a function the pre-step registers
                pre(conn)
            conn.executescript(sql)
            conn.execute("INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, 'x')", (v, name))
    conn.commit()
    return conn


def _cols(conn, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


BATCH = ["id", "created_at", "requested_by", "strategy_ids", "settings_json", "settings_hash", "status", "job_id",
         "finished_at", "error"]
RUN = ["id", "batch_id", "strategy_id", "prereg", "underlying", "status", "verdict", "checks", "metrics", "prereg_hash",
       "plugin_version", "data_hash", "git_commit", "report_path", "started_at", "finished_at", "error"]


def test_upgrade_from_v26_adds_the_gate_tables_and_keeps_data():
    conn = _db_at(26)
    conn.execute("INSERT INTO audit_log (actor, action, target, details_json, ts_utc) VALUES ('t', 'a', 'x', '{}', 'now')")
    conn.commit()
    assert m.apply_migrations(conn)[0] == 27  # later migrations follow
    assert _cols(conn, "gate_batches") == BATCH and _cols(conn, "gate_runs") == RUN
    assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 1
    conn.execute("INSERT INTO gate_batches (created_at, requested_by, strategy_ids, settings_json, settings_hash, status) "
                 "VALUES ('now', 'cli', '[\"idx-orb\"]', '{}', 'h', 'queued')")
    conn.execute("INSERT INTO gate_runs (batch_id, strategy_id, prereg, underlying, status) VALUES (1, 'idx-orb', 'idx-orb', 'NIFTY', 'queued')")
    with pytest.raises(sqlite3.IntegrityError):  # one row per (batch, strategy, underlying)
        conn.execute("INSERT INTO gate_runs (batch_id, strategy_id, prereg, underlying, status) VALUES (1, 'idx-orb', 'idx-orb', 'NIFTY', 'queued')")
    with pytest.raises(sqlite3.IntegrityError):  # status is one of the known states
        conn.execute("INSERT INTO gate_runs (batch_id, strategy_id, prereg, underlying, status) VALUES (1, 'idx-orb', 'idx-orb', 'BANKNIFTY', 'weird')")
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")  # as db/connection.py does; a no-op inside a transaction
    with pytest.raises(sqlite3.IntegrityError):  # a run belongs to a batch
        conn.execute("INSERT INTO gate_runs (batch_id, strategy_id, prereg, underlying, status) VALUES (99, 'x', 'x', '', 'queued')")


def test_fresh_database_reaches_v27():
    conn = _db_at(0)
    assert 27 in m.apply_migrations(conn)
    assert _cols(conn, "gate_runs") == RUN


def test_migration_applies_on_a_copy_of_the_real_database(tmp_path):
    real = Path(__file__).resolve().parents[2] / "data" / "algo.db"
    if not real.exists():
        pytest.skip("no data/algo.db on this machine")
    copy = tmp_path / "algo.db"
    src, dst = sqlite3.connect(real), sqlite3.connect(copy)
    src.backup(dst)
    src.close()
    dst.row_factory = sqlite3.Row
    applied = m.apply_migrations(dst)
    assert 27 in applied or m.current_schema_version(dst) >= 27
    assert _cols(dst, "gate_batches") == BATCH
