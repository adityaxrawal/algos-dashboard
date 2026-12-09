"""Research discipline for runs started from the dashboard (frontend plan PRC-1, PRC-2).

* **Hold-out guard (PRC-1)** — a run of a pre-registered strategy whose window reaches the locked hold-out is refused
  (``HOLDOUT_LOCKED``, 409) unless its prereg has a recorded §6.2 pass and has not had its final run; every allowed
  read is logged to the ledger as ``ui-holdout-read``. A strategy without a prereg is not blocked, but its run is
  flagged as a hold-out read.
* **Trial counting (PRC-2)** — every run of a pre-registered strategy appends one ledger row per *distinct*
  configuration (same hashing as the CLI), so the Deflated Sharpe's trial count includes dashboard runs. An optimiser
  grid of 9 is 9 trials; a repeat adds none.

Generic: no strategy is named here; the strategy -> prereg binding is ``docs/research/prereg/registry.json``.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from ..clock import RealClock
from ..errors import AppError
from ..research.binding import Binding, Registry, gate_status
from ..research.ledger import ResearchLedger, config_hash
from ..research.optimizer import sample_combinations

_LOCK = threading.Lock()


@dataclass(frozen=True)
class TrialPlan:
    strategy_id: str
    binding: Binding | None
    start: str
    end: date
    configs: list[dict[str, Any]]


def _strip(config: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in config.items() if k != "run_id"}


class ResearchGuard:
    def __init__(self, research_dir: str | Path, *, ledger: ResearchLedger | None = None) -> None:
        self.dir = Path(research_dir)
        self.ledger = ledger or ResearchLedger(self.dir / "ledger.md")

    @property
    def registry(self) -> Registry:  # re-read each time: approving a prereg needs no restart
        return Registry.load(self.dir / "prereg" / "registry.json")

    # ---- plans -------------------------------------------------------------------------------

    def _plan(self, config: dict[str, Any], configs: list[dict[str, Any]]) -> TrialPlan:
        return TrialPlan(config["strategy_id"], self.registry.binding(config["strategy_id"]), str(config["from"]),
                         date.fromisoformat(str(config["to"])), configs)

    def plan_backtest(self, config: dict[str, Any]) -> TrialPlan:
        return self._plan(config, [_strip(config)])

    def plan_research(self, rc: dict[str, Any]) -> TrialPlan:
        base = _strip(rc["base"])
        combos, _info = sample_combinations(rc["param_ranges"], rc["method"], rc["max_iterations"], rc["seed"])
        configs = [{**base, "params": {**(base.get("params") or {}), **combo}} for combo in combos]
        return self._plan(base, configs)

    # ---- hold-out ----------------------------------------------------------------------------

    def _reads_holdout(self, plan: TrialPlan) -> bool:
        start = plan.binding.holdout_start if plan.binding else self.registry.default_holdout_start
        return start is not None and plan.end >= start

    def _refusal(self, plan: TrialPlan) -> str | None:
        b = plan.binding
        if b is None or plan.end < b.holdout_start:
            return None
        status = gate_status(self.ledger, b.prereg)
        lock = f"The hold-out window (from {b.holdout_start}) of {b.prereg} is locked"
        if status == "spent":  # M31 (owner 2026-12-09): readable once the hold-out run was taken; each read is logged
            return None
        if status == "failed":
            return f"{lock} for good: the prereg failed §6.2 and is closed (a new attempt needs a new prereg with a later hold-out)."
        if status == "passed":
            return (f"{lock} until its one §6.3 hold-out run is taken (F13 LIBRARY → RUN HOLD-OUT, or "
                    f"`algod library holdout {plan.strategy_id}`). End the run before {b.holdout_start}.")
        return f"{lock} until the prereg passes §6.2 (algod strategy-test). End the run before {b.holdout_start}."

    def check(self, plan: TrialPlan) -> dict[str, Any]:
        reason = self._refusal(plan)
        if reason:
            b = plan.binding
            raise AppError(reason, error_code="HOLDOUT_LOCKED", http_status=409,
                           details={"strategy_id": plan.strategy_id, "prereg": b.prereg if b else None,
                                    "holdout_start": str(b.holdout_start) if b else None})
        return {"holdout_read": self._reads_holdout(plan)}

    # ---- counting ----------------------------------------------------------------------------

    def _known(self, prereg: str) -> set[str]:
        return {r["config"].split(" ", 1)[0] for r in self.ledger.rows(prereg)}

    def preview(self, plan: TrialPlan) -> dict[str, Any]:
        b = plan.binding
        reason = self._refusal(plan)
        out: dict[str, Any] = {
            "prereg": b.prereg if b else None, "status": gate_status(self.ledger, b.prereg) if b else None,
            "holdout_start": str(b.holdout_start) if b else None, "reads_holdout": self._reads_holdout(plan),
            "locked": reason is not None, "reason": reason, "trials_recorded": 0, "new_trials": 0,
        }
        if b:
            known = self._known(b.prereg)
            out["trials_recorded"] = len(known)
            out["new_trials"] = len({config_hash(c) for c in plan.configs} - known)
        return out

    def commit(self, plan: TrialPlan, kind: str, run_id: str) -> None:
        """Append the ledger rows for a run that was accepted (call after :meth:`check`)."""
        b = plan.binding
        window = f"{plan.start}..{plan.end}"
        if b is None:
            exp_path = self.dir / "exploration.md"
            with _LOCK:
                if not exp_path.exists():
                    exp_path.write_text(
                        "# Exploration Log (unregistered strategies)\n\n"
                        "| date | strategy | run | config_hash | window | run_id |\n"
                        "|---|---|---|---|---|---|\n",
                        encoding="utf-8",
                    )
                today = RealClock().today_ist().isoformat()
                with exp_path.open("a", encoding="utf-8") as fh:
                    for cfg in plan.configs:
                        fh.write(f"| {today} | {plan.strategy_id} | ui-{kind} | {config_hash(cfg)} | {window} | {run_id} |\n")
            return
        with _LOCK:
            known = self._known(b.prereg)
            for cfg in plan.configs:
                h = config_hash(cfg)
                if h in known:
                    continue
                known.add(h)
                self.ledger.record(b.prereg, cfg, f"dashboard {kind} {run_id}", window, f"queued from the dashboard ({run_id})",
                                   "trial", run="ui")
            if plan.end >= b.holdout_start:
                self.ledger.record(b.prereg, plan.configs[0], f"dashboard {kind} {run_id} read the hold-out", window,
                                   f"{len(plan.configs)} configuration(s) over the locked window", "logged", run="ui-holdout-read")

    def binding_info(self, strategy_id: str) -> dict[str, Any]:
        b = self.registry.binding(strategy_id)
        if b is None:
            return {"strategy_id": strategy_id, "prereg": None, "holdout_start": None, "status": None,
                    "default_holdout_start": str(self.registry.default_holdout_start) if self.registry.default_holdout_start else None,
                    "trials_recorded": 0}
        return {"strategy_id": strategy_id, "prereg": b.prereg, "holdout_start": str(b.holdout_start),
                "status": gate_status(self.ledger, b.prereg), "default_holdout_start": str(b.holdout_start),
                "trials_recorded": len(self._known(b.prereg))}
