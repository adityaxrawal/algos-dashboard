"""Point-in-time universe loader (survivorship-bias control).

The universe file is CSV with validity windows — a symbol is only tradable
between `valid_from` and `valid_to` (inclusive):

    symbol,valid_from,valid_to
    TCS,2022-01-01,2026-12-31
    YESBANK,2022-01-01,2023-06-15      # dropped from the index mid-sample

Build it from NSE's historical index-constituent changes (point-in-time); the
file is data you maintain — this module only enforces it.
"""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import pandas as pd


class PointInTimeUniverse:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._rows: list[dict] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            raise FileNotFoundError(
                f"universe file not found: {self.path}. Create it with columns "
                f"symbol,valid_from,valid_to (see module docstring)."
            )
        with self.path.open() as fh:
            for row in csv.DictReader(fh):
                self._rows.append(
                    {
                        "symbol": row["symbol"].strip(),
                        "valid_from": date.fromisoformat(row["valid_from"].strip()),
                        "valid_to": date.fromisoformat(row["valid_to"].strip()),
                    }
                )

    def members_at(self, when: date) -> list[str]:
        return [r["symbol"] for r in self._rows if r["valid_from"] <= when <= r["valid_to"]]

    def members_over(self, start: date, end: date) -> list[str]:
        """Symbols valid at ANY point in [start, end] (for data fetching)."""
        return [r["symbol"] for r in self._rows if r["valid_from"] <= end and r["valid_to"] >= start]

    def filter_history(self, frames: dict[str, pd.DataFrame], when: date) -> dict[str, pd.DataFrame]:
        """Drop symbols not in the universe at `when` (prevents hindsight picks)."""
        keep = set(self.members_at(when))
        return {s: f for s, f in frames.items() if s in keep}
