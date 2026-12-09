"""M23.1 edge-decay monitor (QS-MON-02, requirements §6.4; owner decisions 2026-12-09, plan §2).

The band: a block bootstrap of the §6.2 gate run's stitched out-of-sample daily returns (the selected parameters), saved
by the gate under the pass row's config hash (`data/research/edge/<hash>.csv`) — the hash a tested deployment carries.
Each IST session is judged once at `JUDGE_AT` (15:20 IST, owner 2026-12-09) while the loop still runs — the loop ends
itself at 15:30, so a stop can still square off: the deployment's cumulative net return since start (equity at the
session's last P&L snapshot so far) is compared with the band's 5th–95th percentile at the same number of sessions;
nothing is judged before `MIN_SESSIONS`. The first session below the band
alerts and halves the size factor (new entries only); a later session below it while halved alerts and stops the
deployment with a square-off. Every action is journaled and audited with the actor `edge-monitor`."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime, time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..clock import IST

logger = logging.getLogger(__name__)

MIN_SESSIONS = 10
N_SIMS = 2000
LOW_PCT, HIGH_PCT = 5, 95
HALF = 0.5
ACTOR = "edge-monitor"
JUDGE_AT = time(15, 20)  # IST: a session is judged from here until the loop ends itself at 15:30
JUDGED_STATES = ("running", "paused")


def band_path(data_dir: Path | str, config_hash: str) -> Path:
    return Path(data_dir) / "research" / "edge" / f"{config_hash}.csv"


def save_oos_returns(data_dir: Path | str, config_hash: str, returns: pd.Series) -> Path:
    """The gate's stitched OOS returns, compounded to one per IST session (`date,ret`)."""
    r = returns.astype(float).dropna()
    idx = pd.DatetimeIndex(r.index)
    if idx.tz is not None:
        idx = idx.tz_convert(IST)
    daily = (1.0 + r).groupby(idx.date).prod() - 1.0
    path = band_path(data_dir, config_hash)
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"date": [d.isoformat() for d in daily.index], "ret": daily.to_numpy()}).to_csv(path, index=False)
    return path


def load_oos_returns(data_dir: Path | str, config_hash: str | None) -> np.ndarray | None:
    if not config_hash:
        return None
    path = band_path(data_dir, config_hash)
    if not path.exists():
        return None
    r = pd.read_csv(path)["ret"].to_numpy(dtype=float)
    r = r[np.isfinite(r)]
    return r if r.size >= 2 else None


def band(returns: np.ndarray, horizon: int, seed: int = 7) -> tuple[float, float]:
    """(5th, 95th) percentile of the cumulative return after `horizon` sessions, stationary block bootstrap."""
    from ..research.montecarlo import simulate

    out = simulate(returns, method="block", n_sims=N_SIMS, horizon=int(horizon), seed=seed)
    fr = out["final_return"]
    return float(fr[f"p{LOW_PCT}"]), float(fr[f"p{HIGH_PCT}"])


def _completed_through(now: datetime):
    ist = now.astimezone(IST)
    return ist.date() if ist.time() >= JUDGE_AT else ist.date() - pd.Timedelta(days=1)


def session_equity(db, deployment_id: str, now: datetime) -> pd.Series:
    """Equity at the last P&L snapshot of each IST session that can be judged by `now` (date -> rupees)."""
    with db.connection() as conn:
        rows = conn.execute("SELECT ts, equity FROM deployment_pnl WHERE deployment_id = ? ORDER BY ts",
                            (deployment_id,)).fetchall()
    if not rows:
        return pd.Series(dtype=float)
    ts = pd.to_datetime([r["ts"] for r in rows], utc=True).tz_convert(IST)
    eq = pd.Series([float(r["equity"]) for r in rows], index=ts)
    daily = eq.groupby(ts.date).last()
    cutoff = _completed_through(now)
    return daily[[d <= cutoff for d in daily.index]]


def evaluate(db, dep: dict[str, Any], data_dir: Path | str, now: datetime) -> dict[str, Any]:
    """The deployment's position against its band: no_band | warming | below | inside | above."""
    returns = load_oos_returns(data_dir, dep.get("config_hash"))
    eq = session_equity(db, dep["deployment_id"], now)
    n = len(eq)
    out: dict[str, Any] = {"sessions": n, "session": eq.index[-1].isoformat() if n else None}
    if returns is None:
        return {**out, "status": "no_band", "why": "no §6.2 out-of-sample returns stored for this config hash"}
    capital = float(dep["capital"])
    cum = float(eq.iloc[-1]) / capital - 1.0 if n else 0.0
    out["cum_return"] = round(cum, 6)
    if n < MIN_SESSIONS:
        return {**out, "status": "warming", "why": f"judged from session {MIN_SESSIONS}"}
    lo, hi = band(returns, n, seed=int(dep.get("config_hash", "0")[:8], 16) if dep.get("config_hash") else 7)
    status = "below" if cum < lo else ("above" if cum > hi else "inside")
    return {**out, "status": status, "p5": round(lo, 6), "p95": round(hi, 6)}


def _save_state(svc, deployment_id: str, state: dict[str, Any]) -> None:
    with svc.db.transaction() as conn:
        row = conn.execute("SELECT config_json FROM deployments WHERE deployment_id = ?", (deployment_id,)).fetchone()
        cfg = json.loads(row["config_json"] or "{}")
        cfg["edge"] = state
        conn.execute("UPDATE deployments SET config_json = ? WHERE deployment_id = ?", (json.dumps(cfg), deployment_id))


def _pct(x: float) -> str:
    return f"{x * 100:+.2f} %"


def enforce(svc, data_dir: Path | str, now: datetime,
            tested: Callable[[dict[str, Any]], bool] | None = None) -> list[dict[str, str]]:
    """Judge every running / paused tested deployment once per completed session; halve or stop on a breach."""
    is_tested = tested or (lambda d: bool(d.get("tested")))
    with svc.db.connection() as conn:
        ids = [r[0] for r in conn.execute(
            f"SELECT deployment_id FROM deployments WHERE state IN ({','.join('?' * len(JUDGED_STATES))})",  # nosec B608 - placeholders only
            JUDGED_STATES)]
    actions: list[dict[str, str]] = []
    for did in ids:
        try:
            act = _judge_one(svc, svc.get(did), data_dir, now, is_tested)
        except Exception:
            logger.exception("edge-decay check failed for %s", did)
            continue
        if act:
            actions.append({"deployment_id": did, "action": act})
    return actions


def _judge_one(svc, dep: dict[str, Any], data_dir, now: datetime, is_tested) -> str | None:
    if not dep.get("config_hash") or not is_tested(dep):
        return None
    prev = dict(dep.get("edge") or {})
    eq = session_equity(svc.db, dep["deployment_id"], now)
    if len(eq) and eq.index[-1].isoformat() == prev.get("judged_session"):
        return None  # this session was judged already (checked every minute; the band is only drawn once a session)
    res = evaluate(svc.db, dep, data_dir, now)
    state = {**prev, **{k: v for k, v in res.items() if k != "session"}, "judged_session": res["session"],
             "checked_at": now.isoformat()}
    if res["status"] != "below":
        _save_state(svc, dep["deployment_id"], state)
        return None
    did = dep["deployment_id"]
    detail = (f"cumulative return {_pct(res['cum_return'])} after {res['sessions']} sessions is below the band's "
              f"{LOW_PCT}th percentile {_pct(res['p5'])} (gate OOS, {res['sessions']}-session horizon)")
    halved = bool(prev.get("halved_on")) and float(dep.get("size_factor", 1.0)) < 1.0
    state["breaches"] = int(prev.get("breaches", 0)) + 1
    if not halved:
        state["halved_on"] = res["session"]
        _save_state(svc, did, state)
        svc.set_size_factor(did, min(HALF, float(dep.get("size_factor", 1.0))),
                            f"edge decay: {detail} — size halved", actor=ACTOR)
        svc._alert("error", "warning", f"EDGE DECAY: {dep['strategy_id']} ({did}) halved",
                   f"{detail}. New entries now trade at half size; a later session below the band stops it.",
                   dedupe_key=f"edge-halve-{did}-{res['session']}")
        return "halve"
    state["stopped_on"] = res["session"]
    _save_state(svc, did, state)
    svc.stop(did, square_off=True, reason=f"edge decay, second breach while halved: {detail}", actor=ACTOR)
    svc._alert("error", "error", f"EDGE DECAY: {dep['strategy_id']} ({did}) stopped",
               f"{detail}, while already halved. The deployment was stopped and its positions squared off.",
               dedupe_key=f"edge-stop-{did}-{res['session']}")
    return "stop"
