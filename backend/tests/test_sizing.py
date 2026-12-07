"""M8 — position sizing modes (pure maths, Context helper, request validation)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.backtest.engine import Context
from algo_dashboard.sizing import SIZING_MODES, SizingConfig, SizingError, compute_qty
from algo_dashboard.types import Instrument, Segment


def _qty(cfg: SizingConfig, **kw) -> int:
    base = {"price": 100.0, "equity": 1_000_000.0, "cash": 1_000_000.0, "lot_size": 1, "margin_rate": 1.0}
    base.update(kw)
    return compute_qty(cfg, **base)


def test_modes_are_the_documented_set():
    assert SIZING_MODES == ("fixed_qty", "fixed_notional", "pct_equity", "vol_target", "risk_per_trade")


def test_fixed_qty_floors_to_lot_multiple():
    assert _qty(SizingConfig("fixed_qty", 130), lot_size=50) == 100
    assert _qty(SizingConfig("fixed_qty", 49), lot_size=50) == 0  # less than one lot -> no order


def test_fixed_notional_divides_by_price():
    assert _qty(SizingConfig("fixed_notional", 50_000)) == 500
    assert _qty(SizingConfig("fixed_notional", 50_000), price=333.0) == 150


def test_pct_equity_uses_equity_not_cash():
    cfg = SizingConfig("pct_equity", 10)  # 10 % of equity = 100k = 1000 sh @ 100
    assert _qty(cfg) == 1000
    assert _qty(cfg, equity=2_000_000.0, cash=1_000_000.0) == 2000


def test_risk_per_trade_needs_a_stop_and_sizes_to_the_stop_distance():
    cfg = SizingConfig("risk_per_trade", 1)  # risk 1 % of 1M = 10k; stop 2.0 away -> 5000 sh
    assert _qty(cfg, stop=98.0, price=100.0, cash=10_000_000.0, equity=1_000_000.0) == 5000
    assert _qty(cfg, stop=None) == 0
    assert _qty(cfg, stop=100.0) == 0  # zero stop distance can never be sized


def test_risk_per_trade_works_for_shorts():
    cfg = SizingConfig("risk_per_trade", 0.5)
    assert _qty(cfg, stop=104.0, price=100.0, cash=10_000_000.0) == 1250  # 5k / 4


def test_vol_target_scales_inversely_with_volatility():
    cfg = SizingConfig("vol_target", 10)  # position contributes 10 % annualised vol on equity
    low = _qty(cfg, daily_vol=0.01, cash=10_000_000.0)
    high = _qty(cfg, daily_vol=0.02, cash=10_000_000.0)
    assert low == pytest.approx(2 * high, abs=1)
    # notional = equity * 10 % / (daily_vol * sqrt(252)) = 629,940 -> 6299 shares @ 100
    assert low == 6299
    assert _qty(cfg, daily_vol=None) == 0
    assert _qty(cfg, daily_vol=0.0) == 0


def test_max_position_pct_caps_every_mode():
    cfg = SizingConfig("fixed_notional", 900_000, max_position_pct=20)
    assert _qty(cfg) == 2000  # capped at 20 % of 1M = 200k


def test_cash_and_margin_cap_the_size():
    cfg = SizingConfig("fixed_qty", 10_000)
    assert _qty(cfg, cash=100_000.0) <= 990  # 1 % headroom, full-cash instrument
    assert _qty(cfg, cash=100_000.0, margin_rate=0.1) <= 9_900
    assert _qty(cfg, cash=100_000.0, margin_rate=0.1) > 9_000


def test_never_negative_and_zero_on_bad_inputs():
    cfg = SizingConfig("fixed_qty", 10)
    assert _qty(cfg, price=0.0) == 0
    assert _qty(cfg, cash=-5.0) == 0
    assert _qty(cfg, equity=0.0) == 0


@pytest.mark.parametrize(
    "bad",
    [
        {"mode": "martingale", "value": 1},
        {"mode": "fixed_qty", "value": -1},
        {"mode": "pct_equity", "value": 0},
        {"mode": "pct_equity", "value": 101},
        {"mode": "fixed_qty", "value": 1, "max_position_pct": 0},
        {"mode": "vol_target", "value": 1, "vol_lookback": 1},
    ],
)
def test_invalid_configs_raise(bad):
    with pytest.raises(SizingError):
        SizingConfig.from_dict(bad)


def test_roundtrip_and_default():
    cfg = SizingConfig.from_dict({"mode": "pct_equity", "value": 12.5, "max_position_pct": 40, "vol_lookback": 30})
    assert SizingConfig.from_dict(cfg.to_dict()) == cfg
    assert SizingConfig.from_dict(None) == SizingConfig("fixed_qty", 1)


# ---- Context helper ---------------------------------------------------------


def _ctx(sizing, closes, *, cash=1_000_000.0, equity=1_000_000.0, lot=1, margin=1.0) -> Context:
    idx = pd.bdate_range("2024-01-01", periods=len(closes))
    frame = pd.DataFrame(
        {"open": closes, "high": closes, "low": closes, "close": closes, "volume": 1_000_000}, index=idx
    )
    inst = Instrument("1", "ABC", Segment.NSE_EQ, "EQUITY", lot_size=lot, margin_pct=margin)
    return Context(
        now=idx[-1],
        cash=cash,
        equity=equity,
        history={"ABC": frame},
        last_prices={"ABC": float(closes[-1])},
        positions={},
        instruments={"ABC": inst},
        daily_history={"ABC": frame},
        sizing=sizing,
    )


def test_context_size_defaults_to_one_lot_without_config():
    ctx = _ctx(None, [100.0] * 30, lot=50)
    assert ctx.size("ABC") == 50


def test_context_size_uses_config_and_last_price():
    ctx = _ctx(SizingConfig("pct_equity", 5), [100.0] * 30)
    assert ctx.size("ABC") == 500


def test_context_size_risk_mode_uses_stop_argument():
    ctx = _ctx(SizingConfig("risk_per_trade", 1), [100.0] * 30)
    # risk 1 % of 1M = 10k over a 1.0 stop distance = 10,000 sh, capped by 99 % of cash at full margin = 9,900
    assert ctx.size("ABC", stop=99.0) == 9900
    assert ctx.size("ABC") == 0  # no stop, no size


def test_context_vol_target_reads_daily_history():
    rng = np.random.default_rng(3)
    closes = list(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 60))))
    ctx = _ctx(SizingConfig("vol_target", 10, vol_lookback=20), closes, cash=50_000_000.0)
    q = ctx.size("ABC")
    assert q > 0
    quiet = _ctx(SizingConfig("vol_target", 10, vol_lookback=20), [100.0 + 0.001 * i for i in range(60)], cash=50_000_000.0)
    assert quiet.size("ABC") > q  # calmer series -> larger size


def test_context_vol_target_needs_enough_history():
    ctx = _ctx(SizingConfig("vol_target", 10, vol_lookback=20), [100.0, 101.0, 100.5])
    assert ctx.size("ABC") == 0
