"""BacktestEngine behaviour: fills, no-lookahead, accounting."""

import pandas as pd
import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import OrderIntent, OrderType, Side


class BuyThenSell(Strategy):
    """Buys 10 shares on bar 2, sells on bar 20."""

    name = "test-bts"

    def on_bar(self, ctx):
        n = len(ctx.history_of("TEST"))
        pos = ctx.position("TEST")
        if n == 2 and not pos.is_open:
            return [OrderIntent("TEST", Side.BUY, 10, tag="t1", reason="entry")]
        if n == 20 and pos.is_open:
            return [OrderIntent("TEST", Side.SELL, 10, tag="t1", reason="exit")]
        return []


def test_market_orders_fill_next_bar_open(daily_frame, equity_instrument):
    engine = BacktestEngine({"TEST": equity_instrument}, CostModel(slippage_pct=0.0), starting_capital=50_000)
    result = engine.run(BuyThenSell(), {"TEST": daily_frame})

    fills = result.fills
    assert len(fills) == 2
    entry = fills.iloc[0]
    # signal on bar index 1 (2nd bar) -> fill at bar index 2's open
    expected_open = float(daily_frame["open"].iloc[2])
    assert entry["price"] == pytest.approx(expected_open, rel=1e-9)
    assert entry["ts"] == daily_frame.index[2]

    assert len(result.trades) == 1
    trade = result.trades.iloc[0]
    assert trade["net_pnl"] == pytest.approx(
        (trade["exit_price"] - trade["entry_price"]) * 10 - trade["costs"], rel=1e-9
    )


def test_no_lookahead_signal_uses_only_past(daily_frame, equity_instrument):
    """A strategy that reads the CURRENT bar's close must still fill on the NEXT bar."""

    class Peek(Strategy):
        name = "peek"

        def on_bar(self, ctx):
            if len(ctx.history_of("TEST")) == 5 and not ctx.position("TEST").is_open:
                return [OrderIntent("TEST", Side.BUY, 1, OrderType.MARKET, tag="p")]
            return []

    engine = BacktestEngine({"TEST": equity_instrument}, CostModel(slippage_pct=0.0))
    result = engine.run(Peek(), {"TEST": daily_frame})
    assert result.fills.iloc[0]["ts"] == daily_frame.index[5]


def test_stop_market_gap_fill_uses_open(equity_instrument):
    idx = pd.bdate_range("2024-01-01", periods=6)
    frame = pd.DataFrame(
        {
            "open": [100, 101, 102, 110, 111, 112],
            "high": [101, 102, 103, 112, 112, 113],
            "low": [99, 100, 101, 109, 110, 111],
            "close": [100, 101, 102, 111, 111, 112],
            "volume": [1000] * 6,
        },
        index=idx,
    )

    class StopBuy(Strategy):
        name = "stop-buy"

        def on_bar(self, ctx):
            if len(ctx.history_of("TEST")) == 3 and not ctx.position("TEST").is_open:
                return [OrderIntent("TEST", Side.BUY, 5, OrderType.STOP_MARKET, stop_price=102.5, tag="s")]
            return []

    engine = BacktestEngine({"TEST": equity_instrument}, CostModel(slippage_pct=0.0), starting_capital=100_000)
    result = engine.run(StopBuy(), {"TEST": frame})
    # first fill is the stop entry; the end-of-backtest force-close adds the exit
    assert len(result.fills) == 2
    # bar index 3 opens at 110, gapping through the 102.5 stop -> fill at open (gap-aware)
    assert float(result.fills.iloc[0]["price"]) == pytest.approx(110.0)
    assert len(result.trades) == 1


def test_insufficient_capital_rejects(daily_frame, equity_instrument):
    class BigBuy(Strategy):
        name = "big"

        def on_bar(self, ctx):
            if len(ctx.history_of("TEST")) == 2 and not ctx.position("TEST").is_open:
                return [OrderIntent("TEST", Side.BUY, 100_000, tag="huge")]
            return []

    engine = BacktestEngine({"TEST": equity_instrument}, starting_capital=1_000)
    result = engine.run(BigBuy(), {"TEST": daily_frame})
    assert result.fills.empty
    assert (result.orders["status"] == "rejected").any()


def test_force_close_at_end(daily_frame, equity_instrument):
    class HoldForever(Strategy):
        name = "hold"

        def on_bar(self, ctx):
            if len(ctx.history_of("TEST")) == 2 and not ctx.position("TEST").is_open:
                return [OrderIntent("TEST", Side.BUY, 10, tag="h")]
            return []

    engine = BacktestEngine({"TEST": equity_instrument}, CostModel(slippage_pct=0.0), starting_capital=50_000)
    result = engine.run(HoldForever(), {"TEST": daily_frame})
    assert len(result.trades) == 1  # force-close realizes the trade
    assert not result.final_positions.get("TEST", None) or not result.final_positions["TEST"].is_open


def test_stop_limit_does_not_fill_outside_bar_range_and_uses_tick_size():
    """ME-03: STOP_LIMIT BUY gapping above limit with low > limit must not fill; tick_size flows to slippage."""
    from algo_dashboard.types import Instrument, Segment

    idx = pd.bdate_range("2024-01-01", periods=4)
    # Bar 1 emits STOP_LIMIT BUY stop=105, limit=106. Bar 2 opens at 110, low=109 -> must NOT fill!
    # Bar 3 opens at 105, low=104, high=106 -> fills if TTL=2, or test TTL=1 expires cleanly.
    frame = pd.DataFrame(
        {
            "open": [100.0, 100.0, 110.0, 111.0],
            "high": [101.0, 101.0, 112.0, 112.0],
            "low": [99.0, 99.0, 109.0, 109.0],
            "close": [100.0, 100.0, 111.0, 111.0],
            "volume": [1000.0] * 4,
        },
        index=idx,
    )

    class StopLimitBuy(Strategy):
        name = "sl"

        def on_bar(self, ctx):
            if len(ctx.history_of("TEST")) == 2:
                return [OrderIntent("TEST", Side.BUY, 1, OrderType.STOP_LIMIT, stop_price=105.0, limit_price=106.0, tag="sl")]
            return []

    inst = Instrument("1", "TEST", Segment.NSE_EQ, "EQUITY", tick_size=0.5)
    res = BacktestEngine({"TEST": inst}, CostModel(slippage_pct=0.0, slippage_ticks=1.0), order_ttl_bars=1).run(
        StopLimitBuy(), {"TEST": frame}
    )
    assert res.fills.empty  # impossible fill at 106 when low=109 avoided


def test_pending_bars_held_ignores_missing_symbol_timestamps():
    """ME-03: Missing bar on one symbol must not expire another symbol's pending order."""
    from algo_dashboard.types import Instrument, Segment

    idx_all = pd.bdate_range("2024-01-01", periods=4)
    idx_b = idx_all[[0, 1, 3]]  # B skips bar 2
    df_a = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000.0}, index=idx_all)
    df_b = pd.DataFrame(
        {"open": [100.0, 100.0, 100.0], "high": [101.0, 101.0, 105.0],
         "low": [99.0, 99.0, 99.0], "close": [100.0, 100.0, 104.0], "volume": [1000.0] * 3},
        index=idx_b,
    )

    class BuyB(Strategy):
        name = "buy-b"

        def on_bar(self, ctx):
            if ctx.now == idx_all[1]:
                return [OrderIntent("B", Side.BUY, 1, OrderType.STOP_MARKET, stop_price=103.0, tag="b")]
            return []

    insts = {
        "A": Instrument("1", "A", Segment.NSE_EQ, "EQUITY"),
        "B": Instrument("2", "B", Segment.NSE_EQ, "EQUITY"),
    }
    res = BacktestEngine(insts, CostModel(slippage_pct=0.0), order_ttl_bars=1).run(
        BuyB(), {"A": df_a, "B": df_b}
    )
    assert not res.fills.empty
    assert res.fills.iloc[0]["ts"] == idx_all[3]
