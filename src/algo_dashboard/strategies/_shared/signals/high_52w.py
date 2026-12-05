"""52-week-high closeness signal (prereg ``eq-52wh``)."""

from __future__ import annotations

import pandas as pd

from ....research.signals import Signal, SignalSpec, register
from .common import to_score

WINDOW = 252
MIN_BARS = 200


@register
class High52w(Signal):
    spec = SignalSpec(
        id="high-52w",
        version=1,
        horizon=21,
        kind="score",
        rationale=(
            "Traders anchor on the 52-week high and under-react to news that pushes a stock towards it; the price "
            "then drifts up as the news is absorbed (George & Hwang 2004). India evidence: none verified before testing."
        ),
    )

    def compute(self, panel: dict[str, pd.DataFrame]) -> pd.DataFrame:
        close = panel["close"]
        peak = panel["high"].reindex_like(close).rolling(WINDOW, min_periods=MIN_BARS).max()
        return to_score(close / peak.where(peak > 0))
