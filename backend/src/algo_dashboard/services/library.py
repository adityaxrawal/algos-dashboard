"""Strategy library catalog (M27.8): one row per strategy, joined from what already exists — the plugin registry,
`docs/research/prereg/registry.json`, the prereg's gate-spec, the research ledger and the promotion gate. Nothing here
names a strategy: a new plugin appears when it is registered, and its research state when its prereg is bound.

Stages (the library funnel): draft (no prereg) -> registered (prereg, no verdict) -> gate failed | gate passed ->
promotable (gate passed + paper sessions + approved review); hold-out spent once the final run is taken; plugin missing
when registry.json binds an id no plugin provides.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from ..paths import REPO_ROOT
from ..research.binding import GATE_MARK, Registry, gate_status
from ..research.gate_spec import GateSpecError, load_prereg
from ..research.ledger import ResearchLedger
from ..strategies import registry as plugins
from . import promotion


def _plugin(cls: type | None, sid: str) -> dict[str, Any]:
    if cls is None:
        return {"name": sid, "version": None, "summary": "", "segments": [], "timeframes": [], "params_schema": None,
                "plugin_missing": True}
    model = getattr(cls, "params_model", None)
    return {"name": str(getattr(cls, "name", sid)), "version": str(getattr(cls, "version", "0.0.0")),
            "summary": str(getattr(cls, "summary", "") or ""), "segments": list(getattr(cls, "segments", ()) or ()),
            "timeframes": list(getattr(cls, "timeframes", ()) or ()),
            "params_schema": model.model_json_schema() if model is not None else None, "plugin_missing": False}


def _prereg(research: Path, prereg_id: str, holdout_start: Any, plugin_version: str | None) -> dict[str, Any]:
    row: dict[str, Any] = {"id": prereg_id, "holdout_start": holdout_start.isoformat() if holdout_start else None,
                           "sleeve": None, "spec_version": None, "version_matches": None, "grid_points": None,
                           "window": None, "hash": None, "error": None}
    try:
        spec, digest = load_prereg(research, prereg_id)
    except GateSpecError as exc:
        row["error"] = str(exc)
        return row
    row.update({"sleeve": spec.sleeve, "spec_version": spec.version, "version_matches": spec.version == plugin_version,
                "grid_points": math.prod(len(v) for v in spec.grid.values()),
                "window": f"{spec.from_}..{spec.to}", "hash": digest[:12]})
    return row


def _latest_gate(ledger: ResearchLedger, prereg_id: str) -> dict[str, Any] | None:
    rows = [r for r in ledger.rows(prereg_id) if r["what_changed"].startswith(GATE_MARK)]
    if not rows:
        return None
    r = rows[-1]
    return {"date": r["date"], "decision": r["decision"], "result": r["result"], "config": r["config"].split(" ", 1)[0]}


def _stage(row: dict[str, Any]) -> str:
    if row["plugin_missing"]:
        return "plugin missing"
    if row["prereg"] is None:
        return "draft"
    status = row["gate"]["status"]
    if status == "spent":
        return "hold-out spent"
    if status == "failed":
        return "gate failed"
    if status == "passed":
        return "promotable" if row["promotion"]["passed"] else "gate passed"
    return "registered"


def library_catalog(db, repo_root: Path | None = None, research_dir: Path | None = None) -> list[dict[str, Any]]:
    root = Path(repo_root or REPO_ROOT)
    research = Path(research_dir) if research_dir is not None else root / "docs" / "research"
    plugins.discover()
    reg = Registry.load(research / "prereg" / "registry.json")
    ledger = ResearchLedger(research / "ledger.md")
    out = []
    for sid in sorted(set(plugins.ids()) | set(reg.bindings)):
        row: dict[str, Any] = {"strategy_id": sid, **_plugin(plugins.get(sid), sid)}
        b = reg.binding(sid)
        if b is None:
            row.update({"prereg": None, "trials": 0, "gate": None})
        else:
            row["prereg"] = _prereg(research, b.prereg, b.holdout_start, row["version"])
            row["trials"] = ledger.trials(b.prereg)
            row["gate"] = {"status": gate_status(ledger, b.prereg), "latest": _latest_gate(ledger, b.prereg)}
        row["promotion"] = promotion.gate_status(db, sid, repo_root=root)
        row["stage"] = _stage(row)
        out.append(row)
    return out
