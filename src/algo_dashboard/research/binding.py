"""Which pre-registration and hold-out start belong to a strategy, and where that pre-registration stands.

The binding lives in ``docs/research/prereg/registry.json`` (written when a prereg is approved)::

    {"default_holdout_start": "2025-12-01",
     "strategies": {"<strategy_id>": {"prereg": "<prereg id>", "holdout_start": "2025-12-01"}}}

The gate state is read from the research ledger, never stored twice: the §6.2 gate row written by
``algod strategy-test`` carries the verdict, and a ``final`` row means the one hold-out run was taken.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .ledger import ResearchLedger

GATE_MARK = "§6.2 gate"  # what_changed prefix of the verdict row `strategy-test` writes


@dataclass(frozen=True)
class Binding:
    strategy_id: str
    prereg: str
    holdout_start: date


@dataclass(frozen=True)
class Registry:
    bindings: dict[str, Binding]
    default_holdout_start: date | None

    @classmethod
    def load(cls, path: str | Path) -> Registry:
        p = Path(path)
        if not p.exists():
            return cls({}, None)
        raw = json.loads(p.read_text(encoding="utf-8"))
        default = raw.get("default_holdout_start")
        out: dict[str, Binding] = {}
        for sid, entry in (raw.get("strategies") or {}).items():
            out[sid] = Binding(sid, str(entry["prereg"]), date.fromisoformat(str(entry.get("holdout_start") or default)))
        return cls(out, date.fromisoformat(default) if default else None)

    def binding(self, strategy_id: str) -> Binding | None:
        return self.bindings.get(strategy_id)


def gate_status(ledger: ResearchLedger, prereg: str) -> str:
    """``open`` (no verdict yet, or inconclusive) · ``passed`` · ``failed`` (closed for good) · ``spent`` (final run taken)."""
    rows = ledger.rows(prereg)
    if any(r["run"] == "final" for r in rows):
        return "spent"
    verdicts = [r["decision"] for r in rows if r["what_changed"].startswith(GATE_MARK) and r["decision"] in ("pass", "fail")]
    if not verdicts:
        return "open"
    return "passed" if verdicts[-1] == "pass" else "failed"
