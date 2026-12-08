"""M26.3 — equity intraday leverage in the backtest engine: an INTRADAY (MIS) entry reserves `intraday_margin[symbol]`
of its notional (1 / min(sheet leverage, Settings cap)); CNC stays full cash; the margin comes back on exit."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import (
    Instrument,
    OrderIntent,
    OrderType,
    ProductType,
    Segment,
    Side,
)


class Scripted(Strategy):
    name = "scripted"

    def __init__(self, script):
        self.script = script

    def on_bar(self, ctx):
        return self.script.get(len(ctx.history_of("T")), [])


def _frame(opens):
    idx = pd.bdate_range("2024-01-01", periods=len(opens))
    arr = np.asarray(opens, dtype=float)
    return pd.DataFrame({"open": arr, "high": arr + 1, "low": arr - 1, "close": arr, "volume": np.full(len(arr), 1e6)}, index=idx)


def _run(script, *, intraday_margin=None, capital=100_000.0, opens=(100, 100, 100, 100, 100)):
    inst = Instrument("1", "T", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)
    eng = BacktestEngine({"T": inst}, CostModel(slippage_pct=0.0), starting_capital=capital, intraday_margin=intraday_margin)
    return eng, eng.run(Scripted(script), {"T": _frame(list(opens))})


def _buy(qty, product=ProductType.INTRADAY):
    return OrderIntent("T", Side.BUY, qty, OrderType.MARKET, product=product, tag="t", reason="s")


def _sell(qty, product=ProductType.INTRADAY):
    return OrderIntent("T", Side.SELL, qty, OrderType.MARKET, product=product, tag="t", reason="s")


def test_a_5x_stock_with_cap_2_reserves_half_the_notional():
    # 1,500 x 100 = 150,000 notional on 100,000 capital: only possible with 50 % margin
    _, res = _run({2: [_buy(1500)], 4: [_sell(1500)]}, intraday_margin={"T": 0.5})
    assert len(res.fills) == 2 and res.rejected_count == 0


def test_without_leverage_the_same_entry_is_rejected():
    _, res = _run({2: [_buy(1500)]})
    assert len(res.fills) == 0 and res.rejected_count == 1


def test_delivery_cnc_ignores_intraday_leverage():
    _, res = _run({2: [_buy(1500, ProductType.CNC)]}, intraday_margin={"T": 0.5})
    assert len(res.fills) == 0 and res.rejected_count == 1


def test_margin_comes_back_on_exit_and_pnl_settles_to_cash():
    eng, res = _run({2: [_buy(1500)], 3: [_sell(1500)]}, intraday_margin={"T": 0.5}, opens=(100, 100, 100, 102, 102, 102))
    trades = res.trades
    assert len(trades) == 1
    net = float(trades.iloc[0]["net_pnl"])
    assert res.final_cash == pytest.approx(100_000 + net) and net == pytest.approx(3_000 - float(trades.iloc[0]["costs"]))
    assert not eng.positions["T"].is_open


def test_a_short_intraday_entry_uses_the_same_margin():
    _, res = _run({2: [_sell(1500)], 4: [_buy(1500)]}, intraday_margin={"T": 0.5})
    assert len(res.fills) == 2 and res.rejected_count == 0


def test_ctx_size_uses_the_intraday_rate_for_mis_and_cash_for_cnc():
    from algo_dashboard.backtest.engine import Context
    from algo_dashboard.sizing import SizingConfig

    inst = Instrument("1", "T", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)
    ctx = Context(now=pd.Timestamp("2024-01-02"), cash=50_000.0, equity=100_000.0, history={}, last_prices={"T": 100.0},
                  positions={}, instruments={"T": inst}, sizing=SizingConfig(mode="fixed_notional", value=90_000),
                  intraday_margin={"T": 0.5})
    assert ctx.size("T") == 900  # 90,000 notional needs 45,000 of the 50,000 cash at 50 % margin
    assert ctx.size("T", product=ProductType.CNC) < 500  # full cash: capped by the 50,000 available
