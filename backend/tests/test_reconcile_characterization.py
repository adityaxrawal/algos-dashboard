"""Characterization of services/reconciliation.reconcile (python-doctor refactor safety net): the full stored state for
matches, quantity diffs, id-vs-symbol keys, broker quirks, open orders and the acknowledged-signature paths."""

from __future__ import annotations

import pytest

from algo_dashboard.db import Database
from algo_dashboard.services import reconciliation as rec
from algo_dashboard.services.kv import kv_get, kv_put

NOW = "2026-12-01T00:00:00Z"


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(rec, "utc_iso", lambda *a: "T0")
    d = Database(tmp_path / "t.db")
    with d.transaction() as conn:
        for dep, mode in (("live1", "live"), ("live2", "live"), ("pap", "paper")):
            conn.execute("INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, "
                         "created_at, updated_at) VALUES (?, ?, ?, 'running', '{}', '{}', '1', ?, ?)", (dep, dep, mode, NOW, NOW))
        for run, sym, sid, qty in (("live1", "infy", "1594", 10), ("live2", "INFY", "1594", 5), ("live1", "TCS", "", -3),
                                   ("live1", "ZERO", "9", 0), ("pap", "HDFC", "1333", 7)):
            conn.execute("INSERT INTO positions (run_id, symbol, security_id, product, qty, avg_price, realized_pnl, opened_at, "
                         "updated_at) VALUES (?, ?, ?, 'CNC', ?, '1', '0', ?, ?)", (run, sym, sid, qty, NOW, NOW))
    return d


def test_match_when_every_quantity_agrees(db):
    st = rec.reconcile(db, [{"tradingSymbol": "INFY-EQ", "securityId": "1594", "netQty": "15"},
                            {"symbol": "TCS", "netQty": -3}], [{"orderId": "x", "orderStatus": "TRADED"}])
    assert st == {"status": "match", "diffs": [], "signature": rec._signature([]), "unknown_open_orders": [],
                  "checked_at": "T0", "acknowledged_signature": None, "acknowledged_by": None}
    assert kv_get(db, rec.KEY)[0] == st


def test_diffs_are_keyed_by_security_id_else_symbol_and_sorted(db):
    st = rec.reconcile(db, [
        {"tradingSymbol": "INFY-EQ", "securityId": "1594", "netQty": 12.0},   # 15 local
        {"tradingSymbol": "SBIN", "securityId": "3045", "netQty": "4"},      # broker only
        {"tradingSymbol": "junk", "netQty": "abc"},                         # unparseable -> 0 -> ignored
        {"tradingSymbol": "ZERO", "securityId": "9", "netQty": 0},
    ], [])                                                                   # local TCS -3 has no broker side
    assert st["status"] == "mismatch" and st["unknown_open_orders"] == []
    assert st["diffs"] == [
        {"symbol": "INFY-EQ", "security_id": "1594", "local_qty": 15, "broker_qty": 12, "delta": -3},
        {"symbol": "SBIN", "security_id": "3045", "local_qty": 0, "broker_qty": 4, "delta": 4},
        {"symbol": "TCS", "security_id": "TCS", "local_qty": -3, "broker_qty": 0, "delta": 3},
    ]
    assert st["signature"] == rec._signature(st["diffs"])


def test_open_orders_alone_are_a_mismatch(db):
    orders = [{"orderId": "a", "orderStatus": "pending"}, {"orderId": "b", "orderStatus": "TRANSIT"},
              {"orderId": "c", "orderStatus": "PART_TRADED"}, {"orderId": "d", "orderStatus": "CANCELLED"}, {"orderId": "e"}]
    st = rec.reconcile(db, [{"securityId": "1594", "netQty": 15}, {"symbol": "TCS", "netQty": -3}], orders)
    assert st["status"] == "mismatch" and st["diffs"] == []
    assert st["unknown_open_orders"] == [{"order_id": "a", "status": "pending"}, {"order_id": "b", "status": "TRANSIT"},
                                         {"order_id": "c", "status": "PART_TRADED"}]


def test_acknowledged_signature_holds_only_for_the_same_diffs_and_no_open_orders(db):
    broker = [{"securityId": "1594", "netQty": 1}, {"symbol": "TCS", "netQty": -3}]
    st = rec.reconcile(db, broker, [])
    kv_put(db, rec.KEY, {**st, "acknowledged_signature": st["signature"], "acknowledged_by": "ops"})
    again = rec.reconcile(db, broker, [])
    assert again["status"] == "acknowledged" and again["acknowledged_signature"] == st["signature"]
    assert again["acknowledged_by"] == "ops"
    with_order = rec.reconcile(db, broker, [{"orderId": "z", "orderStatus": "PENDING"}])
    assert with_order["status"] == "mismatch" and with_order["acknowledged_signature"] is None
    assert with_order["acknowledged_by"] is None
    kv_put(db, rec.KEY, {**st, "acknowledged_signature": st["signature"], "acknowledged_by": "ops"})
    changed = rec.reconcile(db, [{"securityId": "1594", "netQty": 2}, {"symbol": "TCS", "netQty": -3}], [])
    assert changed["status"] == "mismatch" and changed["acknowledged_by"] is None
