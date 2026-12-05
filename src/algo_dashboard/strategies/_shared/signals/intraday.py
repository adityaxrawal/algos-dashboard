"""Intraday-return persistence signal (prereg ``eq-intraday-mom``)."""

from __future__ import annotations

import pandas as pd

from ....research.signals import Signal, SignalSpec, register
from .common import liquid_mask, to_score

WINDOW = 20
MIN_SESSIONS = 15
LIQUID_N = 200
LIQUID_WINDOW = 60


@register
class IntradayMom20(Signal):
    spec = SignalSpec(
        id="intraday-mom-20",
        version=1,
        horizon=1,
        kind="score",
        rationale=(
            "The intraday (open to close) part of a stock's return persists across stocks for weeks, because the "
            "clienteles trading during the session (institutions) keep pushing the same way (Lou, Polk & Skouras 2019; "
            "Heston, Korajczyk & Sadka 2010). Traded open to close the next session, intraday. India evidence: none "
            "verified before testing."
        ),
        returns="next_open_to_close",
        product="INTRADAY",
    )

    def compute(self, panel: dict[str, pd.DataFrame]) -> pd.DataFrame:
        close = panel["close"]
        open_ = panel["open"].reindex_like(close)
        oc = close / open_.where(open_ > 0) - 1.0
        persist = oc.rolling(WINDOW, min_periods=MIN_SESSIONS).mean()
        liquid = liquid_mask(close, panel["volume"], LIQUID_N, LIQUID_WINDOW)
        return to_score(persist.where(liquid))
