"""Data quality checks at ingestion and on-demand coverage/quality audits."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, time
from typing import Any

import numpy as np
import pandas as pd

from .calendar import NSECalendar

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
        idx = idx - pd.Timedelta(hours=5, minutes=30)
    return idx


def ensure_ist_index(frame: pd.DataFrame) -> pd.DataFrame:
    """Make a frame's index tz-aware Asia/Kolkata (naive stamps = IST wall clock)."""
    if frame.empty:
        return frame
    idx = frame.index
    frame = frame.copy()
    if getattr(idx, "tz", None) is None:
        frame.index = idx.tz_localize(IST)
    else:
        frame.index = idx.tz_convert(IST)
    return frame


def ensure_utc_index(frame: pd.DataFrame) -> pd.DataFrame:
    """Convert index to tz-aware UTC (naive timestamps assumed Asia/Kolkata)."""
    if frame.empty:
        return frame
    idx = pd.DatetimeIndex(frame.index)
    frame = frame.copy()
    if getattr(idx, "tz", None) is None:
        frame.index = idx.tz_localize(IST).tz_convert("UTC")
    else:
        frame.index = idx.tz_convert("UTC")
    return frame


def sanitize_intraday_frame(
    frame: pd.DataFrame,
    timeframe: str,
    *,
    session_open: time = time(9, 15),
    session_close: time = time(15, 40),
) -> pd.DataFrame:
    """Drop junk bars from an intraday frame: outside the session window or
    misaligned to the timeframe grid (e.g. stray 12:14 / 18:15 timestamps from
    broken vendor responses). Daily frames are returned unchanged."""
    if frame is None or frame.empty:
        return frame
    tf_min = _timeframe_minutes(timeframe)
    if tf_min is None:
        return frame
    f = ensure_ist_index(frame)
    t = f.index.time
    keep = (t >= session_open) & (t <= session_close)
    # Special sessions (Muhurat, evening) are kept inside their own calendar window.
    from .calendar import DEFAULT_SPECIAL_SESSIONS

    days = f.index.date
    for day, (sp_open, sp_close, _label) in DEFAULT_SPECIAL_SESSIONS.items():
        on_day = days == day
        if on_day.any():
            keep |= on_day & (t >= sp_open) & (t <= sp_close)
    mins = f.index.hour * 60 + f.index.minute
    keep &= (mins % tf_min == 0) & (f.index.second == 0)
    return f.loc[keep]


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
    frame["high"] = frame[["open", "high", "low", "close"]].max(axis=1)
    frame["low"] = frame[["open", "high", "low", "close"]].min(axis=1)
    return frame


@dataclass
class QualityReport:
    symbol: str
    timeframe: str
    total_bars: int
    first_ts: str | None
    last_ts: str | None
    duplicate_timestamps: int
    zero_or_negative_prices: int
    ohlc_inconsistencies: int
    outside_session_bars: int
    misaligned_bars: int
    holiday_bars: int
    zero_volume_bars: int
    volume_spikes: int
    intraday_gaps: int
    missing_trading_days: int
    expected_trading_days: int
    coverage_pct: float
    stale_days: int | None
    passed: bool

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _timeframe_minutes(timeframe: str) -> int | None:
    tf = timeframe.strip().lower()
    if tf.endswith("m") and tf[:-1].isdigit():
        return int(tf[:-1])
    return None


def analyze_frame_quality(
    frame: pd.DataFrame | None,
    *,
    symbol: str,
    timeframe: str,
    calendar: NSECalendar | None = None,
    as_of_date: date | None = None,
) -> QualityReport:
    """Run full Phase 1 quality checks without mutating the input DataFrame."""
    cal = calendar or NSECalendar()
    if frame is None or frame.empty:
        return QualityReport(
            symbol=symbol,
            timeframe=timeframe,
            total_bars=0,
            first_ts=None,
            last_ts=None,
            duplicate_timestamps=0,
            zero_or_negative_prices=0,
            ohlc_inconsistencies=0,
            outside_session_bars=0,
            misaligned_bars=0,
            holiday_bars=0,
            zero_volume_bars=0,
            volume_spikes=0,
            intraday_gaps=0,
            missing_trading_days=0,
            expected_trading_days=0,
            coverage_pct=0.0,
            stale_days=None,
            passed=False,
        )

    f = ensure_ist_index(frame)
    idx = f.index
    dup_count = int(idx.duplicated().sum())
    o = pd.to_numeric(f["open"], errors="coerce")
    h = pd.to_numeric(f["high"], errors="coerce")
    l_col = pd.to_numeric(f["low"], errors="coerce")
    c = pd.to_numeric(f["close"], errors="coerce")
    v = pd.to_numeric(f.get("volume", pd.Series(0.0, index=idx)), errors="coerce").fillna(0.0)

    bad_price = int(((o <= 0) | (h <= 0) | (l_col <= 0) | (c <= 0) | o.isna() | h.isna() | l_col.isna() | c.isna()).sum())
    bad_ohlc = int(((h < l_col) | (h < o) | (h < c) | (l_col > o) | (l_col > c)).sum())

    tf_min = _timeframe_minutes(timeframe)
    outside_session = 0
    holiday_bars = 0
    intraday_gaps = 0
    misaligned = 0
    if tf_min is not None:
        mins = idx.hour * 60 + idx.minute
        misaligned = int((((mins % tf_min != 0) | (idx.second != 0))).sum())

    dates = pd.Series(idx.date, index=idx)
    unique_dates = sorted(set(dates.tolist()))
    # Detect NSE Equity Closing Auction Session (continuous 5m bars end at 15:10, i.e. 15:15 close)
    is_cas_eq = False
    if tf_min is not None and not dates.empty:
        reg_max_times = [
            idx[dates == d].time.max()
            for d in unique_dates
            if cal.session_info(d).is_trading_day and not cal.session_info(d).is_special
        ]
        if reg_max_times and max(reg_max_times) <= time(15, 15 - tf_min):
            is_cas_eq = True

    for d in unique_dates:
        info = cal.session_info(d)
        if not info.is_trading_day:
            holiday_bars += int((dates == d).sum())
            continue
        if tf_min is not None and info.open_time is not None and info.close_time is not None:
            day_idx = idx[dates == d]
            times = day_idx.time
            op = info.open_time
            cl = info.close_time
            outside_session += int(sum(1 for t in times if not (op <= t <= cl)))
            effective_close = time(15, 15) if (is_cas_eq and cl == time(15, 30)) else cl
            expected_slots = int(
                ((effective_close.hour * 60 + effective_close.minute) - (op.hour * 60 + op.minute)) // tf_min
            )
            in_win = [t for t in times if time(op.hour, op.minute) <= t < time(effective_close.hour, effective_close.minute)]
            if len(in_win) < expected_slots:
                intraday_gaps += max(0, expected_slots - len(set(in_win)))

    zero_vol = int((v <= 0).sum())
    med_vol = float(v[v > 0].median()) if (v > 0).any() else 0.0
    vol_spikes = int((v > 20.0 * med_vol).sum()) if med_vol > 0 else 0

    first_d = unique_dates[0]
    last_d = unique_dates[-1]
    expected_days = cal.trading_days_between(first_d, last_d)
    present_trading = {d for d in unique_dates if cal.is_trading_day(d)}
    missing_days = max(0, len(expected_days) - len(present_trading))
    coverage = round(100.0 * len(present_trading) / max(len(expected_days), 1), 2)

    stale_days: int | None = None
    if as_of_date is not None:
        stale_days = max(0, cal.trading_days_count(last_d, as_of_date) - 1)

    passed = (
        len(f) > 0
        and dup_count == 0
        and bad_price == 0
        and bad_ohlc == 0
        and outside_session == 0
        and misaligned == 0
        and holiday_bars == 0
    )

    return QualityReport(
        symbol=symbol,
        timeframe=timeframe,
        total_bars=len(f),
        first_ts=idx[0].isoformat(),
        last_ts=idx[-1].isoformat(),
        duplicate_timestamps=dup_count,
        zero_or_negative_prices=bad_price,
        ohlc_inconsistencies=bad_ohlc,
        outside_session_bars=outside_session,
        misaligned_bars=misaligned,
        holiday_bars=holiday_bars,
        zero_volume_bars=zero_vol,
        volume_spikes=vol_spikes,
        intraday_gaps=intraday_gaps,
        missing_trading_days=missing_days,
        expected_trading_days=len(expected_days),
        coverage_pct=coverage,
        stale_days=stale_days,
        passed=passed,
    )
