"""M32.5 — curated bars are built from raw; nothing repairs a curated file in place any more.

A curated series = its base (the latest `rebase` fetch, or — when Dhan was never fetched in full since M32.3 — the
M32.4 legacy snapshot) + every later `increment` fetch (a later `fetched_at` wins per timestamp) + the deterministic
NSE repair (`nse_prices.repair_dhan`) against the stored repair reference. The build is a pure function of raw files,
so it runs twice to the same bytes, and `as_of=T` rebuilds the series as it stood at T from rows fetched by then.
Raw files are only read."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..clock import utc_iso
from .layout import DataLayout
from .nse_prices import repair_dhan
from .raw_store import BAR_COLUMNS, RawStore

REPAIR_SOURCE = "nse"
REPAIR_DATASET = "repair_ref"


def _legacy(lay: DataLayout, symbol: str, tf: str, as_of: str | None) -> pd.DataFrame | None:
    folder = lay.raw("legacy", f"bars_{tf}")
    path = folder / f"{symbol}.parquet"
    if not path.exists():
        return None
    if as_of is not None:
        man = folder / "manifest.jsonl"
        lines = [json.loads(x) for x in man.read_text(encoding="utf-8").splitlines() if x.strip()] if man.exists() else []
        copied = [x["copied_at"] for x in lines if x.get("symbol") == symbol]
        if not copied or min(copied) > as_of:
            return None
    frame = pd.read_parquet(path)
    frame.index = pd.DatetimeIndex(pd.to_datetime(frame.index, utc=True))
    return frame


def _from_rows(rows: pd.DataFrame) -> pd.DataFrame:
    """Raw rows (in fetch order) → one row per timestamp, the latest fetch winning."""
    rows = rows.drop_duplicates("ts", keep="last").sort_values("ts")
    out = pd.DataFrame({c: rows[c].to_numpy() for c in BAR_COLUMNS if c in rows.columns and rows[c].notna().any()},
                       index=pd.DatetimeIndex(pd.to_datetime(rows["ts"], utc=True), name="timestamp"))
    out["source"] = "dhan"
    out["fetched_at"] = rows["fetched_at"].to_numpy()
    out["adjusted"] = False
    return out


TICK = 0.05        # NSE equity tick
REL_TOL = 1e-4     # 0.01 %
_PRICES = ("open", "high", "low", "close")


def classify_overlap(old: pd.DataFrame, new: pd.DataFrame, *, tick: float = TICK, rel_tol: float = REL_TOL
                     ) -> dict[str, Any]:
    """M32.14: compare the bars both frames hold. `match` (within 1 tick / 0.01 %), `adjustment` (every price off by
    one common ratio != 1: a split, bonus or Dhan re-adjusting its history -> rebase), `revision` (any other
    difference -> the later fetch replaces it) or `none` (no common bar)."""
    o = old.copy()
    n = new.copy()
    o.index = pd.DatetimeIndex(pd.to_datetime(o.index, utc=True))
    n.index = pd.DatetimeIndex(pd.to_datetime(n.index, utc=True))
    common = o.index.intersection(n.index)
    if not len(common):
        return {"kind": "none", "bars": 0}
    po = o.loc[common, list(_PRICES)].astype(float).to_numpy()
    pn = n.loc[common, list(_PRICES)].astype(float).to_numpy()

    def within(a, b):
        return bool((abs(a - b) <= np.maximum(tick, rel_tol * abs(b))).all())

    vol_same = "volume" not in o.columns or "volume" not in n.columns or \
        bool((o.loc[common, "volume"].astype(float).to_numpy() == n.loc[common, "volume"].astype(float).to_numpy()).all())
    if within(pn, po) and vol_same:
        return {"kind": "match", "bars": len(common)}
    ratio = float(np.median(pn / po))
    if abs(ratio - 1) > rel_tol and within(pn, ratio * po):
        return {"kind": "adjustment", "bars": len(common), "ratio": ratio}
    return {"kind": "revision", "bars": len(common)}


def save_repair_ref(data_dir: str | Path, symbol: str, ref: pd.DataFrame) -> Path:
    """The NSE unadjusted daily rows a repair is made against, stored content-addressed (an identical reference is one
    file); the manifest line's time lets `as_of` builds pick the reference they had."""
    lay = DataLayout(data_dir)
    folder = lay.raw(REPAIR_SOURCE, REPAIR_DATASET)
    folder.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    ref.to_parquet(buf)
    data = buf.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    path = folder / f"{symbol}-{digest[:16]}.parquet"
    if not path.exists():
        tmp = folder / f".{path.name}.tmp"
        tmp.write_bytes(data)
        tmp.replace(path)
        path.chmod(0o444)
    with (folder / "manifest.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"symbol": symbol, "file": path.name, "sha256": digest,
                             "saved_at": utc_iso()}, sort_keys=True) + "\n")
    return path


def load_repair_ref(data_dir: str | Path, symbol: str, as_of: str | None = None) -> pd.DataFrame | None:
    folder = DataLayout(data_dir).raw(REPAIR_SOURCE, REPAIR_DATASET)
    man = folder / "manifest.jsonl"
    if not man.exists():
        return None
    lines = [json.loads(x) for x in man.read_text(encoding="utf-8").splitlines() if x.strip()]
    picks = [x for x in lines if x["symbol"] == symbol and (as_of is None or x["saved_at"] <= as_of)]
    return pd.read_parquet(folder / picks[-1]["file"]) if picks else None


def build(data_dir: str | Path, symbol: str, tf: str = "daily", *, as_of: str | None = None
          ) -> tuple[pd.DataFrame | None, dict[str, Any]]:
    """The curated series of `symbol` from raw (None when there is nothing to build it from)."""
    from .renames import aliases

    lay = DataLayout(data_dir)
    earlier = aliases(data_dir, symbol)
    rows = RawStore(lay).read_bars(tf, symbol, as_of=as_of, aliases=earlier)
    rep: dict[str, Any] = {"symbol": symbol, "timeframe": tf, "raw_rows": len(rows)}
    base: pd.DataFrame | None = None
    if len(rows) and "kind" in rows.columns and (rows["kind"] == "rebase").any():
        last = rows.loc[rows["kind"] == "rebase", "fetched_at"].max()
        rows = rows[rows["fetched_at"] >= last]
        rep["base"] = "rebase"
    else:
        base = next((b for b in (_legacy(lay, name, tf, as_of) for name in (symbol, *earlier)) if b is not None), None)
        rep["base"] = "legacy" if base is not None else None
    if base is None and not len(rows):
        return None, {**rep, "why": "no raw fetch and no legacy snapshot (run `algod data-freeze-legacy` first, M32.4)"}
    parts = [p for p in (base, _from_rows(rows) if len(rows) else None) if p is not None]
    frame = pd.concat(parts) if len(parts) > 1 else parts[0]
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    frame.index.name = "timestamp"
    if tf == "daily":
        ref = load_repair_ref(data_dir, symbol, as_of)
        if ref is not None:
            ist = frame.copy()
            ist.index = ist.index.tz_convert("Asia/Kolkata")
            fixed, rep["repair"] = repair_dhan(ist, ref, symbol)
            fixed.index = pd.DatetimeIndex(fixed.index).tz_convert("UTC")
            frame = fixed
    rep["bars"] = len(frame)
    return frame, rep


def rebuild(data_dir: str | Path, symbol: str, tf: str = "daily") -> dict[str, Any]:
    """Build and atomically replace the curated file (never writes raw)."""
    from .store import BarStore

    frame, rep = build(data_dir, symbol, tf)
    if frame is None:
        return {**rep, "written": False}
    path = BarStore(data_dir).save(symbol, frame, tf, raw=False)
    return {**rep, "written": True, "path": str(path)}
