"""Reference cross-sectional momentum signal (12-month return, skipping the latest month).

This is the reference implementation of the signal contract, used by the contract tests. It is **not** an accepted
signal: it enters ``docs/research/signals.md`` only after a pre-registered test passes requirements §6.1.
"""

from __future__ import annotations

import pandas as pd

from ....research.signals import Signal, SignalSpec, register

LOOKBACK = 252  # trading days, ~12 months
SKIP = 21  # trading days, ~1 month: the latest month shows short-term reversal instead


@register
class Momentum12_1(Signal):
    spec = SignalSpec(
        id="momentum-12-1",
        version=1,
        horizon=21,
        kind="score",
        rationale=(
            "Stocks with the highest returns over the past year, excluding the latest month, keep outperforming "
            "for months (Jegadeesh & Titman 1993): investors under-react to news and trends persist. Reported "
            "for Indian equities too (NSE publishes NIFTY200 Momentum 30). The latest month is skipped because it "
            "tends to reverse."
        ),
    )

    def compute(self, panel: dict[str, pd.DataFrame]) -> pd.DataFrame:
        close = panel["close"]
        ret = close.shift(SKIP) / close.shift(LOOKBACK) - 1.0
        return ret.rank(axis=1, pct=True) * 2.0 - 1.0
