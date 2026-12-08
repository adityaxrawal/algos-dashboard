"""Dhan's public margin sheet (M26.1): equity leverage (intraday / MTF / T+5) and the exchange surveillance lists.

The sheet id is a Settings value (Settings > Margins), not code. Each tab is found by NAME on the sheet's public
``htmlview`` page and downloaded as CSV. Tabs carry note rows above the header, so the header row is found by its column
names; a renamed or missing column fails loudly instead of silently importing the wrong field.

A dated snapshot is kept per import day under ``data/reference/margins/<YYYY-MM-DD>/``: the raw CSV of every tab
(``raw/<tab-slug>.csv``) and two parsed tables, ``leverage.parquet`` and ``surveillance.parquet`` (Decimal values are
stored as strings). Each import is diffed against the previous snapshot. There is no history before the first import, so
backtests use the latest snapshot on or before the run date (the owner's decision: today's rates for all history).

The sheet has no F&O margins; those come from Dhan's margin calculator (M26.5)."""

from __future__ import annotations

import csv
import io
import logging
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Protocol

import pandas as pd

from ..clock import Clock, RealClock

logger = logging.getLogger(__name__)

BASE = "https://docs.google.com/spreadsheets/d/{sheet}"
LEVERAGE_TAB = "Leverage for Intraday & Margin"
LIST_NAMES = ("ASM", "GSM", "ESM", "SMS")


@dataclass(frozen=True)
class SurveillanceTab:
    exchange: str
    list: str
    symbol: str  # column holding the exchange symbol (BSE tabs: the scrip code where there is no symbol)
    isin: str | None
    stage: str | None
    name: str


# Column names as the sheet spells them (read 2026-12-08). Header cells are compared after stripping spaces.
SURVEILLANCE_TABS: dict[str, SurveillanceTab] = {
    "GSM Scrips (NSE)": SurveillanceTab("NSE", "GSM", "Symbol", "ISIN", "GSM Stage", "Scrip Name"),
    "GSM Scrips (BSE)": SurveillanceTab("BSE", "GSM", "Symbol", "ISIN", "GSM Stage", "Scrip Name"),
    "ASM Scrips (NSE)": SurveillanceTab("NSE", "ASM", "Symbol", "ISIN", "ASM Stage", "Scrip Name"),
    "ASM Scrips (BSE)": SurveillanceTab("BSE", "ASM", "Scrip Code", "ISIN", "ASM Stage", "Scrip Name"),
    "ESM Scrips (NSE)": SurveillanceTab("NSE", "ESM", "Symbol", "ISIN", "ESM Stage", "Scrip Name"),
    "Unsolicited SMS Scrips (BSE)": SurveillanceTab("BSE", "SMS", "Symbol", None, None, "Name of the Company"),
}
LEVERAGE_COLUMNS = {"symbol": "Scrip Name", "isin": "ISIN No", "intraday": "Intraday", "mtf": "MTF", "t5": "T+5"}
LEVERAGE_FIELDS = ("intraday", "mtf", "t5")


class MarginSheetError(ValueError):
    """The sheet no longer looks like the one this importer was written for."""


class Fetcher(Protocol):
    def get(self, url: str) -> tuple[int, bytes]: ...


class HttpFetcher:
    def __init__(self, timeout_s: float = 30.0) -> None:
        import requests

        self.session = requests.Session()
        self.timeout_s = timeout_s

    def get(self, url: str) -> tuple[int, bytes]:
        resp = self.session.get(url, timeout=self.timeout_s)
        return resp.status_code, resp.content


def slug(tab: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", tab.lower()).strip("-")


_LEVERAGE = re.compile(r"^(\d+(?:\.\d+)?)\s*x$", re.IGNORECASE)


def parse_leverage(text: str) -> Decimal | None:
    """'5 x', '5x', '4.55x' -> Decimal; '-' or blank -> None (not allowed for that product)."""
    t = (text or "").strip()
    if t in ("", "-"):
        return None
    m = _LEVERAGE.match(t)
    if not m:
        raise MarginSheetError(f"leverage not recognised: {text!r}")
    try:
        return Decimal(m.group(1))
    except InvalidOperation as exc:  # pragma: no cover - the regex admits only numbers
        raise MarginSheetError(f"leverage not recognised: {text!r}") from exc


def _rows(text: str, required: list[str], what: str) -> tuple[dict[str, int], list[list[str]]]:
    """Locate the header row by its column names; return column positions and the rows below it."""
    rows = list(csv.reader(io.StringIO(text)))
    for i, row in enumerate(rows):
        cells = [c.strip() for c in row]
        if required[0] in cells and len(set(required) & set(cells)) >= 2:
            missing = [c for c in required if c not in cells]
            if missing:
                raise MarginSheetError(f"{what}: header has changed, missing column(s) {missing}; found {cells}")
            return {c: cells.index(c) for c in required}, rows[i + 1:]
    raise MarginSheetError(f"{what}: header row with {required} not found")


def _cell(row: list[str], pos: int) -> str:
    return row[pos].strip() if pos < len(row) else ""


def parse_leverage_tab(text: str) -> pd.DataFrame:
    """One row per scrip: symbol (the sheet's 'Scrip Name' column holds the NSE symbol), isin, intraday, mtf, t5."""
    cols, body = _rows(text, list(LEVERAGE_COLUMNS.values()), LEVERAGE_TAB)
    out = []
    for row in body:
        sym, isin = _cell(row, cols["Scrip Name"]), _cell(row, cols["ISIN No"])
        if not sym or not isin:
            continue
        rec = {"symbol": sym, "isin": isin}
        for f in LEVERAGE_FIELDS:
            rec[f] = parse_leverage(_cell(row, cols[LEVERAGE_COLUMNS[f]]))
        out.append(rec)
    if not out:
        raise MarginSheetError(f"{LEVERAGE_TAB}: no rows")
    return pd.DataFrame(out, columns=["symbol", "isin", *LEVERAGE_FIELDS])


_ISIN = re.compile(r"^IN[A-Z0-9]{10}$")


def _isin_by_value(cols: dict[str, int], body: list[list[str]], spec: SurveillanceTab, tab: str) -> dict[str, int]:
    """The 'ASM Scrips (BSE)' header (2026-12-08) labels ISIN and Scrip Name the wrong way round; trust the values."""
    filled = [r for r in body if _cell(r, cols[spec.symbol])]
    if not filled:
        return cols

    def share(pos: int) -> float:
        return sum(bool(_ISIN.match(_cell(r, pos))) for r in filled) / len(filled)

    if share(cols[spec.isin]) >= 0.9:
        return cols
    width = max(len(r) for r in filled)
    best = max(range(width), key=share)
    if share(best) < 0.9:
        raise MarginSheetError(f"{tab}: no column holds ISINs")
    logger.warning("%s: header %r is not the ISIN column; using column %d by its values", tab, spec.isin, best + 1)
    swapped = dict(cols)
    other = next((k for k, v in cols.items() if v == best), None)
    if other is not None:
        swapped[other] = cols[spec.isin]
    swapped[spec.isin] = best
    return swapped


def parse_surveillance_tab(text: str, tab: str) -> pd.DataFrame:
    spec = SURVEILLANCE_TABS[tab]
    required = [spec.symbol, *(c for c in (spec.isin, spec.stage) if c), spec.name]
    cols, body = _rows(text, required, tab)
    if spec.isin:
        cols = _isin_by_value(cols, body, spec, tab)
    out = []
    for row in body:
        sym = _cell(row, cols[spec.symbol])
        if not sym:
            continue
        out.append({"exchange": spec.exchange, "list": spec.list, "symbol": sym,
                    "isin": _cell(row, cols[spec.isin]) if spec.isin else "",
                    "stage": _cell(row, cols[spec.stage]) if spec.stage else "",
                    "name": _cell(row, cols[spec.name])})
    df = pd.DataFrame(out, columns=["exchange", "list", "symbol", "isin", "stage", "name"])
    return df.drop_duplicates(["exchange", "list", "symbol"], keep="first").reset_index(drop=True)  # the sheet repeats some


_TAB_ENTRY = re.compile(r'items\.push\(\{name: "((?:[^"\\]|\\.)*)", pageUrl: "[^"]*", gid: "(\d+)"')


def _unescape(js: str) -> str:
    return re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), js).replace("\\/", "/")


def sheet_tabs(fetcher: Fetcher, sheet_id: str) -> dict[str, str]:
    """Tab name -> gid, read from the sheet's public htmlview page."""
    status, raw = fetcher.get(f"{BASE.format(sheet=sheet_id)}/htmlview")
    if status != 200:
        raise MarginSheetError(f"margin sheet page answered HTTP {status}")
    return {_unescape(n): g for n, g in _TAB_ENTRY.findall(raw.decode("utf-8", errors="replace"))}


@dataclass
class ImportResult:
    day: str
    previous: str | None
    leverage_rows: int
    surveillance_rows: int
    diff: dict = field(default_factory=dict)
    path: str = ""

    def summary(self) -> str:
        lv, sv = self.diff.get("leverage", {}), self.diff.get("surveillance", {})
        if self.previous is None:
            return f"margins {self.day}: {self.leverage_rows:,} leverage rows, {self.surveillance_rows:,} surveillance rows (first snapshot)"
        return (f"margins {self.day} vs {self.previous}: leverage +{len(lv['added'])} -{len(lv['removed'])} "
                f"~{len(lv['changed'])}; surveillance +{len(sv['added'])} -{len(sv['removed'])} ~{len(sv['changed'])}")


def _root(data_dir: Path) -> Path:
    return Path(data_dir) / "reference" / "margins"


def _snapshot_days(data_dir: Path) -> list[date]:
    root = _root(data_dir)
    if not root.exists():
        return []
    days = []
    for p in root.iterdir():
        try:
            d = date.fromisoformat(p.name)
        except ValueError:
            continue
        if (p / "leverage.parquet").exists() and (p / "surveillance.parquet").exists():
            days.append(d)
    return sorted(days)


def _to_store(lev: pd.DataFrame) -> pd.DataFrame:
    out = lev.copy()
    for f in LEVERAGE_FIELDS:
        out[f] = [None if v is None else str(v) for v in out[f]]
    return out


def _from_store(lev: pd.DataFrame) -> pd.DataFrame:
    out = lev.copy()
    for f in LEVERAGE_FIELDS:
        out[f] = [None if v is None or (isinstance(v, float) and pd.isna(v)) else Decimal(str(v)) for v in out[f]]
    return out


def load_snapshot(data_dir: Path, on_or_before: date | None = None) -> tuple[pd.DataFrame, pd.DataFrame, date] | None:
    """(leverage, surveillance, snapshot day) of the latest snapshot on or before `on_or_before` (default: latest)."""
    days = [d for d in _snapshot_days(data_dir) if on_or_before is None or d <= on_or_before]
    if not days:
        return None
    d = days[-1]
    folder = _root(data_dir) / d.isoformat()
    return _from_store(pd.read_parquet(folder / "leverage.parquet")), pd.read_parquet(folder / "surveillance.parquet"), d


def _fmt(v) -> str | None:
    return None if v is None else format(v, "f")


def diff_snapshots(old_lev: pd.DataFrame, old_surv: pd.DataFrame, lev: pd.DataFrame, surv: pd.DataFrame) -> dict:
    o = {r.symbol: r for r in old_lev.itertuples(index=False)}
    n = {r.symbol: r for r in lev.itertuples(index=False)}
    changed = []
    for s in sorted(set(o) & set(n)):
        delta = {f: [_fmt(getattr(o[s], f)), _fmt(getattr(n[s], f))] for f in LEVERAGE_FIELDS
                 if getattr(o[s], f) != getattr(n[s], f)}
        if delta:
            changed.append({"symbol": s, **delta})

    def keyed(df: pd.DataFrame) -> dict[str, str]:
        return {f"{r.exchange} {r.list} {r.symbol}": r.stage for r in df.itertuples(index=False)}

    os_, ns = keyed(old_surv), keyed(surv)
    return {
        "leverage": {"added": sorted(set(n) - set(o)), "removed": sorted(set(o) - set(n)), "changed": changed},
        "surveillance": {"added": sorted(set(ns) - set(os_)), "removed": sorted(set(os_) - set(ns)),
                         "changed": [{"key": k, "stage": [os_[k], ns[k]]} for k in sorted(set(os_) & set(ns)) if os_[k] != ns[k]]},
    }


def save_snapshot_to_db(db, day: date, lev: pd.DataFrame, surv: pd.DataFrame) -> None:
    """Replace the `day` rows of equity_leverage and surveillance (migration v24) in one transaction."""
    d = day.isoformat()
    with db.transaction() as conn:
        conn.execute("DELETE FROM equity_leverage WHERE snapshot_date = ?", (d,))
        conn.execute("DELETE FROM surveillance WHERE snapshot_date = ?", (d,))
        conn.executemany(
            "INSERT INTO equity_leverage (snapshot_date, symbol, isin, intraday, mtf, t5) VALUES (?, ?, ?, ?, ?, ?)",
            [(d, r.symbol, r.isin, *(_fmt(getattr(r, f)) for f in LEVERAGE_FIELDS)) for r in lev.itertuples(index=False)])
        conn.executemany(
            "INSERT INTO surveillance (snapshot_date, exchange, list, symbol, isin, stage, name) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(d, r.exchange, r.list, r.symbol, r.isin, r.stage, r.name) for r in surv.itertuples(index=False)])


def import_margin_sheet(fetcher: Fetcher, sheet_id: str, data_dir: Path, *, clock: Clock | None = None, db=None) -> ImportResult:
    """Download every tab, parse, store today's snapshot (files, and the DB when `db` is given; an earlier import from the
    same day is replaced) and diff it against the previous day's."""
    if not sheet_id:
        raise MarginSheetError("no margin sheet id configured (Settings > Margins)")
    today = (clock or RealClock()).today_ist()
    tabs = sheet_tabs(fetcher, sheet_id)
    wanted = [LEVERAGE_TAB, *SURVEILLANCE_TABS]
    missing = [t for t in wanted if t not in tabs]
    if missing:
        raise MarginSheetError(f"margin sheet tab(s) not found: {missing}; sheet has {sorted(tabs)}")
    texts: dict[str, str] = {}
    for tab in wanted:
        status, raw = fetcher.get(f"{BASE.format(sheet=sheet_id)}/export?format=csv&gid={tabs[tab]}")
        if status != 200:
            raise MarginSheetError(f"{tab}: HTTP {status}")
        texts[tab] = raw.decode("utf-8-sig", errors="replace")
    lev = parse_leverage_tab(texts[LEVERAGE_TAB])
    surv = pd.concat([parse_surveillance_tab(texts[t], t) for t in SURVEILLANCE_TABS], ignore_index=True)

    prev = load_snapshot(data_dir, on_or_before=date.fromordinal(today.toordinal() - 1))
    folder = _root(data_dir) / today.isoformat()
    (folder / "raw").mkdir(parents=True, exist_ok=True)
    for tab, text in texts.items():
        (folder / "raw" / f"{slug(tab)}.csv").write_text(text)
    _to_store(lev).to_parquet(folder / "leverage.parquet", index=False)
    surv.to_parquet(folder / "surveillance.parquet", index=False)
    if db is not None:
        save_snapshot_to_db(db, today, lev, surv)

    res = ImportResult(day=today.isoformat(), previous=prev[2].isoformat() if prev else None,
                       leverage_rows=len(lev), surveillance_rows=len(surv), path=str(folder))
    if prev:
        res.diff = diff_snapshots(prev[0], prev[1], lev, surv)
    logger.info(res.summary())
    return res
