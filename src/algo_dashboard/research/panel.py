"""Daily panel for signal research: wide frames (IST trading date × symbol) for a point-in-time universe.

Symbols that were members at any time in the window are loaded; ``universe`` marks, per date, which of them were
members then (pass it to the evaluation so non-members are ignored). Members with no stored daily bars are listed in
``missing``: results are optimistic by that much (delisted names are missing from Dhan history).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

from ..data.store import BarStore
from ..data.universe import PointInTimeUniverse

FIELDS = ("open", "high", "low", "close", "volume")


@dataclass
class LoadedPanel:
    panel: dict[str, pd.DataFrame]
    universe: pd.DataFrame  # bool, dates × symbols
    missing: list[str]


def load_daily_panel(bars: BarStore, universe: PointInTimeUniverse, start: date, end: date) -> LoadedPanel:
    wanted = sorted(set(universe.members_over(start, end)))
    frames, missing = {}, []
    for sym in wanted:
        f = bars.load(sym, "daily")
        if f is None or f.empty:
            missing.append(sym)
            continue
        f = f.copy()
        f.index = f.index.tz_convert("Asia/Kolkata").tz_localize(None).normalize()
        f = f[(f.index >= pd.Timestamp(start)) & (f.index <= pd.Timestamp(end))]
        if f.empty:
            missing.append(sym)
            continue
        frames[sym] = f[~f.index.duplicated(keep="last")]
    panel = {fld: pd.DataFrame({s: f[fld] for s, f in frames.items() if fld in f}).sort_index() for fld in FIELDS}
    dates = panel["close"].index
    mask = pd.DataFrame(False, index=dates, columns=panel["close"].columns)
    for d in dates:
        members = [s for s in universe.members_at(d.date()) if s in mask.columns]
        mask.loc[d, members] = True
    return LoadedPanel(panel=panel, universe=mask, missing=missing)
