"""Stored point-in-time universes (`<data_dir>/universes/<name>.csv`: symbol,valid_from,valid_to) — see data/universe.py."""

from __future__ import annotations

import csv
import io
import re
from datetime import date
from pathlib import Path
from typing import Any

from ..config import ensure_within
from ..data.universe import PointInTimeUniverse
from ..errors import AppError

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
MAX_ROWS = 20_000
HEADER = ["symbol", "valid_from", "valid_to"]


def _bad(msg: str, status: int = 400) -> AppError:
    return AppError(msg, error_code="INVALID_PARAMS" if status == 400 else "NOT_FOUND", http_status=status)


def _dir(data_dir: Path) -> Path:
    d = data_dir / "universes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _path(data_dir: Path, name: str) -> Path:
    if not NAME_RE.match(name or ""):
        raise _bad("universe name must be 1-40 chars of letters, digits, '_' or '-'")
    base = _dir(data_dir)
    return ensure_within(base / f"{name}.csv", base)


def _parse(text: str) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(text.strip()))
    if [h.strip() for h in (reader.fieldnames or [])] != HEADER:
        raise _bad(f"header must be exactly: {','.join(HEADER)}")
    rows: list[dict[str, str]] = []
    for n, r in enumerate(reader, start=2):
        sym = (r.get("symbol") or "").strip().upper()
        if not sym:
            raise _bad(f"line {n}: symbol is empty")
        try:
            a, b = date.fromisoformat((r.get("valid_from") or "").strip()), date.fromisoformat((r.get("valid_to") or "").strip())
        except ValueError as exc:
            raise _bad(f"line {n}: dates must be YYYY-MM-DD") from exc
        if a > b:
            raise _bad(f"line {n}: valid_from is after valid_to")
        rows.append({"symbol": sym, "valid_from": a.isoformat(), "valid_to": b.isoformat()})
        if len(rows) > MAX_ROWS:
            raise _bad(f"more than {MAX_ROWS} rows")
    if not rows:
        raise _bad("the universe has no rows")
    return rows


def save_universe(data_dir: Path, name: str, csv_text: str) -> dict[str, Any]:
    path = _path(data_dir, name)
    rows = _parse(csv_text)
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=HEADER, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    path.write_text(out.getvalue())
    return {"name": name, "n_rows": len(rows), "n_symbols": len({r["symbol"] for r in rows})}


def list_universes(data_dir: Path) -> list[dict[str, Any]]:
    out = []
    for p in sorted(_dir(data_dir).glob("*.csv")):
        try:
            rows = _parse(p.read_text())
        except (AppError, OSError):
            continue
        out.append({"name": p.stem, "n_rows": len(rows), "n_symbols": len({r["symbol"] for r in rows}),
                    "from": min(r["valid_from"] for r in rows), "to": max(r["valid_to"] for r in rows)})
    return out


def get_universe(data_dir: Path, name: str) -> dict[str, Any]:
    path = _path(data_dir, name)
    if not path.exists():
        raise _bad(f"Unknown universe {name!r}", 404)
    return {"name": name, "rows": _parse(path.read_text())}


def delete_universe(data_dir: Path, name: str) -> None:
    path = _path(data_dir, name)
    if not path.exists():
        raise _bad(f"Unknown universe {name!r}", 404)
    path.unlink()


def load_point_in_time(data_dir: Path, name: str) -> PointInTimeUniverse:
    path = _path(data_dir, name)
    if not path.exists():
        raise _bad(f"Unknown universe {name!r}", 404)
    return PointInTimeUniverse(path)
