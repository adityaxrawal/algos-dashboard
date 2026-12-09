"""Local parquet-backed OHLCV store with file locking, atomic writes, and UTC storage.

Everything the backtester reads comes from here: either fetched from Dhan and
persisted, or imported from a vendor CSV. Timestamps are persisted as UTC in
Parquet alongside provenance columns (`source`, `fetched_at`, `adjusted`), and
returned in tz-aware Asia/Kolkata for market/strategy logic.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import os
from collections.abc import Iterator
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from .quality import (
    QualityReport,
    analyze_frame_quality,
    ensure_ist_index,
    ensure_utc_index,
    sanitize_intraday_frame,
    validate_ohlcv,
)

COLUMNS = ["open", "high", "low", "close", "volume", "oi"]
META_COLUMNS = ["source", "fetched_at", "adjusted"]


@contextlib.contextmanager
def _file_lock(lock_path: Path) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _atomic_write_parquet(frame: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    try:
        frame.to_parquet(tmp_path)
        with tmp_path.open("rb") as fh:
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


atomic_write_parquet = _atomic_write_parquet  # for other caches (data/fno): a killed write never leaves a half file


class BarStore:
    def __init__(self, root: str | Path = "data") -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, symbol: str, timeframe: str) -> Path:
        from .layout import DataLayout  # M32.1: the one owner of data paths

        return DataLayout(self.root).bars(symbol, timeframe)

    def save(
        self,
        symbol: str,
        frame: pd.DataFrame,
        timeframe: str = "daily",
        *,
        source: str = "dhan",
        adjusted: bool = False,
        raw: bool = True,
        security_id: str = "",
    ) -> Path:
        path = self._path(symbol, timeframe)
        self._write_raw(symbol, frame, timeframe, source=source, raw=raw, security_id=security_id, kind="rebase")
        lock_path = path.with_suffix(".parquet.lock")
        cleaned = validate_ohlcv(sanitize_intraday_frame(frame, timeframe))
        utc_frame = ensure_utc_index(cleaned)
        utc_frame.index.name = "timestamp"
        if "source" not in utc_frame.columns:
            utc_frame["source"] = source
        if "fetched_at" not in utc_frame.columns:
            utc_frame["fetched_at"] = datetime.now(timezone.utc).isoformat()
        if "adjusted" not in utc_frame.columns:
            utc_frame["adjusted"] = bool(adjusted)
        with _file_lock(lock_path):
            _atomic_write_parquet(utc_frame, path)
        return path

    def _write_raw(self, symbol: str, frame: pd.DataFrame, timeframe: str, *, source: str, raw: bool,
                   security_id: str, kind: str = "increment") -> None:
        """M32.3: a Dhan response goes to the immutable raw layer before the curated file is touched. A repair of an
        existing series (`raw=False`, e.g. `nse-prices`) or a non-Dhan source writes no raw file."""
        if not raw or source != "dhan" or "source" in frame.columns:
            return
        from .raw_store import RawStore

        RawStore(self.root).write_bars(timeframe, symbol, frame, security_id=security_id, kind=kind)

    def load_raw(self, symbol: str, timeframe: str = "daily") -> pd.DataFrame | None:
        path = self._path(symbol, timeframe)
        if not path.exists():
            return None
        lock_path = path.with_suffix(".parquet.lock")
        with _file_lock(lock_path):
            frame = pd.read_parquet(path)
        frame.index = pd.to_datetime(frame.index)
        return ensure_ist_index(validate_ohlcv(frame))

    def load(self, symbol: str, timeframe: str = "daily") -> pd.DataFrame | None:
        frame = self.load_raw(symbol, timeframe)
        if frame is None:
            return None
        keep = [c for c in COLUMNS if c in frame.columns]
        return frame[keep] if keep else frame

    def append(
        self,
        symbol: str,
        new_bars: pd.DataFrame,
        timeframe: str = "1m",
        *,
        source: str = "dhan",
        adjusted: bool = False,
        raw: bool = True,
        security_id: str = "",
    ) -> pd.DataFrame:
        """Merge new bars into existing history (locked, atomic, idempotent on timestamp)."""
        path = self._path(symbol, timeframe)
        self._write_raw(symbol, new_bars, timeframe, source=source, raw=raw, security_id=security_id)
        lock_path = path.with_suffix(".parquet.lock")
        cleaned_new = ensure_utc_index(validate_ohlcv(sanitize_intraday_frame(new_bars, timeframe)))
        if "source" not in cleaned_new.columns:
            cleaned_new["source"] = source
        if "fetched_at" not in cleaned_new.columns:
            cleaned_new["fetched_at"] = datetime.now(timezone.utc).isoformat()
        if "adjusted" not in cleaned_new.columns:
            cleaned_new["adjusted"] = bool(adjusted)

        with _file_lock(lock_path):
            if path.exists():
                existing = ensure_utc_index(validate_ohlcv(pd.read_parquet(path)))
                merged = (
                    pd.concat([existing, cleaned_new])
                    .sort_index()
                    .loc[lambda f: ~f.index.duplicated(keep="last")]
                )
            else:
                merged = cleaned_new
            merged = ensure_utc_index(validate_ohlcv(sanitize_intraday_frame(merged, timeframe)))
            merged.index.name = "timestamp"
            _atomic_write_parquet(merged, path)

        keep = [c for c in COLUMNS if c in merged.columns]
        return ensure_ist_index(merged[keep] if keep else merged)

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

    def import_csv(
        self,
        symbol: str,
        csv_path: str | Path,
        timeframe: str = "daily",
        *,
        source: str = "vendor_csv",
        adjusted: bool = False,
    ) -> pd.DataFrame:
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
        frame = ensure_ist_index(validate_ohlcv(frame))
        self.save(symbol, frame, timeframe, source=source, adjusted=adjusted)
        return frame

    def data_version_hash(self, symbols: list[str], timeframe: str) -> str:
        """Compute deterministic content hash across stored parquet files for reproducibility."""
        h = hashlib.sha256()
        for sym in sorted(symbols):
            p = self._path(sym, timeframe)
            h.update(sym.encode("utf-8"))
            if not p.exists():
                h.update(b"MISSING")
                continue
            df = self.load(sym, timeframe)
            if df is None or df.empty:
                h.update(b"EMPTY")
                continue
            h.update(f"{len(df)}:{df.index[0].isoformat()}:{df.index[-1].isoformat()}:{float(df['close'].sum()):.6f}".encode())
        return h.hexdigest()[:16]

    def quality_report(
        self,
        symbols: list[str] | None = None,
        timeframe: str = "daily",
        *,
        as_of_date: date | None = None,
    ) -> list[QualityReport]:
        targets = symbols if symbols is not None else self.symbols(timeframe)
        return [
            analyze_frame_quality(
                self.load(sym, timeframe),
                symbol=sym,
                timeframe=timeframe,
                as_of_date=as_of_date,
            )
            for sym in targets
        ]
