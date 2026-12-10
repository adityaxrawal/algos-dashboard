"""Characterization of services/orders.list_orders (python-doctor refactor safety net): every filter, their
combination, the IST date window, its errors and cursor paging, on a seeded database."""

from __future__ import annotations

import pytest

from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.services import orders as svc

ORDERS = [  # uid, run, symbol, side, state, reason, created (UTC)
    ("o1", "dp", "INFY", "BUY", "filled", None, "2026-12-01T04:00:00Z"),
    ("o2", "dp", "INFY", "SELL", "rejected", "margin shortfall", "2026-12-01T05:00:00Z"),
    ("o3", "dl", "TCS", "BUY", "rejected", "RMS: price band", "2026-12-01T19:00:00Z"),   # 2 Dec 00:30 IST
    ("o4", "dl", "TCS", "SELL", "filled", None, "2026-12-02T06:00:00Z"),
    ("o5", "dl", "INFY", "BUY", "open", None, "2026-12-02T06:00:00Z"),                    # same time as o4
    ("o6", "dx", "HDFC", "BUY", "filled", None, "2026-12-03T06:00:00Z"),                  # no deployment row
]


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    d = Database(tmp_path_factory.mktemp("orders") / "t.db")
    now = "2026-12-01T00:00:00Z"
    with d.transaction() as conn:
        for dep, mode in (("dp", "paper"), ("dl", "live")):
            conn.execute("INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, "
                         "created_at, updated_at) VALUES (?, 's', ?, 'stopped', '{}', '{}', '1', ?, ?)", (dep, mode, now, now))
        for uid, run, sym, side, state, reason, ts in ORDERS:
            conn.execute("INSERT INTO orders (order_uid, run_id, correlation_id, symbol, security_id, segment, side, order_type, "
                         "product, qty, filled_qty, remaining_qty, state, reject_reason, created_at, updated_at) "
                         "VALUES (?, ?, ?, ?, '1', 'NSE_EQ', ?, 'MARKET', 'CNC', 1, 0, 1, ?, ?, ?, ?)",
                         (uid, run, uid, sym, side, state, reason, ts, ts))
    return d


def _list(db, limit=50, after=None, **kw):
    """Callers' flat filters -> list_orders(filters=OrderFilter(...))."""
    return svc.list_orders(db, filters=svc.OrderFilter(**kw), limit=limit, after=after)


def _ids(db, **kw):
    items, more = _list(db, **kw)
    return [i["order_id"] for i in items], more


@pytest.mark.parametrize(("kw", "ids"), [
    ({}, ["o6", "o5", "o4", "o3", "o2", "o1"]),
    ({"mode": "live"}, ["o5", "o4", "o3"]),
    ({"status": "rejected"}, ["o3", "o2"]),
    ({"symbol": "INFY"}, ["o5", "o2", "o1"]),
    ({"deployment_id": "dx"}, ["o6"]),
    ({"side": "sell"}, ["o4", "o2"]),                      # side is upper-cased
    ({"status": "FILLED"}, []),                            # other filters are not
    ({"reason": "band"}, ["o3"]),
    ({"reason": "%"}, ["o3", "o2"]),                       # LIKE: a bare % matches every reason, NULL never
    ({"date_from": "2026-12-02"}, ["o6", "o5", "o4", "o3"]),
    ({"date_to": "2026-12-01"}, ["o2", "o1"]),
    ({"date_from": "2026-12-02", "date_to": "2026-12-02"}, ["o5", "o4", "o3"]),
    ({"mode": "live", "side": "BUY", "symbol": "TCS"}, ["o3"]),
    ({"mode": "", "status": None}, ["o6", "o5", "o4", "o3", "o2", "o1"]),  # empty values do not filter
])
def test_filters(db, kw, ids):
    assert _ids(db, **kw) == (ids, False)


def test_paging_by_cursor_breaks_created_at_ties_by_uid(db):
    page1, more = _list(db, limit=2)
    assert [i["order_id"] for i in page1] == ["o6", "o5"] and more
    after = (page1[-1]["created_at"], page1[-1]["order_id"])
    assert _ids(db, limit=2, after=after) == (["o4", "o3"], True)
    assert _ids(db, limit=10, after=("2026-12-01T05:00:00Z", "o2")) == (["o1"], False)
    assert _ids(db, limit=3, mode="live", after=after) == (["o4", "o3"], False)


def test_row_shape(db):
    item = _list(db, symbol="TCS", status="rejected")[0][0]
    assert item == {"order_id": "o3", "deployment_id": "dl", "mode": "live", "strategy_id": "s", "broker_order_id": None,
                    "symbol": "TCS", "side": "BUY", "order_type": "MARKET", "product": "CNC", "qty": 1, "filled_qty": 0,
                    "state": "rejected", "reject_reason": "RMS: price band", "created_at": "2026-12-01T19:00:00Z",
                    "updated_at": "2026-12-01T19:00:00Z"}


@pytest.mark.parametrize(("kw", "message"), [
    ({"date_from": "2026-12-05", "date_to": "2026-12-01"}, "date range must be 0-366 days"),
    ({"date_from": "2025-01-01", "date_to": "2026-12-01"}, "date range must be 0-366 days"),
    ({"date_from": "x", "date_to": "2026-12-01"}, "from/to must be YYYY-MM-DD"),
])
def test_date_errors(db, kw, message):
    with pytest.raises(AppError) as e:
        _list(db, **kw)
    assert str(e.value) == message and e.value.http_status == 400


def test_a_366_day_range_is_allowed(db):
    assert _ids(db, date_from="2025-12-01", date_to="2026-12-02")[0] == ["o5", "o4", "o3", "o2", "o1"]
