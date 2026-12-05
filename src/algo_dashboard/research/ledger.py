"""Research ledger (QS-SIG-05): every hypothesis test run, failures included, in ``docs/research/ledger.md``.

Append only. A row's ``config`` is a hash of the exact configuration; the number of distinct hashes per
pre-registration is the trial count the Deflated Sharpe needs (``research/overfitting.py``). A ``final`` row marks
the single hold-out run a pre-registration is allowed (see ``research/holdout.py``).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from ..clock import Clock, RealClock
from ._mdtable import append_row, rows

HEADER = """# Research ledger

Every signal or strategy test run, including failures (QS-SIG-05). Append only: never edit or delete a row; a wrong
row gets a correction row. `config` is a hash of the exact configuration: distinct hashes per prereg = the number of
trials for the Deflated Sharpe. `run` is `research`, `final` (the one hold-out run), `ui` (started from the dashboard) or `ui-holdout-read` (a dashboard run that read the hold-out window). Written by
`algo_dashboard.research` (see `docs/research/README.md`); a hand-written row follows the same columns.

| date | prereg | run | config | what changed | window | result | decision |
|---|---|---|---|---|---|---|---|
"""
CELLS = 8


def config_hash(config: dict) -> str:
    return hashlib.sha256(json.dumps(config, sort_keys=True, default=str).encode()).hexdigest()[:10]


class ResearchLedger:
    def __init__(self, path: str | Path, *, clock: Clock | None = None) -> None:
        self.path = Path(path)
        self.clock = clock or RealClock()

    def record(self, prereg: str, config: dict, what_changed: str, window: str, result: str, decision: str, *,
               final: bool = False, run: str | None = None) -> None:
        """``run`` overrides the run kind: ``ui`` (a run started from the dashboard) or ``ui-holdout-read``."""
        if not prereg.strip():
            raise ValueError("a ledger row needs a prereg id")
        cfg = f"{config_hash(config)} {json.dumps(config, sort_keys=True, default=str)}"
        append_row(self.path, HEADER, [self.clock.today_ist().isoformat(), prereg, run or ("final" if final else "research"),
                                       cfg, what_changed, window, result, decision])

    def rows(self, prereg: str | None = None) -> list[dict]:
        names = ["date", "prereg", "run", "config", "what_changed", "window", "result", "decision"]
        out = [dict(zip(names, r, strict=True)) for r in rows(self.path, CELLS)]
        return [r for r in out if prereg is None or r["prereg"] == prereg]

    def trials(self, prereg: str) -> int:
        return len({r["config"].split(" ", 1)[0] for r in self.rows(prereg)})

    def has_final(self, prereg: str) -> bool:
        return any(r["run"] == "final" for r in self.rows(prereg))
