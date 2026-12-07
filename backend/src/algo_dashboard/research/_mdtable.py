"""Append-only markdown tables (research ledger, signal register): one row per line, cells escaped."""

from __future__ import annotations

from pathlib import Path


def cell(value: object) -> str:
    text = " ".join(str(value).split())  # newlines and runs of spaces -> one space
    return text.replace("|", "\\|") or "-"


def uncell(text: str) -> str:
    return text.replace("\\|", "|")


def append_row(path: Path, header: str, values: list[object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(header)
    with path.open("a", encoding="utf-8") as fh:
        fh.write("| " + " | ".join(cell(v) for v in values) + " |\n")


def rows(path: Path, n_cells: int) -> list[list[str]]:
    """Data rows (column-name row and separator skipped) as lists of unescaped cells."""
    if not path.exists():
        return []
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.startswith("| ")]
    out = []
    for line in lines[1:]:  # lines[0] is the column-name row
        cells = [uncell(c) for c in line[2:-2].split(" | ")]
        if len(cells) == n_cells:
            out.append(cells)
    return out
