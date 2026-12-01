"""M14 — bracket (Super Order) emulation in the paper/live TradingLoop: tick-driven OCO, persisted across restarts."""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.execution.feed import FakeQuoteFeed
from algo_dashboard.execution.journal import TradeJournal
from algo_dashboard.execution.notify import Notifier
from algo_dashboard.execution.paper import PaperBroker
from algo_dashboard.execution.runner import LoopConfig, TradingLoop
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import Instrument, OrderIntent, ProductType, Segment, Side

INST = Instrument("1", "TEST", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)
TS = pd.Timestamp("2024-06-03 10:00", tz="Asia/Kolkata")


class Idle(Strategy):
    name = "idle"

    def on_bar(self, ctx):
        return []


def _loop(tmp_path, broker=None, price=100.0):
    return TradingLoop(
        strategy=Idle(), broker=broker or PaperBroker(starting_capital=500_000, cost_model=CostModel(slippage_pct=0.0)),
        feed=FakeQuoteFeed({"TEST": price}), instruments={"TEST": INST},
        config=LoopConfig(strategy_name="t", mode="paper", poll_seconds=0, max_iterations=1), cost_model=CostModel(slippage_pct=0.0),
        starting_capital=500_000, journal=TradeJournal(tmp_path / "j"), notifier=Notifier(), clock=lambda: datetime(2024, 6, 3, 10, 0),
    )


def _enter(loop, bracket, side=Side.BUY, price=100.0):
    loop.prices["TEST"] = price
    loop._execute(OrderIntent("TEST", side, 10, product=ProductType.INTRADAY, tag="b", reason="entry", meta={"bracket": bracket}), TS)


def _exit_reason(tmp_path) -> str:
    """The reason on the last filled ORDER (the trade row carries the position's entry tag instead)."""
    orders = TradeJournal(tmp_path / "j").orders()
    return str(orders[orders["status"] == "filled"].iloc[-1]["reason"])


def test_a_filled_entry_registers_the_bracket_at_the_fill_price(tmp_path):
    loop = _loop(tmp_path)
    _enter(loop, {"stop": 98.0, "target": 105.0, "trail": 1.0})
    assert loop._brackets["TEST"] == {"stop": 98.0, "target": 105.0, "trail": 1.0, "anchor": pytest.approx(100.0)}


def test_price_through_the_stop_exits_and_clears_the_bracket(tmp_path):
    loop = _loop(tmp_path)
    _enter(loop, {"stop": 98.0, "target": 105.0})
    loop.prices["TEST"] = 99.0
    loop._service_brackets(TS)
    assert loop.portfolio.positions["TEST"].is_open  # still inside the bracket
    loop.prices["TEST"] = 97.5
    loop._service_brackets(TS)
    assert not loop.portfolio.positions["TEST"].is_open and "TEST" not in loop._brackets
    assert _exit_reason(tmp_path) == "bracket stop"


def test_price_through_the_target_exits(tmp_path):
    loop = _loop(tmp_path)
    _enter(loop, {"stop": 98.0, "target": 105.0})
    loop.prices["TEST"] = 105.5
    loop._service_brackets(TS)
    assert not loop.portfolio.positions["TEST"].is_open
    assert _exit_reason(tmp_path) == "bracket target"


def test_a_short_bracket_is_mirrored(tmp_path):
    loop = _loop(tmp_path)
    _enter(loop, {"stop": 102.0, "target": 95.0}, side=Side.SELL)
    loop.prices["TEST"] = 94.9
    loop._service_brackets(TS)
    assert not loop.portfolio.positions["TEST"].is_open
    assert _exit_reason(tmp_path) == "bracket target"


def test_trailing_moves_the_stop_up_in_whole_steps_and_never_down(tmp_path):
    loop = _loop(tmp_path)
    _enter(loop, {"stop": 98.0, "target": 120.0, "trail": 1.0})
    loop.prices["TEST"] = 103.4
    loop._service_brackets(TS)
    assert loop._brackets["TEST"]["stop"] == pytest.approx(101.0)
    loop.prices["TEST"] = 102.0
    loop._service_brackets(TS)
    assert loop._brackets["TEST"]["stop"] == pytest.approx(101.0)  # a pullback does not loosen it
    loop.prices["TEST"] = 100.9
    loop._service_brackets(TS)
    assert not loop.portfolio.positions["TEST"].is_open


def test_an_incoherent_bracket_is_refused_and_the_entry_is_left_unprotected_loudly(tmp_path):
    msgs: list[str] = []

    class N(Notifier):
        def send(self, text, level="info"):
            msgs.append(text)

    loop = _loop(tmp_path)
    loop.notifier = N()
    _enter(loop, {"stop": 110.0, "target": 90.0})  # stop above a long's entry
    assert "TEST" not in loop._brackets
    assert any("bracket" in m.lower() for m in msgs)


def test_a_manual_exit_clears_the_bracket(tmp_path):
    loop = _loop(tmp_path)
    _enter(loop, {"stop": 98.0, "target": 105.0})
    loop._execute(OrderIntent("TEST", Side.SELL, 10, product=ProductType.INTRADAY, tag="b", reason="manual"), TS)
    loop._service_brackets(TS)
    assert "TEST" not in loop._brackets


def test_brackets_survive_a_restart(tmp_path):
    first = _loop(tmp_path)
    _enter(first, {"stop": 98.0, "target": 105.0, "trail": 0.5})
    first._save_state()
    second = _loop(tmp_path)
    second._restore_state()
    assert second._brackets["TEST"]["stop"] == 98.0 and second._brackets["TEST"]["trail"] == 0.5


def test_an_exchange_managed_bracket_is_not_also_emulated(tmp_path):
    class SuperBroker(PaperBroker):
        def supports_super_order(self, intent):
            return True

    loop = _loop(tmp_path, broker=SuperBroker(starting_capital=500_000, cost_model=CostModel(slippage_pct=0.0)))
    _enter(loop, {"stop": 98.0, "target": 105.0})
    assert "TEST" not in loop._brackets  # the exchange owns the exits: emulating them too would double-exit
