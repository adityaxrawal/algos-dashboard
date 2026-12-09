"""Strategy library catalog (M27.8): one row per strategy, joined from what already exists — the plugin registry,
`docs/research/prereg/registry.json`, the prereg's gate-spec, the research ledger and the promotion gate. Nothing here
names a strategy: a new plugin appears when it is registered, and its research state when its prereg is bound.

Stages (the library funnel): draft (no prereg) -> registered (prereg, no verdict) -> gate failed | gate passed ->
promotable (gate passed + paper sessions + approved review); hold-out spent once the final run is taken; plugin missing
when registry.json binds an id no plugin provides.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from ..data.layout import DataLayout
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


def _instrument(spec: Any) -> str:
    if spec.sleeve == "equity":
        return "stocks"
    fno = spec.fno or {}
    parts = [x for x, on in (("options", fno.get("options", True)), ("futures", fno.get("futures"))) if on]
    return "index " + " + ".join(parts)


def _latest_runs(db, sid: str, holdout: bool = False) -> dict[str, dict[str, Any]]:
    """underlying key -> the newest gate_runs row of the strategy (any status), with its batch's source: §6.2 gate runs,
    or with `holdout` the §6.3 hold-out runs (batches requested by 'holdout' / 'holdout-cli', M31.2)."""
    with db.connection() as conn:
        rows = conn.execute(
            "SELECT r.*, b.requested_by FROM gate_runs r JOIN gate_batches b ON b.id = r.batch_id WHERE r.strategy_id = ? "  # nosec B608 - placeholders / constant identifiers only
            f"AND b.requested_by {'' if holdout else 'NOT '}LIKE 'holdout%' "
            "ORDER BY COALESCE(r.finished_at, r.started_at, b.created_at), r.id", (sid,)).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        m = json.loads(r["metrics"]) if r["metrics"] else {}
        out[r["underlying"]] = {"run_id": r["id"], "batch_id": r["batch_id"], "status": r["status"], "verdict": r["verdict"],
                                "checks": json.loads(r["checks"]) if r["checks"] else None, "selected": m.get("selected"),
                                "trials": m.get("trials"), "finished_at": r["finished_at"], "error": r["error"],
                                "source": r["requested_by"], "imported": bool(m.get("imported_from"))}
    return out


def _probe_ids(strategy: str) -> set[str]:
    """Probe ids the probe file assigns to the strategy (reports written before probes carried `strategy` lack it)."""
    from ..data import fno_coverage

    try:
        body = json.loads(Path(fno_coverage.DEFAULT_PROBES).read_text())
    except (OSError, ValueError):
        return set()
    return {p["id"] for p in body.get("probes", []) if p.get("strategy") == strategy and "id" in p}


def data_coverage(spec: Any, data_dir: Path) -> dict[str, Any]:
    """M30.1: options -> the lowest grid-point coverage of this strategy's probes in the latest `fno-coverage` report of
    the underlying; futures only -> whether the signal bars exist; equity -> universe members with bars."""
    from ..data.store import BarStore

    store = BarStore(data_dir)
    if spec.sleeve == "fno":
        fno = spec.fno or {}
        if not fno.get("options", True):
            sym = (spec.signal_symbol or "").upper()
            have = int(bool(sym) and Path(store._path(sym, spec.timeframe)).exists())
            return {"kind": "signal", "have": have, "total": 1, "note": "" if have else f"no {spec.timeframe} bars for {sym}"}
        ul = spec.underlyings()[0]
        reports = sorted((DataLayout(data_dir).reports()).glob(f"fno-coverage-{ul}-*.json"))
        if not reports:
            return {"kind": "option_legs", "pct": None, "report": None, "note": f"no fno-coverage report for {ul}"}
        try:
            probes = json.loads(reports[-1].read_text()).get("probes") or []
        except (OSError, ValueError):
            return {"kind": "option_legs", "pct": None, "report": reports[-1].name, "note": "coverage report unreadable"}
        ids = _probe_ids(spec.strategy)
        mine = [p.get("covered_pct") for p in probes
                if (p.get("strategy") == spec.strategy or p.get("id") in ids) and p.get("covered_pct") is not None]
        if not mine:
            return {"kind": "option_legs", "pct": None, "report": reports[-1].name,
                    "note": "no coverage probe for this strategy in the report"}
        return {"kind": "option_legs", "pct": float(min(mine)), "report": reports[-1].name, "note": ""}
    from .universes import load_point_in_time

    try:
        members = sorted(set(load_point_in_time(data_dir, spec.universe).members_over(spec.from_, spec.to)))
    except Exception as exc:  # noqa: BLE001 - a missing universe is shown, not raised
        return {"kind": "symbols", "have": 0, "total": 0, "note": f"universe {spec.universe}: {exc}"}
    have = sum(1 for m in members if Path(store._path(m, spec.timeframe)).exists())
    return {"kind": "symbols", "have": have, "total": len(members), "note": ""}


def holdout_ready(states: dict[str, dict[str, Any]], key: str) -> dict[str, Any]:
    """Whether the line's one §6.3 hold-out run may start (M31.2): after a §6.2 pass, never twice."""
    st = states.get(key) or {"gate": None, "final": None}
    if st["final"]:
        return {"ok": False, "why": f"already had its hold-out run ({st['final']}); it is never repeated"}
    if st["gate"] == "fail":
        return {"ok": False, "why": "failed §6.2: closed"}
    if st["gate"] != "pass":
        return {"ok": False, "why": "no §6.2 pass yet"}
    return {"ok": True, "why": ""}


def _lines(db, sid: str, spec: Any, data_dir: Path, ledger: ResearchLedger, prereg: str) -> list[dict[str, Any]]:
    from ..research.binding import underlying_states
    from . import gated_paper
    from .gate_batch import already_gated

    uls = spec.underlyings() if spec.sleeve == "fno" else []
    keys = uls if len(uls) > 1 else [""]
    runs, holdouts, states = _latest_runs(db, sid), _latest_runs(db, sid, holdout=True), underlying_states(ledger, prereg)
    out = []
    for k in keys:
        one = spec.for_underlying(k or None)
        label = k or (uls[0] if uls else str(spec.universe))
        out.append({"key": k, "label": label, "run": runs.get(k), "coverage": data_coverage(one, data_dir),
                    "gated": already_gated(ledger, prereg, k), "holdout": holdouts.get(k),
                    "holdout_ready": holdout_ready(states, k),
                    "paper": gated_paper.readiness(db, ledger.path.parent, sid, k)})
    return out


def trials_total(rows: list[dict[str, Any]]) -> int:
    """Library-wide trials (owner Q1: shown beside the per-prereg count): each prereg counted once."""
    return sum({(r["prereg"] or {}).get("id"): r["trials"] for r in rows if r.get("prereg")}.values())


def library_catalog(db, repo_root: Path | None = None, research_dir: Path | None = None,
                    data_dir: Path | None = None) -> list[dict[str, Any]]:
    root = Path(repo_root or REPO_ROOT)
    research = Path(research_dir) if research_dir is not None else root / "docs" / "research"
    plugins.discover()
    reg = Registry.load(research / "prereg" / "registry.json")
    ledger = ResearchLedger(research / "ledger.md")
    if data_dir is None:
        from ..config import Settings

        data_dir = Settings.load().data_dir
    out = []
    for sid in sorted(set(plugins.ids()) | set(reg.bindings)):
        row: dict[str, Any] = {"strategy_id": sid, **_plugin(plugins.get(sid), sid)}
        b = reg.binding(sid)
        row.update({"instrument": None, "lines": []})
        if b is None:
            row.update({"prereg": None, "trials": 0, "gate": None})
        else:
            row["prereg"] = _prereg(research, b.prereg, b.holdout_start, row["version"])
            if row["prereg"]["error"] is None:
                spec, _ = load_prereg(research, b.prereg)
                row["instrument"] = _instrument(spec)
                row["lines"] = _lines(db, sid, spec, Path(data_dir), ledger, b.prereg)
            else:  # no gate-spec (a pre-M27 prereg): still show what was gated, e.g. an imported verdict
                from .gate_batch import already_gated

                holds = _latest_runs(db, sid, holdout=True)
                row["lines"] = [{"key": k, "label": k or b.prereg, "run": run, "gated": already_gated(ledger, b.prereg, k),
                                 "coverage": {"kind": "unknown", "pct": None, "note": "the prereg has no loadable gate-spec"},
                                 "holdout": holds.get(k),
                                 "holdout_ready": {"ok": False, "why": "the prereg has no loadable gate-spec"},
                                 "paper": {"ok": False, "why": "the prereg has no loadable gate-spec", "deployment_id": None}}
                                for k, run in _latest_runs(db, sid).items()]
            row["trials"] = ledger.trials(b.prereg)
            row["gate"] = {"status": gate_status(ledger, b.prereg), "latest": _latest_gate(ledger, b.prereg)}
        row["promotion"] = promotion.gate_status(db, sid, repo_root=root)
        row["stage"] = _stage(row)
        out.append(row)
    return out
