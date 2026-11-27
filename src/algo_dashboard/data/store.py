"""Local parquet-backed OHLCV store.

Everything the backtester reads comes from here: either fetched from Dhan and
persisted, or imported from a vendor CSV. The store is the single source of
truth so results are reproducible.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from ..config import ensure_within, validate_safe_name

COLUMNS = ["open", "high", "low", "close", "volume", "oi"]


class BarStore:
    def __init__(self, root: str | Path = "data") -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, symbol: str, timeframe: str) -> Path:
        validate_safe_name(symbol, "symbol")
        validate_safe_name(timeframe, "timeframe")
        path = self.root / timeframe / f"{symbol}.parquet"
        return ensure_within(path, self.root)

    def save(self, symbol: str, frame: pd.DataFrame, timeframe: str = "daily") -> Path:
        frame = frame.copy()
        frame.index.name = "timestamp"
        path = self._path(symbol, timeframe)
        path.parent.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(path)
        return path

    def load(self, symbol: str, timeframe: str = "daily") -> pd.DataFrame | None:
        path = self._path(symbol, timeframe)
        if not path.exists():
            return None
        frame = pd.read_parquet(path)
        frame.index = pd.to_datetime(frame.index)
        from .quality import ensure_ist_index, validate_ohlcv

        return ensure_ist_index(validate_ohlcv(frame))

    def append(self, symbol: str, new_bars: pd.DataFrame, timeframe: str = "1m") -> pd.DataFrame:
        """Merge new bars into existing history (idempotent on timestamp)."""
        existing = self.load(symbol, timeframe)
        if existing is None or existing.empty:
            merged = new_bars
        else:
            merged = (
                pd.concat([existing, new_bars])
                .sort_index()
                .loc[lambda f: ~f.index.duplicated(keep="last")]
            )
        self.save(symbol, merged, timeframe)
        return merged

    def symbols(self, timeframe: str = "daily") -> list[str]:
        folder = self.root / timeframe
        if not folder.exists():
            return []
        return sorted(p.stem for p in folder.glob("*.parquet"))

    def load_many(
        self, symbols: list[str], timeframe: str = "daily", from_: str | None = None, to: str | None = None
    ) -> dict[str, pd.DataFrame]:
        out: dict[str, pd.DataFrame] = {}
        for sym in symbols:
            frame = self.load(sym, timeframe)
            if frame is None:
                continue
            if from_:
                frame = frame.loc[from_:]
            if to:
                frame = frame.loc[:to]
            if not frame.empty:
                out[sym] = frame
        return out

    def import_csv(self, symbol: str, csv_path: str | Path, timeframe: str = "daily") -> pd.DataFrame:
        """Import a vendor CSV. Expects timestamp/date, open, high, low, close, volume columns."""
        frame = pd.read_csv(csv_path)
        lower = {c.lower(): c for c in frame.columns}
        time_col = lower.get("timestamp") or lower.get("date") or lower.get("datetime")
        if time_col is None:
            raise ValueError("CSV needs a timestamp/date/datetime column")
        frame[time_col] = pd.to_datetime(frame[time_col])
        frame = frame.set_index(time_col).sort_index()
        rename = {}
        for col in ("open", "high", "low", "close", "volume", "oi"):
            for candidate in (col, col.capitalize(), col.upper()):
                if candidate in frame.columns:
                    rename[candidate] = col
                    break
        frame = frame.rename(columns=rename)[[c for c in COLUMNS if c in rename.values() or c in frame.columns]]
        from .quality import ensure_ist_index, validate_ohlcv

        frame = ensure_ist_index(validate_ohlcv(frame))
        self.save(symbol, frame, timeframe)
        return frame
