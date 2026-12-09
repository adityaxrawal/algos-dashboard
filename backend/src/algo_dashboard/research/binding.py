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


def row_underlying(row: dict) -> str:
    """The underlying a ledger row was run for ('' = the spec's only underlying, or an equity universe)."""
    try:
        cfg = json.loads(row["config"].split(" ", 1)[1])
    except (IndexError, ValueError):
        return ""
    return str(cfg.get("underlying") or "") if isinstance(cfg, dict) else ""


def underlying_states(ledger: ResearchLedger, prereg: str) -> dict[str, dict[str, str | None]]:
    """Per underlying: the latest §6.2 verdict (`pass`/`fail`, None = none or inconclusive) and the hold-out run's
    result (`final`: `pass`/`fail`, None = not taken). M31.2: each underlying has its own gate and hold-out run."""
    out: dict[str, dict[str, str | None]] = {}
    for r in ledger.rows(prereg):
        st = out.setdefault(row_underlying(r), {"gate": None, "final": None})
        if r["run"] == "final":
            st["final"] = r["decision"] if r["decision"] in ("pass", "fail") else "fail"
        elif r["what_changed"].startswith(GATE_MARK) and r["decision"] in ("pass", "fail"):
            st["gate"] = r["decision"]
    return {k: v for k, v in out.items() if v["gate"] or v["final"]}


def gate_status(ledger: ResearchLedger, prereg: str) -> str:
    """``open`` (no verdict yet, or inconclusive) · ``passed`` (an underlying passed §6.2 and still awaits its hold-out
    run) · ``failed`` (every verdict failed: closed for good) · ``spent`` (every passed underlying had its hold-out run)."""
    states = underlying_states(ledger, prereg).values()
    if any(s["gate"] == "pass" and s["final"] is None for s in states):
        return "passed"
    if any(s["final"] for s in states):
        return "spent"
    if any(s["gate"] for s in states):
        return "failed"
    return "open"
