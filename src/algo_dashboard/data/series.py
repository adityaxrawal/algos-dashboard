"""Alternative-data series (e.g. FII/DII net flows, India VIX, any daily number you own) for strategies.

Source of truth is YOUR file: import a CSV (`date,value`, ISO dates) or drop `<series_name>.csv` into the inbox folder. There is
deliberately no built-in scraper of exchange websites. (Dhan's API has no market-wide FII/DII flows — only per-stock holding %.)

Point-in-time rule (no lookahead): a daily number is treated as known only AFTER its date, so a strategy running on 2025-03-05
sees values dated up to 2025-03-04 (`Context.series`). Flows are published after the close; this is the safe reading.
"""

from __future__ import annotations

import io
import math
import re
import shutil
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from ..db import Database
from ..errors import AppError

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_]{0,63}$")
MAX_ROWS = 50_000


def _bad(msg: str, status: int = 400) -> AppError:
    return AppError(msg, error_code="INVALID_PARAMS" if status == 400 else "NOT_FOUND", http_status=status)


def parse_series_csv(text: str) -> pd.Series:
    """`date,value` CSV -> float Series on a DatetimeIndex. ISO dates only, finite numbers, no duplicate dates."""
    lines = [ln for ln in (text or "").strip().splitlines() if ln.strip()]
    if not lines:
        raise _bad("the file is empty")
    header = [h.strip().lower() for h in lines[0].split(",")]
    if header != ["date", "value"]:
        raise _bad("header must be exactly: date,value")
    if len(lines) == 1:
        raise _bad("the file has no data rows")
    if len(lines) - 1 > MAX_ROWS:
        raise _bad(f"more than {MAX_ROWS} rows")
    dates, values = [], []
    for n, ln in enumerate(lines[1:], start=2):
        parts = [p.strip() for p in ln.split(",")]
        if len(parts) != 2:
            raise _bad(f"line {n}: expected date,value")
        try:
            d = date.fromisoformat(parts[0])
        except ValueError as exc:
            raise _bad(f"line {n}: date must be YYYY-MM-DD") from exc
        try:
            v = float(parts[1])
        except ValueError as exc:
            raise _bad(f"line {n}: value must be a number") from exc
        if not math.isfinite(v):
            raise _bad(f"line {n}: value must be finite")
        dates.append(pd.Timestamp(d))
        values.append(v)
    s = pd.Series(values, index=pd.DatetimeIndex(dates), dtype="float64").sort_index()
    if s.index.has_duplicates:
        raise _bad("duplicate dates in the file")
    return s


class SeriesStore:
    def __init__(self, db: Database, inbox_dir: str | Path | None = None) -> None:
        self.db = db
        self.inbox = Path(inbox_dir) if inbox_dir else None

    @staticmethod
    def check_name(name: str) -> str:
        if not NAME_RE.match(name or ""):
            raise _bad("series name must be lowercase letters, digits or '_' (1-64 chars, starting with a letter or digit)")
        return name

    def put(self, name: str, series: pd.Series, source: str = "manual") -> dict[str, Any]:
        self.check_name(name)
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.db.transaction() as conn:
            conn.executemany(
                "INSERT INTO data_series (name, date, value, source, updated_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(name, date) DO UPDATE SET value=excluded.value, source=excluded.source, updated_at=excluded.updated_at",
                [(name, ts.strftime("%Y-%m-%d"), float(v), source, now) for ts, v in series.items()],
            )
        return {"name": name, "rows": len(series), "first": series.index.min().strftime("%Y-%m-%d"),
                "last": series.index.max().strftime("%Y-%m-%d"), "source": source}

    def import_csv(self, name: str, text: str, source: str = "csv import") -> dict[str, Any]:
        return self.put(name, parse_series_csv(text), source)

    def get(self, name: str) -> pd.Series:
        with self.db.connection() as conn:
            rows = conn.execute("SELECT date, value FROM data_series WHERE name = ? ORDER BY date", (name,)).fetchall()
        return pd.Series([r["value"] for r in rows], index=pd.to_datetime([r["date"] for r in rows]), dtype="float64", name=name)

    def list(self) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT name, COUNT(*) AS rows, MIN(date) AS first, MAX(date) AS last, MAX(source) AS source, MAX(updated_at) AS updated_at "
                "FROM data_series GROUP BY name ORDER BY name").fetchall()
        return [dict(r) for r in rows]

    def delete(self, name: str) -> None:
        with self.db.transaction() as conn:
            n = conn.execute("DELETE FROM data_series WHERE name = ?", (name,)).rowcount
        if n == 0:
            raise _bad(f"Unknown series {name!r}", 404)

    def load_many(self, names: list[str]) -> dict[str, pd.Series]:
        have = {s["name"] for s in self.list()}
        missing = [n for n in names if n not in have]
        if missing:
            raise AppError(f"unknown data series: {', '.join(missing)} (import them in F6 first)", error_code="PRECONDITION_FAILED", http_status=412)
        return {n: self.get(n) for n in names}

    def import_inbox(self) -> dict[str, Any]:
        """Import every `<name>.csv` in the inbox folder; successes move to `done/`, failures stay for you to fix."""
        out: dict[str, Any] = {"imported": [], "failed": []}
        if self.inbox is None or not self.inbox.exists():
            return out
        for path in sorted(self.inbox.glob("*.csv")):
            try:
                res = self.import_csv(path.stem, path.read_text(), source=f"inbox: {path.name}")
            except AppError as exc:
                out["failed"].append({"file": path.name, "error": str(exc)})
                continue
            done = self.inbox / "done"
            done.mkdir(exist_ok=True)
            shutil.move(str(path), str(done / path.name))
            out["imported"].append(res)
        return out


__all__ = ["SeriesStore", "io", "parse_series_csv"]
