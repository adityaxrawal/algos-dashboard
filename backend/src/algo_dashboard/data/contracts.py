"""Fix plan P6-1: data contracts for the NSE archive datasets. One `Contract` per dataset: the columns a consumer relies
on, the unique key, a plausible row-count range and a freshness SLA in sessions. `check` returns the breaches of a
parsed day; the archive quarantines a file that has any (see `NSEArchive.ingest`)."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .nse_archives import DATASETS

_OHLC = ("open", "high", "low", "close")
_FO_COLS = ("instrument", "symbol", "expiry", "strike", "option_type", *_OHLC)
_NULLABLE_KEY_PARTS = ("strike", "option_type")  # futures carry no strike / option type


@dataclass(frozen=True)
class Contract:
    dataset: str
    columns: tuple[str, ...]
    key: tuple[str, ...]
    min_rows: int
    max_rows: int
    max_lag_sessions: int  # freshness SLA: the newest stored day may trail the last session by this many


def _c(name: str, columns: tuple[str, ...], lo: int, hi: int, lag: int = 1) -> tuple[str, Contract]:
    return name, Contract(name, columns, DATASETS[name].key, lo, hi, lag)


CONTRACTS: dict[str, Contract] = dict([
    _c("bhavcopy", ("symbol", "series", *_OHLC, "volume", "deliv_qty", "deliv_per"), 500, 20_000),
    _c("bhavcopy_legacy", ("symbol", "series", *_OHLC, "volume"), 100, 20_000),
    _c("delivery_mto", ("symbol", "series", "volume", "deliv_qty", "deliv_per"), 100, 20_000),
    _c("index_close", ("index_name", *_OHLC), 10, 500),
    _c("participant_oi", ("client_type",), 4, 10),
    _c("fo_ban", ("symbol",), 0, 500),  # an empty list is a normal day
    _c("fo_bhavcopy", _FO_COLS, 200, 500_000),
    _c("fo_bhavcopy_legacy", _FO_COLS, 100, 500_000),
])


def check(contract: Contract, frame: pd.DataFrame) -> list[str]:
    """Breaches of `contract` in one parsed trade day (empty list = the file may be stored)."""
    out: list[str] = []
    n = len(frame)
    if n < contract.min_rows or n > contract.max_rows:
        out.append(f"{n} rows outside the plausible range {contract.min_rows}..{contract.max_rows}")
    if n == 0:
        return out
    missing = [c for c in contract.columns if c not in frame.columns]
    out += [f"missing column {c}" for c in missing]
    if missing:
        return out
    for col in contract.key:
        if col in _NULLABLE_KEY_PARTS:
            continue
        nulls = int(frame[col].isna().sum())
        if nulls:
            out.append(f"{nulls} null value(s) in key column {col}")
    key_frame = frame[list(contract.key)].copy()
    for col in _NULLABLE_KEY_PARTS:
        if col in key_frame.columns:
            key_frame[col] = key_frame[col].fillna(-1) if col == "strike" else key_frame[col].fillna("")
    dups = int(key_frame.duplicated().sum())
    if dups:
        out.append(f"{dups} duplicate key row(s) on {', '.join(contract.key)}")
    return out


def is_stale(contract: Contract, *, lag_sessions: int) -> bool:
    return lag_sessions > contract.max_lag_sessions
