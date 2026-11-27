"""Instrument master: security IDs, lot sizes, freeze quantities.

Source of truth: Dhan's instrument list (CSV per exchange segment) —
`GET /instrument/{exchange_segment}`. Cached locally after first download.
Never hardcode security IDs for F&O contracts (they change every expiry).
"""

from __future__ import annotations

import io
from datetime import date
from pathlib import Path

import pandas as pd
import requests

from ..types import Instrument, Segment

INSTRUMENT_URL = "https://api.dhan.co/v2/instrument/{segment}"

# Well-known spot index security IDs published by Dhan (IDX_I segment, data-only).
# Spot indices are NOT tradable; live orders require an NSE_FNO contract ID.
INDEX_SEEDS = {
    "NIFTY": Instrument("13", "NIFTY", Segment.IDX_I, "INDEX", lot_size=75, margin_pct=0.12),
    "BANKNIFTY": Instrument("25", "BANKNIFTY", Segment.IDX_I, "INDEX", lot_size=35, margin_pct=0.12),
}


class InstrumentMaster:
    def __init__(self, cache_dir: str | Path = "data/instruments") -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._frames: dict[str, pd.DataFrame] = {}

    def refresh(self, segment: str, access_token: str, client_id: str) -> pd.DataFrame:
        """Download the instrument CSV for a segment and cache it locally."""
        url = INSTRUMENT_URL.format(segment=segment)
        resp = requests.get(url, headers={"access-token": access_token, "client-id": client_id}, timeout=60)
        resp.raise_for_status()
        frame = pd.read_csv(io.StringIO(resp.text))
        frame.columns = [c.strip().lower().replace(" ", "_") for c in frame.columns]
        frame.to_csv(self.cache_dir / f"{segment}.csv", index=False)
        self._frames[segment] = frame
        return frame

    def _load(self, segment: str) -> pd.DataFrame:
        if segment in self._frames:
            return self._frames[segment]
        path = self.cache_dir / f"{segment}.csv"
        if not path.exists():
            raise FileNotFoundError(
                f"No cached instrument list for {segment}. Run: "
                f"InstrumentMaster().refresh('{segment}', token, client_id)"
            )
        frame = pd.read_csv(path)
        self._frames[segment] = frame
        return frame

    def find(
        self,
        trading_symbol: str,
        segment: str = "NSE_FNO",
        instrument_type: str | None = None,
        as_of: date | None = None,
    ) -> Instrument | None:
        """Resolve an instrument from the cached CSV.

        Supports exact `trading_symbol` matches and, for F&O contracts when
        an underlying symbol (e.g. ``NIFTY`` with ``instrument_type="FUTIDX"``)
        is supplied, selects the nearest non-expired contract on or after `as_of`.
        """
        frame = self._load(segment)
        sym_col = _first_col(frame, ("trading_symbol", "tradingsymbol", "sem_trading_symbol", "sem_custom_symbol"))
        if sym_col is None:
            return None

        target = trading_symbol.upper()
        inst_col = _first_col(frame, ("instrument", "sem_instrument_name", "instrument_type"))
        exp_col = _first_col(frame, ("expiry_date", "sem_expiry_date", "expiry"))

        rows = frame[frame[sym_col].astype(str).str.upper() == target]
        if rows.empty and segment == "NSE_FNO":
            und_col = _first_col(frame, ("underlying_symbol", "sem_underlying_symbol", "underlying"))
            if und_col is not None:
                mask = frame[und_col].astype(str).str.upper() == target
            else:
                # Fallback: match leading symbol token (e.g. "NIFTY-..." or "NIFTY ...")
                mask = frame[sym_col].astype(str).str.upper().str.match(rf"^{target}(?:[-_\s]|$)")
            if instrument_type and inst_col is not None:
                mask = mask & (frame[inst_col].astype(str).str.upper() == instrument_type.upper())
            rows = frame[mask]

        if rows.empty:
            return None

        row = _pick_nearest_contract(rows, exp_col, as_of or date.today())
        sec_col = _first_col(frame, ("security_id", "securityid", "sem_smst_security_id"))
        lot_col = _first_col(frame, ("lot_size", "sem_lot_units"))
        tick_col = _first_col(frame, ("tick_size", "sem_tick_size"))
        sec_val = str(row[sec_col]) if sec_col else ""
        inst_val = str(row[inst_col]).upper() if inst_col else (instrument_type or "EQUITY").upper()
        lot_val = int(float(row[lot_col])) if lot_col and pd.notna(row[lot_col]) and float(row[lot_col]) > 0 else 1
        tick_val = (
            float(row[tick_col]) if tick_col and pd.notna(row[tick_col]) and float(row[tick_col]) > 0 else 0.05
        )
        return Instrument(
            security_id=sec_val,
            symbol=str(row[sym_col]),
            segment=Segment(segment),
            instrument_type=inst_val,
            lot_size=lot_val,
            margin_pct=0.12 if "FNO" in segment else 1.0,
            tick_size=tick_val,
        )

    def index(self, name: str) -> Instrument:
        try:
            return INDEX_SEEDS[name.upper()]
        except KeyError:
            raise KeyError(f"{name} not in INDEX_SEEDS; add it or load from the master") from None

    def lot_size(self, trading_symbol: str, segment: str = "NSE_FNO") -> int:
        inst = self.find(trading_symbol, segment)
        return inst.lot_size if inst else 1


def _first_col(frame: pd.DataFrame, candidates: tuple[str, ...]) -> str | None:
    for col in candidates:
        if col in frame.columns:
            return col
    return None


def _pick_nearest_contract(rows: pd.DataFrame, exp_col: str | None, as_of: date) -> pd.Series:
    if exp_col is None or len(rows) == 1:
        return rows.iloc[-1]
    parsed = pd.to_datetime(rows[exp_col], errors="coerce").dt.date
    valid = rows[parsed.notna() & (parsed >= as_of)]
    if not valid.empty:
        nearest_idx = parsed.loc[valid.index].idxmin()
        return rows.loc[nearest_idx]
    return rows.iloc[-1]
