"""Write docs/operations/data-commands-reference.md from the algod parser (fix plan P5-4). `--check` only compares."""

from __future__ import annotations

import sys
from pathlib import Path

from algo_dashboard.cli.docgen import render

TARGET = Path(__file__).resolve().parents[2] / "docs" / "operations" / "data-commands-reference.md"

if __name__ == "__main__":
    text = render()
    if "--check" in sys.argv:
        sys.exit(0 if TARGET.exists() and TARGET.read_text() == text else 1)
    TARGET.write_text(text)
    print(f"wrote {TARGET}")
