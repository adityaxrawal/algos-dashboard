"""M31.4 (owner 2026-12-09): paper fills at Dhan's quote touch — a market BUY at the best ask and a SELL at the best bid,
walking the 5 depth levels for the size — so paper slippage is measured, not the cost model's own assumption. Without
depth the fill falls back to the model and is marked unmeasured (`touch` False), so it never enters the slippage check."""

from __future__ import annotations

import json

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.execution.paper import PaperBroker
from algo_dashboard.execution.touch import DhanTouch, depth_price
from algo_dashboard.services.drift import _live_frames  # noqa: F401 - imported to keep the reader under test
from algo_dashboard.services.orders import split_fill_costs
from algo_dashboard.types import (
    Instrument,
    OrderIntent,
    OrderType,
    ProductType,
    Segment,
    Side,
)

INFY = Instrument("1594", "INFY", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)
DEPTH = {"buy": [{"price": 99.9, "quantity": 10}, {"price": 99.8, "quantity": 50}],
         "sell": [{"price": 100.1, "quantity": 10}, {"price": 100.2, "quantity": 50}]}


def test_depth_price_walks_the_book_for_the_size():
    assert depth_price(DEPTH, "BUY", 10) == 100.1
    assert abs(depth_price(DEPTH, "BUY", 20) - 100.15) < 1e-9  # 10 @ 100.1 + 10 @ 100.2
    assert depth_price(DEPTH, "SELL", 10) == 99.9
    assert abs(depth_price(DEPTH, "SELL", 70) - (10 * 99.9 + 60 * 99.8) / 70) < 1e-9  # past the book: the last level
    assert depth_price({}, "BUY", 1) is None
    assert depth_price({"sell": [{"price": 0, "quantity": 0}]}, "BUY", 1) is None


def _broker(touch):
    return PaperBroker(starting_capital=1_000_000.0, cost_model=CostModel(slippage_pct=0.0005), touch=touch)


def test_a_market_order_fills_at_the_touch_and_is_marked_measured():
    b = _broker(lambda inst, side, qty: depth_price(DEPTH, side, qty))
    res = b.place(OrderIntent("INFY", Side.BUY, 20, product=ProductType.INTRADAY), INFY, 100.0)
    assert res.ok and abs(res.fill.price - 100.15) < 1e-9 and res.fill.touch is True


def test_without_depth_the_model_prices_it_and_it_is_not_measured():
    b = _broker(lambda inst, side, qty: None)
    res = b.place(OrderIntent("INFY", Side.BUY, 1, product=ProductType.INTRADAY), INFY, 100.0)
    assert res.ok and res.fill.price == 100.05 and res.fill.touch is False
    assert _broker(None).place(OrderIntent("INFY", Side.BUY, 1), INFY, 100.0).fill.touch is False


def test_a_limit_order_fills_only_when_the_touch_crosses_it():
    b = _broker(lambda inst, side, qty: depth_price(DEPTH, side, qty))
    assert not b.place(OrderIntent("INFY", Side.BUY, 1, order_type=OrderType.LIMIT, limit_price=100.0), INFY, 99.95).ok
    res = b.place(OrderIntent("INFY", Side.SELL, 1, order_type=OrderType.LIMIT, limit_price=99.9), INFY, 100.0)
    assert res.ok and res.fill.price == 99.9


def test_dhan_touch_reads_the_quote_depth_from_dhan():
    from algo_dashboard.data.dhan_client import DhanClient
    from algo_dashboard.testing.fake_dhan import FakeDhanServer

    with FakeDhanServer() as srv:
        srv.state.ltp_map[("NSE_EQ", "1594")] = 1500.0
        touch = DhanTouch(DhanClient(srv.state.client_id, srv.state.access_token, base_url=srv.v2_url))
        ask, bid = touch(INFY, "BUY", 1), touch(INFY, "SELL", 1)
    assert ask is not None and bid is not None and bid < 1500.0 < ask


def test_markers_in_a_fills_costs_are_never_charges():
    costs, slip = split_fill_costs(100.15, "BUY", json.dumps({"brokerage": 20.0, "_ref_price": 100.0, "_touch": 1}))
    assert set(costs) == {"brokerage"} and slip["slippage_bps"] == "15.00"


def test_the_paper_worker_fills_at_the_touch_only_with_a_dhan_quote_feed(tmp_path):
    from algo_dashboard.db import Database
    from algo_dashboard.execution.paper_worker import PaperWorker

    class Client:
        def quote(self, securities):
            return {"data": {}}

    class Feed:
        client = Client()

    w = PaperWorker({"deployment_id": "d", "strategy_id": "x", "capital": "1", "instrument_ids": [], "params": {}},
                    db=Database(tmp_path / "t.db"), feed=None, journal_root=tmp_path / "j")
    assert isinstance(w._make_broker(1.0, {}, Feed()).touch, DhanTouch)
    assert w._make_broker(1.0, {}, object()).touch is None  # a simulated feed: the cost model prices the fills
