"""Read-only NIFTY 500 membership history (MIS-6): members on date, change log, corrections, open conflicts."""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path
from typing import Any

from ..paths import REPO_ROOT
from .universes import load_point_in_time

OPEN_CONFLICTS = [
    {
        "symbol": "BALKRISIND",
        "note": "Added 2012-09-28 and again 2015-09-28 with no exit release on file; counted as member 2012-09..2015-09.",
    },
    {
        "symbol": "MUNJALSHOW",
        "note": "Removed 2011-03-25 and again 2016-04-01 with no return release on file; absent 2011-03..2016-04.",
    },
]


def _read_csv_rows(path: Path, limit: int = 300) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8") as fh:
        rows = [dict(r) for r in csv.DictReader(fh)]
    return rows[-limit:][::-1]


def build_history(data_dir: Path, as_of: date, repo_root: Path | None = None) -> dict[str, Any]:
    root = repo_root or REPO_ROOT
    pit_path = data_dir / "universes" / "nifty500-pit.csv"
    members: list[str] = []
    if pit_path.is_file():
        members = sorted(load_point_in_time(data_dir, "nifty500-pit").members_at(as_of))

    changes_path = data_dir / "universes" / "changes.csv"
    if not changes_path.is_file():
        changes_path = data_dir / "universes" / "nifty500-changes.csv"
    corr_path = root / "docs" / "reference" / "nifty500-corrections.csv"

    return {
        "as_of": as_of.isoformat(),
        "members": members,
        "changes": _read_csv_rows(changes_path, limit=200),
        "corrections": _read_csv_rows(corr_path, limit=200),
        "conflicts": OPEN_CONFLICTS,
    }
