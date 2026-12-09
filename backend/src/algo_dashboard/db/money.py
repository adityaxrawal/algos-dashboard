"""M32.8 — money in SQLite as decimal strings (CLAUDE.md rule 7).

`to_db` is what every writer of a money column passes to SQLite; `from_db` is how code reads one back. A float is
written as `str(Decimal(repr(x)))` — the shortest text that round-trips to the same float — so a value computed in
float is stored exactly as it was, and a Decimal is stored as written."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any


def to_db(x: Any) -> str | None:
    if x is None:
        return None
    if isinstance(x, bool):
        raise TypeError(f"not a money value: {x!r}")
    if isinstance(x, Decimal):
        return str(x)
    if isinstance(x, int):
        return str(x)
    if isinstance(x, float):
        return str(Decimal(repr(x)))
    try:
        return str(Decimal(str(x).strip()))
    except InvalidOperation as exc:
        raise ValueError(f"not a money value: {x!r}") from exc


def from_db(v: Any) -> Decimal | None:
    if v is None:
        return None
    if isinstance(v, float):
        return Decimal(repr(v))
    return Decimal(str(v))
