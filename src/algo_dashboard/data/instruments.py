"""Instrument master: security IDs, lot sizes, freeze quantities.

Source of truth: Dhan's instrument list (CSV per exchange segment) —
`GET /instrument/{exchange_segment}`. Cached locally after first download.
Never hardcode security IDs for F&O contracts (they change every expiry).
"""

from __future__ import annotations

import io
from pathlib import Path

import pandas as pd
import requests

from ..types import Instrument, Segment

INSTRUMENT_URL = "https://api.dhan.co/v2/instrument/{segment}"

# Well-known index security IDs published by Dhan (IDX_I segment).
# Verify against the instrument master before live use.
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

    def find(self, trading_symbol: str, segment: str = "NSE_FNO") -> Instrument | None:
        frame = self._load(segment)
        col = "trading_symbol" if "trading_symbol" in frame.columns else "tradingsymbol"
        mask = frame[col].astype(str).str.upper() == trading_symbol.upper()
        rows = frame[mask]
        if rows.empty:
            return None
        row = rows.iloc[-1]
        return Instrument(
            security_id=str(row.get("security_id") or row.get("securityid")),
            symbol=str(row[col]),
            segment=Segment(segment),
            instrument_type=str(row.get("instrument", "EQUITY")).upper(),
            lot_size=int(row.get("lot_size", 1) or 1),
            margin_pct=0.12 if "FNO" in segment else 1.0,
            tick_size=float(row.get("tick_size", 0.05) or 0.05),
        )

    def index(self, name: str) -> Instrument:
        try:
            return INDEX_SEEDS[name.upper()]
        except KeyError:
            raise KeyError(f"{name} not in INDEX_SEEDS; add it or load from the master") from None

    def lot_size(self, trading_symbol: str, segment: str = "NSE_FNO") -> int:
        inst = self.find(trading_symbol, segment)
        return inst.lot_size if inst else 1
