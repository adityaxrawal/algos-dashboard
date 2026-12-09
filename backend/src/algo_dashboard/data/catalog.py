"""M32.6 — the series catalog (`bar_series`): one row per (Dhan security id, timeframe) describing the curated file.

`refresh` scans `data/<tf>/*.parquet`; a file whose size and mtime are unchanged is skipped (unless `full`), otherwise
its first/last bar, bar count, dominant source and content hash v2 are recorded, and `generation` goes up whenever the
content hash changed — the token M32.7's loader re-checks so a rewrite during a backtest load is noticed. A symbol is
mapped to its security id from Dhan's instrument list (NSE_EQ, series EQ then BE) or the index seeds; a series Dhan does
not list (an NSE-built delisted name) is keyed `NSE:<symbol>` with source `nse`."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pandas as pd

from ..clock import utc_iso
from .layout import DataLayout

TIMEFRAMES = ("daily", "1m", "5m", "15m", "25m", "60m")


def frame_hash_v2(frame: pd.DataFrame) -> str:
    """sha256 over `pd.util.hash_pandas_object` of every column and the index (hash v2: any O/H/L/C/V change shows)."""
    h = hashlib.sha256()
    h.update(",".join(map(str, frame.columns)).encode())
    if len(frame.index):
        h.update(pd.util.hash_pandas_object(frame, index=True).to_numpy().tobytes())
    return h.hexdigest()


def security_map(data_dir: str | Path) -> dict[str, tuple[str, str]]:
    """symbol -> (security id, segment)."""
    from .instruments import INDEX_SEEDS, REFERENCE_INDICES

    out = {sym: (inst.security_id, "IDX_I") for sym, inst in INDEX_SEEDS.items()}
    out.update({sym: (sid, "IDX_I") for sym, sid in REFERENCE_INDICES.items()})
    path = DataLayout(data_dir).instruments() / "NSE_EQ.csv"
    if path.exists():
        eq = pd.read_csv(path, dtype=str, low_memory=False)
        eq.columns = [c.strip().lower() for c in eq.columns]
        eq = eq[(eq["segment"] == "E") & eq["series"].isin(("EQ", "BE"))]
        eq = eq.assign(_r=eq["series"].map({"EQ": 0, "BE": 1})).sort_values("_r")
        for sym, sid in zip(eq["underlying_symbol"], eq["security_id"], strict=False):
            out.setdefault(str(sym), (str(sid), "NSE_EQ"))
    return out


def _describe(path: Path) -> dict[str, Any]:
    frame = pd.read_parquet(path)
    idx = pd.DatetimeIndex(pd.to_datetime(frame.index, utc=True))
    src = str(frame["source"].astype(str).mode().iloc[0]) if "source" in frame.columns and len(frame) else "dhan"
    return {"first_ts": utc_iso(idx.min()) if len(idx) else None, "last_ts": utc_iso(idx.max()) if len(idx) else None,
            "bars": len(frame), "source": "nse" if src == "nse" else "dhan", "content_hash": frame_hash_v2(frame)}


def refresh(db, data_dir: str | Path, *, timeframes: tuple[str, ...] = TIMEFRAMES, full: bool = False,
            symbols: set[str] | None = None) -> dict[str, Any]:
    lay = DataLayout(data_dir)
    ids = security_map(data_dir)
    now = utc_iso()
    rep = {"scanned": 0, "unchanged": 0, "updated": 0, "new": 0, "generation_bumps": 0, "renamed": 0}
    with db.transaction() as conn:
        for tf in timeframes:
            folder = lay.bars_dir(tf)
            if not folder.exists():
                continue
            for path in sorted(folder.glob("*.parquet")):
                sym = path.stem
                if symbols is not None and sym not in symbols:
                    continue
                rep["scanned"] += 1
                sid, seg = ids.get(sym, (f"NSE:{sym}", "NSE_EQ"))
                st = path.stat()
                row = conn.execute("SELECT * FROM bar_series WHERE security_id = ? AND tf = ?", (sid, tf)).fetchone()
                # the symbol now resolves to a real id: move its placeholder row (keeps the generation)
                if row is None and not sid.startswith("NSE:") and conn.execute(
                        "UPDATE bar_series SET security_id = ?, segment = ? WHERE security_id = ? AND tf = ?",
                        (sid, seg, f"NSE:{sym}", tf)).rowcount:
                    row = conn.execute("SELECT * FROM bar_series WHERE security_id = ? AND tf = ?", (sid, tf)).fetchone()
                if row is not None and not full and row["file_mtime_ns"] == st.st_mtime_ns and row["file_size"] == st.st_size \
                        and row["symbol"] == sym:
                    rep["unchanged"] += 1
                    continue
                d = _describe(path)
                if row is None:
                    rep["new"] += 1
                    conn.execute(
                        "INSERT INTO bar_series (security_id, symbol, segment, tf, source, first_ts, last_official_ts, bars, "
                        "generation, content_hash, file_mtime_ns, file_size, last_checked_at, state, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, 'ok', ?)",
                        (sid, sym, seg, tf, d["source"], d["first_ts"], d["last_ts"], d["bars"], d["content_hash"],
                         st.st_mtime_ns, st.st_size, now, now))
                    continue
                bump = 1 if row["content_hash"] != d["content_hash"] else 0
                rep["generation_bumps"] += bump
                rep["renamed"] += int(row["symbol"] != sym)
                rep["updated"] += 1
                conn.execute(
                    "UPDATE bar_series SET symbol = ?, segment = ?, source = ?, first_ts = ?, last_official_ts = ?, bars = ?, "
                    "generation = generation + ?, content_hash = ?, file_mtime_ns = ?, file_size = ?, last_checked_at = ?, "
                    "updated_at = ? WHERE security_id = ? AND tf = ?",
                    (sym, seg, d["source"], d["first_ts"], d["last_ts"], d["bars"], bump, d["content_hash"],
                     st.st_mtime_ns, st.st_size, now, now, sid, tf))
    return rep


def generation(db, symbol: str, tf: str) -> int | None:
    with db.connection() as conn:
        row = conn.execute("SELECT generation FROM bar_series WHERE symbol = ? AND tf = ?", (symbol, tf)).fetchone()
    return int(row["generation"]) if row else None
