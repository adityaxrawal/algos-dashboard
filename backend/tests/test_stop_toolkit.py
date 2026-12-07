"""M8 — stop toolkit for strategy-managed exits (pure helpers, restart-safe state)."""

from __future__ import annotations

import pandas as pd
import pytest

from algo_dashboard.strategies.toolkit import (
    TrailingStop,
    bracket_exits,
    breakeven_stop,
    stop_exit_intent,
    time_stop_due,
)
from algo_dashboard.types import OrderType, Position, ProductType, Side


def test_long_pct_trail_only_ratchets_up():
    t = TrailingStop(side=Side.BUY, entry=100.0, mode="pct", distance=2.0)
    assert t.stop == pytest.approx(98.0)
    assert t.update(high=105.0, low=101.0) == pytest.approx(102.9)
    assert t.update(high=104.0, low=103.0) == pytest.approx(102.9)  # never loosens
    assert t.update(high=106.0, low=104.0) == pytest.approx(103.88)


def test_short_trail_only_ratchets_down():
    t = TrailingStop(side=Side.SELL, entry=100.0, mode="abs", distance=3.0)
    assert t.stop == pytest.approx(103.0)
    assert t.update(high=99.0, low=95.0) == pytest.approx(98.0)
    assert t.update(high=99.5, low=97.0) == pytest.approx(98.0)


def test_atr_mode_uses_supplied_atr():
    t = TrailingStop(side=Side.BUY, entry=100.0, mode="atr", distance=2.0, atr=1.5)
    assert t.stop == pytest.approx(97.0)
    assert t.update(high=110.0, low=108.0, atr=2.0) == pytest.approx(106.0)


def test_hit_detection_is_side_aware():
    long = TrailingStop(side=Side.BUY, entry=100.0, mode="pct", distance=2.0)
    assert long.hit(high=101, low=97.9) and not long.hit(high=101, low=98.5)
    short = TrailingStop(side=Side.SELL, entry=100.0, mode="pct", distance=2.0)
    assert short.hit(high=102.1, low=99) and not short.hit(high=101.5, low=99)


def test_state_roundtrips_json_for_restarts():
    t = TrailingStop(side=Side.BUY, entry=100.0, mode="pct", distance=2.0)
    t.update(high=108.0, low=104.0)
    again = TrailingStop.from_dict(t.to_dict())
    assert again == t and again.stop == t.stop


@pytest.mark.parametrize(
    "kw",
    [{"mode": "x"}, {"distance": 0}, {"distance": -1}, {"mode": "atr", "atr": None}, {"entry": 0}],
)
def test_invalid_trails_raise(kw):
    base = {"side": Side.BUY, "entry": 100.0, "mode": "pct", "distance": 2.0, "atr": None}
    base.update(kw)
    with pytest.raises(ValueError):
        TrailingStop(**base)


def test_breakeven_moves_stop_after_trigger_r():
    # long, entry 100, initial stop 98 (risk 2); at +1R (102) the stop moves to entry + buffer
    assert breakeven_stop(Side.BUY, entry=100, stop=98, price=101.9, trigger_r=1.0) == 98
    assert breakeven_stop(Side.BUY, entry=100, stop=98, price=102.0, trigger_r=1.0, buffer=0.1) == pytest.approx(100.1)
    # short mirror
    assert breakeven_stop(Side.SELL, entry=100, stop=102, price=98.0, trigger_r=1.0, buffer=0.1) == pytest.approx(99.9)
    # never loosens an already-better stop
    assert breakeven_stop(Side.BUY, entry=100, stop=101, price=103, trigger_r=1.0) == 101


def test_time_stop_by_bars_and_minutes():
    t0 = pd.Timestamp("2024-06-03 09:20")
    assert time_stop_due(t0, pd.Timestamp("2024-06-03 10:20"), max_minutes=60)
    assert not time_stop_due(t0, pd.Timestamp("2024-06-03 10:19"), max_minutes=60)
    assert time_stop_due(t0, pd.Timestamp("2024-06-03 09:50"), bars_held=6, max_bars=6)
    assert not time_stop_due(t0, pd.Timestamp("2024-06-03 09:50"), bars_held=5, max_bars=6)
    assert not time_stop_due(t0, pd.Timestamp("2030-01-01"))  # no limits -> never


def test_stop_exit_intent_flips_side_and_uses_position_size():
    pos = Position("ABC", quantity=30, avg_price=100.0, product=ProductType.INTRADAY, tag="e1")
    i = stop_exit_intent(pos, 98.0)
    assert (i.side, i.quantity, i.order_type, i.stop_price) == (Side.SELL, 30, OrderType.STOP_MARKET, 98.0)
    assert i.tag == "e1" and i.product == ProductType.INTRADAY
    short = Position("ABC", quantity=-10, avg_price=100.0, tag="e2")
    assert stop_exit_intent(short, 103.0).side == Side.BUY
    assert stop_exit_intent(Position("ABC"), 98.0) is None  # flat -> nothing to protect


def test_bracket_exits_gives_stop_and_target_for_the_position():
    pos = Position("ABC", quantity=10, avg_price=100.0, tag="e1")
    stop, target = bracket_exits(pos, stop=98.0, target=105.0)
    assert stop.order_type == OrderType.STOP_MARKET and stop.stop_price == 98.0
    assert target.order_type == OrderType.LIMIT and target.limit_price == 105.0
    assert stop.side == target.side == Side.SELL and stop.quantity == target.quantity == 10
    with pytest.raises(ValueError):
        bracket_exits(pos, stop=101.0, target=105.0)  # stop on the wrong side of a long
    with pytest.raises(ValueError):
        bracket_exits(pos, stop=98.0, target=99.0)  # target below entry for a long


# ---- through the real engine -------------------------------------------------


def _frame(rows):
    idx = pd.bdate_range("2024-01-01", periods=len(rows))
    return pd.DataFrame(
        {"open": [r[0] for r in rows], "high": [r[1] for r in rows], "low": [r[2] for r in rows],
         "close": [r[3] for r in rows], "volume": [10_000] * len(rows)},
        index=idx,
    )


def test_trailing_stop_exits_gap_aware_through_the_engine(equity_instrument):
    from algo_dashboard.backtest.costs import CostModel
    from algo_dashboard.backtest.engine import BacktestEngine
    from algo_dashboard.strategies.base import Strategy

    class Trail(Strategy):
        name = "toolkit-trail"

        def __init__(self):
            self.trail = None

        def on_bar(self, ctx):
            hist = ctx.history_of("TEST")
            pos = ctx.position("TEST")
            if not pos.is_open:
                if len(hist) == 2 and not ctx.has_pending("TEST"):
                    return [OrderIntentBuy()]
                return []
            last = hist.iloc[-1]
            if self.trail is None:
                self.trail = TrailingStop(Side.BUY, pos.avg_price, "pct", 5.0)
            self.trail.update(float(last["high"]), float(last["low"]))
            intent = stop_exit_intent(pos, self.trail.stop)
            return [intent] if intent else []

    def OrderIntentBuy():
        from algo_dashboard.types import OrderIntent
        return OrderIntent("TEST", Side.BUY, 10, tag="t1", reason="entry")

    rows = [
        (100, 101, 99, 100), (100, 101, 99, 100), (100, 101, 99, 100),  # entry fills bar 2 open @100
        (101, 110, 100, 109),                                           # best 110 -> stop 104.5
        (109, 111, 108, 110),                                           # best 111 -> stop 105.45
        (102, 103, 100, 101),                                           # gaps below the stop: fills at open 102
        (101, 102, 100, 101),
    ]
    engine = BacktestEngine({"TEST": equity_instrument}, CostModel(slippage_pct=0.0), starting_capital=100_000)
    result = engine.run(Trail(), {"TEST": _frame(rows)})
    trades = result.trades
    assert len(trades) == 1
    assert trades.iloc[0]["exit_price"] == pytest.approx(102.0)  # gap-aware: open 102 is below the 105.45 stop
    assert trades.iloc[0]["entry_price"] == pytest.approx(100.0)


def test_bracket_resolves_stop_first_and_cancels_the_sibling(equity_instrument):
    from algo_dashboard.backtest.costs import CostModel
    from algo_dashboard.backtest.engine import BacktestEngine
    from algo_dashboard.strategies.base import Strategy
    from algo_dashboard.types import OrderIntent

    class Bracket(Strategy):
        name = "toolkit-bracket"

        def on_bar(self, ctx):
            pos = ctx.position("TEST")
            n = len(ctx.history_of("TEST"))
            if not pos.is_open and n == 2 and not ctx.has_pending("TEST"):
                return [OrderIntent("TEST", Side.BUY, 10, tag="b1", reason="entry")]
            if pos.is_open and not ctx.has_pending("TEST"):
                return list(bracket_exits(pos, stop=98.0, target=104.0))
            return []

    rows = [(100, 101, 99, 100)] * 3 + [(100, 105, 97, 100)] + [(100, 101, 99, 100)] * 2  # bar 3 touches both
    engine = BacktestEngine({"TEST": equity_instrument}, CostModel(slippage_pct=0.0), starting_capital=100_000, order_ttl_bars=3)
    result = engine.run(Bracket(), {"TEST": _frame(rows)})
    assert len(result.trades) == 1
    assert result.trades.iloc[0]["exit_price"] == pytest.approx(98.0)  # stop wins when both trade on one bar
    assert (result.orders["status"] == "cancelled").any()
