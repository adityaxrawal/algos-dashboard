import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.types import ProductType, Segment


def test_delivery_equity_zero_brokerage():
    costs = CostModel()
    breakdown = costs.fill_cost(100.0, 100, "BUY", ProductType.CNC, Segment.NSE_EQ, "EQUITY")
    assert breakdown["brokerage"] == 0.0
    assert breakdown["dp_charge"] == 0.0
    assert breakdown["stamp"] > 0  # stamp on buy
    assert breakdown["stt"] > 0    # delivery STT both sides


def test_delivery_equity_sell_charges_dp_and_gst():
    costs = CostModel()
    sell = costs.fill_cost(100.0, 100, "SELL", ProductType.CNC, Segment.NSE_EQ, "EQUITY")
    assert sell["brokerage"] == 0.0
    assert sell["dp_charge"] == pytest.approx(12.5)
    assert sell["gst"] >= round(12.5 * 0.18, 2)


def test_intraday_equity_charges_sell_side_stt():
    costs = CostModel()
    buy = costs.fill_cost(100.0, 100, "BUY", ProductType.INTRADAY, Segment.NSE_EQ, "EQUITY")
    sell = costs.fill_cost(100.0, 100, "SELL", ProductType.INTRADAY, Segment.NSE_EQ, "EQUITY")
    assert sell["stt"] > 0
    assert buy["stt"] == 0.0
    # brokerage = min(20, 0.03% of 10,000 = 3) = 3
    assert buy["brokerage"] == 3.0


def test_futures_flat_brokerage_and_sell_stt():
    costs = CostModel()
    breakdown = costs.fill_cost(22000.0, 75, "SELL", ProductType.INTRADAY, Segment.NSE_FNO, "FUTIDX")
    assert breakdown["brokerage"] == 20.0
    assert breakdown["stt"] > 0
    total = sum(breakdown.values())
    assert total < 22000 * 75 * 0.002  # sane upper bound


def test_slippage_direction():
    costs = CostModel(slippage_pct=0.001)
    assert costs.slippage_price(100.0, "BUY") > 100.0
    assert costs.slippage_price(100.0, "SELL") < 100.0


def test_index_instrument_type_rejected_and_slippage_snaps_to_tick():
    """MED-01: CostModel must reject non-tradable 'INDEX' and snap slippage to tick_size."""
    costs = CostModel(slippage_pct=0.0005, slippage_ticks=1.0)
    with pytest.raises(ValueError, match="non-tradable"):
        costs.fill_cost(22000.0, 75, "SELL", ProductType.INTRADAY, Segment.IDX_I, "INDEX")

    # 100.02 + 0.05001 + 0.05 = 100.12001 -> snapped to 0.05 tick = 100.10
    assert costs.slippage_price(100.02, "BUY", tick_size=0.05) == pytest.approx(100.10)
    # 100.0 with custom tick_size=0.25 and 1 tick + 5 bps (0.05) -> 100.30 -> snapped to 0.25 = 100.25
    assert costs.slippage_price(100.0, "BUY", tick_size=0.25) == pytest.approx(100.25)
