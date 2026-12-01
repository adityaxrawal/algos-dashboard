"""CR-06 regression tests: BacktestEngine accounting invariants.

Verified with arithmetic identities computed from the recorded fills/trades —
not by calling the engine's own helpers:
  * gross_pnl == (exit_price - entry_price) * qty * direction
  * reversal round turns log the correct entry side
  * final equity point includes force-close costs (equity[-1] == final_cash
    when flat)
  * underfunded reversals are rejected atomically (no negative cash)
"""

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import Instrument, OrderIntent, OrderType, Segment, Side


class Scripted(Strategy):
    """Emits intents keyed by the number of bars seen so far."""

    name = "scripted"

    def __init__(self, script: dict[int, list[OrderIntent]]):
        self.script = script

    def on_bar(self, ctx):
        return self.script.get(len(ctx.history_of("T")), [])


def _frame(opens: list[float]) -> pd.DataFrame:
    idx = pd.bdate_range("2024-01-01", periods=len(opens))
    arr = np.asarray(opens, dtype=float)
    return pd.DataFrame(
        {"open": arr, "high": arr + 1, "low": arr - 1, "close": arr, "volume": np.full(len(arr), 1000.0)},
        index=idx,
    )


def _inst() -> Instrument:
    return Instrument("1", "T", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)


def _run(script: dict[int, list[OrderIntent]], opens: list[float], capital: float = 1_000_000):
    engine = BacktestEngine({"T": _inst()}, CostModel(slippage_pct=0.0), starting_capital=capital)
    return engine.run(Scripted(script), {"T": _frame(opens)})


def _intent(side: Side, qty: int, tag: str) -> OrderIntent:
    return OrderIntent("T", side, qty, OrderType.MARKET, tag=tag, reason="script")


# ---- reversal bookkeeping --------------------------------------------------

def test_reversal_logs_correct_entry_side_and_price():
    opens = [100, 105, 110, 115, 120]
    result = _run(
        {
            2: [_intent(Side.BUY, 10, "a")],
            3: [_intent(Side.SELL, 25, "b")],   # long 10 -> short 15
            4: [_intent(Side.BUY, 15, "b")],    # cover the short
        },
        opens,
    )
    fills = result.fills
    assert len(fills) == 3
    o2, o3, o4 = 110.0, 115.0, 120.0  # fill prices = next bar opens
    assert float(fills.iloc[0]["price"]) == o2
    assert float(fills.iloc[1]["price"]) == o3
    assert float(fills.iloc[2]["price"]) == o4

    trades = result.trades
    assert len(trades) == 2

    t1 = trades.iloc[0]
    assert t1["side"] == "BUY"
    assert t1["quantity"] == 10
    assert t1["gross_pnl"] == pytest.approx((o3 - o2) * 10)

    t2 = trades.iloc[1]
    # CR-06 pre-fix: this logged side=BUY via the stale _open_trades entry
    assert t2["side"] == "SELL"
    assert t2["quantity"] == 15
    assert t2["entry_price"] == pytest.approx(o3)  # leftover opens at the flip price
    assert t2["gross_pnl"] == pytest.approx((o3 - o4) * 15)
    # identity: gross == (exit - entry) * qty * direction
    assert t2["gross_pnl"] == pytest.approx((t2["exit_price"] - t2["entry_price"]) * t2["quantity"] * (-1))


def test_short_reversal_to_long_logs_sell_entry_side():
    opens = [100, 95, 90, 85, 80]
    result = _run(
        {
            2: [_intent(Side.SELL, 10, "s")],   # short 10
            3: [_intent(Side.BUY, 25, "l")],    # short -> long 15
            4: [_intent(Side.SELL, 15, "l")],   # flatten
        },
        opens,
    )
    t2 = result.trades.iloc[1]
    assert t2["side"] == "BUY"  # the reversal's leftover was a long
    assert t2["quantity"] == 15
    assert t2["gross_pnl"] == pytest.approx((t2["exit_price"] - t2["entry_price"]) * 15)


# ---- partial exits / weighted average --------------------------------------

def test_partial_exit_entry_price_matches_gross_pnl_identity():
    opens = [100, 100, 120, 140, 150]
    result = _run(
        {
            2: [_intent(Side.BUY, 10, "a")],   # fills at next open: 120
            3: [_intent(Side.BUY, 10, "a")],   # fills at next open: 140 -> avg 130
            4: [_intent(Side.SELL, 10, "a")],  # closes half at next open: 150
        },
        opens,
    )
    trades = result.trades
    assert len(trades) == 2  # the scripted half-close + force-close of the rest
    t = trades.iloc[0]
    assert t["quantity"] == 10
    assert t["entry_price"] == pytest.approx(130.0)  # weighted average
    assert t["exit_price"] == pytest.approx(150.0)
    assert t["gross_pnl"] == pytest.approx((150.0 - 130.0) * 10)
    # the audited identity: gross must equal (exit - entry) * qty
    assert t["gross_pnl"] == pytest.approx((t["exit_price"] - t["entry_price"]) * t["quantity"])
    # the remainder keeps the same weighted average entry
    t2 = trades.iloc[1]
    assert t2["entry_price"] == pytest.approx(130.0)
    assert t2["gross_pnl"] == pytest.approx((t2["exit_price"] - t2["entry_price"]) * t2["quantity"])


def test_force_close_round_turn_identity():
    opens = [100, 100, 120, 140, 150]
    result = _run(
        {
            2: [_intent(Side.BUY, 10, "a")],   # fill 120
            3: [_intent(Side.BUY, 10, "a")],   # fill 140 -> avg 130
        },
        opens,
    )
    # force-close at final close (150) of the full 20-share weighted position
    t = result.trades.iloc[0]
    assert t["quantity"] == 20
    assert t["exit_price"] == pytest.approx(150.0)
    assert t["gross_pnl"] == pytest.approx((150.0 - 130.0) * 20)


# ---- final equity includes force-close costs -------------------------------

def test_final_equity_point_includes_force_close_costs():
    opens = [100, 100, 120, 140, 150]
    result = _run({2: [_intent(Side.BUY, 5, "a")]}, opens)
    assert not result.final_positions["T"].is_open
    # CR-06 pre-fix: equity.iloc[-1] was recorded before force-close
    assert result.equity.iloc[-1] == pytest.approx(result.final_cash, rel=1e-12)
    # and the identity equity = start + sum(net pnl) holds at the last point
    total_net = result.trades["net_pnl"].sum()
    assert result.equity.iloc[-1] == pytest.approx(1_000_000 + total_net, rel=1e-9)


# ---- underfunded reversal is rejected atomically ---------------------------

def test_underfunded_reversal_rejected_without_negative_cash():
    opens = [100, 100, 100, 100, 100]
    # capital 1200: buy 10 @100 (~1030 with costs) leaves ~170;
    # flipping to short 15 would need 1500 fresh margin -> must reject
    result = _run(
        {
            2: [_intent(Side.BUY, 10, "a")],
            3: [_intent(Side.SELL, 25, "b")],
        },
        opens,
        capital=1_200,
    )
    rejected = result.orders[result.orders["status"] == "rejected"]
    assert len(rejected) == 1
    # the flip fill must not exist: only the original entry + the end-of-test
    # force-close of the untouched long
    fills = result.fills
    assert len(fills) == 2
    assert list(fills["side"]) == ["BUY", "SELL"]
    assert list(fills["quantity"]) == [10, 10]
    assert result.final_cash > 0  # never went negative


# ---- empty data (edge case, Section I) -------------------------------------

def test_empty_data_returns_zero_metrics():
    engine = BacktestEngine({"T": _inst()}, starting_capital=1000)
    result = engine.run(Scripted({}), {"T": pd.DataFrame(columns=["open", "high", "low", "close", "volume"])})
    assert result.metrics.n_trades == 0
    assert result.equity.empty
    assert result.final_cash == 1000


def test_shared_accounting_helper_parity():
    from algo_dashboard.accounting import apply_fill_accounting, mark_to_market_equity

    # 1. Derivative long open (margin_rate = 0.2), scale-in, partial close, reversal
    open_res = apply_fill_accounting(0, 0.0, 10, +1, price=100.0, total_cost=5.0, margin_rate=0.2)
    assert open_res.new_qty == 10
    assert open_res.new_avg_price == pytest.approx(100.0)
    assert open_res.closed_qty == 0
    assert open_res.gross_pnl == pytest.approx(0.0)
    assert open_res.opened_or_scaled is True
    assert open_res.reversed_side is False
    # cash delta = -(10 * 100 * 0.2 + 5) = -205
    assert open_res.cash_delta == pytest.approx(-205.0)

    # Scale in +5 @ 110 -> weighted avg = (10*100 + 5*110)/15 = 1550/15
    scale_res = apply_fill_accounting(10, 100.0, 5, +1, price=110.0, total_cost=3.0, margin_rate=0.2)
    assert scale_res.new_qty == 15
    assert scale_res.new_avg_price == pytest.approx(1550.0 / 15.0)
    assert scale_res.cash_delta == pytest.approx(-(5 * 110.0 * 0.2 + 3.0))

    # Mark-to-market equity at 112: cash + locked_margin + unrealized
    cash = 10_000.0 + open_res.cash_delta + scale_res.cash_delta
    equity = mark_to_market_equity(
        cash,
        {"FUT": type("Pos", (), {"quantity": scale_res.new_qty, "avg_price": scale_res.new_avg_price})()},
        {"FUT": 112.0},
        {"FUT": 0.2},
    )
    expected_unrealized = 15 * (112.0 - scale_res.new_avg_price)
    expected_equity = 10_000.0 + expected_unrealized - 5.0 - 3.0
    assert equity == pytest.approx(expected_equity)

    # Partial close 5 @ 120: margin released (5 * avg * 0.2) + gross_pnl - cost
    avg = scale_res.new_avg_price
    close_res = apply_fill_accounting(15, avg, 5, -1, price=120.0, total_cost=2.0, margin_rate=0.2)
    assert close_res.new_qty == 10
    assert close_res.closed_qty == 5
    assert close_res.gross_pnl == pytest.approx(5 * (120.0 - avg))
    assert close_res.opened_or_scaled is False
    assert close_res.reversed_side is False
    assert close_res.cash_delta == pytest.approx(5 * avg * 0.2 + 5 * (120.0 - avg) - 2.0)

    # Full reversal: close 10 long @ 100 and open 4 short @ 100 on cash instrument (margin_rate = 1.0)
    rev_res = apply_fill_accounting(10, 90.0, 14, -1, price=100.0, total_cost=4.0, margin_rate=1.0)
    assert rev_res.new_qty == -4
    assert rev_res.new_avg_price == pytest.approx(100.0)
    assert rev_res.closed_qty == 10
    assert rev_res.gross_pnl == pytest.approx(10 * (100.0 - 90.0))
    assert rev_res.opened_or_scaled is False
    assert rev_res.reversed_side is True
    # Cash: receive 10*100 (sell long) - 4*100 (short margin) - 4 cost = +596
    assert rev_res.cash_delta == pytest.approx(10 * 90.0 * 1.0 + 10 * (100.0 - 90.0) - 4 * 100.0 * 1.0 - 4.0)


def test_partial_exit_prorates_entry_costs_matching_portfolio_state():
    """HIGH-01: 2-tranche partial exit must pro-rate entry costs equally across legs,
    matching PortfolioState.apply() and conserving total fill costs."""
    from algo_dashboard.execution.runner import PortfolioState
    from algo_dashboard.types import ProductType

    opens = [100.0, 100.0, 120.0, 130.0, 140.0]
    inst = Instrument("49081", "T", Segment.NSE_FNO, "FUTIDX", lot_size=10, margin_pct=0.2)
    cm = CostModel(slippage_pct=0.0)
    engine = BacktestEngine({"T": inst}, cm, starting_capital=1_000_000)
    res = engine.run(
        Scripted({
            2: [OrderIntent("T", Side.BUY, 20, OrderType.MARKET, product=ProductType.INTRADAY, tag="p")],
            3: [OrderIntent("T", Side.SELL, 10, OrderType.MARKET, product=ProductType.INTRADAY, tag="p")],
            4: [OrderIntent("T", Side.SELL, 10, OrderType.MARKET, product=ProductType.INTRADAY, tag="p")],
        }),
        {"T": _frame(opens)},
    )
    assert len(res.trades) == 2

    # Mirror the exact 3 fills through PortfolioState.apply()
    ps = PortfolioState(cash=1_000_000.0)
    ps_trades = []
    for _, f in res.fills.iterrows():
        realized = ps.apply(
            "T", Side(f["side"]), int(f["quantity"]), float(f["price"]),
            float(f["costs"]), inst.margin_pct, f["tag"], f["ts"], product=ProductType.INTRADAY,
        )
        if realized:
            ps_trades.append(realized)

    assert len(ps_trades) == 2
    for i in range(2):
        assert float(res.trades.iloc[i]["costs"]) == pytest.approx(ps_trades[i]["costs"], rel=1e-12)
        assert float(res.trades.iloc[i]["net_pnl"]) == pytest.approx(ps_trades[i]["net_pnl"], rel=1e-12)
    # Conservation: both legs got 50% of entry cost, neither got 0%
    assert float(res.trades.iloc[0]["costs"]) == pytest.approx(float(res.trades.iloc[1]["costs"]), abs=0.5)
    assert res.trades["costs"].sum() == pytest.approx(res.fills["costs"].sum(), rel=1e-12)


def test_cnc_dp_charge_applied_once_per_symbol_per_day():
    """MED-01: Two CNC sells on the same day for the same symbol charge DP fee once."""
    from algo_dashboard.types import ProductType

    idx = pd.date_range("2024-06-03 09:15", periods=5, freq="5min")
    df = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000.0}, index=idx
    )
    inst = Instrument("1", "T", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)
    res = BacktestEngine({"T": inst}, CostModel(slippage_pct=0.0), starting_capital=100_000).run(
        Scripted({
            1: [OrderIntent("T", Side.BUY, 10, OrderType.MARKET, product=ProductType.CNC, tag="c")],
            2: [OrderIntent("T", Side.SELL, 5, OrderType.MARKET, product=ProductType.CNC, tag="c")],
            3: [OrderIntent("T", Side.SELL, 5, OrderType.MARKET, product=ProductType.CNC, tag="c")],
        }),
        {"T": df},
    )
    sells = res.fills[res.fills["side"] == "SELL"]
    assert len(sells) == 2
    assert list(sells["dp_charge"]) == [12.5, 0.0]

