"""M26.3 — paper/live sizing uses the same intraday leverage as backtests: an INTRADAY equity entry is accounted and
placed at `LoopConfig.intraday_margin[symbol]`; CNC at full cash; strategies see it through ctx.size()."""

from datetime import datetime, timedelta

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.execution.feed import FakeQuoteFeed
from algo_dashboard.execution.journal import TradeJournal
from algo_dashboard.execution.notify import Notifier
from algo_dashboard.execution.paper import PaperBroker
from algo_dashboard.execution.runner import LoopConfig, TradingLoop
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import (
    Instrument,
    OrderIntent,
    OrderType,
    ProductType,
    Segment,
    Side,
)


class BuyOnce(Strategy):
    name = "buy-once"

    def __init__(self, qty, product):
        self.qty, self.product, self.done, self.sized = qty, product, False, None

    def on_bar(self, ctx):
        if self.done:
            return []
        self.done = True
        self.sized = ctx.intraday_margin.get("TEST")
        return [OrderIntent("TEST", Side.BUY, self.qty, OrderType.MARKET, product=self.product, tag="t", reason="entry")]


def _run(tmp_path, qty, product=ProductType.INTRADAY, intraday_margin=None):
    inst = Instrument("1", "TEST", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)
    broker = PaperBroker(starting_capital=50_000, cost_model=CostModel(slippage_pct=0.0))
    journal = TradeJournal(tmp_path / "journal")
    state = {"t": datetime(2024, 6, 3, 9, 25, 0)}

    def clock():
        cur = state["t"]
        state["t"] = cur + timedelta(minutes=5)
        return cur

    strat = BuyOnce(qty, product)
    TradingLoop(strategy=strat, broker=broker, feed=FakeQuoteFeed({"TEST": 100.0}), instruments={"TEST": inst},
                config=LoopConfig(strategy_name="lev", mode="paper", max_iterations=3, poll_seconds=0, intraday_margin=intraday_margin),
                cost_model=CostModel(slippage_pct=0.0), starting_capital=50_000, journal=journal, notifier=Notifier(),
                clock=clock).run()
    return journal.orders(), strat


def test_intraday_entry_beyond_cash_fills_with_leverage(tmp_path):
    orders, strat = _run(tmp_path, 800, intraday_margin={"TEST": 0.5})  # 80,000 notional on 50,000 at 50 % margin
    assert strat.sized == 0.5
    assert (orders["status"] == "filled").all() and len(orders) == 2  # entry + shutdown square-off


def test_the_same_entry_without_leverage_or_as_cnc_is_refused(tmp_path):
    for kw in ({}, {"product": ProductType.CNC, "intraday_margin": {"TEST": 0.5}}):
        orders, _ = _run(tmp_path / str(len(kw)), 800, **kw)
        assert not (orders["status"] == "filled").any() if len(orders) else True
