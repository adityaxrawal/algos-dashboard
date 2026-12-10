"""Rule 7 / fix plan P1-1: "today" comes from `clock.py` (IST), never the machine's wall clock."""

from __future__ import annotations

import re

from algo_dashboard.paths import BACKEND_ROOT

PKG = BACKEND_ROOT / "src" / "algo_dashboard"
WALL_CLOCK = re.compile(r"\b(?:date\.today|datetime\.(?:now|utcnow|today))\(")


def test_only_clock_py_reads_the_wall_clock():
    hits = [f"{p.relative_to(PKG)}:{n}: {line.strip()}"
            for p in sorted(PKG.rglob("*.py")) if p.name != "clock.py" or p.parent != PKG
            for n, line in enumerate(p.read_text().splitlines(), 1) if WALL_CLOCK.search(line)]
    assert hits == [], "use clock.py (RealClock().today_ist() or an injected Clock):\n" + "\n".join(hits)
