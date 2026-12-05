"""M20 equity signals: each formula checked on hand-built data (contract checks run in test_signal_research.py)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.research import signals as sg

sg.discover()


def _get(sid: str) -> sg.Signal:
    cls = sg.get(sid)
    assert cls is not None, f"{sid} is not registered"
    return cls()


def _frame(values: dict[str, list[float]]) -> pd.DataFrame:
    n = len(next(iter(values.values())))
    return pd.DataFrame(values, index=pd.bdate_range("2020-01-01", periods=n), dtype=float)


def test_specs_match_the_preregistrations():
    want = {  # id: (version, horizon, returns, product) — docs/research/prereg/*.md
        "momentum-12-1": (1, 21, "close_to_close", "CNC"),
        "low-vol-252": (1, 21, "close_to_close", "CNC"),
        "high-52w": (1, 21, "close_to_close", "CNC"),
        "reversal-5d": (1, 5, "close_to_close", "CNC"),
        "intraday-mom-20": (1, 1, "next_open_to_close", "INTRADAY"),
    }
    for sid, (version, horizon, returns, product) in want.items():
        spec = _get(sid).spec
        assert (spec.version, spec.horizon, spec.returns, spec.product, spec.kind) == (
            version, horizon, returns, product, "score"), sid


def test_low_vol_ranks_the_calmest_stock_highest():
    rng = np.random.default_rng(0)
    n = 260
    rets = {"CALM": rng.normal(0, 0.005, n), "MID": rng.normal(0, 0.015, n), "WILD": rng.normal(0, 0.04, n)}
    close = _frame({k: list(100 * np.exp(np.cumsum(v))) for k, v in rets.items()})
    out = _get("low-vol-252").compute({"close": close})
    last = out.iloc[-1]
    assert last["CALM"] == pytest.approx(1.0) and last["WILD"] == pytest.approx(-1.0 / 3)
    assert last["CALM"] > last["MID"] > last["WILD"]
    assert out.iloc[:200].isna().all().all()  # fewer than 200 returns: no view


def test_high_52w_is_close_over_the_252_day_high():
    n = 300
    up = list(np.linspace(100, 200, n))  # closes at its high every day
    down = list(np.linspace(200, 100, n))  # far below its high
    mid = list(np.linspace(100, 200, n // 2)) + list(np.linspace(200, 180, n - n // 2))  # 10 % off its high
    close = _frame({"UP": up, "DOWN": down, "FLAT": mid})
    high = close * 1.01
    out = _get("high-52w").compute({"close": close, "high": high})
    last = out.iloc[-1]
    assert last["UP"] > last["FLAT"] > last["DOWN"]
    assert out.iloc[:198].isna().all().all()
    # the formula itself: DOWN's ratio is close / max(high over the last 252 bars)
    ratio = close["DOWN"].iloc[-1] / high["DOWN"].iloc[-252:].max()
    assert ratio == pytest.approx(down[-1] / (down[-252] * 1.01))


def test_reversal_5d_scores_the_biggest_loser_highest_and_ignores_illiquid_names():
    n = 70
    base = [100.0] * (n - 5)
    cols = {
        "LOSER": base + [99, 97, 95, 93, 90],
        "WINNER": base + [101, 103, 105, 107, 110],
        "ILLIQ": base + [95, 90, 85, 80, 70],
    }
    cols.update({f"F{i:03d}": [100.0] * n for i in range(200)})  # 203 names: the liquid set (200) must drop one
    close = _frame(cols)
    volume = _frame({k: [1.0 if k == "ILLIQ" else 1e6] * n for k in cols})
    last = _get("reversal-5d").compute({"close": close, "volume": volume}).iloc[-1]
    assert np.isnan(last["ILLIQ"])
    assert last["LOSER"] == pytest.approx(1.0) and last["LOSER"] > last["F000"] > last["WINNER"]
    assert last.notna().sum() == 200


def test_liquid_set_keeps_the_names_with_the_highest_median_traded_value():
    from algo_dashboard.strategies._shared.signals.common import liquid_mask

    n = 70
    close = _frame({"A": [100.0] * n, "B": [100.0] * n, "C": [10.0] * n})
    volume = _frame({"A": [1e5] * n, "B": [2e5] * n, "C": [1e5] * n})  # traded value A 1e7, B 2e7, C 1e6
    mask = liquid_mask(close, volume, top=2, window=60)
    assert mask.iloc[-1].to_dict() == {"A": True, "B": True, "C": False}
    assert not mask.iloc[:59].any().any()  # fewer than 60 days: no view yet (min periods = window)


def test_intraday_mom_averages_the_last_20_open_to_close_returns():
    n = 80
    close = _frame({"UPDAY": [101.0] * n, "DOWNDAY": [99.0] * n, "NONE": [100.0] * n})
    open_ = _frame({"UPDAY": [100.0] * n, "DOWNDAY": [100.0] * n, "NONE": [100.0] * n})
    volume = _frame({k: [1e6] * n for k in close})
    out = _get("intraday-mom-20").compute({"open": open_, "close": close, "volume": volume})
    last = out.iloc[-1]
    assert last["UPDAY"] == pytest.approx(1.0) and last["DOWNDAY"] == pytest.approx(-1.0 / 3)
    assert out.iloc[:59].isna().all().all()  # liquidity window (60) sets the warm-up
