"""Shared fixtures: synthetic OHLCV frames."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.types import Instrument, Segment


@pytest.fixture
def daily_frame() -> pd.DataFrame:
    rng = np.random.default_rng(42)
    n = 120
    idx = pd.bdate_range("2024-01-01", periods=n)
    close = 100 + np.cumsum(rng.normal(0.05, 1.0, n))
    high = close + rng.uniform(0.2, 1.2, n)
    low = close - rng.uniform(0.2, 1.2, n)
    open_ = close + rng.normal(0, 0.4, n)
    return pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close, "volume": rng.integers(10_000, 100_000, n)},
        index=idx,
    )


@pytest.fixture
def intraday_frame() -> pd.DataFrame:
    """Three sessions of 5-minute bars, 09:15-15:00."""
    rng = np.random.default_rng(7)
    frames = []
    for day in pd.bdate_range("2024-06-03", periods=3):
        times = pd.date_range(f"{day.date()} 09:15", f"{day.date()} 15:00", freq="5min")
        n = len(times)
        close = 22000 + np.cumsum(rng.normal(0, 12, n))
        frames.append(
            pd.DataFrame(
                {
                    "open": close + rng.normal(0, 3, n),
                    "high": close + rng.uniform(2, 15, n),
                    "low": close - rng.uniform(2, 15, n),
                    "close": close,
                    "volume": rng.integers(1_000, 20_000, n),
                },
                index=times,
            )
        )
    return pd.concat(frames)


@pytest.fixture
def equity_instrument() -> Instrument:
    return Instrument("1", "TEST", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)


@pytest.fixture
def fut_instrument() -> Instrument:
    return Instrument("13", "NIFTY", Segment.NSE_FNO, "FUTIDX", lot_size=75, margin_pct=0.12)
