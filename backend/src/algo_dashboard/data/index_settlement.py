"""QS-DATA-07 — NSE's official closing index values, the final settlement price of index F&O.

Index options and futures are cash-settled against the official closing value of the index on expiry day, which comes
from NSE's ``index_close`` archive (``ind_close_all_DDMMYYYY.csv``, M17). Index names in that file changed over time
(Nifty 50 was "CNX Nifty" until Nov 2015 and "S&P CNX Nifty" before Feb 2013), so every name is listed. An underlying
missing from this map has no official close: the engine then settles on Dhan's spot and counts it.
"""

from __future__ import annotations

from datetime import date

from .nse_archives import NSEArchive

# F&O underlying symbol -> its names in the index_close archive (checked against the stored archive 2026-12-05)
INDEX_CLOSE_NAMES: dict[str, tuple[str, ...]] = {
    "NIFTY": ("Nifty 50", "CNX Nifty", "S&P CNX Nifty"),
    "BANKNIFTY": ("Nifty Bank", "CNX Bank"),
    "FINNIFTY": ("Nifty Financial Services", "CNX Finance"),
    "MIDCPNIFTY": ("Nifty Midcap Select",),
    "NIFTYNXT50": ("Nifty Next 50", "CNX Nifty Junior"),
}


def official_closes(archive: NSEArchive, underlyings: list[str], start: date, end: date) -> dict[str, dict[date, float]]:
    """{underlying: {trade date: official close}} for the mapped underlyings in [start, end]; others are omitted."""
    wanted = {u.upper(): {n.lower() for n in INDEX_CLOSE_NAMES[u.upper()]} for u in underlyings if u.upper() in INDEX_CLOSE_NAMES}
    if not wanted:
        return {}
    rows = archive.load("index_close", start, end)
    out: dict[str, dict[date, float]] = {u: {} for u in wanted}
    if rows.empty:
        return out
    names = rows["index_name"].str.lower()
    for u, aliases in wanted.items():
        part = rows[names.isin(aliases)]
        for ts, close in zip(part["trade_date"], part["close"], strict=True):
            out[u][ts.date()] = float(close)  # NSE's 2 duplicate index_close keys are other indices (status 7e)
    return out
