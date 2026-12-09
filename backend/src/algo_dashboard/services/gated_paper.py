"""M31.3 — a paper deployment from a gated config (owner decisions 2026-12-09, plan §2).

Only after the line's §6.3 hold-out run passed. The deployment takes the §6.2 pass row's selected parameters (any other
values are a new prereg, so they are refused), the Settings sleeve capital, the spec's instruments (F&O: the signal
index and the underlyings; equity: today's members of the spec's universe) and timeframe, and is stamped with that
row's config hash — the PRC-4 link that lets its paper sessions count toward promotion. One per underlying, one open at a
time; it is created, not started (the owner checks the preflight in F1 and starts it).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..research.binding import underlying_states
from ..research.ledger import ResearchLedger
from . import app_settings
from .holdout_run import _refuse, gate_pass, resolve_line

OPEN_STATES = ("created", "preflight", "running", "pausing", "paused", "stopping", "errored")  # errored may hold positions


def _open_deployment(db, config_hash: str) -> str | None:
    marks = ",".join("?" for _ in OPEN_STATES)
    with db.connection() as conn:
        row = conn.execute(f"SELECT deployment_id FROM deployments WHERE config_hash = ? AND mode = 'paper' AND state IN ({marks}) "  # nosec B608 - placeholders / constant identifiers only
                           "ORDER BY created_at DESC LIMIT 1", (config_hash, *OPEN_STATES)).fetchone()
    return row["deployment_id"] if row else None


def _check(research: Path, strategy_id: str, underlying: str | None):
    b, spec, key, label = resolve_line(research, strategy_id, underlying, what="paper deployment")
    st = underlying_states(ResearchLedger(research / "ledger.md"), b.prereg).get(key, {"gate": None, "final": None})
    if st["gate"] == "fail" and not st["final"]:
        raise _refuse(f"{label} failed §6.2 and is closed")
    if st["final"] == "fail":
        raise _refuse(f"{label} failed its hold-out run; it never goes to paper (a new attempt needs a new prereg)")
    if st["final"] != "pass":
        raise _refuse(f"{label}: paper comes after its one §6.3 hold-out run passes (RUN HOLD-OUT first)")
    digest, cfg = gate_pass(research, b.prereg, key, label)
    return b, spec.for_underlying(key or None), key, label, digest, cfg


def readiness(db, research_dir: Path | str, strategy_id: str, key: str) -> dict[str, Any]:
    """Whether the library line may create its paper deployment, and the open one if there is one."""
    try:
        *_, label, digest, _cfg = _check(Path(research_dir), strategy_id, key)
    except Exception as exc:  # noqa: BLE001 - every refusal is a reason to show, not an error
        return {"ok": False, "why": getattr(exc, "message", str(exc)), "deployment_id": None}
    open_id = _open_deployment(db, digest)
    if open_id:
        return {"ok": False, "why": f"{label} already has paper deployment {open_id}", "deployment_id": open_id}
    return {"ok": True, "why": "", "deployment_id": None}


def _instrument_ids(db, spec) -> list[str]:
    from .backtest import INDEX_UNDERLYINGS

    want: dict[str, str] = {}
    sig = (spec.signal_symbol or "").upper()
    if sig:
        want[sig] = "IDX_I"
    for u in (spec.fno or {}).get("underlyings", []):
        sym = str(u["symbol"]).upper()
        kind = u.get("kind") or ("index" if sym in INDEX_UNDERLYINGS else "stock")
        want.setdefault(sym, "IDX_I" if kind == "index" else "NSE_EQ")
    ids, missing = [], []
    with db.connection() as conn:
        for sym, seg in want.items():
            row = conn.execute("SELECT instrument_id FROM instruments WHERE symbol = ? AND upper(segment) = ? "
                               "ORDER BY instrument_id LIMIT 1", (sym, seg)).fetchone()
            (ids.append(row["instrument_id"]) if row else missing.append(f"{sym} ({seg})"))
    if missing:
        raise _refuse(f"instruments not in the local master: {', '.join(missing)} — sync instruments (F3) first")
    return ids


def create(db, deployments, research_dir: Path | str, strategy_id: str, underlying: str | None, *,
           params: dict[str, Any] | None = None) -> dict[str, Any]:
    """LIB-10: create (not start) the paper deployment of one gated line."""
    from ..strategies import registry

    research = Path(research_dir)
    b, spec, key, label, digest, cfg = _check(research, strategy_id, underlying)
    selected = dict(cfg["params"])
    if params is not None and dict(params) != selected:
        raise _refuse(f"{label} runs the gate's selected parameters {selected}; other values are a new prereg "
                      "(a new hypothesis, its own §6.2 gate and hold-out run)")
    open_id = _open_deployment(db, digest)
    if open_id:
        raise _refuse(f"{label} already has paper deployment {open_id}: stop it before creating another")
    cls = registry.require(strategy_id)
    body: dict[str, Any] = {
        "strategy_id": strategy_id, "mode": "paper", "params": selected,
        "capital": str(app_settings.sleeve_capital(db, spec.sleeve)), "timeframe": spec.timeframe,
        "allow_overnight": bool(getattr(cls, "allows_overnight", False)),
    }
    if spec.sleeve == "fno":
        body.update({"instrument_ids": _instrument_ids(db, spec), "fno": spec.fno})
    else:
        body["universe"] = spec.universe
    return deployments.create(body, gate_hash=digest, gate={"prereg": b.prereg, "underlying": key})
