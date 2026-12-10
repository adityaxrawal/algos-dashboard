"""M32.3 — the raw layer: every Dhan bar response is written here *before* anything else, as an immutable file.

`data/raw/dhan/bars_<tf>/fetch_date=<IST date>/part-<run>-<n>.parquet` holds the rows as Dhan sent them (symbol,
security id, UTC timestamp, OHLCV, OI, `fetched_at`, `request_id`). A file is created once (exclusive link, read-only)
and never rewritten; `manifest.jsonl` next to the dated folders has one line per file (sha256, rows, symbol). Curated
series (`data/<tf>/<SYM>.parquet`) are a product of these files (M32.5), so a crash between fetch and curated write
loses nothing: the curated file is rebuilt from raw."""

from __future__ import annotations

import fcntl
import hashlib
import itertools
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from ..clock import IST, RealClock, normalise_ts, utc_iso
from .layout import DataLayout
from .quality import ensure_utc_index

RUN_ID = uuid.uuid4().hex[:8]  # one per process: file names never collide across processes
_COUNTER = itertools.count(1)
BAR_COLUMNS = ["open", "high", "low", "close", "volume", "oi"]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class RawStore:
    def __init__(self, root: str | Path | DataLayout, source: str = "dhan") -> None:
        self.layout = root if isinstance(root, DataLayout) else DataLayout(root)
        self.source = source

    def dataset_dir(self, timeframe: str) -> Path:
        return self.layout.raw(self.source, f"bars_{timeframe}")

    def manifest_path(self, timeframe: str) -> Path:
        return self.dataset_dir(timeframe) / "manifest.jsonl"

    def write_bars(self, timeframe: str, symbol: str, frame: pd.DataFrame, *, security_id: str = "",
                   request_id: str = "", fetched_at: datetime | None = None, kind: str = "increment") -> Path | None:
        """One immutable file for one response; returns its path (None for an empty response). `kind` = `rebase` for
        a full-history fetch that replaces the series (Dhan re-adjusts its whole history), else `increment`."""
        if kind not in ("increment", "rebase"):
            raise ValueError(f"kind must be increment or rebase, got {kind!r}")
        if frame is None or len(frame.index) == 0:
            return None
        at = (fetched_at or RealClock().now_utc()).astimezone(timezone.utc)
        utc = ensure_utc_index(frame)
        rows = pd.DataFrame({"symbol": symbol, "security_id": str(security_id), "ts": pd.DatetimeIndex(utc.index)})
        for c in BAR_COLUMNS:
            rows[c] = utc[c].to_numpy() if c in utc.columns else None
        rows["fetched_at"] = utc_iso(at)
        rows["request_id"] = request_id or uuid.uuid4().hex[:12]
        rows["kind"] = kind
        ist_day = at.astimezone(IST).date()
        folder = self.dataset_dir(timeframe) / f"fetch_date={ist_day.isoformat()}"
        folder.mkdir(parents=True, exist_ok=True)
        while True:
            final = folder / f"part-{RUN_ID}-{next(_COUNTER):06d}.parquet"
            if not final.exists():
                break
        tmp = folder / f".{final.name}.tmp"
        rows.to_parquet(tmp, index=False)
        try:
            os.link(tmp, final)  # fails if the name exists: a raw file is never replaced
        finally:
            tmp.unlink(missing_ok=True)
        os.chmod(final, 0o444)
        entry = {"file": final.relative_to(self.dataset_dir(timeframe)).as_posix(), "sha256": _sha256(final),
                 "rows": len(rows), "symbol": symbol, "security_id": str(security_id), "fetched_at": utc_iso(at), "kind": kind,
                 "request_id": str(rows["request_id"].iloc[0])}
        if os.environ.get("ALGOD_RUN_ID", "").isdigit():  # P6-2: lineage to the data_runs row of the command that fetched it
            entry["data_run"] = int(os.environ["ALGOD_RUN_ID"])
        self._append_manifest(timeframe, entry)
        return final

    def _append_manifest(self, timeframe: str, entry: dict[str, Any]) -> None:
        path = self.manifest_path(timeframe)
        with path.open("a", encoding="utf-8") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def manifest(self, timeframe: str) -> list[dict[str, Any]]:
        path = self.manifest_path(timeframe)
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def read_bars(self, timeframe: str, symbol: str, *, as_of: str | None = None,
                  aliases: tuple[str, ...] | list[str] = ()) -> pd.DataFrame:
        """Every raw row of `symbol` (and of its earlier names, M32.24) fetched no later than `as_of` (ISO UTC), in
        fetch order."""
        # M32.9: files written before the one timestamp format carry `+00:00` text; normalise before comparing as text
        cutoff = normalise_ts(as_of) if as_of is not None else None
        names = {symbol, *aliases}
        parts = [e for e in self.manifest(timeframe)
                 if e["symbol"] in names and (cutoff is None or normalise_ts(e["fetched_at"]) <= cutoff)]
        frames = [pd.read_parquet(self.dataset_dir(timeframe) / e["file"]) for e in parts]
        if not frames:
            return pd.DataFrame(columns=["symbol", "security_id", "ts", *BAR_COLUMNS, "fetched_at", "request_id"])
        out = pd.concat(frames, ignore_index=True)
        out["fetched_at"] = out["fetched_at"].map(normalise_ts)
        return out.sort_values(["fetched_at", "ts"], kind="stable").reset_index(drop=True)

    def verify(self, timeframe: str) -> list[str]:
        """Files whose bytes no longer match their manifest hash (should always be empty)."""
        return [e["file"] for e in self.manifest(timeframe) if _sha256(self.dataset_dir(timeframe) / e["file"]) != e["sha256"]]
