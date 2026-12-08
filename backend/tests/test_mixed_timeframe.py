"""M27.1 — one run mixing an index's 5-minute bars (the signal) with 1-minute contract bars (the trade).

Bars are stamped with their OPEN time. On a 1-minute clock, a decision at step t is taken when the 1-minute bar t has
closed (t + 1 min); a 5-minute bar stamped s has closed at s + 5 min. So the 5-minute bar may be seen only when
s + 5 min <= t + 1 min, and an order sent at step t fills at the next 1-minute bar's open."""

from __future__ import annotations

import numpy as np
import pandas as pd

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import Instrument, OrderIntent, OrderType, Segment, Side

DAY = "2024-06-03"
ONE = pd.Timedelta(minutes=1)
FIVE = pd.Timedelta(minutes=5)


def _bars(freq: str, start: str, periods: int, base: float, step: float) -> pd.DataFrame:
    idx = pd.date_range(f"{DAY} {start}", periods=periods, freq=freq, tz="Asia/Kolkata")
    px = base + step * np.arange(periods)
    return pd.DataFrame({"open": px, "high": px + 1, "low": px - 1, "close": px + 0.5, "volume": 1e5}, index=idx)


INDEX = _bars("5min", "09:15", 12, 22_000.0, 10.0)   # 09:15 .. 10:10
OPTION = _bars("1min", "09:15", 60, 100.0, 1.0)      # 09:15 .. 10:14


class Spy(Strategy):
    """Records what it sees; buys the option once the first 5-minute bar has closed."""

    name = "spy"

    def __init__(self):
        self.seen: list[tuple[pd.Timestamp, pd.Timestamp | None]] = []
        self.sent_at: pd.Timestamp | None = None

    def on_bar(self, ctx):
        idx = ctx.history["NIFTY"]
        self.seen.append((ctx.now, idx.index[-1] if len(idx) else None))
        if self.sent_at is None and len(idx):
            self.sent_at = ctx.now
            return [OrderIntent("OPT", Side.BUY, 1, OrderType.MARKET, tag="t", reason="signal")]
        return []


def _run():
    inst = {
        "NIFTY": Instrument("13", "NIFTY", Segment.IDX_I, "INDEX", lot_size=1),
        "OPT": Instrument("1", "OPT", Segment.NSE_EQ, "EQUITY", lot_size=1),
    }
    spy = Spy()
    res = BacktestEngine(inst, CostModel(slippage_pct=0.0), starting_capital=1_000_000).run(spy, {"NIFTY": INDEX, "OPT": OPTION})
    return spy, res


def test_a_five_minute_bar_is_visible_only_after_it_closes():
    spy, _ = _run()
    assert spy.seen, "strategy never ran"
    for now, last in spy.seen:
        if last is not None:
            assert last + FIVE <= now + ONE, f"at {now} the strategy saw the 5-min bar of {last}, which closes at {last + FIVE}"


def test_the_first_five_minute_bar_appears_at_the_step_that_closes_it():
    spy, _ = _run()
    first = next(now for now, last in spy.seen if last is not None)
    assert first == pd.Timestamp(f"{DAY} 09:19", tz="Asia/Kolkata")  # 1-min bar 09:19 ends at 09:20 = 5-min bar's close


def test_the_order_fills_at_the_next_one_minute_open():
    spy, res = _run()
    fill = res.fills.iloc[0]
    nxt = spy.sent_at + ONE
    assert pd.Timestamp(fill["ts"]) == nxt and float(fill["price"]) == float(OPTION.loc[nxt, "open"])


def test_a_single_timeframe_run_is_unchanged():
    seen = []

    class Watch(Strategy):
        name = "watch"

        def on_bar(self, ctx):
            seen.append((ctx.now, ctx.history["OPT"].index[-1]))
            return []

    inst = {"OPT": Instrument("1", "OPT", Segment.NSE_EQ, "EQUITY", lot_size=1)}
    BacktestEngine(inst, CostModel(slippage_pct=0.0), starting_capital=1e6).run(Watch(), {"OPT": OPTION})
    assert all(now == last for now, last in seen) and len(seen) == len(OPTION)


def test_an_illiquid_one_minute_contract_with_gaps_stays_tradable():
    from algo_dashboard.backtest.engine import _visibility_shifts

    sparse = OPTION.drop(OPTION.index[[3, 4, 7, 9, 10, 11, 20, 21, 22]])  # median gap could exceed 1 minute
    assert _visibility_shifts({"OPT": OPTION, "THIN": sparse}) == {}
    assert _visibility_shifts({"NIFTY": INDEX, "THIN": sparse}) == {"NIFTY": 4 * 60 * 10**9}


# ---- paper runner: the same rule with live bar building --------------------------------------------------------------


def test_paper_runner_builds_each_symbol_at_its_own_interval_without_look_ahead(tmp_path):
    from datetime import datetime, timedelta

    from algo_dashboard.execution.feed import Quote
    from algo_dashboard.execution.journal import TradeJournal
    from algo_dashboard.execution.notify import Notifier
    from algo_dashboard.execution.paper import PaperBroker
    from algo_dashboard.execution.runner import LoopConfig, TradingLoop

    class StepFeed:
        """One quote per symbol per poll; prices rise every poll."""

        def __init__(self):
            self.n = 0

        def fetch(self, symbols):
            self.n += 1
            return {s: Quote(symbol=s, ltp=(22_000.0 if s == "NIFTY" else 100.0) + self.n, volume=1.0) for s in symbols}

        def history(self, *a, **k):
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

    state = {"t": datetime(2024, 6, 3, 9, 15, 30)}

    def clock():  # one poll a minute, 30 s into the minute
        cur = state["t"]
        state["t"] = cur + timedelta(minutes=1)
        return cur

    spy = Spy()
    inst = {
        "NIFTY": Instrument("13", "NIFTY", Segment.IDX_I, "INDEX", lot_size=1),
        "OPT": Instrument("1", "OPT", Segment.NSE_EQ, "EQUITY", lot_size=1),
    }
    loop = TradingLoop(strategy=spy, broker=PaperBroker(starting_capital=1e6, cost_model=CostModel(slippage_pct=0.0)),
                       feed=StepFeed(), instruments=inst,
                       config=LoopConfig(strategy_name="mixed", mode="paper", max_iterations=16, poll_seconds=0,
                                         bar_interval_min=1, bar_intervals={"NIFTY": 5}),
                       cost_model=CostModel(slippage_pct=0.0), starting_capital=1e6, journal=TradeJournal(tmp_path / "j"),
                       notifier=Notifier(), clock=clock)
    loop.run()
    assert spy.seen
    for now, last in spy.seen:
        now = pd.Timestamp(now).tz_localize(None) if pd.Timestamp(now).tzinfo else pd.Timestamp(now)
        if last is not None:
            last = last.tz_localize(None) if last.tzinfo else last
            assert last + FIVE <= now + ONE, f"at {now} the runner showed the 5-min bar of {last}"
    firsts = [now for now, last in spy.seen if last is not None]
    assert firsts and pd.Timestamp(firsts[0]).strftime("%H:%M") == "09:19"
    assert len(loop.history["OPT"]) > len(loop.history["NIFTY"]) >= 2  # 1-min contract bars vs 5-min index bars
