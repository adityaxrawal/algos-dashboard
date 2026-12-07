"""M14 — target-position helper (never trades on an unknown book), strategy-driven cancel of working orders."""

from __future__ import annotations

from datetime import datetime, timedelta

import pandas as pd

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine, Context
from algo_dashboard.execution.feed import FakeQuoteFeed
from algo_dashboard.execution.journal import TradeJournal
from algo_dashboard.execution.notify import Notifier
from algo_dashboard.execution.paper import PaperBroker
from algo_dashboard.execution.runner import LoopConfig, TradingLoop
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.strategies.toolkit import (
    cancel_pending_intent,
    target_position_intent,
)
from algo_dashboard.types import (
    Instrument,
    OrderIntent,
    OrderType,
    Position,
    ProductType,
    Segment,
    Side,
)

INST = {"AAA": Instrument("1", "AAA", Segment.NSE_EQ, "EQUITY", lot_size=10, margin_pct=1.0)}


def _ctx(held=0, pending=(), reliable=True):
    pos = {"AAA": Position("AAA", quantity=held, avg_price=100.0)} if held else {}
    return Context(
        now=pd.Timestamp("2025-03-18 10:00"), cash=1e6, equity=1e6, history={}, last_prices={"AAA": 100.0}, positions=pos,
        instruments=INST, pending_symbols=frozenset(pending), positions_reliable=reliable,
    )


# ---- target position ------------------------------------------------------------------------------------------------


def test_delta_is_computed_from_the_current_position():
    buy = target_position_intent(_ctx(held=0), "AAA", 50)
    assert (buy.side, buy.quantity, buy.order_type) == (Side.BUY, 50, OrderType.MARKET)
    assert target_position_intent(_ctx(held=30), "AAA", 50).quantity == 20
    sell = target_position_intent(_ctx(held=50), "AAA", 20)
    assert (sell.side, sell.quantity) == (Side.SELL, 30)
    flat = target_position_intent(_ctx(held=50), "AAA", 0)
    assert (flat.side, flat.quantity) == (Side.SELL, 50)
    short = target_position_intent(_ctx(held=10), "AAA", -20)
    assert (short.side, short.quantity) == (Side.SELL, 30)  # one order flips long 10 -> short 20


def test_nothing_to_do_when_already_at_target_or_an_order_is_working():
    assert target_position_intent(_ctx(held=50), "AAA", 50) is None
    assert target_position_intent(_ctx(held=0, pending={"AAA"}), "AAA", 50) is None  # never stack a second order


def test_a_target_that_is_not_a_lot_multiple_is_refused_not_rounded():
    ctx = _ctx()
    assert target_position_intent(ctx, "AAA", 55) is None
    assert ctx.diagnostics.get("target_not_lot_multiple") == 1


def test_an_unreliable_position_view_means_no_order():
    ctx = _ctx(held=0, reliable=False)
    assert target_position_intent(ctx, "AAA", 50) is None  # we do NOT assume flat and buy the full target on top of an unknown book
    assert ctx.diagnostics.get("position_unknown") == 1


def test_product_tag_and_reason_pass_through():
    i = target_position_intent(_ctx(), "AAA", 10, product=ProductType.CNC, tag="rb", reason="rebalance")
    assert (i.product, i.tag, i.reason) == (ProductType.CNC, "rb", "rebalance")


# ---- the live loop marks the view unreliable when the broker read fails ---------------------------------------------------


class _FlakyBroker(PaperBroker):
    fail = False

    def positions(self):
        if self.fail:
            raise ConnectionError("broker down")
        return super().positions()


def test_a_failed_periodic_reconcile_makes_the_context_unreliable_until_the_next_good_read(tmp_path):
    inst = Instrument("1", "TEST", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)
    broker = _FlakyBroker(starting_capital=50_000, cost_model=CostModel(slippage_pct=0.0))

    class Idle(Strategy):
        name = "idle"

        def on_bar(self, ctx):
            return []

    loop = TradingLoop(
        strategy=Idle(), broker=broker, feed=FakeQuoteFeed({"TEST": 100.0}), instruments={"TEST": inst},
        config=LoopConfig(strategy_name="t", mode="live", reconcile_interval_s=1, poll_seconds=0, max_iterations=1),
        cost_model=CostModel(slippage_pct=0.0), starting_capital=50_000, journal=TradeJournal(tmp_path / "j"), notifier=Notifier(),
        clock=lambda: datetime(2025, 3, 18, 10, 0),
    )
    t0 = pd.Timestamp("2025-03-18 10:00:00")
    assert loop._context(t0).positions_reliable is True
    broker.fail = True
    loop._reconcile_periodic(t0)
    assert loop._context(t0).positions_reliable is False
    broker.fail = False
    loop._reconcile_periodic(t0 + timedelta(seconds=5))
    assert loop._context(t0).positions_reliable is True


# ---- strategy cancels a working order -------------------------------------------------------------------------------------


def test_cancel_intent_shape():
    c = cancel_pending_intent("AAA")
    assert c.symbol == "AAA" and c.meta == {"action": "cancel_pending"}


class _LimitThenCancel(Strategy):
    """Places a far-from-market limit buy, then cancels it two bars later."""

    name = "limit-cancel"

    def __init__(self):
        self.n = 0

    def on_bar(self, ctx):
        self.n += 1
        if self.n == 2:
            return [OrderIntent("TEST", Side.BUY, 5, OrderType.LIMIT, limit_price=1.0, tag="l", reason="far limit")]
        if self.n == 4:
            return [cancel_pending_intent("TEST")]
        return []


def test_backtest_engine_cancels_a_working_order_on_request(daily_frame, equity_instrument):
    eng = BacktestEngine({"TEST": equity_instrument}, CostModel(slippage_pct=0.0), starting_capital=100_000, order_ttl_bars=10)
    res = eng.run(_LimitThenCancel(), {"TEST": daily_frame})
    assert res.fills.empty
    statuses = list(res.orders["status"])
    assert "queued" in statuses and "cancelled" in statuses and "expired" not in statuses
    assert any("strategy" in str(r) for r in res.orders["reason"])


def test_paper_loop_cancels_a_working_order_on_request(tmp_path):
    inst = Instrument("1", "TEST", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)
    cancelled: list[str] = []

    class _Broker(PaperBroker):
        def cancel(self, order_id):
            cancelled.append(order_id)
            return True

    loop = TradingLoop(
        strategy=_LimitThenCancel(), broker=_Broker(starting_capital=50_000, cost_model=CostModel(slippage_pct=0.0)),
        feed=FakeQuoteFeed({"TEST": 100.0}), instruments={"TEST": inst},
        config=LoopConfig(strategy_name="t", mode="paper", poll_seconds=0, max_iterations=1), cost_model=CostModel(slippage_pct=0.0),
        starting_capital=50_000, journal=TradeJournal(tmp_path / "j"), notifier=Notifier(), clock=lambda: datetime(2025, 3, 18, 10, 0),
    )
    loop._pending_orders["oid-1"] = {"intent": OrderIntent("TEST", Side.BUY, 5, OrderType.LIMIT, limit_price=1.0)}
    loop._execute(cancel_pending_intent("TEST"), pd.Timestamp("2025-03-18 10:00"))
    assert cancelled == ["oid-1"] and not loop._pending_orders
    loop._execute(cancel_pending_intent("TEST"), pd.Timestamp("2025-03-18 10:00"))  # nothing left: a quiet no-op
    assert cancelled == ["oid-1"]


# ---- partial fills: the remainder keeps working until the strategy cancels ----------------------------------------------------


def test_a_partial_fill_keeps_the_filled_part_and_the_remainder_working_until_cancelled(tmp_path):
    from algo_dashboard.execution.broker import OrderResult
    from algo_dashboard.types import Fill

    inst = Instrument("1", "TEST", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)
    events: list[str] = []

    class Partial(PaperBroker):
        def place(self, intent, instrument, ref_price, timeout_s=None):
            events.append("place")
            return OrderResult(True, "oid-9", "submitted, fill pending")

        def check_order(self, order_id, intent, instrument):
            fill = Fill("TEST", Side.BUY, 3, 100.0, pd.Timestamp("2025-03-18 10:01", tz="Asia/Kolkata"), costs={}, tag="p")
            return "part_traded", fill, ""

        def cancel(self, order_id):
            events.append(f"cancel:{order_id}")
            return True

    loop = TradingLoop(
        strategy=_LimitThenCancel(), broker=Partial(starting_capital=50_000, cost_model=CostModel(slippage_pct=0.0)),
        feed=FakeQuoteFeed({"TEST": 100.0}), instruments={"TEST": inst},
        config=LoopConfig(strategy_name="t", mode="paper", poll_seconds=0, max_iterations=1), cost_model=CostModel(slippage_pct=0.0),
        starting_capital=50_000, journal=TradeJournal(tmp_path / "j"), notifier=Notifier(), clock=lambda: datetime(2025, 3, 18, 10, 0),
    )
    t = pd.Timestamp("2025-03-18 10:00", tz="Asia/Kolkata")
    loop.prices["TEST"] = 100.0
    loop._execute(OrderIntent("TEST", Side.BUY, 10, tag="p", reason="entry"), t)
    assert "oid-9" in loop._pending_orders and loop._has_pending("TEST")

    loop._reconcile_pending(t)  # the broker reports 3 of 10 filled
    assert loop.portfolio.positions["TEST"].quantity == 3
    assert "oid-9" in loop._pending_orders  # the other 7 are still working
    loop._execute(OrderIntent("TEST", Side.BUY, 5, tag="p", reason="second try"), t)
    assert events.count("place") == 1  # never stack a second order on a working one

    loop._execute(cancel_pending_intent("TEST"), t)  # the strategy decides to give up on the remainder
    assert events[-1] == "cancel:oid-9" and not loop._pending_orders
    assert loop.portfolio.positions["TEST"].quantity == 3  # what filled stays
