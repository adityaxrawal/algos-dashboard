"""M14 — bracket (Super Order) emulation in the backtest engine: stop / target / trailing, conservative ordering."""

from __future__ import annotations

import pandas as pd
import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import Instrument, OrderIntent, ProductType, Segment, Side

INST = Instrument("1", "TEST", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)


def _bars(rows):
    idx = pd.bdate_range("2025-03-03", periods=len(rows), tz="Asia/Kolkata")
    return pd.DataFrame({"open": [r[0] for r in rows], "high": [r[1] for r in rows], "low": [r[2] for r in rows],
                         "close": [r[3] for r in rows], "volume": 1000.0}, index=idx)


class Entry(Strategy):
    """Enters once on the 2nd bar with a bracket; optionally exits itself later."""

    name = "bracket-entry"

    def __init__(self, side=Side.BUY, bracket=None, exit_at=None):
        self.side, self.bracket, self.exit_at, self.done = side, bracket, exit_at, False

    def on_bar(self, ctx):
        n = len(ctx.history_of("TEST"))
        pos = ctx.position("TEST")
        if n == 2 and not self.done:
            self.done = True
            return [OrderIntent("TEST", self.side, 10, product=ProductType.CNC, tag="b", reason="entry", meta={"bracket": self.bracket})]
        if self.exit_at and n == self.exit_at and pos.is_open:
            return [OrderIntent("TEST", Side.SELL if pos.quantity > 0 else Side.BUY, abs(pos.quantity), product=ProductType.CNC, tag="b", reason="manual exit")]
        return []


def _run(rows, **kw):
    eng = BacktestEngine({"TEST": INST}, CostModel(slippage_pct=0.0), starting_capital=1_000_000)
    return eng.run(Entry(**kw), {"TEST": _bars(rows)})


# entry fills at the open of bar index 2 (price 100)
HEAD = [(100, 101, 99, 100), (100, 101, 99, 100)]
B = {"stop": 98.0, "target": 105.0}


def test_target_hit_exits_at_the_target_price():
    res = _run(HEAD + [(100, 101, 99, 100), (101, 106, 100, 105), (105, 106, 104, 105)], bracket=B)
    t = res.trades.iloc[0]
    assert t["exit_price"] == pytest.approx(105.0) and t["reason"] == "bracket target"
    assert t["gross_pnl"] == pytest.approx(50.0)


def test_stop_hit_exits_at_the_stop_price():
    res = _run(HEAD + [(100, 101, 99, 100), (99, 100, 97, 98), (98, 99, 97, 98)], bracket=B)
    t = res.trades.iloc[0]
    assert t["exit_price"] == pytest.approx(98.0) and t["reason"] == "bracket stop"


def test_when_stop_and_target_trade_on_the_same_bar_the_stop_wins():
    res = _run(HEAD + [(100, 101, 99, 100), (100, 106, 97, 100), (100, 101, 99, 100)], bracket=B)
    assert res.trades.iloc[0]["reason"] == "bracket stop"


def test_a_gap_through_the_stop_fills_at_the_open_not_the_stop():
    res = _run(HEAD + [(100, 101, 99, 100), (95, 96, 94, 95), (95, 96, 94, 95)], bracket=B)
    assert res.trades.iloc[0]["exit_price"] == pytest.approx(95.0)


def test_trailing_jump_ratchets_the_stop_in_whole_steps():
    # trail 1.0: price reaches 103.4 -> three whole steps -> stop 98 + 3 = 101; a dip to 100.5 is then stopped at 101
    rows = HEAD + [(100, 101, 99, 100), (100, 103.4, 99.5, 103), (103, 103.5, 100.5, 101), (101, 102, 100, 101)]
    res = _run(rows, bracket={**B, "target": 120.0, "trail": 1.0})
    t = res.trades.iloc[0]
    assert t["exit_price"] == pytest.approx(101.0) and t["reason"] == "bracket stop" and t["gross_pnl"] == pytest.approx(10.0)


def test_a_short_bracket_is_mirrored():
    res = _run(HEAD + [(100, 101, 99, 100), (100, 100.5, 94, 95), (95, 96, 94, 95)], side=Side.SELL, bracket={"stop": 102.0, "target": 95.0})
    t = res.trades.iloc[0]
    assert t["side"] == "SELL" and t["exit_price"] == pytest.approx(95.0) and t["reason"] == "bracket target"
    assert t["gross_pnl"] == pytest.approx(50.0)


def test_a_manual_exit_cancels_the_bracket_so_it_cannot_fire_later():
    rows = HEAD + [(100, 101, 99, 100), (100, 101, 99, 100), (100, 101, 99, 100), (100, 110, 90, 100), (100, 101, 99, 100)]
    res = _run(rows, bracket=B, exit_at=5)
    assert len(res.trades) == 1 and res.trades.iloc[0]["reason"] == "manual exit"  # the wild bar afterwards finds no bracket


def test_no_bracket_keeps_the_old_behaviour():
    res = _run(HEAD + [(100, 101, 99, 100), (100, 120, 80, 100), (100, 101, 99, 100)], bracket=None)
    assert res.trades.empty or res.trades.iloc[0]["reason"] != "bracket stop"


def test_a_malformed_bracket_is_ignored_loudly_not_silently_misused():
    res = _run(HEAD + [(100, 101, 99, 100), (99, 100, 97, 98)], bracket={"stop": 110.0, "target": 90.0})  # stop above entry for a long
    assert res.trades.empty
    assert res.skipped_trades.get("invalid_bracket") == 1
