"""Events calendar: dates to skip for gap/event-driven strategies (S4).

CSV format:  date,label
2025-02-01,Union Budget
2025-02-07,RBI Policy
"""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path


def load_events(path: str | Path) -> set[date]:
    path = Path(path)
    if not path.exists():
        return set()
    out: set[date] = set()
    with path.open() as fh:
        for row in csv.DictReader(fh):
            raw = (row.get("date") or "").strip()
            if not raw:
                continue
            try:
                out.add(date.fromisoformat(raw))
            except ValueError:
                continue
    return out


def save_template(path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return
    path.write_text("date,label\n2025-02-01,Union Budget\n2025-02-07,RBI Policy\n2025-03-19,FOMC\n")
