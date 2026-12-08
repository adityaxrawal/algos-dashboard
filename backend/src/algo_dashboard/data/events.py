"""Events calendar: dates to skip for gap/event-driven strategies (S4).

The file is `config/events.csv` (editable in Settings, audited; `services/events.py`):  date,type,label,source
`load_events` reads only the dates (legacy two-column files too). `load_event_calendar` is the STRICT reader for research
(M25.7, the L07 skip rule and report flags): every row needs an ISO date, a known type, a label and an http(s) source,
or it raises — a skip rule must not quietly run on an unsourced or misspelt date.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from pathlib import Path

TYPES = ("budget", "rbi_policy", "fomc", "election", "other")


@dataclass(frozen=True)
class Event:
    day: date
    type: str
    label: str
    source: str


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


def load_event_calendar(path: str | Path) -> list[Event]:
    """Every row, validated; ValueError names the row (1 = first data row) and the field."""
    out: list[Event] = []
    with Path(path).open() as fh:
        for n, row in enumerate(csv.DictReader(fh), start=1):
            r = {k.strip(): (v or "").strip() for k, v in row.items() if k}
            try:
                day = date.fromisoformat(r.get("date", ""))
                if day.isoformat() != r["date"]:
                    raise ValueError
            except ValueError:
                raise ValueError(f"row {n}: date must be YYYY-MM-DD, got {r.get('date')!r}") from None
            if r.get("type") not in TYPES:
                raise ValueError(f"row {n}: type must be one of {', '.join(TYPES)}, got {r.get('type')!r}")
            if not r.get("label"):
                raise ValueError(f"row {n}: label is required")
            if not r.get("source", "").startswith(("https://", "http://")):
                raise ValueError(f"row {n}: source must be an http(s) link to where the date is published")
            out.append(Event(day, r["type"], r["label"], r["source"]))
    return sorted(out, key=lambda e: (e.day, e.type))
