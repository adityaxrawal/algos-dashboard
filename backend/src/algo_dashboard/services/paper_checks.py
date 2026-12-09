"""M31.4 — the promotion review's paper checks (requirements §6.4; owner decisions 2026-12-09, plan §2).

For a strategy with a prereg, approval needs, over its gated paper deployments (M31.3):

* **slippage** — the average of the measured paper fills (priced at Dhan's quote touch, `touch`) is at most
  SLIPPAGE_LIMIT × the slippage the backtest models for the same window, over at least MIN_TRADES paper trades;
* **drift** — the drift report against a **baseline**: the gated config re-run as a backtest over the paper window
  (earlier bars only warm it up). A 'bad' flag blocks unless the reviewer explains it (stored with the review).

The baseline is an ordinary backtest job, so it passes the PRC-1 hold-out guard and is logged like any dashboard run; which
run is the baseline of which deployment is kept in the audit log (`promotion.baseline`). A baseline whose window no longer
matches the paper trades is stale and has to be re-run.
"""

from __future__ import annotations

import json
import math
import uuid
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from ..errors import AppError
from . import drift

SLIPPAGE_LIMIT = 1.5
MIN_TRADES = drift.MIN_TRADES
EXPLANATION_MIN = 20


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def gated_deployments(db, strategy_id: str, repo_root: Any = None) -> tuple[bool, list[dict[str, Any]]]:
    """(has_prereg, its paper deployments that carry a gated config hash), newest first."""
    from .promotion import passed_config_hash

    has, hashes = passed_config_hash(strategy_id, repo_root)
    if not has or not hashes:
        return has, []
    marks = ",".join("?" for _ in hashes)
    with db.connection() as conn:
        rows = conn.execute(
            f"SELECT deployment_id, config_json, params_json, capital, state, config_hash FROM deployments WHERE strategy_id = ? "  # nosec B608 - placeholders / constant identifiers only
            f"AND mode = 'paper' AND config_hash IN ({marks}) ORDER BY created_at DESC", (strategy_id, *sorted(hashes))).fetchall()
    return has, [dict(r) for r in rows]


def paper_window(db, deployment_id: str) -> tuple[date, date] | None:
    trades, _ = drift._live_frames(db, deployment_id)
    if trades.empty:
        return None
    return drift._days(trades["entry_ts"]).min().date(), drift._days(trades["exit_ts"]).max().date()


def baseline(db, deployment_id: str) -> dict[str, Any] | None:
    """The latest baseline run of a deployment and its state: done / queued / running / failed."""
    with db.connection() as conn:
        row = conn.execute("SELECT details_json, ts_utc FROM audit_log WHERE action = 'promotion.baseline' AND target = ? "
                           "ORDER BY id DESC LIMIT 1", (deployment_id,)).fetchone()
        if row is None:
            return None
        info = json.loads(row["details_json"] or "{}")
        done = conn.execute("SELECT 1 FROM backtest_runs WHERE run_id = ?", (info.get("run_id"),)).fetchone()
        job = conn.execute("SELECT status, error FROM jobs WHERE job_id = ?", (info.get("job_id"),)).fetchone()
    state = "done" if done else (str(job["status"]) if job else "missing")
    return {**info, "state": state, "error": (job["error"] if job and not done else None), "requested_at": row["ts_utc"]}


def _warmup_days(strategy_id: str, timeframe: str) -> int:
    """Calendar days before the paper window the baseline loads, from the plugin's `warmup_bars` (M31.1's rule)."""
    from ..strategies import registry

    bars = getattr(registry.get(strategy_id), "warmup_bars", None)
    if timeframe == "daily":
        return max(120, int(bars * 1.5) + 10) if bars else 120
    minutes = int(timeframe.removesuffix("m") or 5)
    sessions = math.ceil(bars * minutes / 375) if bars else 5
    return max(10, int(sessions * 1.5) + 3)


def baseline_request(db, research_dir: Path, dep: dict[str, Any], window: tuple[date, date], settings) -> dict[str, Any]:
    """The BT-01 body: the deployment's gated spec and parameters over the paper window, warmed up on earlier bars."""
    from ..research.gate_spec import GateSpecError, load_prereg
    from . import app_settings
    from .gate_runner import build_config

    cfg = json.loads(dep["config_json"] or "{}")
    gate = cfg.get("gate") or {}
    if not gate.get("prereg"):
        raise AppError(f"{dep['deployment_id']} was not created from a gated config", error_code="PRECONDITION_FAILED", http_status=412)
    try:
        spec, _ = load_prereg(research_dir, gate["prereg"])
    except GateSpecError as exc:
        raise AppError(f"{gate['prereg']}: {exc}", error_code="PRECONDITION_FAILED", http_status=412) from exc
    spec = spec.for_underlying(gate.get("underlying") or None)
    lo, hi = window
    spec = spec.model_copy(update={"from_": lo - timedelta(days=_warmup_days(spec.strategy, spec.timeframe)), "to": hi})
    config, _ = build_config(spec, settings, Decimal(str(dep["capital"])), fno_defaults=app_settings.get_defaults(db)["fno"])
    config["params"] = {**config["params"], **json.loads(dep["params_json"] or "{}")}
    config["trade_start"] = lo.isoformat()
    if config.get("universe"):  # BT-01 resolves the universe by name
        config["symbols"] = []
    return json.loads(json.dumps(config, default=str))


def start_baselines(db, research_dir: Path | str, strategy_id: str, jobs_runner, settings=None,
                    repo_root: Any = None) -> list[dict[str, Any]]:
    """Queue a baseline backtest for every gated paper deployment whose baseline is missing, failed or stale."""
    from ..config import Settings
    from . import backtest as bt
    from .research_guard import ResearchGuard

    settings = settings or Settings.load()
    _, deps = gated_deployments(db, strategy_id, repo_root)
    out = []
    for dep in deps:
        window = paper_window(db, dep["deployment_id"])
        if window is None:
            out.append({"deployment_id": dep["deployment_id"], "queued": False, "why": "no paper trades yet"})
            continue
        current = baseline(db, dep["deployment_id"])
        span = f"{window[0]}..{window[1]}"
        if current and current.get("window") == span and current["state"] in ("done", "queued", "running"):
            out.append({"deployment_id": dep["deployment_id"], "queued": False, "why": f"baseline {current['run_id']} is {current['state']}"})
            continue
        params = baseline_request(db, Path(research_dir), dep, window, settings)
        config = bt.validate_request(params)
        bt.resolve_symbols_from_db(config, db, settings.data_dir)
        params["symbols"] = config["symbols"]
        guard = ResearchGuard(research_dir)
        plan = guard.plan_backtest(config)
        flags = guard.check(plan)  # PRC-1: refused while the hold-out is still locked
        run_id = f"bt-{uuid.uuid4().hex[:12]}"
        params.update(run_id=run_id, holdout_read=flags["holdout_read"])
        job = jobs_runner.submit("backtest", bt.run_backtest, params, params=params)
        guard.commit(plan, "backtest", run_id)
        info = {"run_id": run_id, "job_id": job["job_id"], "window": span}
        with db.transaction() as conn:
            conn.execute("INSERT INTO audit_log (actor, action, target, details_json, ts_utc) VALUES ('api', 'promotion.baseline', ?, ?, ?)",
                         (dep["deployment_id"], json.dumps(info), _now()))
        out.append({"deployment_id": dep["deployment_id"], "queued": True, **info})
    return out


def _deployment_checks(db, data_dir: Path, dep: dict[str, Any]) -> dict[str, Any]:
    dep_id = dep["deployment_id"]
    trades, fills = drift._live_frames(db, dep_id)
    measured = fills[fills["touch"].astype(bool)] if len(fills) else fills
    paper_bps = drift.side_metrics(trades.iloc[:0], measured)["avg_slippage_bps"] if len(measured) else None
    window = paper_window(db, dep_id)
    span = f"{window[0]}..{window[1]}" if window else None
    base = baseline(db, dep_id)
    out: dict[str, Any] = {
        "deployment_id": dep_id, "gate": json.loads(dep["config_json"] or "{}").get("gate"), "state": dep["state"],
        "trades": len(trades), "measured_fills": len(measured), "window": span, "baseline": base,
        "paper_slippage_bps": paper_bps, "model_slippage_bps": None, "slippage_ratio": None,
        "flags": [], "blocked": [],
    }
    if len(trades) < MIN_TRADES or len(measured) < MIN_TRADES:
        out["blocked"].append(f"{dep_id}: {len(trades)} paper trades and {len(measured)} measured fills — need {MIN_TRADES} of each")
    if base is None or base["state"] != "done":
        out["blocked"].append(f"{dep_id}: no finished baseline backtest ({base['state'] if base else 'not run'}) — RUN BASELINE")
        return out
    if base.get("window") != span:
        out["blocked"].append(f"{dep_id}: the baseline covers {base.get('window')}, the paper trades {span} — re-run it")
    rep = drift.drift_report(db, data_dir, dep_id, base["run_id"])
    out["flags"] = rep.get("flags") or []
    model = (rep.get("backtest") or {}).get("avg_slippage_bps")
    if model is None:
        model = float((drift.bt.load_manifest(data_dir, base["run_id"]).get("config") or {}).get("slippage_bps") or 0.0)
    out["model_slippage_bps"] = model
    if paper_bps is not None:
        out["slippage_ratio"] = (paper_bps / model) if model > 0 else None  # no ratio to a zero model; the test below still holds
        if paper_bps > SLIPPAGE_LIMIT * model:
            out["blocked"].append(f"{dep_id}: paper slippage {paper_bps:.1f} bps > {SLIPPAGE_LIMIT}× the modelled {model:.1f} bps")
    return out


def paper_checks(db, data_dir: Path | str, strategy_id: str, repo_root: Any = None) -> dict[str, Any]:
    """What the review shows and what approval needs. `applies` False = a strategy without a prereg (sessions only)."""
    has, deps = gated_deployments(db, strategy_id, repo_root)
    if not has:
        return {"applies": False, "deployments": [], "blocked": [], "bad_flags": [], "needs_explanation": False}
    latest: dict[str, dict[str, Any]] = {}  # the newest deployment of each gated line is the one judged
    for d in deps:
        latest.setdefault(d["config_hash"], d)
    rows = [_deployment_checks(db, Path(data_dir), d) for d in latest.values()]
    blocked = [b for r in rows for b in r["blocked"]]
    if not rows:
        blocked.append("no paper deployment of a gated config yet (F13 → CREATE PAPER after the hold-out passes)")
    bad = [{"deployment_id": r["deployment_id"], **f} for r in rows for f in r["flags"] if f.get("level") == "bad"]
    return {"applies": True, "deployments": rows, "blocked": blocked, "bad_flags": bad, "needs_explanation": bool(bad),
            "slippage_limit": SLIPPAGE_LIMIT, "min_trades": MIN_TRADES, "explanation_min": EXPLANATION_MIN}
