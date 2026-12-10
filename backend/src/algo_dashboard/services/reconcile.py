"""Fix plan P6-3: scheduled reconciliation of Dhan's daily closes against NSE's official ones. Read-only.

Index options settle on NSE's official index close, so NIFTY and BANKNIFTY are compared exactly (the existing
`index-close-check` rule); a deterministic sample of equities is compared with the bhavcopy `EQ` close within a relative
tolerance (a split or bonus inside the window shows up here, which is the point: `nse-prices` repairs it)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

from ..data.index_close_check import compare_index_close
from ..data.nse_archives import NSEArchive
from ..data.store import BarStore

INDEX_NAMES: dict[str, tuple[str, ...]] = {
    "NIFTY": ("Nifty 50", "CNX Nifty", "S&P CNX Nifty"),
    "BANKNIFTY": ("Nifty Bank", "CNX Bank", "Bank Nifty"),
}
EQUITY_TOLERANCE = 0.01  # relative
SAMPLE = 25


def _equity(store: BarStore, archive: NSEArchive, start: date, end: date, sample: int, tol: float) -> dict[str, Any]:
    rows = archive.load("bhavcopy", start, end)
    if rows.empty:
        return {"symbols": [], "compared": 0, "mismatches": []}
    rows = rows[rows["series"] == "EQ"]
    nse: dict[str, dict[str, float]] = {}
    for d, sym, close in zip(rows["trade_date"], rows["symbol"], rows["close"], strict=True):
        nse.setdefault(sym, {})[d.date().isoformat()] = float(close)
    symbols = [s for s in store.symbols("daily") if s in nse and s not in INDEX_NAMES][:sample]
    compared, mismatches = 0, []
    for sym in symbols:
        frame = store.load(sym, "daily")
        if frame is None:
            continue
        for ts, close in frame["close"].items():
            day = ts.date().isoformat()
            if day in nse[sym] and start <= ts.date() <= end:
                compared += 1
                ref = nse[sym][day]
                if ref and abs(float(close) - ref) / abs(ref) > tol:
                    mismatches.append({"symbol": sym, "date": day, "dhan": float(close), "nse": ref,
                                       "rel_diff": round((float(close) - ref) / ref, 4)})
    return {"symbols": symbols, "compared": compared, "mismatches": mismatches}


def run(data_dir: str | Path, archive: NSEArchive, today: date, *, window_days: int = 30, sample: int = SAMPLE,
        equity_tolerance: float = EQUITY_TOLERANCE) -> dict[str, Any]:
    start = today - timedelta(days=window_days)
    store = BarStore(data_dir)
    index = {sym: compare_index_close(store, archive, sym, names, start, today) for sym, names in INDEX_NAMES.items()}
    equity = _equity(store, archive, start, today, sample, equity_tolerance)
    return {
        "as_of": today.isoformat(), "from": start.isoformat(), "to": today.isoformat(),
        "index": index, "equity": equity,
        "index_mismatches": sum(len(r["mismatches"]) for r in index.values()),
        "equity_mismatches": len(equity["mismatches"]),
        "compared": sum(r["compared"] for r in index.values()) + equity["compared"],
    }
