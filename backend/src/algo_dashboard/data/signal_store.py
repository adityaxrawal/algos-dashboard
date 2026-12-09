"""Versioned, point-in-time signal store (QS-DATA-08).

A signal is computed once and re-used by research and strategies. Rows are ``date, symbol, value, available_at``:
``available_at`` (UTC) is the earliest moment the value could have been known, and ``read(as_of=...)`` hides
everything later. Values live in ``<root>/signals/<signal_id>/v<version>.parquet``; the registry (code hash,
parameters, row count) is the ``signal_versions`` table.

A version is immutable in meaning: a different code hash or parameter set needs a new version number, and a
re-computation that changes an existing value is refused. Appending new dates under the same version is allowed.
Generic: nothing here knows any particular signal or strategy.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..clock import IST, UTC, Clock, RealClock, utc_iso
from ..config import ensure_within
from ..db import Database
from .store import _atomic_write_parquet, _file_lock

_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
COLUMNS = ["date", "symbol", "value", "available_at"]
KEY = ["date", "symbol"]


class SignalStore:
    def __init__(self, root: str | Path, db: Database, *, clock: Clock | None = None) -> None:
        self.root = Path(root)
        self.db = db
        self.clock = clock or RealClock()

    def _path(self, signal_id: str, version: int) -> Path:
        if not _ID.match(signal_id or ""):
            raise ValueError(f"signal id must be lowercase letters, digits, '-' or '_', got {signal_id!r}")
        if not isinstance(version, int) or version < 1:
            raise ValueError("signal version must be a positive integer")
        return ensure_within(self.root / "signals" / signal_id / f"v{version}.parquet", self.root)

    def write(
        self,
        signal_id: str,
        version: int,
        frame: pd.DataFrame,
        *,
        code_hash: str,
        params: dict,
        description: str,
    ) -> int:
        path = self._path(signal_id, version)
        new = _validate(frame)
        params_json = json.dumps(params, sort_keys=True, default=str)
        meta = self._meta(signal_id, version)
        if meta and (meta["code_hash"] != code_hash or meta["params_json"] != params_json):
            raise ValueError(
                f"{signal_id} v{version} was stored with different code or parameters; write a new version instead"
            )
        with _file_lock(path.with_suffix(".parquet.lock")):
            if path.exists():
                old = pd.read_parquet(path)
                both = old.merge(new, on=KEY, suffixes=("_old", "_new"))
                changed = ~np.isclose(both["value_old"], both["value_new"], rtol=0, atol=1e-12, equal_nan=True)
                if changed.any():
                    raise ValueError(
                        f"{int(changed.sum())} recomputed values differ from the stored {signal_id} v{version}; "
                        "the computation is not deterministic or changed — write a new version"
                    )
                keys = pd.MultiIndex.from_frame(new[KEY])
                keep = old[~pd.MultiIndex.from_frame(old[KEY]).isin(keys)]
                merged = pd.concat([keep, new], ignore_index=True) if not keep.empty else new
            else:
                merged = new
            merged = merged.sort_values(KEY).reset_index(drop=True)
            path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_parquet(merged, path)
        now = utc_iso(self.clock.now_utc())
        with self.db.transaction() as conn:
            conn.execute(
                """INSERT INTO signal_versions (signal_id, version, code_hash, params_json, description, rows,
                       first_date, last_date, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(signal_id, version) DO UPDATE SET rows=excluded.rows, first_date=excluded.first_date,
                     last_date=excluded.last_date, description=excluded.description, updated_at=excluded.updated_at""",
                (
                    signal_id,
                    version,
                    code_hash,
                    params_json,
                    description,
                    len(merged),
                    merged["date"].min().date().isoformat(),
                    merged["date"].max().date().isoformat(),
                    now,
                    now,
                ),
            )
        return len(merged)

    def read(
        self,
        signal_id: str,
        version: int,
        *,
        start: str | None = None,
        end: str | None = None,
        as_of: datetime | None = None,
        symbols: list[str] | None = None,
    ) -> pd.DataFrame:
        path = self._path(signal_id, version)
        if not path.exists():
            raise KeyError(f"no stored values for {signal_id} v{version}")
        with _file_lock(path.with_suffix(".parquet.lock")):
            df = pd.read_parquet(path)
        if start:
            df = df[df["date"] >= pd.Timestamp(start)]
        if end:
            df = df[df["date"] <= pd.Timestamp(end)]
        if as_of is not None:
            df = df[df["available_at"] <= pd.Timestamp(as_of).tz_convert(UTC)]
        if symbols is not None:
            df = df[df["symbol"].isin(symbols)]
        return df.reset_index(drop=True)

    def _meta(self, signal_id: str, version: int):
        with self.db.connection() as conn:
            return conn.execute(
                "SELECT * FROM signal_versions WHERE signal_id = ? AND version = ?", (signal_id, version)
            ).fetchone()

    def versions(self, signal_id: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM signal_versions", ()
        if signal_id is not None:
            sql, args = sql + " WHERE signal_id = ?", (signal_id,)
        with self.db.connection() as conn:
            rows = conn.execute(sql + " ORDER BY signal_id, version", args).fetchall()
        return [dict(r) for r in rows]


def _validate(frame: pd.DataFrame) -> pd.DataFrame:
    missing = set(COLUMNS) - set(frame.columns)
    if missing:
        raise ValueError(f"signal frame needs columns {COLUMNS}; missing {sorted(missing)}")
    df = frame[COLUMNS].copy()
    df["date"] = pd.to_datetime(df["date"]).dt.tz_localize(None).dt.normalize()
    df["symbol"] = df["symbol"].astype(str)
    df["value"] = pd.to_numeric(df["value"], errors="raise").astype(float)
    df["available_at"] = pd.to_datetime(df["available_at"])
    if df["available_at"].dt.tz is None:
        raise ValueError("available_at must be timezone-aware (UTC)")
    df["available_at"] = df["available_at"].dt.tz_convert(UTC)
    if df[KEY].isna().any().any() or df["available_at"].isna().any():
        raise ValueError("date, symbol and available_at must not be empty")
    if df.duplicated(KEY).any():
        raise ValueError(f"{int(df.duplicated(KEY).sum())} duplicate (date, symbol) rows")
    day_start = df["date"].dt.tz_localize(IST).dt.tz_convert(UTC)
    early = df["available_at"] < day_start
    if early.any():
        raise ValueError(f"{int(early.sum())} values marked available before the start of their own date (IST)")
    return df
