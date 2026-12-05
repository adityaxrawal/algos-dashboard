"""Low-volatility signal (prereg ``eq-lowvol``)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from ....research.signals import Signal, SignalSpec, register
from .common import to_score

WINDOW = 252  # trading days, ~1 year
MIN_RETURNS = 200


@register
class LowVol252(Signal):
    spec = SignalSpec(
        id="low-vol-252",
        version=1,
        horizon=21,
        kind="score",
        rationale=(
            "Leverage-constrained investors buy high-volatility 'lottery' stocks for market exposure and bid them up, "
            "leaving low-volatility stocks cheap (Frazzini & Pedersen 2014; Ang et al. 2006). Reported for India by "
            "Agarwalla, Jacob, Varma & Vasudevan (2014) and Joshipura & Joshipura (2016)."
        ),
    )

    def compute(self, panel: dict[str, pd.DataFrame]) -> pd.DataFrame:
        close = panel["close"]
        rets = np.log(close.where(close > 0)).diff()
        vol = rets.rolling(WINDOW, min_periods=MIN_RETURNS).std()
        return to_score(-vol)
