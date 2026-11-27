"""Data quality at the ingestion boundary: timestamp normalization + OHLCV validation.

Every bar source (Dhan REST, vendor CSV, live bar builder) flows through here:

* Timestamps are normalized to **tz-aware Asia/Kolkata** so intraday session
  gates (09:15-15:30) compare against wall-clock IST regardless of the feed's
  epoch convention. Dhan-style UTC epochs convert directly; feeds that encode
  IST wall-clock as if it were UTC (a common Indian-vendor convention) are
  detected and shifted back.
* OHLCV rows are validated: deduplicated (keep last), sorted, non-finite or
  impossible rows (close <= 0, high < low) dropped, and wicks repaired so
  high/low bracket open/close.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

IST = "Asia/Kolkata"
_MARKET_START_MIN = 9 * 60 + 15    # 09:15
_MARKET_END_MIN = 15 * 60 + 30     # 15:30
_SHIFTED_START_MIN = 14 * 60 + 45  # market_start + 5:30
_SHIFTED_END_MIN = 21 * 60         # market_end + 5:30


def ist_index_from_epoch(seconds) -> pd.DatetimeIndex:
    """Unix epochs -> tz-aware Asia/Kolkata, correcting IST-as-UTC feeds."""
    idx = pd.to_datetime(seconds, unit="s", utc=True).tz_convert(IST)
    if len(idx) == 0:
        return idx
    mins = idx.hour * 60 + idx.minute
    in_market = float(((mins >= _MARKET_START_MIN) & (mins <= _MARKET_END_MIN)).mean())
    in_shifted = float(((mins >= _SHIFTED_START_MIN) & (mins <= _SHIFTED_END_MIN)).mean())
    if in_market < 0.5 and in_shifted > 0.8:
        # the feed encoded IST wall-clock as UTC: shift back to true IST
        idx = idx - pd.Timedelta(hours=5, minutes=30)
    return idx


def ensure_ist_index(frame: pd.DataFrame) -> pd.DataFrame:
    """Make a frame's index tz-aware Asia/Kolkata (naive stamps = IST wall clock)."""
    if frame.empty:
        return frame
    idx = frame.index
    if getattr(idx, "tz", None) is None:
        frame = frame.copy()
        frame.index = idx.tz_localize(IST)
    else:
        frame = frame.copy()
        frame.index = idx.tz_convert(IST)
    return frame


def validate_ohlcv(frame: pd.DataFrame) -> pd.DataFrame:
    """Dedupe/sort/drop impossible rows; repair wicks to bracket open/close."""
    if frame.empty:
        return frame
    frame = frame.copy()
    frame.index = pd.DatetimeIndex(frame.index)
    frame = frame.sort_index()
    frame = frame[~frame.index.duplicated(keep="last")]

    required = ["open", "high", "low", "close"]
    for col in required + ["volume"]:
        if col not in frame.columns:
            frame[col] = 0.0 if col == "volume" else np.nan

    numeric = frame[required].apply(pd.to_numeric, errors="coerce")
    finite = np.isfinite(numeric.to_numpy(dtype=float)).all(axis=1)
    # non-finite or zero/negative prices are dropped; crossed wicks are repaired below
    valid = (
        finite
        & (numeric["open"] > 0)
        & (numeric["high"] > 0)
        & (numeric["low"] > 0)
        & (numeric["close"] > 0)
    )
    frame = frame.loc[valid].copy()
    if frame.empty:
        return frame

    frame[required] = numeric.loc[valid]
    frame["volume"] = pd.to_numeric(frame["volume"], errors="coerce").fillna(0.0).clip(lower=0.0)
    # repair wicks: high must bracket open/close, low likewise
    frame["high"] = frame[["open", "high", "low", "close"]].max(axis=1)
    frame["low"] = frame[["open", "high", "low", "close"]].min(axis=1)
    return frame
