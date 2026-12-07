"""M8 — fill model: fill price, latency, spread, vol-scaled slippage, participation cap."""

from __future__ import annotations

import pandas as pd
import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.backtest.fillmodel import FillModel, FillModelError
from algo_dashboard.errors import AppError
from algo_dashboard.services.backtest import validate_request
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import OrderIntent, Side


def _frame(n=12, *, o=100.0, h=101.0, low=99.0, c=100.5, vol=10_000):
    idx = pd.bdate_range("2024-01-01", periods=n)
    return pd.DataFrame({"open": [o] * n, "high": [h] * n, "low": [low] * n, "close": [c] * n, "volume": [vol] * n}, index=idx)


class BuySellOnce(Strategy):
    """Buys `qty` on the 3rd bar, sells it on the 6th."""

    name = "fm-buy-sell"

    def __init__(self, qty: int = 10):
        self.qty = qty

    def on_bar(self, ctx):
        n = len(ctx.history_of("TEST"))
        pos = ctx.position("TEST")
        if n == 3 and not pos.is_open:
            return [OrderIntent("TEST", Side.BUY, self.qty, tag="x", reason="entry")]
        if n == 6 and pos.is_open:
            return [OrderIntent("TEST", Side.SELL, pos.quantity, tag="x", reason="exit")]
        return []


def _run(fm, equity_instrument, frame=None, qty=10, ttl=1):
    eng = BacktestEngine(
        {"TEST": equity_instrument}, CostModel(slippage_pct=0.0), starting_capital=1_000_000,
        fill_model=fm, order_ttl_bars=ttl,
    )
    return eng.run(BuySellOnce(qty), {"TEST": frame if frame is not None else _frame()})


def test_defaults_and_validation():
    assert FillModel() == FillModel.from_dict(None)
    assert FillModel.from_dict(FillModel(fill_price="close", latency_bars=2).to_dict()).latency_bars == 2
    for bad in [
        {"fill_price": "vwap"}, {"latency_bars": -1}, {"latency_bars": 11}, {"max_participation": 1.5},
        {"spread_bps": -1}, {"slippage_vol_mult": -0.1}, {"nope": 1}, "x",
    ]:
        with pytest.raises(FillModelError):
            FillModel.from_dict(bad)


def test_default_model_changes_nothing(equity_instrument):
    base = BacktestEngine({"TEST": equity_instrument}, CostModel(slippage_pct=0.0), starting_capital=1_000_000)
    ref = base.run(BuySellOnce(), {"TEST": _frame()})
    got = _run(FillModel(), equity_instrument)
    assert list(ref.fills["price"]) == list(got.fills["price"])
    assert list(ref.fills["ts"]) == list(got.fills["ts"])


def test_next_close_fill(equity_instrument):
    r = _run(FillModel(fill_price="close"), equity_instrument)
    assert r.fills.iloc[0]["price"] == pytest.approx(100.5)


def test_latency_delays_the_fill_by_whole_bars(equity_instrument):
    frame = _frame()
    frame["open"] = [100 + i for i in range(len(frame))]
    r = _run(FillModel(latency_bars=2), equity_instrument, frame, ttl=1)
    entry = r.fills.iloc[0]
    assert entry["ts"] == frame.index[3 + 2]  # signalled on bar idx 2 -> normally idx 3; +2 bars -> idx 5
    assert entry["price"] == pytest.approx(float(frame["open"].iloc[5]))


def test_spread_costs_half_the_spread_each_side(equity_instrument):
    r = _run(FillModel(spread_bps=20), equity_instrument)
    buy, sell = r.fills.iloc[0], r.fills.iloc[1]
    assert buy["price"] == pytest.approx(100.0 * 1.001, abs=0.051)  # tick-snapped (0.05)
    assert sell["price"] == pytest.approx(100.0 * 0.999, abs=0.051)


def test_vol_scaled_slippage_uses_prior_bars_only(equity_instrument):
    # every bar range is (101-99)/100.5 ~ 1.99 %; 10 % of that ~ 0.199 % adverse
    r = _run(FillModel(slippage_vol_mult=0.1), equity_instrument)
    assert r.fills.iloc[0]["price"] == pytest.approx(100.0 * (1 + 0.1 * 2.0 / 100.5), abs=0.051)
    assert r.fills.iloc[0]["price"] > 100.0


def test_participation_cap_partially_fills_and_drops_the_rest(equity_instrument):
    # bar volume 1000, cap 10 % -> at most 100 shares of a 300-share order; remainder dropped and counted
    r = _run(FillModel(max_participation=0.10), equity_instrument, _frame(vol=1000), qty=300)
    assert int(r.fills.iloc[0]["quantity"]) == 100
    assert r.skipped_trades.get("capped_fills", 0) >= 1 or r.skip_log


def test_cap_below_one_lot_waits_then_expires(equity_instrument):
    inst = equity_instrument.__class__(
        "1", "TEST", equity_instrument.segment, "EQUITY", lot_size=50, margin_pct=1.0
    )
    r = _run(FillModel(max_participation=0.01), inst, _frame(vol=1000), qty=100)  # cap 10 shares < one 50-lot
    assert r.fills.empty


def test_request_normalises_and_rejects_fill_model():
    body = {"strategy_id": "x", "symbols": [{"symbol": "G"}], "timeframe": "daily", "from": "2025-02-03", "to": "2025-02-14"}
    assert validate_request(body)["fill_model"] == FillModel().to_dict()
    ok = validate_request({**body, "fill_model": {"fill_price": "close", "latency_bars": 1}})["fill_model"]
    assert ok["fill_price"] == "close" and ok["latency_bars"] == 1
    with pytest.raises(AppError) as exc:
        validate_request({**body, "fill_model": {"latency_bars": 99}})
    assert exc.value.error_code == "INVALID_PARAMS"
