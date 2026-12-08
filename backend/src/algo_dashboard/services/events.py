"""PAR-7 — the event calendar (`config/events.csv`): dates event-aware strategies skip (Budget, RBI, elections, FOMC).

The file stays the source of truth and stays readable by `data/events.load_events` (it only needs a `date` column). The
UI writes it directly (owner decision 2026-12-05); every save is validated and leaves an `audit_log` row.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from ..errors import AppError, atomic_write_text

TYPES = ("budget", "rbi_policy", "fomc", "election", "other")
COLUMNS = ("date", "type", "label", "source")
MAX_ROWS = 2000
USED_BY = [
    "Event-aware strategies skip these dates (data/events.py `load_events`); the first user will be the library's weekly credit spread (L07) skip rule, read strictly by `load_event_calendar` (plan M25.7).",
    "Nothing consumes the file yet, so editing it changes no running strategy today.",
]


def _bad(message: str) -> AppError:
    return AppError(message, error_code="INVALID_PARAMS", http_status=400)


def infer_type(label: str) -> str:
    low = label.lower()
    if "budget" in low:
        return "budget"
    if "rbi" in low:
        return "rbi_policy"
    if "fomc" in low:
        return "fomc"
    if "election" in low:
        return "election"
    return "other"


def _row(raw: dict[str, Any]) -> dict[str, str]:
    label = (raw.get("label") or "").strip()
    typ = (raw.get("type") or "").strip() or infer_type(label)
    return {"date": (raw.get("date") or "").strip(), "type": typ, "label": label, "source": (raw.get("source") or "").strip()}


def _read(text: str) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or "date" not in [f.strip() for f in reader.fieldnames]:
        raise _bad("events CSV needs a 'date' header column (date,type,label,source)")
    return [_row({k.strip(): v for k, v in r.items() if k}) for r in reader if any((v or "").strip() for v in r.values())]


def validate(items: list[dict[str, Any]]) -> list[dict[str, str]]:
    if len(items) > MAX_ROWS:
        raise _bad(f"at most {MAX_ROWS} events")
    out: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for n, raw in enumerate(items, start=1):
        r = _row(raw)
        try:
            if date.fromisoformat(r["date"]).isoformat() != r["date"]:
                raise ValueError
        except ValueError:
            raise _bad(f"row {n}: date must be YYYY-MM-DD (IST calendar day), got {r['date']!r}") from None
        if r["type"] not in TYPES:
            raise _bad(f"row {n}: type must be one of {', '.join(TYPES)}, got {r['type']!r}")
        if not r["label"] or len(r["label"]) > 120:
            raise _bad(f"row {n}: label is required and at most 120 characters")
        if r["source"] and not (r["source"].startswith(("https://", "http://")) and len(r["source"]) <= 300):
            raise _bad(f"row {n}: source must be an http(s) link of at most 300 characters")
        if (r["date"], r["type"]) in seen:
            raise _bad(f"row {n}: duplicate {r['type']} event on {r['date']}")
        seen.add((r["date"], r["type"]))
        out.append(r)
    return sorted(out, key=lambda r: (r["date"], r["type"]))


def load(path: Path) -> list[dict[str, str]]:
    """Rows of the file (legacy `date,label` files get a type inferred from the label); `[]` when it does not exist."""
    p = Path(path)
    if not p.exists():
        return []
    reader = csv.DictReader(io.StringIO(p.read_text()))
    rows = [_row({k.strip(): v for k, v in r.items() if k}) for r in reader]
    return sorted((r for r in rows if r["date"]), key=lambda r: (r["date"], r["type"]))


def parse_csv(text: str) -> list[dict[str, str]]:
    """Import preview: validated rows from pasted CSV (`date,label` or `date,type,label,source`). Writes nothing."""
    return validate(_read(text))


def _diff(old: list[dict[str, str]], new: list[dict[str, str]]) -> dict[str, int]:
    o = {(r["date"], r["type"]): r for r in old}
    n = {(r["date"], r["type"]): r for r in new}
    return {
        "added": len(n.keys() - o.keys()),
        "removed": len(o.keys() - n.keys()),
        "changed": sum(1 for k in n.keys() & o.keys() if (n[k]["label"], n[k]["source"]) != (o[k]["label"], o[k]["source"])),
    }


def save(path: Path, items: list[dict[str, Any]], db: Any, *, actor: str = "api") -> list[dict[str, str]]:
    rows = validate(items)
    p = Path(path)
    before = load(p)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    text = buf.getvalue()
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(p, text)
    details = {**_diff(before, rows), "rows": len(rows), "sha256": hashlib.sha256(text.encode()).hexdigest()}
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO audit_log (actor, action, target, details_json, ts_utc) VALUES (?, 'events.update', ?, ?, ?)",
            (actor, "config/events.csv", json.dumps(details), datetime.now(timezone.utc).isoformat()),
        )
    return rows
