"""M12b — engine support for F&O: short options (margin on the UNDERLYING's value), uncovered-short flags, expiry."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import Instrument, OrderIntent, ProductType, Segment, Side

CAP = 2_000_000.0


def _opt_inst(sym="NIFTY-27MAR2025-24500-CE", expiry=date(2025, 3, 27), kind="OPTIDX", lot=50):
    return Instrument("1", sym, Segment.NSE_FNO, kind, lot_size=lot, margin_pct=1.0, underlying="NIFTY", expiry=expiry)


def _frame(prices, start="2025-03-17", spot=25_000.0):
    idx = pd.bdate_range(start, periods=len(prices), tz="Asia/Kolkata")
    p = pd.Series(prices, index=idx, dtype=float)
    return pd.DataFrame({"open": p, "high": p + 0.5, "low": p - 0.5, "close": p, "volume": 10_000.0, "spot": spot}, index=idx)


class Script(Strategy):
    """Plays a fixed script: {bar_count: [(symbol, side, qty)]}."""

    name = "fno-script"

    def __init__(self, plan):
        self.plan = plan

    def on_bar(self, ctx):
        n = len(next(iter(ctx.history.values())))
        return [OrderIntent(s, side, q, product=ProductType.MARGIN, tag=f"t{n}-{s}", reason="script") for s, side, q in self.plan.get(n, [])]


def _engine(insts, **kw):
    return BacktestEngine(insts, CostModel(slippage_pct=0.0), starting_capital=kw.pop("capital", CAP), **kw)


def test_short_options_are_rejected_unless_enabled():
    inst = _opt_inst()
    data = {inst.symbol: _frame([100.0] * 8)}
    plan = {2: [(inst.symbol, Side.SELL, 50)]}
    off = _engine({inst.symbol: inst}).run(Script(plan), data)
    assert off.fills.empty
    on = _engine({inst.symbol: inst}, allow_short_options=True).run(Script(plan), data)
    assert len(on.fills) >= 1


def test_short_option_margin_is_a_share_of_the_underlying_not_the_premium():
    inst = _opt_inst()
    # premium 100 -> if margin were on premium, a lot would tie up only ~5,000. On spot 25,000 x 50 x 15 % it is 187,500.
    data = {inst.symbol: _frame([100.0] * 10, spot=25_000.0)}
    plan = {2: [(inst.symbol, Side.SELL, 50)], 6: [(inst.symbol, Side.BUY, 50)]}
    eng = _engine({inst.symbol: inst}, allow_short_options=True, short_option_margin_pct=0.15)
    res = eng.run(Script(plan), data)
    assert eng.cash == pytest.approx(CAP + res.trades["net_pnl"].sum(), rel=1e-9)  # margin fully released at the close
    mid = res.equity.iloc[4]  # position open, premium unchanged
    assert mid == pytest.approx(CAP - res.fills["costs"].iloc[0], rel=1e-6)        # equity unchanged by tying margin up
    # and the margin really was tied: with too little capital the entry is refused
    tight = _engine({inst.symbol: inst}, allow_short_options=True, short_option_margin_pct=0.15, capital=150_000.0).run(Script(plan), data)
    # the short was refused for margin (the script's later BUY then simply opens a long, which is affordable)
    assert tight.skipped_trades.get("rejected_margin", 0) >= 1
    assert tight.fills["side"].iloc[0] == "BUY"  # the first fill is that long: no short was ever opened


def test_short_option_pnl_is_entry_minus_exit_per_unit():
    inst = _opt_inst()
    prices = [100, 100, 100, 100, 80, 80, 80, 80]  # premium decays: a short option profits
    data = {inst.symbol: _frame(prices)}
    plan = {2: [(inst.symbol, Side.SELL, 50)], 6: [(inst.symbol, Side.BUY, 50)]}
    res = _engine({inst.symbol: inst}, allow_short_options=True).run(Script(plan), data)
    t = res.trades.iloc[0]
    assert t["side"] == "SELL" and t["gross_pnl"] == pytest.approx((100 - 80) * 50)


def test_uncovered_shorts_are_counted_but_hedged_ones_are_not():
    short, hedge = _opt_inst("NIFTY-27MAR2025-24500-CE"), _opt_inst("NIFTY-27MAR2025-25000-CE")
    insts = {short.symbol: short, hedge.symbol: hedge}
    data = {short.symbol: _frame([100.0] * 8), hedge.symbol: _frame([40.0] * 8)}
    naked = _engine(insts, allow_short_options=True).run(Script({2: [(short.symbol, Side.SELL, 50)]}), data)
    assert naked.skipped_trades.get("uncovered_short_option_entries") == 1
    spread = _engine(insts, allow_short_options=True).run(
        Script({2: [(hedge.symbol, Side.BUY, 50)], 3: [(short.symbol, Side.SELL, 50)]}), data)
    assert spread.skipped_trades.get("uncovered_short_option_entries", 0) == 0


def test_index_future_cash_settles_on_the_last_bar_of_expiry_day():
    fut = Instrument("2", "NIFTY-FUT-20MAR2025", Segment.NSE_FNO, "FUTIDX", lot_size=50, margin_pct=0.12, underlying="NIFTY", expiry=date(2025, 3, 20))
    idx = pd.date_range("2025-03-17 09:15", periods=6, freq="D", tz="Asia/Kolkata")
    f = pd.DataFrame({"open": [100, 101, 102, 103, 104, 105.0], "high": 110.0, "low": 90.0, "close": [100, 101, 102, 103, 104, 105.0], "volume": 1000.0}, index=idx)
    res = _engine({fut.symbol: fut}, index_expiry_exit_days=0).run(Script({2: [(fut.symbol, Side.BUY, 50)]}), {fut.symbol: f})
    t = res.trades.iloc[0]
    assert pd.Timestamp(t["exit_ts"]).date() == date(2025, 3, 20)  # settled on expiry day, not carried past it
    assert t["reason"] == "expiry settlement"
    assert res.skipped_trades.get("expiry_forced_close") == 1


def test_stock_future_is_closed_before_expiry_and_flagged_instead_of_physically_settled():
    fut = Instrument("3", "RELIANCE-FUT-20MAR2025", Segment.NSE_FNO, "FUTSTK", lot_size=250, margin_pct=0.2, underlying="RELIANCE", expiry=date(2025, 3, 20))
    idx = pd.bdate_range("2025-03-12", periods=8, tz="Asia/Kolkata")
    f = pd.DataFrame({"open": [100 + i for i in range(8)], "high": 200.0, "low": 50.0, "close": [100 + i for i in range(8)], "volume": 1000.0}, index=idx)
    res = _engine({fut.symbol: fut}, expiry_exit_days=1).run(Script({2: [(fut.symbol, Side.BUY, 250)]}), {fut.symbol: f})
    t = res.trades.iloc[0]
    assert pd.Timestamp(t["exit_ts"]).date() == date(2025, 3, 19)  # one trading day before the 20th
    assert t["reason"] == "expiry exit"
    assert res.skipped_trades.get("physical_settlement_avoided") == 1


def test_default_engine_behaviour_is_unchanged_for_equities(equity_instrument, daily_frame):
    eng = BacktestEngine({"TEST": equity_instrument}, CostModel(slippage_pct=0.0), starting_capital=50_000)
    res = eng.run(Script({2: [("TEST", Side.BUY, 5)], 9: [("TEST", Side.SELL, 5)]}), {"TEST": daily_frame})
    assert len(res.trades) == 1 and "expiry_forced_close" not in res.skipped_trades
