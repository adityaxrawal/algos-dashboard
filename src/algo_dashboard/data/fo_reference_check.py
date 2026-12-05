"""M19 — check our F&O reference tables (expiry rules, lot sizes) against NSE's own F&O bhavcopies.

The expiry rules and lot sizes in ``FnoReference`` were seeded from memory and are editable; a backtest that trusts a
wrong expiry trades the wrong contract. NSE's F&O bhavcopy lists every live contract with its real expiry date (and,
from 2024-07-08, its lot size), so:

- one file per week (the week's first session) lists every weekly expiry, because each file shows the next several;
- the file of each expiry day carries NSE's settlement prices for that day's contracts;
- lot sizes come from the UDiFF ``NewBrdLotQty`` column (2024-07-08 on) and, before that, from the near-month index
  future: traded value / (contracts x close) is the lot within a fraction of a unit (the average trade price is not the
  close), so it is rounded to the nearest whole unit and reported as DERIVED, never as published.
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from .calendar import NSECalendar
from .nse_archives import FO_UDIFF_FROM, IngestResult, NSEArchive, fo_bhavcopy_dataset


def weekly_sample_dates(start: date, end: date, cal: NSECalendar | None = None) -> list[date]:
    """The first trading day of every Monday-to-Sunday week in [start, end]."""
    cal = cal or NSECalendar()
    out, monday = [], start - timedelta(days=start.weekday())
    while monday <= end:
        for i in range(7):
            d = monday + timedelta(days=i)
            if start <= d <= end and cal.is_trading_day(d):
                out.append(d)
                break
        monday += timedelta(days=7)
    return out


def fetch(archive: NSEArchive, days: list[date]) -> list[IngestResult]:
    return [archive.ingest(fo_bhavcopy_dataset(d), d) for d in days]


def load_index_fo(archive: NSEArchive, start: date, end: date) -> pd.DataFrame:
    """Parsed index-derivative rows of both F&O bhavcopy layouts for trade dates in [start, end]."""
    parts = []
    if start < FO_UDIFF_FROM:
        parts.append(archive.load("fo_bhavcopy_legacy", start, min(end, FO_UDIFF_FROM - timedelta(days=1))))
    if end >= FO_UDIFF_FROM:
        parts.append(archive.load("fo_bhavcopy", max(start, FO_UDIFF_FROM), end))
    parts = [p for p in parts if not p.empty]
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def actual_expiries(frame: pd.DataFrame, underlying: str, start: date, end: date, instrument: str = "OPTIDX") -> list[date]:
    """Every expiry date in [start, end] that NSE listed for `underlying`'s `instrument` contracts in the stored files."""
    if frame.empty:
        return []
    rows = frame[(frame["symbol"] == underlying.upper()) & (frame["instrument"] == instrument)]
    days = sorted({ts.date() for ts in rows["expiry"]})
    return [d for d in days if start <= d <= end]


def settled_expiries(frame: pd.DataFrame, underlying: str, instrument: str = "OPTIDX") -> list[date]:
    """Expiries that really happened: dates whose OWN file lists `underlying` contracts expiring that day. A file lists the
    next several expiries, and NSE moves them (holiday changes, the 2025 Thursday -> Tuesday switch), so a date that was
    only ever listed is not proof. Needs each candidate expiry day's file (`fetch` it first)."""
    if frame.empty:
        return []
    rows = frame[(frame["symbol"] == underlying.upper()) & (frame["instrument"] == instrument) & (frame["expiry"] == frame["trade_date"])]
    return sorted({ts.date() for ts in rows["trade_date"]})


def compare_expiries(actual: list[date], generated: list[date], covered_from: date, end: date) -> dict:
    """Rule-generated vs NSE-listed expiries over [covered_from, end] (dates before the first sample are not covered)."""
    a = {d for d in actual if covered_from <= d <= end}
    g = {d for d in generated if covered_from <= d <= end}
    return {"covered_from": covered_from.isoformat(), "end": end.isoformat(), "nse": len(a), "rules": len(g),
            "matched": len(a & g), "nse_only": sorted(d.isoformat() for d in a - g), "rules_only": sorted(d.isoformat() for d in g - a)}


def observed_lot_sizes(frame: pd.DataFrame, underlying: str) -> pd.DataFrame:
    """Lot size per trade date: published (UDiFF NewBrdLotQty, the most common value that day) or derived from the
    near-month future (legacy files). Columns: trade_date, lot_size, source ('nse-bhavcopy' | 'derived-legacy-futures')."""
    if frame.empty:
        return pd.DataFrame(columns=["trade_date", "lot_size", "source"])
    rows = frame[frame["symbol"] == underlying.upper()]
    out = []
    for day, part in rows.groupby("trade_date"):
        published = part["lot_size"].dropna()
        if not published.empty:
            out.append({"trade_date": day, "lot_size": int(published.mode().iloc[0]), "source": "nse-bhavcopy"})
            continue
        fut = part[(part["instrument"] == "FUTIDX") & (part["contracts"] > 0) & (part["close"] > 0)].sort_values("expiry")
        if fut.empty:
            continue
        near = fut.iloc[0]
        out.append({"trade_date": day, "lot_size": round(float(near["value_lakh"]) * 1e5 / (float(near["contracts"]) * float(near["close"]))),
                    "source": "derived-legacy-futures"})
    return pd.DataFrame(out).sort_values("trade_date").reset_index(drop=True)


def check_settled_lots(frame: pd.DataFrame, underlying: str, lot_on, tolerance: float = 0.03) -> dict:
    """Every settled contract's lot on its own expiry day against `lot_on(expiry) -> int | None` (the stored history, keyed
    by expiry). Published lot (UDiFF) must match exactly; legacy files only allow a derived lot (value / (contracts x close)
    of the future expiring that day), which must be within `tolerance`. Returns {checked, published, derived, mismatches}."""
    out: dict = {"checked": 0, "published": 0, "derived": 0, "no_evidence": [], "mismatches": []}
    if frame.empty:
        return out
    rows = frame[(frame["symbol"] == underlying.upper()) & (frame["expiry"] == frame["trade_date"])]
    for day, part in rows.groupby("trade_date"):
        d = day.date()
        stored = lot_on(d)
        published = part["lot_size"].dropna() if "lot_size" in part else pd.Series(dtype=float)
        if not published.empty:
            got, kind = int(published.mode().iloc[0]), "published"
            ok = stored == got
        else:
            fut = part[(part["instrument"] == "FUTIDX") & (part["contracts"] > 0) & (part["close"] > 0)]
            if fut.empty:
                out["no_evidence"].append(d.isoformat())
                continue
            f = fut.iloc[0]
            got, kind = float(f["value_lakh"]) * 1e5 / (float(f["contracts"]) * float(f["close"])), "derived"
            ok = stored is not None and abs(got - stored) <= tolerance * stored
        out["checked"] += 1
        out[kind] += 1
        if not ok:
            out["mismatches"].append({"expiry": d.isoformat(), "stored": stored, kind: round(got, 2)})
    return out


def lot_changes(observed: pd.DataFrame) -> list[dict]:
    """Runs of one lot size: [{lot_size, first_seen, last_seen, sources}] in date order."""
    runs: list[dict] = []
    for rec in observed.itertuples():
        d = rec.trade_date.date()
        if runs and runs[-1]["lot_size"] == rec.lot_size:
            runs[-1]["last_seen"] = d.isoformat()
            runs[-1]["sources"] = sorted(set(runs[-1]["sources"]) | {rec.source})
        else:
            runs.append({"lot_size": int(rec.lot_size), "first_seen": d.isoformat(), "last_seen": d.isoformat(), "sources": [rec.source]})
    return runs
