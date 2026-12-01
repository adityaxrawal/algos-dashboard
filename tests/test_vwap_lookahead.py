"""CR-10 regression tests: vwap_session look-ahead and band computation.

The key property is prefix invariance: for every prefix k, the VWAP/band of the
series truncated at k must equal the values at k-1 of the full series. The old
`.bfill()` violated this on zero-volume prefixes (later bars' VWAP leaked
backward).
"""

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.backtest.indicators import vwap_session


def _frame(volumes: list[float], closes: list[float] | None = None) -> pd.DataFrame:
    n = len(volumes)
    closes = closes if closes is not None else [100.0 + i for i in range(n)]
    idx = pd.date_range("2024-06-03 09:15", periods=n, freq="5min")
    return pd.DataFrame(
        {
            "open": closes,
            "high": [c + 0.5 for c in closes],
            "low": [c - 0.5 for c in closes],
            "close": closes,
            "volume": volumes,
        },
        index=idx,
    )


def test_zero_volume_prefix_uses_own_price_not_future_vwap():
    """Audit repro: bar 0 with volume=0 used to return 104.0 (future) via bfill."""
    frame = _frame(volumes=[0, 0, 500, 400, 300], closes=[100.0, 101.0, 104.0, 103.0, 102.0])
    vwap, _ = vwap_session(frame)

    assert not np.isnan(vwap.iloc[0])
    # causal fallback: each zero-volume bar takes its own typical price
    typical0 = (frame["high"].iloc[0] + frame["low"].iloc[0] + frame["close"].iloc[0]) / 3
    assert float(vwap.iloc[0]) == pytest.approx(float(typical0))
    assert float(vwap.iloc[1]) != pytest.approx(104.0)  # no leak from bar 2
    # once volume arrives, VWAP is the true cumulative value
    assert float(vwap.iloc[2]) > 100.0


def test_prefix_invariance_including_zero_volume_bars():
    frame = _frame(
        volumes=[0, 0, 500, 0, 400, 300, 250, 0, 200, 500],
        closes=[100, 101, 104, 103, 102, 105, 106, 107, 108, 110],
    )
    full_vwap, full_band = vwap_session(frame)
    for k in range(1, len(frame) + 1):
        pv, pb = vwap_session(frame.iloc[:k])
        assert float(pv.iloc[-1]) == pytest.approx(float(full_vwap.iloc[k - 1]), rel=1e-12), f"vwap prefix k={k}"
        assert float(pb.iloc[-1]) == pytest.approx(float(full_band.iloc[k - 1]), rel=1e-12), f"band prefix k={k}"


def test_prefix_invariance_across_sessions():
    a = _frame(volumes=[100, 200, 300], closes=[100, 102, 101])
    b = _frame(volumes=[0, 150, 250], closes=[104, 105, 103])
    b.index = pd.date_range("2024-06-04 09:15", periods=3, freq="5min")
    frame = pd.concat([a, b])
    full_vwap, full_band = vwap_session(frame)
    for k in range(1, len(frame) + 1):
        pv, pb = vwap_session(frame.iloc[:k])
        assert float(pv.iloc[-1]) == pytest.approx(float(full_vwap.iloc[k - 1]), rel=1e-12)
        assert float(pb.iloc[-1]) == pytest.approx(float(full_band.iloc[k - 1]), rel=1e-12)


def test_band_matches_expanding_rms_reference():
    frame = _frame(volumes=[100, 200, 150, 300, 250], closes=[100, 102, 101, 103, 104])
    vwap, band = vwap_session(frame)

    # independent reference: expanding RMS of (close - vwap) computed in pure Python
    for i in range(len(frame)):
        devs = [(float(frame["close"].iloc[j]) - float(vwap.iloc[j])) ** 2 for j in range(i + 1)]
        expected = float(np.sqrt(sum(devs) / len(devs)))
        assert float(band.iloc[i]) == pytest.approx(expected, rel=1e-12)


def test_vwap_matches_traded_price_reference():
    frame = _frame(volumes=[100, 300], closes=[100.0, 104.0])
    # typical prices: high=c+0.5, low=c-0.5 -> typical = c
    vwap, _ = vwap_session(frame)
    # reference: cumulative (typical * vol) / cumulative vol with typical == close
    expected1 = (100.0 * 100 + 104.0 * 300) / 400
    assert float(vwap.iloc[1]) == pytest.approx(expected1, rel=1e-12)
