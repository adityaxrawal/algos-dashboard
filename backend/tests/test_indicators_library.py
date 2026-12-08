"""M27.4 — supertrend (plain and session-reset) and vwap_z against hand-computed values."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.backtest.indicators import (
    atr,
    supertrend,
    supertrend_session,
    vwap_z,
)

SHEET = Path(__file__).parent / "fixtures" / "indicators" / "supertrend_p2_m1.csv"


def _sheet() -> pd.DataFrame:
    df = pd.read_csv(SHEET, comment="#", parse_dates=["ts"]).set_index("ts")
    df["open"] = df["close"]
    return df


def test_supertrend_matches_the_hand_computed_sheet():
    df = _sheet()
    np.testing.assert_allclose(atr(df, 2).to_numpy(), df["atr"].to_numpy())
    got = supertrend(df, period=2, mult=1.0)
    np.testing.assert_allclose(got["supertrend"].to_numpy(), df["supertrend"].to_numpy(), equal_nan=True)
    np.testing.assert_allclose(got["direction"].to_numpy(), df["direction"].to_numpy(), equal_nan=True)


def test_supertrend_is_causal():
    df = _sheet()
    full = supertrend(df, 2, 1.0)
    for k in range(2, len(df) + 1):
        part = supertrend(df.iloc[:k], 2, 1.0)
        pd.testing.assert_frame_equal(part, full.iloc[:k])


def test_too_few_bars_is_all_nan():
    got = supertrend(_sheet().iloc[:1], period=2)
    assert got["supertrend"].isna().all()


def test_session_variant_restarts_each_day():
    day1 = _sheet()
    day2 = day1.copy()
    day2.index = day2.index + pd.Timedelta(days=1)
    both = pd.concat([day1, day2])
    got = supertrend_session(both, 2, 1.0)
    assert np.isnan(got["supertrend"].iloc[len(day1)])  # day 2's first bar: warm-up again
    np.testing.assert_allclose(got["supertrend"].iloc[len(day1):].to_numpy(),
                               day1["supertrend"].to_numpy(), equal_nan=True)  # same as day 2 alone
    # the plain version carries day 1's state over the night: different from a restart
    assert not np.isnan(supertrend(both, 2, 1.0)["supertrend"].iloc[len(day1)])


def test_vwap_z_by_hand():
    idx = pd.date_range("2024-06-03 09:15", periods=3, freq="5min")
    c = [100.0, 102.0, 101.0]
    df = pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": [1.0, 1.0, 2.0]}, index=idx)
    # vwap 100, 101, (100 + 102 + 2*101) / 4 = 101 -> deviations 0, 1, 0; window 2 population std 0.5
    z = vwap_z(df, window=2)
    assert np.isnan(z.iloc[0])
    assert z.iloc[1] == pytest.approx(2.0) and z.iloc[2] == pytest.approx(0.0)


def test_vwap_z_flat_deviation_is_nan_not_inf():
    idx = pd.date_range("2024-06-03 09:15", periods=3, freq="5min")
    df = pd.DataFrame({"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "volume": 1.0}, index=idx)
    assert vwap_z(df, 2).isna().all()
