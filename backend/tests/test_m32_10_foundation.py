"""M32.10 — small foundation fixes: the migration runner splits statements with `sqlite3.complete_statement` (a `;`
inside a string literal or a trigger body no longer breaks a migration), and the backup copies the immutable `raw/`
files incrementally into a mirror that snapshot pruning never touches."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone

from algo_dashboard.data.layout import DataLayout
from algo_dashboard.db import migrations as m
from algo_dashboard.ops.backup import create_backup


def test_split_keeps_a_semicolon_inside_a_string_literal():
    sql = """
        CREATE TABLE t (note TEXT);
        INSERT INTO t (note) VALUES ('seed; with a semicolon');
        CREATE TRIGGER tr AFTER INSERT ON t BEGIN UPDATE t SET note = note || ';x' WHERE rowid = NEW.rowid; END;
        INSERT INTO t (note) VALUES ('b')
    """
    stmts = m._split_sql(sql)
    assert len(stmts) == 4
    conn = sqlite3.connect(":memory:")
    for s in stmts:
        conn.execute(s)
    assert [r[0] for r in conn.execute("SELECT note FROM t ORDER BY rowid")] == ["seed; with a semicolon", "b;x"]


def test_every_shipped_migration_splits_the_same_as_before():
    for version, _name, sql in m.MIGRATIONS:  # none of them has a `;` in a literal, so nothing may change
        old = [s.strip() for s in sql.split(";") if s.strip()]
        assert [s.rstrip(";").strip() for s in m._split_sql(sql)] == old, version


def _raw(data_dir, rel, body=b"x"):
    p = DataLayout(data_dir).raw_root() / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(body)
    return p


def test_backup_copies_raw_files_once_and_keeps_them_beyond_snapshot_retention(tmp_path):
    data, cfg, root = tmp_path / "data", tmp_path / "config", tmp_path / "bk"
    data.mkdir()
    _raw(data, "dhan/bars_daily/fetch_date=2026-12-09/part-a-0.parquet", b"one")
    _raw(data, "dhan/bars_daily/manifest.jsonl", b'{"a":1}\n')
    t = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
    r1 = create_backup(data, cfg, backup_root=root, retention=1, now=t)
    assert r1["raw"]["copied"] == 2 and r1["raw"]["skipped"] == 0
    mirror = root / "raw-mirror" / "dhan" / "bars_daily" / "fetch_date=2026-12-09" / "part-a-0.parquet"
    assert mirror.read_bytes() == b"one"

    _raw(data, "dhan/bars_daily/fetch_date=2026-12-10/part-b-0.parquet", b"two")
    _raw(data, "dhan/bars_daily/manifest.jsonl", b'{"a":1}\n{"b":2}\n')  # the manifest grows (append-only)
    r2 = create_backup(data, cfg, backup_root=root, retention=1, now=t.replace(hour=13))
    assert r2["raw"]["copied"] == 2 and r2["raw"]["skipped"] == 1  # new part + grown manifest; old part skipped
    assert (root / "raw-mirror" / "dhan" / "bars_daily" / "manifest.jsonl").read_bytes().count(b"\n") == 2
    assert len([p for p in root.iterdir() if p.name.startswith("snapshot-")]) == 1  # pruned...
    assert mirror.exists()  # ...but the raw mirror is not


def test_a_raw_file_that_changed_is_reported_not_overwritten(tmp_path):
    data, cfg, root = tmp_path / "data", tmp_path / "config", tmp_path / "bk"
    data.mkdir()
    p = _raw(data, "dhan/bars_5m/fetch_date=2026-12-09/part-a-0.parquet", b"one")
    create_backup(data, cfg, backup_root=root)
    os.chmod(p, 0o644)
    p.write_bytes(b"ONE!")  # an immutable file must never change; the backup keeps the first copy
    rep = create_backup(data, cfg, backup_root=root)
    assert rep["raw"]["mismatched"] == ["dhan/bars_5m/fetch_date=2026-12-09/part-a-0.parquet"]
    assert (root / "raw-mirror" / "dhan" / "bars_5m" / "fetch_date=2026-12-09" / "part-a-0.parquet").read_bytes() == b"one"
