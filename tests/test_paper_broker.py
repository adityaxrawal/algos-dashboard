"""CR-04 regression tests: PaperBroker cash gating and average-price accounting.

Verified via end-state cash identities (start ± realized PnL − total costs),
computed independently of the broker's internal helpers.
"""

import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.execution.paper import PaperBroker
from algo_dashboard.types import (
    Instrument,
    OrderIntent,
    OrderType,
    ProductType,
    Segment,
    Side,
)


def _equity() -> Instrument:
    return Instrument("1594", "INFY", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)


def _option() -> Instrument:
    return Instrument("12345", "NIFTY24000CE", Segment.NSE_FNO, "OPTIDX", lot_size=75, margin_pct=1.0)


def _broker(capital: float = 100_000.0) -> PaperBroker:
    # slippage 0 -> cash identities are exact
    return PaperBroker(starting_capital=capital, cost_model=CostModel(slippage_pct=0.0, slippage_ticks=0.0))


def _buy(qty: int, price: float, **kw) -> OrderIntent:
    return OrderIntent(kw.pop("symbol", "INFY"), Side.BUY, qty, OrderType.MARKET,
                       product=kw.pop("product", ProductType.INTRADAY), tag="t", reason="entry")


def _sell(qty: int, price: float, **kw) -> OrderIntent:
    return OrderIntent(kw.pop("symbol", "INFY"), Side.SELL, qty, OrderType.MARKET,
                       product=kw.pop("product", ProductType.INTRADAY), tag="t", reason="exit")


def _total_costs(broker: PaperBroker) -> float:
    return sum(f.total_cost for f in broker.fills)


# CR-04.1: a close must fill even when free cash is below the trade notional

def test_close_allowed_when_fully_invested():
    broker = _broker(100_000)
    inst = _equity()
    buy = broker.place(_buy(95, 1000.0), inst, ref_price=1000.0)
    assert buy.ok
    assert broker.cash < 95_000.0  # free cash below the 95,000 sell notional

    sell = broker.place(_sell(95, 1000.0), inst, ref_price=1000.0)
    assert sell.ok and sell.fill is not None  # must NOT be "insufficient capital"
    assert broker.positions() == {}
    # independent identity: flat round trip at the same price -> cash = start - costs
    assert broker.cash == pytest.approx(100_000 - _total_costs(broker), rel=1e-9)


# CR-04.2: scale-ins move the weighted average entry price

def test_scale_in_weighted_average_price():
    broker = _broker(100_000)
    inst = _equity()
    assert broker.place(_buy(10, 1000.0), inst, ref_price=1000.0).ok
    assert broker.place(_buy(10, 1200.0), inst, ref_price=1200.0).ok
    # flat at the true breakeven of the weighted avg (1100): gross PnL must be 0
    assert broker.place(_sell(20, 1100.0), inst, ref_price=1100.0).ok
    assert broker.positions() == {}
    # if avg had stayed 1000 (the old bug), selling at 1100 would book +2000 gross
    assert broker.cash == pytest.approx(100_000 - _total_costs(broker), rel=1e-9)


def test_scale_in_partial_close_uses_weighted_average():
    broker = _broker(100_000)
    inst = _equity()
    broker.place(_buy(10, 1000.0), inst, ref_price=1000.0)
    broker.place(_buy(10, 1200.0), inst, ref_price=1200.0)
    broker.place(_sell(10, 1100.0), inst, ref_price=1100.0)  # closes at weighted avg -> 0 gross
    # remaining 10 should still carry the weighted avg; flat at 1100 -> 0 gross again
    broker.place(_sell(10, 1100.0), inst, ref_price=1100.0)
    assert broker.cash == pytest.approx(100_000 - _total_costs(broker), rel=1e-9)


# CR-04.3: reversal closes the old side and books the leftover at the fill price

def test_reversal_rebooks_leftover_at_fill_price():
    broker = _broker(100_000)
    inst = _equity()
    broker.place(_buy(10, 1000.0), inst, ref_price=1000.0)
    result = broker.place(_sell(25, 1100.0), inst, ref_price=1100.0)  # long 10 -> short 15
    assert result.ok
    assert broker.positions() == {"INFY": -15}

    # cover the short at its entry (1100) -> zero PnL on the short leg
    broker.place(_buy(15, 1100.0), inst, ref_price=1100.0)
    assert broker.positions() == {}
    # independent identity: gross = (1100-1000)*10 on the closed long, 0 on the short
    assert broker.cash == pytest.approx(100_000 + 1000.0 - _total_costs(broker), rel=1e-9)


def test_reversal_of_short_rebooks_leftover():
    broker = _broker(100_000)
    inst = _equity()
    broker.place(_sell(10, 1000.0), inst, ref_price=1000.0)      # short 10 @1000
    broker.place(_buy(25, 900.0), inst, ref_price=900.0)          # short->long 15 @900
    assert broker.positions() == {"INFY": 15}
    broker.place(_sell(15, 900.0), inst, ref_price=900.0)         # flat at leftover entry
    # gross = (1000-900)*10 on the short, 0 on the long
    assert broker.cash == pytest.approx(100_000 + 1000.0 - _total_costs(broker), rel=1e-9)


# capital checks still apply to entries

def test_entry_rejected_when_insufficient_capital():
    broker = _broker(100_000)
    result = broker.place(_buy(200, 1000.0), _equity(), ref_price=1000.0)  # 200k > 100k
    assert result.ok is False
    assert "insufficient capital" in result.message
    assert broker.positions() == {}


# instrument metadata drives statutory charges (options STT on sell premium)

def test_options_sell_stt_charged_on_premium():
    broker = _broker(10_000_000)
    inst = _option()
    result = broker.place(_sell(10, 100.0, symbol="NIFTY24000CE"), inst, ref_price=100.0)
    assert result.ok
    turnover = 10.0 * 100.0
    # independent reference: Budget 2026 options STT on sell of premium = 0.15% of turnover
    assert result.fill.costs["stt"] == pytest.approx(turnover * 0.0015, rel=1e-6)
    # and NOT the futures rate (0.05%) that old "FUTIDX" hardcoding would produce
    assert result.fill.costs["stt"] != pytest.approx(turnover * 0.0005, rel=1e-6)


def test_paper_broker_passes_tick_size_and_caps_dp_charge_once_per_day():
    """MED-01: PaperBroker snaps slippage to instrument.tick_size and charges DP once/day."""
    inst = Instrument("1594", "INFY", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0, tick_size=0.25)
    broker = PaperBroker(
        starting_capital=100_000.0,
        cost_model=CostModel(slippage_pct=0.0, slippage_ticks=1.0),
    )
    b = broker.place(_buy(10, 1000.0, product=ProductType.CNC), inst, ref_price=1000.0)
    assert b.fill is not None and b.fill.price == pytest.approx(1000.25)

    s1 = broker.place(_sell(5, 1000.0, product=ProductType.CNC), inst, ref_price=1000.0)
    s2 = broker.place(_sell(5, 1000.0, product=ProductType.CNC), inst, ref_price=1000.0)
    assert s1.fill is not None and s1.fill.price == pytest.approx(999.75)
    assert s1.fill.costs["dp_charge"] == 12.5
    assert s2.fill is not None and s2.fill.costs["dp_charge"] == 0.0
