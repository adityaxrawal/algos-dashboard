"""Synthetic demo data: exercise the whole pipeline before Dhan credentials exist.

Generates daily bars (for S3/S5) and 5-minute intraday bars (for S1/S2/S4) with
plausible microstructure — trend days, range days, gaps — then the `algod demo`
command runs the comparison protocol over them. Numbers are NOT real market
results; they only prove the machinery works end to end.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .data.store import BarStore

DEMO_DAILY_SYMBOLS = ["DEMO-TCS", "DEMO-INFY", "DEMO-RELIANCE", "DEMO-HDFCBANK", "DEMO-ITC", "DEMO-SBIN"]
DEMO_INTRADAY_SYMBOLS = ["DEMO-NIFTY", "DEMO-BANKNIFTY"]


def make_daily(symbol: str, n: int = 180, seed: int = 0, start: str = "2024-01-01") -> pd.DataFrame:
    rng = np.random.default_rng(abs(hash(symbol)) % (2**32) + seed)
    idx = pd.bdate_range(start, periods=n)
    drift = rng.normal(0.15, 0.25)
    close = 1000 + np.cumsum(rng.normal(drift, 9.0, n))
    # inject a squeeze window (low vol) and an expansion, so S5 has something to find
    close[60:75] = close[59] + np.cumsum(rng.normal(0, 1.0, 15))
    return pd.DataFrame(
        {
            "open": close + rng.normal(0, 2.5, n),
            "high": close + rng.uniform(1, 12, n),
            "low": close - rng.uniform(1, 12, n),
            "close": close,
            "volume": rng.integers(120_000, 950_000, n),
        },
        index=idx,
    )


def make_intraday(symbol: str, n_sessions: int = 30, interval: int = 5, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(abs(hash(symbol)) % (2**32) + seed)
    base = 48_000 if "BANKNIFTY" in symbol.upper() else 22_000
    frames = []
    for day in pd.bdate_range("2024-06-03", periods=n_sessions):
        times = pd.date_range(f"{day.date()} 09:15", f"{day.date()} 15:00", freq=f"{interval}min")
        n = len(times)
        gap = rng.normal(0, 45)  # overnight gap
        if rng.random() < 0.25:
            gap *= 3.0  # occasional big gap day
        # regime: 40% trend days, 60% range days
        trend = rng.normal(0, 6.0) if rng.random() < 0.4 else 0.0
        noise = rng.normal(trend / n, 8.0, n)
        close = base + gap + np.cumsum(noise)
        frames.append(
            pd.DataFrame(
                {
                    "open": close + rng.normal(0, 2, n),
                    "high": close + rng.uniform(1, 14, n),
                    "low": close - rng.uniform(1, 14, n),
                    "close": close,
                    "volume": rng.integers(2_000, 40_000, n),
                },
                index=times,
            )
        )
        base = close[-1]  # session continuity
    return pd.concat(frames)


def populate(store: BarStore, seed: int = 0) -> dict[str, int]:
    counts = {}
    for sym in DEMO_DAILY_SYMBOLS:
        frame = make_daily(sym, seed=seed)
        store.save(sym, frame, "daily")
        counts[sym] = len(frame)
    for sym in DEMO_INTRADAY_SYMBOLS:
        frame = make_intraday(sym, seed=seed)
        store.save(sym, frame, "5m")
        counts[sym] = len(frame)
    return counts
