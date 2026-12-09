"""M31.3/M31.4 — v28 widens the one-active-deployment index to (strategy, mode, config hash), so the gated paper
deployments of one strategy's underlyings (each its own §6.2 config hash) can run at once (owner 2026-12-09); two active
copies of one config, or two hand-made ones (no hash), still cannot. Append-only; fresh and upgrade paths."""

from __future__ import annotations

import sqlite3

import pytest
from test_migration_v27 import _db_at

from algo_dashboard.db import migrations as m


def _dep(conn, dep: str, state: str = "running", config_hash: str | None = None, strategy: str = "opt-straddle"):
    conn.execute("INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, "
                 "config_hash, created_at, updated_at) VALUES (?, ?, 'paper', ?, '{}', '{}', '1', ?, 'x', 'x')",
                 (dep, strategy, state, config_hash))


def test_upgrade_from_v27_lets_each_gated_line_run_and_keeps_rows():
    conn = _db_at(27)
    _dep(conn, "d-nifty", config_hash="hash-nifty")
    conn.commit()
    assert m.apply_migrations(conn)[0] == 28  # later migrations follow
    assert conn.execute("SELECT COUNT(*) FROM deployments").fetchone()[0] == 1
    _dep(conn, "d-bank", config_hash="hash-bank")  # another underlying's gated config: allowed now
    with pytest.raises(sqlite3.IntegrityError):  # a second active copy of one config: still one
        _dep(conn, "d-nifty-2", config_hash="hash-nifty")
    _dep(conn, "d-hand", config_hash=None)
    with pytest.raises(sqlite3.IntegrityError):  # hand-made deployments (no hash) stay one active per strategy
        _dep(conn, "d-hand-2", state="paused", config_hash=None)
    _dep(conn, "d-old", state="stopped", config_hash="hash-nifty")  # stopped rows are never counted


def test_fresh_database_reaches_v28():
    conn = _db_at(0)
    assert 28 in m.apply_migrations(conn)


def test_migration_applies_on_a_copy_of_the_real_database(tmp_path):
    from pathlib import Path

    real = Path(__file__).resolve().parents[2] / "data" / "algo.db"
    if not real.exists():
        pytest.skip("no data/algo.db on this machine")
    src, dst = sqlite3.connect(real), sqlite3.connect(tmp_path / "algo.db")
    src.backup(dst)  # online backup: safe while the dashboard has the file open
    src.close()
    dst.row_factory = sqlite3.Row
    before = dst.execute("SELECT COUNT(*) FROM deployments").fetchone()[0]
    m.apply_migrations(dst)
    assert m.current_schema_version(dst) >= 28
    assert dst.execute("SELECT COUNT(*) FROM deployments").fetchone()[0] == before
    sql = dst.execute("SELECT sql FROM sqlite_master WHERE name = 'uq_deployments_active'").fetchone()[0]
    assert "config_hash" in sql
