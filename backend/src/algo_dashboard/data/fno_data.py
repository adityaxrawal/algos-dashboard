"""On-demand F&O data for backtests, rebuilt into FIXED-contract bars.

Dhan's expired-options endpoint serves series RELATIVE to spot ("the ATM+1 call"), where the actual strike changes as
spot moves; each candle carries its real `strike` and `spot`. A position, though, is in ONE strike. So for each day we
fetch the requested offsets x types, and regroup every candle by its actual strike into a contract
`UNDERLYING-DDMMMYYYY-STRIKE-CE|PE` — the contract's bars are the union of the candles where that strike sat at some
offset. A contract is only visible while it is within the fetched offset window (Dhan: ATM±10 for near-expiry index
options, ±3 otherwise); outside it there are simply no bars, never invented ones.

The expiry date of each day's series comes from `FnoReference` (editable, holiday-shifted rules) — Dhan does not return it.
Day results are cached as parquet, so a repeat backtest makes no API calls. Expired FUTURES exist at Dhan only as the
near-month DAILY series (the intraday endpoint takes no expiry code), so futures backtests are daily.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Protocol

import pandas as pd

from ..types import Instrument, Segment
from .dhan_client import DhanAPIError
from .fno_reference import (
    FnoReference,
    format_future_symbol,
    format_option_symbol,
    parse_contract_symbol,
)
from .quality import ist_index_from_epoch
from .store import atomic_write_parquet

logger = logging.getLogger(__name__)
FUTURES_MARGIN_DEFAULT = 0.12
_COLS = ["open", "high", "low", "close", "volume", "oi", "iv", "spot", "strike"]


class RollingClient(Protocol):
    def rolling_option(self, *a: Any, **k: Any) -> dict[str, Any]: ...
    def historical_daily(self, *a: Any, **k: Any) -> pd.DataFrame: ...


@dataclass
class FnoData:
    frames: dict[str, pd.DataFrame] = field(default_factory=dict)
    missing: dict[str, list[str]] = field(default_factory=dict)  # day -> what could not be fetched
    warnings: list[str] = field(default_factory=list)
    start: date | None = None
    end: date | None = None
    instrument: str = "OPTIDX"
    underlying: str = ""


def _strike_arg(offset: int) -> str:
    return "ATM" if offset == 0 else f"ATM{offset:+d}"


def label(offset: int, option_type: str) -> str:
    return f"{_strike_arg(offset)}/{option_type}"


def cache_key(underlying: str, expiry_flag: str, expiry_code: int, offset: int, opt_type: str, day: date, interval: int) -> str:
    """File name of one day's relative-strike series in `data/fno/` (shared by backtests and the M25 back-fill)."""
    return f"{underlying}_{expiry_flag}{expiry_code}_{'m' if offset < 0 else 'p'}{abs(offset)}_{opt_type}_{day}_{interval}m.parquet"


class MissingLedger:
    """Series Dhan answered EMPTY (not errors), so no one asks again: `data/fno/_missing.json`, key -> {reason, on}.

    The back-fill records here instead of writing an empty file, so the coverage report can tell "absent at Dhan" from
    "not fetched yet"; `FnoDataService` reads it before calling Dhan. Writes are atomic (tmp file + rename)."""

    NAME = "_missing.json"

    def __init__(self, cache_dir: str | Path) -> None:
        self.path = Path(cache_dir) / self.NAME
        self._entries: dict[str, dict[str, str]] | None = None

    @property
    def entries(self) -> dict[str, dict[str, str]]:
        if self._entries is None:
            self._entries = json.loads(self.path.read_text()) if self.path.exists() else {}
        return self._entries

    def has(self, key: str) -> bool:
        return key in self.entries

    def add(self, key: str, reason: str, on: str) -> None:
        self.entries[key] = {"reason": reason, "on": on}

    def discard(self, key: str) -> None:
        self.entries.pop(key, None)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.entries, indent=0, sort_keys=True))
        os.replace(tmp, self.path)


def _leg_frame(leg: dict[str, Any]) -> pd.DataFrame:
    df = pd.DataFrame({c: pd.to_numeric(pd.Series(leg.get(c, [])), errors="coerce") for c in _COLS})
    df["volume"], df["oi"] = df["volume"].fillna(0.0), df["oi"].fillna(0.0)
    df.index = ist_index_from_epoch(leg["timestamp"])
    df.index.name = "timestamp"
    return df.dropna(subset=["open", "high", "low", "close", "strike"])


class FnoDataService:
    def __init__(self, client: RollingClient, cache_dir: str | Path, ref: FnoReference, futures_margin: float = FUTURES_MARGIN_DEFAULT) -> None:
        self.client, self.ref, self.futures_margin = client, ref, futures_margin
        self.cache = Path(cache_dir) / "fno"
        self.cache.mkdir(parents=True, exist_ok=True)
        self.missing = MissingLedger(self.cache)

    # ---- options ----------------------------------------------------------------------------------------------

    def _day_series(self, p: dict[str, Any], day: date, offset: int, opt_type: str) -> pd.DataFrame | None:
        key = cache_key(p["underlying"], p["expiry_flag"], p["expiry_code"], offset, opt_type, day, p["interval"])
        path = self.cache / key
        if path.exists():
            return pd.read_parquet(path)
        if self.missing.has(key):  # the back-fill already learned Dhan has nothing here
            return pd.DataFrame(columns=_COLS)
        body = self.client.rolling_option(
            security_id=p["security_id"], exchange_segment=p["segment"], instrument=p["instrument"], from_date=day.isoformat(),
            to_date=day.isoformat(), interval=p["interval"], expiry_flag=p["expiry_flag"], expiry_code=p["expiry_code"],
            strike=_strike_arg(offset), drv_option_type="CALL" if opt_type == "CE" else "PUT",
        )
        leg = (body.get("data") or {}).get("ce" if opt_type == "CE" else "pe")
        df = _leg_frame(leg) if isinstance(leg, dict) and leg.get("timestamp") else pd.DataFrame(columns=_COLS)
        atomic_write_parquet(df, path)  # genuine empties are cached too; API errors raise before this line and are not
        return df

    def _in_session(self, df: pd.DataFrame | None, day: date) -> pd.DataFrame | None:
        """Only bars inside the day's NSE session (open <= t < close; special sessions keep their own window). Dhan's
        expired-option series carry bars stamped 15:30-15:39 IST, after index F&O stops trading: a backtest must not trade or
        settle on them (owner decision 2026-12-05). The raw cache keeps them."""
        if df is None or df.empty:
            return df
        window = self.ref.cal.session_window(day)
        if window is None:
            return df.iloc[:0]
        t = df.index.time
        return df[(t >= window[0]) & (t < window[1])]

    def option_contracts(self, *, underlying: str, security_id: str, segment: str, instrument: str, start: date, end: date,
                         expiry_flag: str, expiry_code: int, offsets: list[int], types: list[str], interval: int = 5) -> FnoData:
        und = underlying.upper()
        kind = "weekly" if expiry_flag == "WEEK" else "monthly"
        p = {"underlying": und, "security_id": security_id, "segment": segment, "instrument": instrument,
             "expiry_flag": expiry_flag, "expiry_code": expiry_code, "interval": interval}
        parts: dict[str, list[pd.DataFrame]] = {}
        out = FnoData(start=start, end=end, instrument=instrument, underlying=und)
        for day in self.ref.cal.trading_days_between(start, end):
            expiry = self.ref.expiry_for(und, kind, day, expiry_code)
            if expiry is None:
                out.missing[day.isoformat()] = [f"no {kind} expiry rule for {und}"]
                continue
            failed: list[str] = []
            for offset in offsets:
                for t in types:
                    try:
                        df = self._day_series(p, day, offset, t)
                    except DhanAPIError as exc:
                        logger.info("rolling option %s %s unavailable: %s", day, label(offset, t), exc)
                        failed.append(label(offset, t))
                        continue
                    df = self._in_session(df, day)
                    if df is None or df.empty:
                        continue
                    for strike, grp in df.groupby("strike"):
                        parts.setdefault(format_option_symbol(und, expiry, float(strike), t), []).append(grp)
            if failed:
                out.missing[day.isoformat()] = failed
        for sym, chunks in parts.items():
            frame = pd.concat(chunks).sort_index()
            out.frames[sym] = frame[~frame.index.duplicated(keep="last")]
        return out

    # ---- futures -----------------------------------------------------------------------------------------------------

    def future_contracts(self, *, underlying: str, security_id: str, segment: str, instrument: str, start: date, end: date) -> FnoData:
        und = underlying.upper()
        out = FnoData(start=start, end=end, instrument=instrument, underlying=und)
        near = self.client.historical_daily(security_id, segment, instrument, start.isoformat(), end.isoformat(), expiry_code=1)
        if near is None or near.empty:
            return out
        expiries = self.ref.expiries(und, "monthly", start - timedelta(days=40), end + timedelta(days=40))
        days = pd.DatetimeIndex(near.index)
        days = (days.tz_localize(None) if days.tz is not None else days).normalize()
        prev = date.min
        for e in expiries:
            mask = (days > pd.Timestamp(prev)) & (days <= pd.Timestamp(e))
            if mask.any():
                out.frames[format_future_symbol(und, e)] = near.loc[mask]
            prev = e
        return out

    # ---- instruments -------------------------------------------------------------------------------------------------------

    def instruments(self, data: FnoData, lot_ref: FnoReference | None = None) -> dict[str, Instrument]:
        ref = lot_ref or self.ref
        out: dict[str, Instrument] = {}
        for sym, frame in data.frames.items():
            info = parse_contract_symbol(sym)
            if info is None or frame.empty:
                continue
            lot = ref.lot_size_on(info["underlying"], info["expiry"])  # NSE revises lots per contract: keyed by expiry
            is_fut = info["kind"] == "FUT"
            kind = data.instrument if data.instrument.startswith(("FUT", "OPT")) else ("FUTIDX" if is_fut else "OPTIDX")
            out[sym] = Instrument(
                security_id="", symbol=sym, segment=Segment.NSE_FNO, instrument_type=kind,
                lot_size=lot[0] if lot else 1, margin_pct=self.futures_margin if is_fut else 1.0,
                underlying=info["underlying"], expiry=info["expiry"],
            )
        return out

    def instruments_warnings(self, data: FnoData, lot_ref: FnoReference | None = None) -> list[str]:
        ref = lot_ref or self.ref
        if data.start is None or data.end is None or not data.underlying:
            return []
        return [f"Lot size for {s} is unverified (or has no entry) over {data.start}..{data.end} - verify the lot-size history in Settings"
                for s in ref.unverified_lot_symbols(data.underlying, data.start, data.end)]
