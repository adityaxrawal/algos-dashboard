"""Fix plan P8-4 (ADR 0013): where the parsed NSE rows live.

    parsed/<year>/<YYYY-MM-DD>.parquet   one file per trading day (the writer; one atomic write, no rewrite of a year)
    parsed/<year>/_compact.parquet       a year's day files merged for fast scans (`compact`)
    parsed/<year>.parquet                the older layout: one file per year, still read while it exists
    parsed_legacy/<year>.parquet         an older year file set aside after `finalize` verified its migration (never deleted)

Per trade date the first source that has it wins: day file, then compacted file, then the older year file. So a re-fetched
day always replaces what was stored, whatever layout the rest of the year is in."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from .store import _atomic_write_parquet

COMPACT = "_compact.parquet"


def day_path(pdir: Path, day: date) -> Path:
    return pdir / str(day.year) / f"{day.isoformat()}.parquet"


def write_day(pdir: Path, day: date, frame: pd.DataFrame) -> Path:
    path = day_path(pdir, day)
    _atomic_write_parquet(frame.reset_index(drop=True), path)
    return path


def _day_files(pdir: Path, year: int) -> list[Path]:
    yd = pdir / str(year)
    return sorted(yd.glob("????-??-??.parquet")) if yd.is_dir() else []


def _years(pdir: Path) -> set[int]:
    years: set[int] = set()
    if pdir.is_dir():
        for p in pdir.iterdir():
            stem = p.stem if p.is_file() else p.name
            if stem.isdigit() and len(stem) == 4:
                years.add(int(stem))
    return years


def _read(path: Path, columns: list[str] | None) -> pd.DataFrame:
    return pd.read_parquet(path, columns=columns)


def _within(frame: pd.DataFrame, start: date | None, end: date | None) -> pd.DataFrame:
    if start is not None:
        frame = frame[frame["trade_date"] >= pd.Timestamp(start)]
    if end is not None:
        frame = frame[frame["trade_date"] <= pd.Timestamp(end)]
    return frame


def _read_year(pdir: Path, year: int, start: date | None, end: date | None, columns: list[str] | None,
               legacy: bool = True) -> list[pd.DataFrame]:
    """The year's frames in precedence order (day files, compacted file, older year file), each within [start, end]."""
    cols = None if columns is None else sorted({"trade_date", *columns})
    out: list[pd.DataFrame] = []
    days = [p for p in _day_files(pdir, year)
            if (start is None or p.stem >= start.isoformat()) and (end is None or p.stem <= end.isoformat())]
    if days:
        out.append(pd.concat([_read(p, cols) for p in days], ignore_index=True))
    compact = pdir / str(year) / COMPACT
    if compact.exists():
        out.append(_within(_read(compact, cols), start, end))
    old = pdir / f"{year}.parquet"
    if legacy and old.exists():
        out.append(_within(_read(old, cols), start, end))
    return out


def read(pdir: Path, start: date, end: date, columns: list[str] | None = None, *, legacy: bool = True) -> pd.DataFrame:
    """Rows with trade date in [start, end]. A compaction may delete day files while this lists them: it writes the merged
    file first, so reading again finds the same rows there."""
    frames: list[pd.DataFrame] = []
    for year in range(start.year, end.year + 1):
        for attempt in range(3):
            try:
                parts = _read_year(pdir, year, start, end, columns, legacy)
                break
            except FileNotFoundError:
                if attempt == 2:
                    raise
        claimed: set = set()
        for part in parts:
            if part.empty:
                continue
            keep = part[~part["trade_date"].isin(claimed)]
            claimed |= set(part["trade_date"].unique())
            if not keep.empty:
                frames.append(keep)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


# ---- migration, finalize, compact -----------------------------------------------------------------------------------


def _slices(frame: pd.DataFrame):
    for ts, part in frame.groupby("trade_date", sort=True):
        yield pd.Timestamp(ts).date(), part.reset_index(drop=True)


def migrate(pdir: Path, years: list[int] | None = None) -> list[dict[str, Any]]:
    """Copy each older year file into day files and compare every day with what was copied. The older file is not touched."""
    report = []
    for year in sorted(_years(pdir)):
        old = pdir / f"{year}.parquet"
        if not old.exists() or (years and year not in years):
            continue
        frame = pd.read_parquet(old)
        rep: dict[str, Any] = {"year": year, "legacy_rows": len(frame), "days": 0, "written": 0, "already": 0,
                               "mismatched": []}
        for day, part in _slices(frame):
            rep["days"] += 1
            path = day_path(pdir, day)
            if path.exists() and pd.read_parquet(path).equals(part):
                rep["already"] += 1
                continue
            write_day(pdir, day, part)
            if pd.read_parquet(path).equals(part):
                rep["written"] += 1
            else:
                rep["mismatched"].append(day.isoformat())
        report.append(rep)
    return report


def verify_year(pdir: Path, year: int) -> tuple[bool, list[str]]:
    """Is every day of the older year file stored, identically, as a day file? (Read-only.)"""
    old = pdir / f"{year}.parquet"
    if not old.exists():
        return False, ["no older year file"]
    bad = []
    for day, part in _slices(pd.read_parquet(old)):
        path = day_path(pdir, day)
        if not path.exists() or not pd.read_parquet(path).equals(part):
            bad.append(day.isoformat())
    return not bad, bad


def finalize(pdir: Path, years: list[int] | None = None) -> dict[str, Any]:
    """Move each verified older year file to `parsed_legacy/` (beside `parsed/`). A year that does not verify is refused."""
    done: list[int] = []
    refused: dict[int, list[str]] = {}
    for year in sorted(_years(pdir)):
        old = pdir / f"{year}.parquet"
        if not old.exists() or (years and year not in years):
            continue
        ok, bad = verify_year(pdir, year)
        if not ok:
            refused[year] = bad
            continue
        target = pdir.parent / "parsed_legacy" / old.name
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(old, target)
        done.append(year)
    return {"finalized": done, "refused": refused}


def compact(pdir: Path, years: list[int] | None = None) -> list[dict[str, Any]]:
    """Merge a year's day files (and an earlier compacted file) into `_compact.parquet`, check the rows, then remove the
    day files that were merged. What `read` returns does not change."""
    report = []
    for year in sorted(_years(pdir)):
        days = _day_files(pdir, year)
        if not days or (years and year not in years):
            continue
        parts = _read_year(pdir, year, None, None, None, legacy=False)
        claimed: set = set()
        kept = []
        for part in parts:
            kept.append(part[~part["trade_date"].isin(claimed)])
            claimed |= set(part["trade_date"].unique())
        merged = pd.concat(kept, ignore_index=True).sort_values("trade_date", kind="stable").reset_index(drop=True)
        target = pdir / str(year) / COMPACT
        _atomic_write_parquet(merged, target)
        if len(pd.read_parquet(target)) != len(merged):
            raise RuntimeError(f"compaction of {year} did not read back: left the day files in place")
        for p in days:
            p.unlink()
        report.append({"year": year, "merged_days": len(days), "rows": len(merged)})
    return report


def status(ds_dir: Path) -> dict[str, Any]:
    pdir = ds_dir / "parsed"
    legacy_set_aside = ds_dir / "parsed_legacy"
    return {
        "legacy_years": sorted(y for y in _years(pdir) if (pdir / f"{y}.parquet").exists()),
        "partitioned_days": sum(len(_day_files(pdir, y)) for y in _years(pdir)),
        "compacted_years": sorted(y for y in _years(pdir) if (pdir / str(y) / COMPACT).exists()),
        "set_aside_years": sorted(int(p.stem) for p in legacy_set_aside.glob("????.parquet")) if legacy_set_aside.is_dir() else [],
    }
