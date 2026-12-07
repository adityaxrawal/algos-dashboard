"""Concurrent startups must not double-apply migrations."""
import threading

from algo_dashboard.db.connection import Database
from algo_dashboard.db.migrations import MIGRATIONS


def test_concurrent_open_applies_each_migration_once(tmp_path):
    path = tmp_path / "c.db"
    errors: list[Exception] = []

    def open_db():
        try:
            Database(path)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    ts = [threading.Thread(target=open_db) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors
    db = Database(path, auto_migrate=False)
    with db.connection() as conn:
        n = conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
    assert n == len(MIGRATIONS)
