"""CR-01 / CR-02 regression tests for RiskManager.

CR-01: default clock must not raise NameError (datetime import).
CR-02: MARKET orders must carry a verifiable reference price, and risk-reducing
       orders must pass daily-loss / kill-switch / entry-window gates.
"""

from datetime import datetime

from algo_dashboard.clock import IST
from algo_dashboard.execution.risk import RiskLimits, RiskManager
from algo_dashboard.types import OrderIntent, OrderType, Position, ProductType, Side


def _entry(**kw) -> OrderIntent:
    defaults = {
        "symbol": "INFY", "side": Side.BUY, "quantity": 10, "order_type": OrderType.MARKET,
        "product": ProductType.INTRADAY, "tag": "t", "reason": "entry",
    }
    defaults.update(kw)
    return OrderIntent(**defaults)


def _long_position(qty: int = 10) -> dict:
    return {"INFY": Position(symbol="INFY", quantity=qty, avg_price=100.0)}


def _in_window_clock():
    """10:00 IST — inside the default entry window (09:20-14:45)."""
    return lambda: datetime(2024, 6, 3, 10, 0, 0)


# ---- CR-01: default clock -------------------------------------------------

def test_default_clock_no_name_error():
    """CR-01: RiskManager() with clock=None must not raise NameError (datetime)."""
    rm = RiskManager()
    # these all hit the wall-clock path that used to crash
    rm.record_fill_pnl(-50.0)
    assert isinstance(rm.square_off_due(), bool)
    assert rm._now_date() == datetime.now(IST).date()  # risk dates are IST; the host clock may be UTC
    # approve() with an in-window wall clock path is exercised via injected clock below
    rm2 = RiskManager(clock=_in_window_clock())
    assert rm2.approve(_entry(), cash=100_000, equity=100_000, positions={}, ref_price=100.0) is None


def test_injected_clock_used():
    clock = lambda: datetime(2024, 6, 3, 9, 25, 0)
    rm = RiskManager(clock=clock)
    assert rm._now() == datetime(2024, 6, 3, 9, 25, 0).time()
    assert rm.approve(_entry(), 1e6, 1e6, {}, ref_price=100.0) is None


# ---- CR-02a: reference price verification --------------------------------

def test_market_order_with_ref_price_passes():
    rm = RiskManager(RiskLimits(), clock=_in_window_clock())
    assert rm.approve(_entry(quantity=50), cash=1e7, equity=1e7, positions={}, ref_price=100.0) is None


def test_market_entry_without_ref_price_rejected():
    """Without limit/stop/ref price the order cannot be verified -> reject."""
    rm = RiskManager()
    reason = rm.approve(_entry(quantity=10), cash=1e7, equity=1e7, positions={}, ref_price=0.0)
    assert reason is not None and "reference price" in reason


def test_per_trade_risk_cap_enforced_with_stop():
    rm = RiskManager(RiskLimits(max_loss_per_trade_inr=1_000), clock=_in_window_clock())
    intent = _entry(quantity=100, order_type=OrderType.LIMIT, limit_price=200.0, stop_price=190.0)
    # risk = |ref 199 - stop 190| * 100 = 900 -> within cap, passes
    assert rm.approve(intent, cash=1e7, equity=1e7, positions={}, ref_price=199.0) is None
    intent_over = _entry(quantity=200, order_type=OrderType.LIMIT, limit_price=200.0, stop_price=190.0)
    reason = rm.approve(intent_over, cash=1e7, equity=1e7, positions={}, ref_price=199.0)
    assert reason is not None and "per-trade risk" in reason


# ---- CR-02b: risk-reducing orders pass halt gates -------------------------

def test_exit_allowed_after_daily_loss_limit():
    rm = RiskManager(RiskLimits(max_loss_per_day_inr=1000))
    rm.record_fill_pnl(-7000)  # well past the daily halt
    exit_intent = _entry(side=Side.SELL, reason="")  # reason-free, like Broker.close_all
    assert rm.approve(exit_intent, cash=1e6, equity=1e6, positions=_long_position(), ref_price=100.0) is None
    # a fresh entry must still be blocked
    entry = rm.approve(_entry(), cash=1e6, equity=1e6, positions=_long_position(), ref_price=100.0)
    assert entry is not None and "daily loss limit" in entry


def test_exit_allowed_when_kill_switch_engaged():
    rm = RiskManager()
    rm.engage_kill_switch()
    exit_intent = _entry(side=Side.SELL, reason="stop")
    assert rm.approve(exit_intent, cash=1e6, equity=1e6, positions=_long_position(), ref_price=100.0) is None
    entry = rm.approve(_entry(), cash=1e6, equity=1e6, positions=_long_position(0), ref_price=100.0)
    assert entry is not None and "kill switch" in entry


def test_cover_allowed_for_short_position():
    rm = RiskManager()
    rm.engage_kill_switch()
    short = {"BANKNIFTY": Position(symbol="BANKNIFTY", quantity=-35, avg_price=48000.0)}
    cover = OrderIntent("BANKNIFTY", Side.BUY, 35, OrderType.MARKET, reason="")
    assert rm.approve(cover, cash=1e6, equity=1e6, positions=short, ref_price=48000.0) is None


# ---- CR-02c: structural exit detection (not reason strings) ---------------

def test_reason_text_does_not_matter_for_exit_classification():
    rm = RiskManager(RiskLimits(entry_start=datetime(2024, 1, 1, 15, 30).time(),
                                entry_end=datetime(2024, 1, 1, 15, 45).time()))
    # 10:00 is outside this entry window, but SELL into a long is risk-reducing
    rm.clock = lambda: datetime(2024, 6, 3, 10, 0, 0)
    exit_intent = _entry(side=Side.SELL, reason="mystery")
    assert rm.approve(exit_intent, cash=1e6, equity=1e6, positions=_long_position(), ref_price=100.0) is None


def test_entry_rejected_outside_window_but_exit_approved():
    clock = lambda: datetime(2024, 6, 3, 15, 10, 0)  # after entry_end 14:45
    rm = RiskManager(clock=clock)
    assert rm.approve(_entry(), cash=1e6, equity=1e6, positions={}, ref_price=100.0) is not None
    assert rm.approve(_entry(side=Side.SELL, reason=""), 1e6, 1e6, _long_position(), 100.0) is None


def test_scale_in_is_an_entry_and_gate_applies():
    clock = lambda: datetime(2024, 6, 3, 15, 10, 0)
    rm = RiskManager(clock=clock)
    # BUY into an existing long = increasing risk -> entry gates apply
    reason = rm.approve(_entry(), cash=1e6, equity=1e6, positions=_long_position(), ref_price=100.0)
    assert reason is not None and "entry window" in reason


def test_overnight_disabled_blocks_cnc_entry_not_exit():
    rm = RiskManager(RiskLimits(allow_overnight=False))
    cnc_entry = _entry(product=ProductType.CNC)
    reason = rm.approve(cnc_entry, cash=1e6, equity=1e6, positions={}, ref_price=100.0)
    assert reason is not None and "overnight" in reason
    cnc_exit = _entry(side=Side.SELL, product=ProductType.CNC, reason="")
    assert rm.approve(cnc_exit, cash=1e6, equity=1e6, positions=_long_position(), ref_price=100.0) is None


# ---- CR-02 (audit) / ME-01: reversals, lot-size multiples, scenario limits, bar-clock ----

def test_reversal_cannot_bypass_entry_gates():
    """ME-01: SELL 1000 into long 10 opens 990 short and must face all entry gates."""
    # Reversal blocked by kill switch
    rm2 = RiskManager(clock=_in_window_clock())
    rm2.engage_kill_switch()
    assert rm2.approve(_entry(side=Side.SELL, quantity=20), 1e7, 1e7, _long_position(10), ref_price=100.0) is not None

    # Exact close (SELL 10) still passes even with kill switch engaged
    assert rm2.approve(_entry(side=Side.SELL, quantity=10), 1e7, 1e7, _long_position(10), ref_price=100.0) is None

    # Reversal blocked outside the entry window
    rm4 = RiskManager(clock=lambda: datetime(2024, 6, 3, 15, 10, 0))
    reason = rm4.approve(_entry(side=Side.SELL, quantity=1000), 1e7, 1e7, _long_position(10), ref_price=100.0)
    assert reason is not None and "entry window" in reason

    # Bounded reversal passes when gates allow
    rm3 = RiskManager(RiskLimits(), clock=_in_window_clock())
    assert rm3.approve(_entry(side=Side.SELL, quantity=20), 1e7, 1e7, _long_position(10), ref_price=100.0) is None


def test_lot_size_multiple_enforced_in_risk_manager():
    rm = RiskManager(RiskLimits(), clock=_in_window_clock())
    reason = rm.approve(_entry(symbol="BANKNIFTY", quantity=17), 1e7, 1e7, {}, ref_price=48_000.0, lot_size=35)
    assert reason is not None and "lot_size" in reason

    # Partial exit with invalid lot size also rejected
    pos = {"BANKNIFTY": Position(symbol="BANKNIFTY", quantity=35, avg_price=48_000.0)}
    partial_bad = _entry(symbol="BANKNIFTY", side=Side.SELL, quantity=17)
    assert rm.approve(partial_bad, 1e7, 1e7, pos, ref_price=48_000.0, lot_size=35) is not None

    # Exact close of full lot passes
    assert rm.approve(_entry(symbol="BANKNIFTY", side=Side.SELL, quantity=35), 1e7, 1e7, pos, 48_000.0, lot_size=35) is None


def test_backtest_engine_passes_simulated_bar_timestamp_to_risk_manager():
    """ME-01: BacktestEngine must evaluate RiskManager against simulated bar `ts`, not wall clock."""
    import pandas as pd

    from algo_dashboard.backtest.costs import CostModel
    from algo_dashboard.backtest.engine import BacktestEngine
    from algo_dashboard.strategies.base import Strategy
    from algo_dashboard.types import Instrument, Segment

    # Wall clock is frozen at 20:00 (after hours!), but simulated bars are 10:00 and 14:50
    rm = RiskManager(
        RiskLimits(entry_start=datetime(2024, 1, 1, 9, 20).time(), entry_end=datetime(2024, 1, 1, 14, 45).time()),
        clock=lambda: datetime(2024, 6, 3, 20, 0, 0),
    )

    class TwoTries(Strategy):
        name = "two"

        def on_bar(self, ctx):
            if ctx.now.time() == datetime(2024, 1, 1, 10, 0).time():
                return [OrderIntent("T", Side.BUY, 10, OrderType.MARKET, tag="ok")]
            if ctx.now.time() == datetime(2024, 1, 1, 14, 50).time():
                return [OrderIntent("T", Side.BUY, 10, OrderType.MARKET, tag="late")]
            return []

    idx = pd.DatetimeIndex(["2024-06-03 10:00", "2024-06-03 10:05", "2024-06-03 14:50", "2024-06-03 14:55"])
    frame = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000.0}, index=idx)
    inst = {"T": Instrument("1", "T", Segment.NSE_EQ, "EQUITY")}
    res = BacktestEngine(inst, CostModel(slippage_pct=0.0), starting_capital=100_000, risk=rm).run(
        TwoTries(), {"T": frame}
    )
    queued = res.orders[res.orders["status"] == "queued"]
    rejected = res.orders[res.orders["status"] == "rejected"]
    assert list(queued["tag"]) == ["ok"]
    assert list(rejected["tag"]) == ["late"]


def test_backtest_engine_force_exits_open_position_on_daily_loss_cap():
    """When unrealized + realized loss hits max_loss_per_day_inr, engine flattens immediately and halts day."""
    import pandas as pd

    from algo_dashboard.backtest.costs import CostModel
    from algo_dashboard.backtest.engine import BacktestEngine
    from algo_dashboard.strategies.base import Strategy
    from algo_dashboard.types import Instrument, Segment

    rm = RiskManager(
        RiskLimits(
            max_loss_per_day_inr=30_000.0,
            max_loss_per_week_inr=100_000.0,
            entry_start=datetime(2024, 1, 1, 9, 15).time(),
            entry_end=datetime(2024, 1, 1, 14, 45).time(),
        )
    )

    class EnterOnce(Strategy):
        name = "enter-once"

        def on_bar(self, ctx):
            if ctx.now.time() == datetime(2024, 1, 1, 9, 30).time():
                return [OrderIntent("NIFTY", Side.BUY, 100, OrderType.MARKET, tag="long1")]
            if ctx.now.time() == datetime(2024, 1, 1, 11, 0).time() and not ctx.position("NIFTY").is_open:
                return [OrderIntent("NIFTY", Side.BUY, 100, OrderType.MARKET, tag="reentry")]
            return []

    idx = pd.DatetimeIndex([
        "2024-06-03 09:30",
        "2024-06-03 09:35",  # fills at open 25000
        "2024-06-03 10:00",  # drops to low 24500 (-50,000 unrealized -> must force exit at 24700!)
        "2024-06-03 11:00",  # attempts reentry -> must be blocked by daily halt
        "2024-06-03 11:05",
    ])
    frame = pd.DataFrame(
        {
            "open": [25000.0, 25000.0, 24950.0, 24600.0, 24600.0],
            "high": [25020.0, 25020.0, 24960.0, 24620.0, 24620.0],
            "low": [24990.0, 24980.0, 24500.0, 24580.0, 24580.0],
            "close": [25000.0, 24990.0, 24550.0, 24600.0, 24600.0],
            "volume": [1000.0] * 5,
        },
        index=idx,
    )
    inst = {"NIFTY": Instrument("13", "NIFTY", Segment.NSE_FNO, "FUTIDX", lot_size=1, margin_pct=0.12)}
    res = BacktestEngine(inst, CostModel(slippage_pct=0.0), starting_capital=1_000_000.0, risk=rm).run(
        EnterOnce(), {"NIFTY": frame}
    )
    assert len(res.trades) == 1
    assert res.trades.iloc[0]["reason"] == "daily loss limit"
    assert res.trades.iloc[0]["exit_price"] == 24700.0
    assert (res.orders["tag"] == "reentry").any()
    assert res.orders[res.orders["tag"] == "reentry"].iloc[0]["status"] == "rejected"


def test_runner_force_exits_open_position_on_daily_loss_tick(tmp_path):
    """Live/paper TradingRunner flattens open position immediately on quote tick when daily loss cap hits."""
    import pandas as pd

    from algo_dashboard.backtest.costs import CostModel
    from algo_dashboard.execution.feed import Quote
    from algo_dashboard.execution.journal import TradeJournal
    from algo_dashboard.execution.notify import Notifier
    from algo_dashboard.execution.paper import PaperBroker
    from algo_dashboard.execution.runner import LoopConfig, TradingLoop
    from algo_dashboard.strategies.base import Strategy
    from algo_dashboard.types import Instrument, Position, Segment

    class StaticFeed:
        def __init__(self, px: float) -> None:
            self.px = px

        def fetch(self, symbols):
            return {s: Quote(symbol=s, ltp=self.px, volume=1000.0, ts=None) for s in symbols}

    class NoopStrategy(Strategy):
        name = "noop"

        def on_bar(self, ctx):
            return []

    now = pd.Timestamp("2024-06-03 10:05", tz="Asia/Kolkata")
    inst = {"NIFTY": Instrument("13", "NIFTY", Segment.NSE_FNO, "FUTIDX", lot_size=50, margin_pct=0.12)}
    broker = PaperBroker(starting_capital=1_000_000.0, cost_model=CostModel(slippage_pct=0.0))
    broker._positions["NIFTY"] = 50
    broker._avg["NIFTY"] = 25000.0

    rm = RiskManager(
        RiskLimits(max_loss_per_day_inr=30_000.0),
        clock=lambda: now,
    )
    loop = TradingLoop(
        strategy=NoopStrategy(),
        broker=broker,
        feed=StaticFeed(24300.0),  # -35,000 unrealized (< -30,000 cap)
        instruments=inst,
        config=LoopConfig(strategy_name="test-strat", mode="paper", poll_seconds=0),
        cost_model=CostModel(slippage_pct=0.0),
        starting_capital=1_000_000.0,
        risk=rm,
        journal=TradeJournal(tmp_path / "journal"),
        notifier=Notifier(),
        clock=lambda: now,
    )
    loop.portfolio.positions["NIFTY"] = Position(symbol="NIFTY", quantity=50, avg_price=25000.0)
    loop.run_once(now)
    assert not loop.portfolio.positions["NIFTY"].is_open
    assert broker.positions().get("NIFTY", 0) == 0
