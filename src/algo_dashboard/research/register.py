"""Accepted-signal register (QS-SIG-06): ``docs/research/signals.md``.

A signal enters only through :meth:`SignalRegister.accept`, with a passing §6.1 verdict and a link to its evidence
(the report ``run_signal_test`` wrote). New signals are checked for overlap against every row here (QS-SIG-03).
"""

from __future__ import annotations

from pathlib import Path

from ..clock import Clock, RealClock
from ._mdtable import append_row, rows
from .signals import SignalSpec

HEADER = """# Accepted signals

Signals that passed every signal-acceptance check of `docs/project/quant-system-requirements.md` §6.1 (QS-SIG-06).
Rows are added by `SignalRegister.accept`; a retired signal gets a note below the table, not a deleted row.

| id | version | horizon | kind | accepted | evidence | rationale |
|---|---|---|---|---|---|---|
"""
CELLS = 7


class SignalRegister:
    def __init__(self, path: str | Path, *, clock: Clock | None = None) -> None:
        self.path = Path(path)
        self.clock = clock or RealClock()

    def accepted(self) -> list[dict]:
        out = []
        for r in rows(self.path, CELLS):
            sid, ver, hor, kind, when, evidence, rationale = r
            out.append({"id": sid, "version": int(ver), "horizon": int(hor), "kind": kind, "accepted": when,
                        "evidence": evidence, "rationale": rationale})
        return out

    def accept(self, spec: SignalSpec, *, evidence: str, verdict) -> None:
        if any(e["id"] == spec.id and e["version"] == spec.version for e in self.accepted()):
            raise ValueError(f"{spec.id} v{spec.version} is already in the register")
        if not verdict.passed:
            raise ValueError(f"{spec.id} v{spec.version} did not pass: {'; '.join(verdict.failures)}")
        if not (evidence or "").strip():
            raise ValueError("acceptance needs an evidence link (the signal test report)")
        append_row(self.path, HEADER, [spec.id, spec.version, spec.horizon, spec.kind,
                                       self.clock.today_ist().isoformat(), evidence, spec.rationale])
