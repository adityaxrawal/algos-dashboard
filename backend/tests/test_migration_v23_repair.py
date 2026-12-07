"""v23 adds `errored` to the one-active-deployment unique index; a pre-23 database (or backup) with an errored deployment
next to an active one must still upgrade. Migration 23 itself is unchanged (append-only); a repair runs before it."""

from __future__ import annotations

import sqlite3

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


def _dep(conn, did, strategy, mode, state, updated):
    conn.execute(
        "INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, '{}', '{}', '100000', ?, ?)",
        (did, strategy, mode, state, updated, updated),
    )


def test_upgrade_from_v22_with_errored_next_to_active_keeps_the_active_and_stops_the_errored():
    conn = _db_at(22)
    _dep(conn, "d-run", "s1", "paper", "running", "2026-12-05T10:00:00Z")
    _dep(conn, "d-err", "s1", "paper", "errored", "2026-12-05T11:00:00Z")
    _dep(conn, "d-err-old", "s2", "live", "errored", "2026-12-01T10:00:00Z")
    _dep(conn, "d-err-new", "s2", "live", "errored", "2026-12-04T10:00:00Z")
    _dep(conn, "d-alone", "s3", "paper", "errored", "2026-12-04T10:00:00Z")
    conn.commit()

    assert m.apply_migrations(conn)[0] == 23
    state = {r["deployment_id"]: r["state"] for r in conn.execute("SELECT deployment_id, state FROM deployments")}
    assert state == {"d-run": "running", "d-err": "stopped", "d-err-old": "stopped", "d-err-new": "errored", "d-alone": "errored"}
    err = conn.execute("SELECT error FROM deployments WHERE deployment_id = 'd-err'").fetchone()["error"]
    assert "migration 23 repair" in err and "d-run" in err
    audited = {r["target"] for r in conn.execute("SELECT target FROM audit_log WHERE action = 'deployment.migration_repair'")}
    assert audited == {"d-err", "d-err-old"}
    # and the new index is in force
    with pytest.raises(sqlite3.IntegrityError):
        _dep(conn, "d-x", "s3", "paper", "running", "2026-12-06T10:00:00Z")


def test_upgrade_from_v22_without_conflicts_changes_no_deployment():
    conn = _db_at(22)
    _dep(conn, "d1", "s1", "paper", "errored", "2026-12-05T10:00:00Z")
    _dep(conn, "d2", "s1", "live", "running", "2026-12-05T10:00:00Z")
    conn.commit()
    m.apply_migrations(conn)
    assert {r["state"] for r in conn.execute("SELECT state FROM deployments")} == {"errored", "running"}
    assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 0
