"""Short-term reversal signal in liquid names (prereg ``eq-rev-5d``)."""

from __future__ import annotations

import pandas as pd

from ....research.signals import Signal, SignalSpec, register
from .common import liquid_mask, to_score

LOOKBACK = 5
LIQUID_N = 200
LIQUID_WINDOW = 60


@register
class Reversal5d(Signal):
    spec = SignalSpec(
        id="reversal-5d",
        version=1,
        horizon=5,
        kind="score",
        rationale=(
            "Short-term moves partly reflect impatient liquidity demand; prices overshoot and revert as liquidity "
            "providers are paid (Jegadeesh 1990; Lehmann 1990; Nagel 2012). Liquid names only, so bid-ask bounce does "
            "not dominate. Expected to struggle after Indian delivery costs (Novy-Marx & Velikov 2016)."
        ),
    )

    def compute(self, panel: dict[str, pd.DataFrame]) -> pd.DataFrame:
        close = panel["close"]
        past = close / close.shift(LOOKBACK) - 1.0
        liquid = liquid_mask(close, panel["volume"], LIQUID_N, LIQUID_WINDOW)
        return to_score(-past.where(liquid))
