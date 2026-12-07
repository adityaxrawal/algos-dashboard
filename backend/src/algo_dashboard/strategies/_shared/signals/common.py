"""Helpers shared by the concrete signals (not a signal itself; registers nothing)."""

from __future__ import annotations

import pandas as pd


def to_score(values: pd.DataFrame) -> pd.DataFrame:
    """Cross-sectional percentile rank per date, scaled to −1..+1 (highest value = +1). NaN stays NaN."""
    return values.rank(axis=1, pct=True) * 2.0 - 1.0


def liquid_mask(close: pd.DataFrame, volume: pd.DataFrame, top: int, window: int = 60) -> pd.DataFrame:
    """True for the ``top`` names per date by median traded value (close × volume) over the last ``window`` sessions
    (all ``window`` needed). Ties break by column order, so the result is deterministic."""
    traded = (close * volume.reindex_like(close)).rolling(window, min_periods=window).median()
    order = traded.rank(axis=1, ascending=False, method="first")
    return order.le(top) & traded.notna()
