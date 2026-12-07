"""TradingLoop + LiveBarBuilder tests with a fake feed (no network)."""

from datetime import datetime, timedelta

import pandas as pd

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.execution.feed import FakeQuoteFeed
from algo_dashboard.execution.journal import TradeJournal
from algo_dashboard.execution.notify import Notifier
from algo_dashboard.execution.paper import PaperBroker
from algo_dashboard.execution.runner import LiveBarBuilder, LoopConfig, TradingLoop
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import (
    Instrument,
    OrderIntent,
    OrderType,
    Segment,
    Side,
)


class BuyFirstBar(Strategy):
    name = "test-buy"

    def __init__(self):
        self.bought = False

    def on_bar(self, ctx):
        if self.bought:
            return []
        self.bought = True
        return [OrderIntent("TEST", Side.BUY, 5, OrderType.MARKET, tag="t", reason="entry")]


def test_bar_builder_completes_on_interval():
    builder = LiveBarBuilder(interval_min=5)
    t0 = pd.Timestamp("2024-06-03 09:15")
    builder.update("TEST", t0, 100.0)
    builder.update("TEST", t0 + pd.Timedelta(minutes=2), 102.0)
    assert builder.drain() == []  # bar still open

    builder.update("TEST", t0 + pd.Timedelta(minutes=5), 101.0)  # new slot -> finalize previous
    completed = builder.drain()
    assert len(completed) == 1
    sym, bar = completed[0]
    assert sym == "TEST"
    assert bar["open"] == 100.0 and bar["high"] == 102.0 and bar["low"] == 100.0 and bar["close"] == 102.0


def test_loop_places_order_and_journals(tmp_path):
    inst = Instrument("1", "TEST", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)
    feed = FakeQuoteFeed({"TEST": 100.0})
    broker = PaperBroker(starting_capital=50_000, cost_model=CostModel(slippage_pct=0.0))
    journal = TradeJournal(tmp_path / "journal")

    clock_state = {"t": datetime(2024, 6, 3, 9, 25, 0)}

    def clock():
        cur = clock_state["t"]
        clock_state["t"] = cur + timedelta(minutes=5)
        return cur

    loop = TradingLoop(
        strategy=BuyFirstBar(),
        broker=broker,
        feed=feed,
        instruments={"TEST": inst},
        config=LoopConfig(strategy_name="test-buy", mode="paper", max_iterations=3, poll_seconds=0),
        cost_model=CostModel(slippage_pct=0.0),
        starting_capital=50_000,
        journal=journal,
        notifier=Notifier(),
        clock=clock,
    )
    loop.run()

    # run() ends with a shutdown square-off, so the round trip is complete:
    # one buy fill + one square-off sell fill -> one realized trade in the journal
    assert broker.positions() == {} or all(q == 0 for q in broker.positions().values())
    orders = journal.orders()
    assert len(orders) == 2
    assert (orders["status"] == "filled").all()
    fills = journal.fills()
    assert len(fills) == 2
    assert fills.iloc[0]["quantity"] == 5
    trades = journal.trades()
    assert len(trades) == 1


def test_loop_square_off_closes_position(tmp_path):
    inst = Instrument("1", "TEST", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)
    feed = FakeQuoteFeed({"TEST": 100.0})
    broker = PaperBroker(starting_capital=50_000, cost_model=CostModel(slippage_pct=0.0))
    journal = TradeJournal(tmp_path / "journal")

    loop = TradingLoop(
        strategy=BuyFirstBar(),
        broker=broker,
        feed=feed,
        instruments={"TEST": inst},
        config=LoopConfig(strategy_name="test-buy", mode="paper", max_iterations=1, poll_seconds=0),
        cost_model=CostModel(slippage_pct=0.0),
        starting_capital=50_000,
        journal=journal,
        notifier=Notifier(),
        clock=lambda: datetime(2024, 6, 3, 9, 25, 0),
    )
    loop.run_once(pd.Timestamp("2024-06-03 09:25"))
    loop.run_once(pd.Timestamp("2024-06-03 09:30"))
    assert broker.positions() == {"TEST": 5}

    loop.square_off()
    assert broker.positions() == {} or all(q == 0 for q in broker.positions().values())
    assert len(journal.trades()) == 1  # round turn realized


def test_square_off_only_flattens_intraday_positions(tmp_path):
    """Swing (CNC) positions must survive EOD square-off; MIS positions must not."""
    from algo_dashboard.types import OrderType, ProductType, Side

    class BuyBoth(Strategy):
        name = "buy-both"

        def __init__(self):
            self.sent = False

        def on_bar(self, ctx):
            if self.sent:
                return []
            self.sent = True
            return [
                OrderIntent("MIS", Side.BUY, 5, OrderType.MARKET, product=ProductType.INTRADAY, tag="m"),
                OrderIntent("CNC", Side.BUY, 5, OrderType.MARKET, product=ProductType.CNC, tag="c"),
            ]

    instruments = {
        "MIS": Instrument("1", "MIS", Segment.NSE_EQ, "EQUITY", margin_pct=1.0),
        "CNC": Instrument("2", "CNC", Segment.NSE_EQ, "EQUITY", margin_pct=1.0),
    }
    feed = FakeQuoteFeed({"MIS": 100.0, "CNC": 100.0})
    broker = PaperBroker(starting_capital=50_000, cost_model=CostModel(slippage_pct=0.0))
    from algo_dashboard.execution.risk import RiskLimits, RiskManager

    clock = lambda: datetime(2024, 6, 3, 9, 25, 0)
    loop = TradingLoop(
        strategy=BuyBoth(), broker=broker, feed=feed, instruments=instruments,
        config=LoopConfig(strategy_name="buy-both", mode="paper", max_iterations=1, poll_seconds=0),
        cost_model=CostModel(slippage_pct=0.0), starting_capital=50_000,
        risk=RiskManager(RiskLimits(allow_overnight=True), clock=clock),
        journal=TradeJournal(tmp_path / "j"), notifier=Notifier(), clock=clock,
    )
    loop.run_once(pd.Timestamp("2024-06-03 09:25"))
    loop.run_once(pd.Timestamp("2024-06-03 09:30"))
    assert broker.positions() == {"MIS": 5, "CNC": 5}

    loop.square_off()
    assert broker.positions() == {"CNC": 5}  # swing leg survives the session


# ---- CR-01: bar-gated execution & OR boundary alignment --------------------

def test_run_once_gates_on_bar_completion_not_poll_ticks(tmp_path):
    """Multiple polls inside one 5m bar must not invoke strategy.on_bar() until the bar closes."""
    calls: list[pd.Timestamp] = []

    class RecordingStrategy(Strategy):
        name = "rec"

        def on_bar(self, ctx):
            calls.append(ctx.now)
            return []

    inst = Instrument("1", "TEST", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)
    feed = FakeQuoteFeed({"TEST": 100.0})
    loop = TradingLoop(
        strategy=RecordingStrategy(),
        broker=PaperBroker(starting_capital=50_000, cost_model=CostModel(slippage_pct=0.0)),
        feed=feed,
        instruments={"TEST": inst},
        config=LoopConfig(strategy_name="rec", mode="paper", bar_interval_min=5, poll_seconds=0),
        journal=TradeJournal(tmp_path / "j"),
        notifier=Notifier(),
        clock=lambda: datetime(2024, 6, 3, 9, 25, 0),
    )

    # 6 polls within the 09:25–09:29:50 bar: zero completed bars -> zero on_bar calls
    for sec in range(0, 300, 50):
        loop.run_once(pd.Timestamp("2024-06-03 09:25:00") + pd.Timedelta(seconds=sec))
    assert calls == []

    # 09:30:00 closes the 09:25 bar: on_bar fires exactly once with ctx.now == 09:25:00
    loop.run_once(pd.Timestamp("2024-06-03 09:30:00"))
    assert calls == [pd.Timestamp("2024-06-03 09:25:00")]


def test_daily_mode_calls_on_bar_once_per_day(tmp_path):
    """CR-01: Daily strategies (S3/S5) must evaluate once per session, never on every 30s poll."""
    calls: list[pd.Timestamp] = []

    class DailyRec(Strategy):
        name = "daily-rec"

        def on_bar(self, ctx):
            calls.append(ctx.now)
            return []

    inst = Instrument("1", "TCS", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)
    feed = FakeQuoteFeed({"TCS": 100.0})
    loop = TradingLoop(
        strategy=DailyRec(),
        broker=PaperBroker(starting_capital=300_000, cost_model=CostModel(slippage_pct=0.0)),
        feed=feed,
        instruments={"TCS": inst},
        config=LoopConfig(strategy_name="test-strat", timeframe="daily", poll_seconds=0),
        journal=TradeJournal(tmp_path / "j"),
        notifier=Notifier(),
        clock=lambda: datetime(2024, 6, 3, 15, 15, 0),
    )

    for minute in range(10):
        loop.run_once(pd.Timestamp("2024-06-03 10:00:00") + pd.Timedelta(minutes=minute))
    assert calls == []

    # At 15:15 daily evaluation triggers once, and subsequent polls on the same day do not re-trigger
    loop.run_once(pd.Timestamp("2024-06-03 15:15:00"))
    loop.run_once(pd.Timestamp("2024-06-03 15:16:00"))
    assert len(calls) == 1


def test_portfolio_state_accumulates_entry_and_exit_costs_and_handles_tz_mismatch(tmp_path):
    """HI-06 & tz safety: PortfolioState round-turn costs == entry + exit; naive/IST _append_bar doesn't crash."""
    from algo_dashboard.execution.runner import PortfolioState

    ps = PortfolioState(cash=100_000.0)
    ps.apply("TCS", Side.BUY, 10, 100.0, costs=5.0, margin_rate=1.0, tag="t", ts=pd.Timestamp("2024-06-03 09:25"))
    realized = ps.apply("TCS", Side.SELL, 10, 110.0, costs=7.5, margin_rate=1.0, tag="t", ts=pd.Timestamp("2024-06-03 10:00"))
    assert realized is not None
    assert realized["costs"] == 12.5  # 5.0 entry + 7.5 exit
    assert realized["net_pnl"] == 100.0 - 12.5

    # Empty 0-byte CSV in TradeJournal must not crash
    j = TradeJournal(tmp_path / "j")
    (tmp_path / "j" / "trades.csv").write_text("")
    assert j.trades().empty

    # Naive bar appended onto IST warmup history must align cleanly without TypeError
    inst = Instrument("1", "TCS", Segment.NSE_EQ, "EQUITY")
    ist_frame = pd.DataFrame(
        {"open": [100.0], "high": [101.0], "low": [99.0], "close": [100.0], "volume": [10.0]},
        index=pd.DatetimeIndex(["2024-06-03 09:15"], tz="Asia/Kolkata"),
    )
    loop = TradingLoop(
        strategy=BuyFirstBar(),
        broker=PaperBroker(starting_capital=100_000),
        feed=FakeQuoteFeed({"TCS": 100.0}, {"TCS": ist_frame}),
        instruments={"TCS": inst},
        journal=j,
        notifier=Notifier(),
    )
    loop.warmup()
    naive_bar = pd.Series(
        {"open": 101.0, "high": 102.0, "low": 100.0, "close": 101.0, "volume": 20.0},
        name=pd.Timestamp("2024-06-03 09:20"),
    )
    loop._append_bar("TCS", naive_bar)
    assert len(loop.history["TCS"]) == 2
    assert str(loop.history["TCS"].index.tz) == "Asia/Kolkata"


# ---- Phase 3: state persistence, heartbeats, error logging, journal lock ----

def test_reconcile_startup_notifies_on_live_broker_error(tmp_path):
    """MED-02: reconcile_startup must log & notify live errors instead of silent pass."""
    class BrokenBroker(PaperBroker):
        def position_details(self):
            raise RuntimeError("Dhan auth token expired")

    messages = []

    class CapNotifier(Notifier):
        def send(self, message, level="info"):
            messages.append((level, message))

    inst = Instrument("49081", "NIFTY", Segment.NSE_FNO, "FUTIDX", lot_size=75, margin_pct=0.12)
    loop = TradingLoop(
        strategy=BuyFirstBar(),
        broker=BrokenBroker(),
        feed=FakeQuoteFeed({"NIFTY": 22000.0}),
        instruments={"NIFTY": inst},
        config=LoopConfig(strategy_name="test-strat", mode="live", poll_seconds=0),
        journal=TradeJournal(tmp_path / "j"),
        notifier=CapNotifier(),
    )
    loop.reconcile_startup()
    assert any(lvl == "error" and "reconciliation failed" in msg for lvl, msg in messages)


def test_trade_journal_concurrent_appends_have_single_header_and_all_rows(tmp_path):
    """MED-02: Concurrent TradeJournal writers produce exact row count and intact CSV."""
    import concurrent.futures

    root = tmp_path / "j"

    def _write(worker_id: int) -> None:
        j = TradeJournal(root)
        for k in range(15):
            j.log_order("s1", "paper", {"symbol": "NIFTY", "side": "BUY", "quantity": 75, "status": "filled",
                                        "order_id": f"w{worker_id}-{k}"})

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_write, range(4)))

    orders = TradeJournal(root).orders()
    assert len(orders) == 60
    assert (tmp_path / "j" / "orders.csv").read_text().count("order_id") == 1
