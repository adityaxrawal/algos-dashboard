"""Daily prices from NSE bhavcopy, adjusted for corporate actions, and repair of breaks in Dhan's adjusted history.

Why: Dhan serves history only for instruments listed today, so past index members have no bars (QS-DATA-02), and
Dhan's own back-adjusted daily history has level breaks — e.g. RELIANCE halves from 2004-12-31 to 2005-01-03 while
NSE shows an ordinary day — that put fake ±50 % days into backtests.

NSE's ``prev_close`` is **not** adjusted on ex-dates (checked: TATASTEEL 2022-07-28), so corporate actions are
inferred from the raw prices:

- **split**: the ISIN changes (a new face value means a new ISIN) and the open gaps down by more than 23 %;
- **bonus**: no ISIN change, but the open *and* close gap down by more than NSE's 20 % daily price band allows;
- the measured gap is snapped to a standard ratio (2:1, 1:1 bonus = 2, 1:2 bonus = 1.5, ...) when within 4 %;
  otherwise (demergers, odd ratios) the measured ratio is kept and the action is ``other``.

Not detectable from prices: 1:4 / 1:5 bonuses (a 20–25 % gap is also a lower-circuit day), rights issues and
dividends. Measured against Dhan's adjusted series for the 500 current NIFTY 500 stocks: persistent level errors fall
from 524 (raw prices) to ~200, most of them < 15 %. Volumes stay raw, like Dhan's daily volume
(``corporate_actions.adjust_daily_volume`` re-bases them).

A **Dhan break** is a lasting step (5-day medians) of more than 10 % in NSE-raw / Dhan on a day when Dhan's price
jumps by more than 10 % but NSE's raw price moves less than 10 %, with no detected corporate action within 5 days:
Dhan applied an adjustment on the wrong date. (On an undetected 1:4 bonus or a demerger the *raw* price jumps and
Dhan's is calm; that is never treated as a break.) Across each *detected* action Dhan's step must equal the action's
ratio, unless Dhan's own factor explains the raw gap within the 20 % price band (then Dhan's announced ratio is
trusted over the snapped guess). Where it cannot (demergers Dhan leaves unadjusted, a bonus it adjusted twice) that is
a break too, so Dhan series end up adjusted the same way as the NSE-built ones. ``repair``
rescales Dhan's bars *before* the break; the recent part, adjusted to today's share count, is never changed.
"""

from __future__ import annotations

import glob
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

SERIES_ORDER = {"EQ": 0, "BE": 1, "BZ": 2}  # rolling, trade-to-trade, trade-to-trade (Z group)
STANDARD = np.array([4 / 3, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 10.0, 20.0])
SNAP_TOL = 0.04  # log distance to a standard ratio
SPLIT_GAP = 1.3
BAND_GAP_OPEN = 1.27  # prev close / open beyond what a 20 % band allows
BAND_GAP_CLOSE = 1.2
BREAK_STEP = 0.10
BREAK_WINDOW = 5
ACTION_GUARD_DAYS = 5
BAND = 0.25  # NSE's widest daily band is 20 %; 25 % allows for open-vs-close noise on the ex-date
ACTION_SKIP = 2  # rows skipped each side of an action when measuring Dhan's step across it
CALM_RAW = 0.10  # NSE's raw return on a Dhan break day must be ordinary
FIELDS = ["open", "high", "low", "close", "volume"]
RENAME_GAP_DAYS = 30  # an old symbol must have traded within this many days of its rename to be followed


@dataclass(frozen=True)
class Action:
    date: pd.Timestamp
    factor: float  # old price / new price (2.0 for a 2:1 split or a 1:1 bonus)
    kind: str  # split | bonus | other
    gap: float = 0.0  # the measured prev close / open on the day (0: same as factor)


@dataclass(frozen=True)
class Break:
    date: pd.Timestamp
    factor: float  # Dhan's spurious jump on that day (0.5 = halved); bars before it are multiplied by this


def load_bhavcopy(data_dir: str | Path, symbols: set[str] | None = None) -> pd.DataFrame:
    """Every stored bhavcopy row (legacy format to 2024-07-05, the full format after), EQ/BE/BZ series only."""
    root = Path(data_dir) / "nse"
    cols = ["trade_date", "symbol", "series", "open", "high", "low", "close", "volume"]
    frames = []
    last_legacy = None
    for p in sorted(glob.glob(str(root / "bhavcopy_legacy" / "parsed" / "*.parquet"))):
        f = pd.read_parquet(p, columns=[*cols, "isin"])
        frames.append(f)
        last_legacy = max(last_legacy or f["trade_date"].max(), f["trade_date"].max())
    for p in sorted(glob.glob(str(root / "bhavcopy" / "parsed" / "*.parquet"))):
        f = pd.read_parquet(p, columns=cols)
        frames.append(f if last_legacy is None else f[f["trade_date"] > last_legacy])
    if not frames:
        return pd.DataFrame(columns=[*cols, "isin"])
    df = pd.concat(frames, ignore_index=True)
    df = df[df["series"].isin(SERIES_ORDER)]
    if symbols is not None:
        df = df[df["symbol"].isin(symbols)]
    return df.reset_index(drop=True)


def raw_daily(rows: pd.DataFrame, symbol: str, renames: list[tuple[date, str, str]]) -> pd.DataFrame:
    """One unadjusted row per trading day for ``symbol``, following it back through its earlier NSE symbols."""
    names = {symbol: None}  # symbol -> rows before this date belong to it (None: no limit)
    cur, until = symbol, None
    for when, old, new in sorted(renames, reverse=True):
        if new == cur and (until is None or pd.Timestamp(when) <= until):
            names[old] = pd.Timestamp(when)
            cur, until = old, pd.Timestamp(when)
    parts = []
    for name, before in names.items():
        part = rows[rows["symbol"] == name]
        if before is not None:
            part = part[part["trade_date"] < before]
            if part.empty or pd.Timestamp(part["trade_date"].max()) < before - pd.Timedelta(days=RENAME_GAP_DAYS):
                break  # the old symbol stopped trading long before the rename: a relisting, not one history
        parts.append(part)
    df = pd.concat(parts) if parts else rows.iloc[:0]
    if df.empty:
        return pd.DataFrame(columns=[*FIELDS, "isin"])
    df = df.assign(_rank=df["series"].map(SERIES_ORDER)).sort_values(["trade_date", "_rank"])
    df = df.drop_duplicates("trade_date").set_index("trade_date").sort_index()
    df.index = pd.DatetimeIndex(df.index).normalize()
    df.index.name = None
    if "isin" not in df:
        df["isin"] = None
    return df[[*FIELDS, "isin"]].astype({f: float for f in FIELDS})


def _snap(gap: float) -> tuple[float, bool]:
    k = int(np.argmin(np.abs(np.log(STANDARD) - np.log(gap))))
    return (float(STANDARD[k]), True) if abs(np.log(STANDARD[k]) - np.log(gap)) < SNAP_TOL else (float(gap), False)


# Ex-dates the price rules cannot see, checked by hand in the bhavcopy. The factor is measured (prev close / close).
# ADANIENT 2015-06-03: demerger of Adani Ports/Power/Transmission; NSE's file shows the day opening at the old price
# (open = high = 573.30, prev close 637) and closing at 109.75, VWAP ~120, so the open-gap rule misses it.
KNOWN_ACTIONS: dict[str, tuple[date, ...]] = {"ADANIENT": (date(2015, 6, 3),)}


def detect_actions(raw: pd.DataFrame, symbol: str | None = None) -> list[Action]:
    if len(raw) < 2:
        return []
    known = {pd.Timestamp(d) for d in KNOWN_ACTIONS.get(symbol or "", ())}
    prev = raw["close"].shift(1)
    gap_open = (prev / raw["open"]).to_numpy()
    gap_close = (prev / raw["close"]).to_numpy()
    isin = raw["isin"]
    isin_changed = ((isin != isin.shift(1)) & isin.notna() & isin.shift(1).notna()).to_numpy()
    out = []
    for i in range(1, len(raw)):
        g = gap_open[i]
        if raw.index[i] in known and np.isfinite(gap_close[i]):
            out.append(Action(raw.index[i], float(gap_close[i]), "other", float(gap_close[i])))
            continue
        if not np.isfinite(g):
            continue
        if isin_changed[i] and g > SPLIT_GAP:
            factor, _ = _snap(g)
            out.append(Action(raw.index[i], factor, "split", float(g)))
        elif g > BAND_GAP_OPEN and gap_close[i] > BAND_GAP_CLOSE:
            factor, standard = _snap(g)
            out.append(Action(raw.index[i], factor, "bonus" if standard else "other", float(g)))
    return out


def adjust(raw: pd.DataFrame, actions: list[Action]) -> pd.DataFrame:
    """Back-adjust OHLC for ``actions`` (prices before each are divided by its factor); volume stays raw."""
    scale = pd.Series(1.0, index=raw.index)
    for a in actions:
        scale[scale.index < a.date] /= a.factor
    out = raw[["open", "high", "low", "close"]].mul(scale, axis=0)
    out["volume"] = raw["volume"]
    return out


def _dates(index: pd.Index) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(index)
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Kolkata").tz_localize(None)
    return idx.normalize()


def find_dhan_breaks(dhan: pd.DataFrame, raw: pd.DataFrame, actions: list[Action]) -> list[Break]:
    vendor = pd.Series(dhan["close"].to_numpy(), index=_dates(dhan.index))
    vendor = vendor[~vendor.index.duplicated(keep="last")]
    j = pd.DataFrame({"raw": raw["close"], "vendor": vendor}).dropna()
    if len(j) < 2 * BREAK_WINDOW + 1:
        return []
    ratio = j["raw"] / j["vendor"]
    day_step = ratio / ratio.shift(1)
    raw_ret = j["raw"].pct_change()
    vendor_ret = j["vendor"].pct_change()
    action_days = [a.date for a in actions]
    out = []
    for i in range(BREAK_WINDOW, len(j) - BREAK_WINDOW + 1):
        if not abs(np.log(day_step.iloc[i])) > np.log(1 + BREAK_STEP):
            continue
        t = j.index[i]
        before = ratio.iloc[i - BREAK_WINDOW : i].median()
        after = ratio.iloc[i : i + BREAK_WINDOW].median()
        if not abs(np.log(after / before)) > np.log(1 + BREAK_STEP):
            continue  # a one-day blip, not a level break
        if any(abs((t - d).days) <= ACTION_GUARD_DAYS for d in action_days):
            continue  # a corporate action Dhan adjusted for
        if not (abs(vendor_ret.iloc[i]) > BREAK_STEP and abs(raw_ret.iloc[i]) < CALM_RAW):
            continue  # the jump must be Dhan's: an undetected bonus or demerger moves the raw price, not Dhan's
        out.append(Break(t, float(before / after)))
    # Across a detected action the ratio must step by exactly the action's factor; Dhan leaves demergers unadjusted
    # and has adjusted some bonuses twice. Medians skip ACTION_SKIP rows each side so a one-day offset still matches.
    for a in actions:
        i = int(j.index.searchsorted(a.date))
        lo, hi = i - ACTION_SKIP - BREAK_WINDOW, i + ACTION_SKIP
        if lo < 0 or hi + BREAK_WINDOW > len(j):
            continue
        before = ratio.iloc[lo : i - ACTION_SKIP].median()
        after = ratio.iloc[hi : hi + BREAK_WINDOW].median()
        applied = before / after  # the factor Dhan applied
        if abs(np.log((a.gap or a.factor) / applied)) < np.log(1 + BAND):
            continue  # Dhan's factor explains the raw gap within the price band: trust its announced ratio
        unadjusted = abs(np.log(applied)) < np.log(1 + BREAK_STEP)
        fix = applied / ((a.gap or a.factor) if unadjusted else a.factor)  # unadjusted: a demerger/payout, use the gap
        if abs(np.log(fix)) > np.log(1 + BREAK_STEP):
            out.append(Break(j.index[i], float(fix)))
    return sorted(out, key=lambda b: b.date)


def repair(dhan: pd.DataFrame, breaks: list[Break]) -> pd.DataFrame:
    """Rescale Dhan's OHLC before each break so the series is continuous; volume and later bars are untouched."""
    fixed = dhan.copy()
    days = _dates(dhan.index)
    for b in breaks:
        before = np.asarray(days < b.date)
        for col in ("open", "high", "low", "close"):
            fixed.loc[before, col] = fixed.loc[before, col] * b.factor
    return fixed


PATCH_WINDOW = 21  # trading days for the rolling median of NSE-raw / Dhan
PATCH_TOL = 0.10


def patch_bad_days(dhan: pd.DataFrame, raw: pd.DataFrame, actions: list[Action]) -> tuple[pd.DataFrame, int]:
    """Rebuild Dhan bars that are off NSE by more than 10 % for a few days (shorter than half the window).

    The adjustment ratio NSE-raw / Dhan is constant between corporate actions; its centred rolling median is the
    expected ratio, and a bar far from it is rebuilt as NSE's raw OHLC divided by that ratio. Days within
    ``ACTION_GUARD_DAYS`` of an action are skipped (the median straddles the step there). Volume is not changed.
    """
    days = _dates(dhan.index)
    pos = pd.Series(np.arange(len(dhan)), index=days)
    pos = pos[~pos.index.duplicated(keep="last")]
    vendor = pd.Series(dhan["close"].to_numpy(), index=days)[~days.duplicated(keep="last")]
    j = pd.DataFrame({"raw": raw["close"], "vendor": vendor}).dropna()
    if len(j) < PATCH_WINDOW:
        return dhan, 0
    ratio = j["raw"] / j["vendor"]
    expected = ratio.rolling(PATCH_WINDOW, center=True, min_periods=PATCH_WINDOW // 2 + 1).median()
    bad = (np.log(ratio / expected).abs() > np.log(1 + PATCH_TOL)).fillna(False)
    for a in actions:
        bad &= ~((j.index >= a.date - pd.Timedelta(days=ACTION_GUARD_DAYS))
                 & (j.index <= a.date + pd.Timedelta(days=ACTION_GUARD_DAYS)))
    if not bad.any():
        return dhan, 0
    fixed = dhan.copy()
    for t in j.index[bad.to_numpy()]:
        row = int(pos[t])
        for col in ("open", "high", "low", "close"):
            fixed.iloc[row, fixed.columns.get_loc(col)] = raw.at[t, col] / expected[t]
    return fixed, int(bad.sum())


def repair_dhan(
    dhan: pd.DataFrame, raw: pd.DataFrame, symbol: str | None = None
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Fix Dhan's level breaks, then its short bad stretches; rows changed get ``source`` ``dhan+nse``."""
    actions = detect_actions(raw, symbol)
    breaks = find_dhan_breaks(dhan, raw, actions)
    fixed, patched = patch_bad_days(repair(dhan, breaks), raw, actions)
    if "source" in fixed.columns and (breaks or patched):
        changed = ~np.isclose(fixed["close"].to_numpy(dtype=float), dhan["close"].to_numpy(dtype=float), rtol=1e-9)
        fixed["source"] = fixed["source"].astype(object)
        fixed.loc[changed, "source"] = "dhan+nse"
    return fixed, {"breaks": len(breaks), "patched_days": patched}


def nse_bars(rows: pd.DataFrame, symbol: str, renames: list[tuple[date, str, str]]) -> pd.DataFrame | None:
    """Adjusted daily bars from NSE bhavcopy, indexed at IST midnight like Dhan's daily bars; None if never traded."""
    raw = raw_daily(rows, symbol, renames)
    if raw.empty:
        return None
    bars = adjust(raw, detect_actions(raw, symbol))
    bars.index = pd.DatetimeIndex(bars.index).tz_localize("Asia/Kolkata")
    return bars


def _fingerprint(data_dir, symbol: str, raw: pd.DataFrame) -> list:
    """What `run` looked at for one symbol: the NSE rows it has and the stored daily file. Unchanged = nothing new to do."""
    path = Path(data_dir) / "daily" / f"{symbol}.parquet"
    st = path.stat() if path.exists() else None
    last = raw.index.max().date().isoformat() if len(raw) else ""
    return [len(raw), last, st.st_size if st else 0, st.st_mtime_ns if st else 0]


def run(data_dir, members: set[str], renames: list, *, state_path=None, full: bool = False) -> dict:
    """Fix plan P5-1 / P8-5: the `algod nse-prices` work. Build daily bars from NSE bhavcopy for members Dhan has no history
    for, and repair level breaks / bad days in every Dhan daily series. Idempotent. With `state_path`, a symbol whose NSE
    rows and stored daily file are unchanged since its last pass is skipped (`full` rechecks all); returns the counts."""
    import json

    from ..errors import atomic_write_text
    from . import curate
    from .store import BarStore

    data_dir = Path(data_dir)
    store = BarStore(data_dir)
    no_base: list[str] = []
    daily_dir = data_dir / "daily"
    on_disk = {p.stem for p in daily_dir.glob("*.parquet")} if daily_dir.exists() else set()
    rows = load_bhavcopy(data_dir)
    seen: dict = {}
    if state_path is not None and Path(state_path).exists() and not full:
        try:
            seen = json.loads(Path(state_path).read_text())
        except (OSError, ValueError):
            seen = {}
    fresh: dict = {}
    built = repaired = breaks = patched = skipped = 0
    no_data: list[str] = []
    for symbol in sorted(members | on_disk):
        raw = raw_daily(rows, symbol, renames)
        if state_path is not None and seen.get(symbol) == _fingerprint(data_dir, symbol, raw):
            fresh[symbol] = seen[symbol]
            skipped += 1
            continue
        existing = store.load_raw(symbol, "daily") if symbol in on_disk else None
        from_dhan = existing is not None and existing["source"].astype(str).str.contains("dhan").any()
        if from_dhan:
            if len(raw) < 2 * BREAK_WINDOW + 1:
                continue  # an index, or a symbol NSE's equity files never had
            _, report = repair_dhan(existing, raw, symbol)
            if report["breaks"] or report["patched_days"]:
                # M32.5: no in-place repair - keep the NSE reference, rebuild the curated series from raw + repair
                curate.save_repair_ref(data_dir, symbol, raw)
                done = curate.rebuild(data_dir, symbol, "daily")
                if not done["written"]:
                    no_base.append(symbol)
                    continue
                repaired += 1
                breaks += report["breaks"]
                patched += report["patched_days"]
            fresh[symbol] = _fingerprint(data_dir, symbol, raw)
            continue
        if symbol not in members:
            continue
        bars = nse_bars(rows, symbol, renames)
        if bars is None:
            no_data.append(symbol)
            continue
        store.save(symbol, bars, "daily", source="nse", adjusted=True)
        built += 1
        fresh[symbol] = _fingerprint(data_dir, symbol, raw)
    if state_path is not None:
        atomic_write_text(Path(state_path), json.dumps(fresh, sort_keys=True))
    return {"built": built, "repaired": repaired, "breaks": breaks, "patched": patched, "skipped_unchanged": skipped,
            "no_base": no_base, "no_data": no_data}
