"""QS-DATA-07 — does Dhan's daily index close equal NSE's official close?

Index options settle against NSE's official closing value, so an F&O backtest that settles on Dhan's close is only
right if the two agree. NSE's value comes from the ``index_close`` archive (``ind_close_all_DDMMYYYY.csv``).
"""

from __future__ import annotations

from datetime import date

from .nse_archives import NSEArchive
from .store import BarStore


def compare_index_close(
    bars: BarStore,
    archive: NSEArchive,
    symbol: str,
    index_name: str,
    start: date,
    end: date,
    *,
    tolerance: float = 0.005,
) -> dict:
    frame = bars.load(symbol, "daily")
    dhan: dict[str, float] = {}
    if frame is not None:
        for ts, close in frame["close"].items():
            d = ts.date()
            if start <= d <= end:
                dhan[d.isoformat()] = float(close)
    nse_rows = archive.load("index_close", start, end)
    nse: dict[str, float] = {}
    if not nse_rows.empty:
        rows = nse_rows[nse_rows["index_name"].str.lower() == index_name.lower()]
        nse = {ts.date().isoformat(): float(c) for ts, c in zip(rows["trade_date"], rows["close"], strict=True)}
    both = sorted(set(dhan) & set(nse))
    mismatches = [
        {"date": d, "dhan": dhan[d], "nse": nse[d], "diff": round(dhan[d] - nse[d], 4)}
        for d in both
        if abs(dhan[d] - nse[d]) > tolerance
    ]
    return {
        "symbol": symbol,
        "index_name": index_name,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "tolerance": tolerance,
        "compared": len(both),
        "mismatches": mismatches,
        "only_dhan": sorted(set(dhan) - set(nse)),
        "only_nse": sorted(set(nse) - set(dhan)),
    }
