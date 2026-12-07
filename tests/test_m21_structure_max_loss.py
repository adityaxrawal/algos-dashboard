"""M21 / QS-RISK-05: an F&O leg group's max loss at expiry (wing width x qty, net of the credit) is checked before any
leg is queued or sent; undefined risk is refused while a cap is set. Same rule in the backtest engine and paper/live."""

from __future__ import annotations

from datetime import time

import pandas as pd
import pytest

from algo_dashboard.execution.risk import RiskLimits, RiskManager
from algo_dashboard.types import OrderIntent, ProductType, Side

EXP = "25JUL2024"
SP_HI, SP_LO = f"NIFTY-{EXP}-24100-PE", f"NIFTY-{EXP}-24000-PE"
CE_SHORT, CE_LONG = f"NIFTY-{EXP}-25000-CE", f"NIFTY-{EXP}-25100-CE"


def _rm(cap: float) -> RiskManager:
    return RiskManager(limits=RiskLimits(max_loss_per_structure_inr=cap, entry_start=time(0, 0), entry_end=time(23, 59),
                                         allow_overnight=True, allow_short_options=True))


def _leg(sym, side, qty=25):
    return OrderIntent(sym, side, qty, product=ProductType.MARGIN, meta={"leg_group": "g"})


def test_bull_put_spread_max_loss_is_wing_minus_credit_times_qty():
    legs = [_leg(SP_HI, Side.SELL), _leg(SP_LO, Side.BUY)]
    prices = {SP_HI: 60.0, SP_LO: 40.0}  # credit 20, wing 100 -> max loss (100 - 20) * 25 = 2,000
    assert _rm(2_000).approve_group(legs, prices, {}) is None
    reason = _rm(1_999).approve_group(legs, prices, {})
    assert reason and "2,000" in reason and "1,999" in reason


def test_undefined_risk_is_refused_while_a_cap_is_set():
    reason = _rm(10_000).approve_group([_leg(CE_SHORT, Side.SELL)], {CE_SHORT: 120.0}, {})
    assert reason and "unbounded" in reason
    assert _rm(0).approve_group([_leg(CE_SHORT, Side.SELL)], {CE_SHORT: 120.0}, {}) is None  # 0 = no cap


def test_closing_a_structure_is_never_blocked():
    class P:
        def __init__(self, q):
            self.quantity = q

    positions = {CE_SHORT: P(-25), CE_LONG: P(25)}
    legs = [_leg(CE_SHORT, Side.BUY), _leg(CE_LONG, Side.SELL)]
    assert _rm(1).approve_group(legs, {CE_SHORT: 500.0, CE_LONG: 1.0}, positions) is None


def test_groups_without_derivatives_are_not_structures():
    legs = [_leg("RELIANCE", Side.BUY), _leg("TCS", Side.SELL)]
    assert _rm(1).approve_group(legs, {"RELIANCE": 2_900.0, "TCS": 4_000.0}, {}) is None


def test_missing_price_refuses_rather_than_guesses():
    reason = _rm(10_000).approve_group([_leg(SP_HI, Side.SELL), _leg(SP_LO, Side.BUY)], {SP_HI: 60.0}, {})
    assert reason and "price" in reason


# ---- the engine and the runner use it -------------------------------------------------------------------------------


def test_backtest_engine_refuses_a_group_over_the_cap_before_queueing():
    from test_m19_fno_engine import CAP, Legs, _bars, _opt

    from algo_dashboard.backtest.costs import CostModel
    from algo_dashboard.backtest.engine import BacktestEngine

    hi, lo = _opt(24_100, "PE", expiry=pd.Timestamp("2024-07-25").date()), _opt(24_000, "PE", expiry=pd.Timestamp("2024-07-25").date())
    days = ("2024-06-25", "2024-06-26", "2024-06-27")
    data = {hi.symbol: _bars(60.0, 25_000.0, days), lo.symbol: _bars(40.0, 25_000.0, days)}

    def run(cap):
        eng = BacktestEngine({i.symbol: i for i in (hi, lo)}, CostModel(slippage_pct=0.0), starting_capital=CAP,
                             allow_short_options=True, allow_overnight=True, short_option_margin_pct=0.15, risk=_rm(cap))
        return eng.run(Legs({1: [(hi.symbol, Side.SELL, 25), (lo.symbol, Side.BUY, 25)]}), data)

    ok = run(2_000)
    assert set(ok.fills["symbol"]) == {hi.symbol, lo.symbol}
    refused = run(1_000)
    assert refused.fills.empty
    assert refused.skipped_trades.get("structure_max_loss") == 1
    rows = refused.orders[refused.orders["status"] == "rejected"]
    assert len(rows) == 2 and rows["reason"].str.contains("max loss").all()


def test_paper_runner_refuses_a_group_over_the_cap_and_sends_nothing(tmp_path):
    from datetime import date

    from test_m19_live_legs import T, _loop, _Scripted

    from algo_dashboard.types import Instrument, Segment

    exp = date(2024, 7, 25)
    insts = {s: Instrument(str(i), s, Segment.NSE_FNO, "OPTIDX", lot_size=25, margin_pct=1.0, underlying="NIFTY", expiry=exp)
             for i, s in enumerate((SP_HI, SP_LO), 10)}
    broker = _Scripted()
    loop, notes = _loop(tmp_path, broker)
    loop.instruments.update(insts)
    loop.prices.update({SP_HI: 60.0, SP_LO: 40.0})
    loop.risk = _rm(1_000)
    loop._execute_group("g1", [_leg(SP_HI, Side.SELL), _leg(SP_LO, Side.BUY)], T)
    assert broker.placed == []
    assert any("max loss" in m for m in notes.sent)


@pytest.mark.parametrize("cap", [0, 7_500])
def test_paper_worker_carries_the_deployment_cap_into_the_gate(cap):
    from algo_dashboard.execution.paper_worker import effective_limits

    dep = {"mode": "paper", "risk": {"max_loss_per_structure_inr": cap} if cap else {}, "global_risk": {}}
    assert effective_limits(dep).max_loss_per_structure_inr == float(cap)
