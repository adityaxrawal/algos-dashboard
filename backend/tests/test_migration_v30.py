"""M32.8 — migration v30: money as decimal strings.

Every REAL column of `orders`, `fills`, `positions`, `trades`, `drawdown_breakers` and `drawdown_breaker_events.drawdown_pct`
becomes TEXT holding `str(Decimal(repr(x)))` of the stored float (owner 2026-12-09), by a table rebuild with foreign keys
off for that migration only. `corporate_actions.factor` and `jobs.progress_pct` stay REAL."""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest
from test_migration_v27 import _db_at

from algo_dashboard.db import migrations as m
from algo_dashboard.db import money

MONEY_TABLES = ("orders", "fills", "positions", "trades", "drawdown_breakers", "drawdown_breaker_events")


def _types(conn, table):
    return {r[1]: r[2].upper() for r in conn.execute(f"PRAGMA table_info({table})")}


def _seed_v29(conn):
    conn.execute("INSERT INTO orders (order_uid, run_id, correlation_id, symbol, security_id, segment, side, order_type, product, "
                 "qty, remaining_qty, price, trigger_price, state, created_at, updated_at) VALUES "
                 "('o1', 'd1', 'c1', 'INFY', '1594', 'NSE_EQ', 'BUY', 'LIMIT', 'INTRADAY', 10, 0, 1523.45, 0.0, 'filled', 't', 't')")
    conn.execute("INSERT INTO order_transitions (order_uid, from_state, to_state, ts_utc) VALUES ('o1', NULL, 'filled', 't')")
    conn.execute("INSERT INTO fills (fill_id, order_uid, run_id, symbol, side, qty, price, costs_json, ts_utc) VALUES "
                 "('f1', 'o1', 'd1', 'INFY', 'BUY', 10, 1523.4500000000001, '{}', 't')")
    conn.execute("INSERT INTO positions (run_id, symbol, security_id, product, qty, avg_price, realized_pnl, updated_at, ltp, spot) "
                 "VALUES ('d1', 'INFY', '1594', 'INTRADAY', 10, 0.1, 0.30000000000000004, 't', 1530.05, NULL)")
    conn.execute("INSERT INTO trades (trade_id, run_id, symbol, side, qty, entry_price, exit_price, entry_ts, exit_ts, gross_pnl, "
                 "costs, net_pnl) VALUES ('t1', 'd1', 'INFY', 'BUY', 10, 1523.45, 1530.05, 'a', 'b', 66.0, 23.17, -1.5e-05)")
    conn.execute("INSERT INTO drawdown_breakers (scope, peak_equity, current_equity, drawdown_pct, limit_pct, updated_at) VALUES "
                 "('account', 600000.0, 589123.45, 1.8128, 15.0, 't')")
    conn.execute("INSERT INTO drawdown_breaker_events (scope, action, drawdown_pct, actor, ts_utc) VALUES ('fno', 'trip', 20.5, 'system', 't')")
    conn.commit()


def test_upgrade_converts_every_real_money_column_without_drift():
    conn = _db_at(29)
    _seed_v29(conn)
    before = {t: [dict(r) for r in conn.execute(f"SELECT * FROM {t}")] for t in MONEY_TABLES}  # nosec B608
    assert m.apply_migrations(conn)[0] == 30
    for t in MONEY_TABLES:
        after = [dict(r) for r in conn.execute(f"SELECT * FROM {t}")]  # nosec B608
        assert len(after) == len(before[t])
        for old, new in zip(before[t], after, strict=True):
            for col, v in old.items():
                if isinstance(v, float):
                    assert isinstance(new[col], str), (t, col)
                    assert new[col] == str(Decimal(repr(v)))
                    assert float(new[col]) == v  # no value drift beyond the original float
                else:
                    assert new[col] == v, (t, col)
    assert conn.execute("SELECT price FROM fills").fetchone()[0] == "1523.45"
    assert conn.execute("SELECT realized_pnl FROM positions").fetchone()[0] == "0.30000000000000004"
    assert conn.execute("SELECT spot FROM positions").fetchone()[0] is None


def test_no_real_column_is_left_in_the_money_tables():
    conn = _db_at(0)
    m.apply_migrations(conn)
    for t in MONEY_TABLES:
        assert "REAL" not in _types(conn, t).values(), t
    assert _types(conn, "corporate_actions")["factor"] == "REAL"
    assert _types(conn, "jobs")["progress_pct"] == "REAL"


def test_indexes_foreign_keys_and_defaults_survive_the_rebuild():
    conn = _db_at(29)
    _seed_v29(conn)
    m.apply_migrations(conn)
    idx = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL")}
    assert {"idx_orders_run", "idx_orders_broker_id", "idx_fills_run", "idx_trades_run"} <= idx
    assert [tuple(r)[2:4] for r in conn.execute("PRAGMA foreign_key_list(fills)")] == [("orders", "order_uid")]
    assert [tuple(r)[2:4] for r in conn.execute("PRAGMA foreign_key_list(order_transitions)")] == [("orders", "order_uid")]
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.execute("INSERT INTO orders (order_uid, run_id, correlation_id, symbol, security_id, segment, side, order_type, product, "
                 "qty, remaining_qty, state, created_at, updated_at) VALUES ('o2','d1','c2','X','1','NSE_EQ','BUY','MARKET','-',1,1,'new','t','t')")
    assert tuple(conn.execute("SELECT price, trigger_price FROM orders WHERE order_uid='o2'").fetchone()) == ("0", "0")


def test_foreign_keys_are_on_again_after_the_migration(tmp_path):
    from algo_dashboard.db import Database

    db = Database(tmp_path / "a.db")
    with db.connection() as conn:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO fills (fill_id, order_uid, run_id, symbol, side, qty, price, costs_json, ts_utc) "
                         "VALUES ('f', 'nope', 'd', 'X', 'BUY', 1, '1', '{}', 't')")


def test_sql_sums_still_work_on_text_money():
    conn = _db_at(0)
    m.apply_migrations(conn)
    for i, pnl in enumerate(("-12.5", "100.25", "3")):
        conn.execute("INSERT INTO trades (trade_id, run_id, symbol, side, qty, entry_price, exit_price, entry_ts, exit_ts, gross_pnl, "
                     "costs, net_pnl) VALUES (?, 'd', 'X', 'BUY', 1, '1', '1', 'a', 'b', '0', '0', ?)", (f"t{i}", pnl))
    assert conn.execute("SELECT SUM(net_pnl) FROM trades").fetchone()[0] == pytest.approx(90.75)


def test_money_helpers():
    assert money.to_db(0.1 + 0.2) == "0.30000000000000004"
    assert money.to_db(Decimal("12.50")) == "12.50"
    assert money.to_db(7) == "7"
    assert money.to_db("1523.45") == "1523.45"
    assert money.to_db(None) is None
    with pytest.raises(ValueError):
        money.to_db("abc")
    assert money.from_db("1523.45") == Decimal("1523.45")
    assert money.from_db(1.5) == Decimal("1.5")  # a REAL left by an old writer still reads exactly as written
    assert money.from_db(None) is None


def test_migration_applies_on_a_copy_of_the_real_database(tmp_path):
    real = Path(__file__).resolve().parents[2] / "data" / "algo.db"
    if not real.exists():
        pytest.skip("no data/algo.db on this machine")
    src, dst = sqlite3.connect(real), sqlite3.connect(tmp_path / "algo.db")
    src.backup(dst)
    src.close()
    dst.row_factory = sqlite3.Row
    counts = {t: dst.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in MONEY_TABLES}  # nosec B608
    m.apply_migrations(dst)
    assert m.current_schema_version(dst) >= 30
    for t in MONEY_TABLES:
        assert dst.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == counts[t]  # nosec B608
        assert "REAL" not in _types(dst, t).values()
