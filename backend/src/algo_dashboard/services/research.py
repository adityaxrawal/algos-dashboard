"""Research runs (M9): parameter optimisation and walk-forward over the real backtest engine.

Both reuse the BT-01 request for everything except the parameters being searched, so a research run sees exactly
the costs, sizing, fill model and risk of a normal backtest. Results are deterministic (seeded sampling, no wall
clock) and stored as JSON under `<data_dir>/research/<run_id>.json` with config/code/data hashes.

optimize      grid / seeded-random search of `param_ranges`; reports every trial, the best by `objective`, the
              overfitting statistics (Deflated Sharpe, PBO, plateau score), per-parameter sensitivity and an
              optional hold-out evaluation of the winner on the last `holdout_pct` of the history.
walk_forward  per fold: optimise on the training window, run the winner on the next (unseen) window, stitch the
              out-of-sample returns into one equity curve; reports IS vs OOS degradation and parameter stability.
"""

from __future__ import annotations

import json
import math
import uuid
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..backtest.metrics import (
    DEFAULT_RISK_FREE_ANNUAL,
    TRADING_DAYS_PER_YEAR,
    daily_returns,
    sharpe_ratio,
)
from ..backtest.repro import (
    HASH_VERSION,
    compute_config_hash,
    compute_data_version_hash_v2,
    get_code_git_hash,
)
from ..config import Settings, ensure_within
from ..db import Database
from ..errors import AppError
from ..research.optimizer import (
    MAX_COMBINATIONS,
    METHODS,
    param_values,
    sample_combinations,
)
from ..research.overfitting import (
    deflated_sharpe,
    pbo_cscv,
    plateau_score,
    sharpe_per_period,
)
from ..research.walkforward import MODES as WF_MODES
from ..research.walkforward import walk_forward_windows
from ..strategies import registry as strategy_registry
from . import backtest as bt

KINDS = ("optimize", "walk_forward")
# objective name -> Metrics field
OBJECTIVES = {
    "sharpe": "sharpe",
    "sortino": "sortino",
    "total_return": "total_return_pct",
    "calmar": "calmar_ratio",
    "profit_factor": "profit_factor",
    "expectancy": "expectancy_inr",
}
_METRIC_KEYS = ("sharpe", "sortino", "total_return_pct", "max_drawdown_pct", "calmar_ratio", "profit_factor",
                "win_rate_pct", "expectancy_inr", "n_trades")
# Research statistics run on EXCESS returns (minus the platform risk-free proxy) so DSR/PBO agree with the Sharpe objective
_RF_DAILY = DEFAULT_RISK_FREE_ANNUAL / TRADING_DAYS_PER_YEAR


def _bad(msg: str, **details: Any) -> AppError:
    return AppError(msg, error_code="INVALID_PARAMS", http_status=400, details=details or None)


# ---- request ---------------------------------------------------------------------------------


def validate_research_request(body: dict[str, Any]) -> dict[str, Any]:
    kind = str(body.get("kind") or "optimize")
    if kind not in KINDS:
        raise _bad(f"kind must be one of {', '.join(KINDS)}")
    base_in = body.get("base")
    if not isinstance(base_in, dict):
        raise _bad("base must be a backtest request object")
    base = bt.validate_request(base_in)
    cls = strategy_registry.require(base["strategy_id"])  # 412 when unknown

    ranges = body.get("param_ranges")
    if not isinstance(ranges, dict) or not ranges:
        raise _bad("param_ranges must be a non-empty object")
    model = getattr(cls, "params_model", None)
    allowed = set(model.model_fields) if model is not None else None
    for name, spec in ranges.items():
        if allowed is not None and name not in allowed:
            raise _bad(f"{name!r} is not a parameter of {base['strategy_id']!r}", allowed=sorted(allowed))
        if not isinstance(spec, dict):
            raise _bad(f"range for {name!r} must be an object")
        try:
            param_values(spec)
        except (ValueError, TypeError) as exc:
            raise _bad(f"range for {name!r}: {exc}") from exc

    method = str(body.get("method") or "grid")
    if method not in METHODS:
        raise _bad(f"method must be one of {', '.join(METHODS)}")
    try:
        max_iter = int(body.get("max_iterations", 200))
        seed = int(body.get("seed", 7))
        holdout = float(body.get("holdout_pct", 0.0))
    except (TypeError, ValueError) as exc:
        raise _bad("max_iterations, seed and holdout_pct must be numbers") from exc
    if not (1 <= max_iter <= MAX_COMBINATIONS):
        raise _bad(f"max_iterations must be in [1, {MAX_COMBINATIONS}]")
    objective = str(body.get("objective") or "sharpe")
    if objective not in OBJECTIVES:
        raise _bad(f"objective must be one of {', '.join(OBJECTIVES)}")
    if not (0.0 <= holdout < 50.0):
        raise _bad("holdout_pct must be in [0, 50)")

    out: dict[str, Any] = {
        "kind": kind, "base": base, "param_ranges": ranges, "method": method, "max_iterations": max_iter,
        "objective": objective, "seed": seed, "holdout_pct": holdout,
    }
    if kind == "walk_forward":
        try:
            n_windows = int(body.get("n_windows", 5))
            train_ratio = float(body.get("train_ratio", 0.7))
            purge = int(body.get("purge_bars", 0))
        except (TypeError, ValueError) as exc:
            raise _bad("n_windows, train_ratio and purge_bars must be numbers") from exc
        mode = str(body.get("wf_mode") or "rolling")
        if not (2 <= n_windows <= 20):
            raise _bad("n_windows must be in [2, 20]")
        if not (0.3 <= train_ratio <= 0.9):
            raise _bad("train_ratio must be in [0.3, 0.9]")
        if mode not in WF_MODES:
            raise _bad(f"wf_mode must be one of {', '.join(WF_MODES)}")
        if purge < 0:
            raise _bad("purge_bars must be >= 0")
        out.update({"n_windows": n_windows, "train_ratio": train_ratio, "wf_mode": mode, "purge_bars": purge})
    return out


# ---- evaluation --------------------------------------------------------------------------------


def _finite(x: Any) -> float | None:
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _slice(data: dict[str, pd.DataFrame], lo: pd.Timestamp | None, hi: pd.Timestamp | None) -> dict[str, pd.DataFrame]:
    """Bars with lo <= ts < hi (None = open-ended); symbols left without bars are dropped."""
    out = {}
    for sym, df in data.items():
        mask = np.ones(len(df), dtype=bool)
        if lo is not None:
            mask &= df.index >= lo
        if hi is not None:
            mask &= df.index < hi
        part = df.loc[mask]
        if len(part):
            out[sym] = part
    return out


class _Evaluator:
    def __init__(self, config: dict[str, Any], instruments, cost_model, objective: str, settlement_closes=None,
                 benchmark: pd.DataFrame | None = None) -> None:
        self.config, self.instruments, self.cost_model, self.objective = config, instruments, cost_model, objective
        self.settlement_closes = settlement_closes
        self.benchmark = benchmark  # the run's benchmark bars, handed to the strategy as in a normal backtest
        self.capital = float(Decimal(config["initial_capital"]))
        self.data_dir = Settings.load().data_dir

    def run(self, combo: dict[str, Any], data: dict[str, pd.DataFrame], trade_start: pd.Timestamp | None = None):
        """-> (trial dict, daily-returns Series). Strategy construction errors are recorded, never fatal."""
        trial: dict[str, Any] = {"params": dict(combo), "objective": None, "n_trades": 0, "metrics": {}, "error": None}
        try:
            cfg = {**self.config, "params": {**(self.config.get("params") or {}), **combo}}
            strategy = bt._build_strategy(cfg)
            engine = bt.build_engine(cfg, self.instruments, self.cost_model, universe=bt.build_universe(cfg, data, self.data_dir),
                                     settlement_closes=self.settlement_closes)
            bench = {} if self.benchmark is None else {"benchmark": self.benchmark,
                                                       "benchmark_symbol": self.config["benchmark"]}
            result = engine.run(strategy, data, trade_start=trade_start, **bench)
        except AppError as exc:
            trial["error"] = str(exc.message if hasattr(exc, "message") else exc)
            return trial, pd.Series(dtype="float64")
        m = result.metrics.as_dict()
        trial["metrics"] = {k: m.get(k) for k in _METRIC_KEYS}
        trial["n_trades"] = int(m.get("n_trades") or 0)
        if trial["n_trades"] > 0:
            trial["objective"] = _finite(m.get(OBJECTIVES[self.objective]))
        return trial, daily_returns(result.equity, self.capital)


def _best(trials: list[dict[str, Any]]) -> dict[str, Any] | None:
    scored = [t for t in trials if t["objective"] is not None]
    if not scored:
        return None
    top = max(t["objective"] for t in scored)
    return next(t for t in scored if t["objective"] == top)  # first on ties -> deterministic


def _sensitivity(trials: list[dict[str, Any]], names: list[str]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for name in names:
        groups: dict[Any, list[float]] = {}
        for t in trials:
            if t["objective"] is not None:
                groups.setdefault(t["params"][name], []).append(t["objective"])
        out[name] = [{"value": v, "mean_objective": float(np.mean(o)), "n": len(o)}
                     for v, o in sorted(groups.items(), key=lambda kv: kv[0])]
    return out


def _overfitting(trials: list[dict[str, Any]], returns: list[pd.Series], best: dict[str, Any]) -> dict[str, Any] | None:
    usable = [i for i, r in enumerate(returns) if len(r) >= 2 and trials[i]["error"] is None]
    if not usable or best is None:
        return None
    frame = pd.concat({i: returns[i] for i in usable}, axis=1).fillna(0.0) - _RF_DAILY
    sharpes = np.array([sharpe_per_period(frame[i].to_numpy()) for i in usable])
    best_i = trials.index(best)
    dsr = deflated_sharpe(frame[best_i].to_numpy(), sharpes) if best_i in frame.columns else None
    if dsr is None:
        return None
    blocks = min(16, (len(frame) // 10) // 2 * 2)
    pbo = pbo_cscv(frame.to_numpy(), n_blocks=blocks) if blocks >= 4 else {"pbo": None, "n_combinations": 0}
    rows = [{"params": t["params"], "objective": t["objective"]} for t in trials if t["objective"] is not None]
    return {**dsr, "pbo": pbo["pbo"], "pbo_blocks": blocks if pbo["pbo"] is not None else None,
            "pbo_combinations": pbo["n_combinations"], "plateau_score": plateau_score(rows, best["params"])}


def _optimize(ev: _Evaluator, rc: dict[str, Any], data: dict[str, pd.DataFrame], log, stats: bool = True) -> dict[str, Any]:
    combos, info = sample_combinations(rc["param_ranges"], rc["method"], rc["max_iterations"], rc["seed"])
    trials, returns = [], []
    for i, combo in enumerate(combos, 1):
        t, r = ev.run(combo, data)
        trials.append(t)
        returns.append(r)
        if i % 5 == 0 or i == len(combos):
            log(f"Trial {i}/{len(combos)}", 10 + int(60 * i / len(combos)))
    best = _best(trials)
    out: dict[str, Any] = {"info": info, "trials": trials, "best": best}
    if stats:
        out["overfitting"] = _overfitting(trials, returns, best) if best else None
        out["sensitivity"] = _sensitivity(trials, list(rc["param_ranges"]))
    return out


# ---- the two job kinds ---------------------------------------------------------------------------


def _iso(ts: pd.Timestamp) -> str:
    return ts.isoformat()


def _run_optimize(ev: _Evaluator, rc, data, timeline, log) -> dict[str, Any]:
    split_ts = None
    train = data
    if rc["holdout_pct"] > 0:
        split_ts = timeline[int(len(timeline) * (1 - rc["holdout_pct"] / 100.0))]
        train = _slice(data, None, split_ts)
        if not train:
            raise _bad("hold-out leaves no training data")
    out = _optimize(ev, rc, train, log)
    out["period"] = {"start": _iso(timeline[0]), "train_start": _iso(timeline[0]),
                     "train_end": _iso(split_ts if split_ts is not None else timeline[-1]), "end": _iso(timeline[-1])}
    out["holdout"] = None
    if split_ts is not None and out["best"] is not None:
        trial, _ = ev.run(out["best"]["params"], data, trade_start=split_ts)
        out["holdout"] = {"start": _iso(split_ts), "end": _iso(timeline[-1]), "params": trial["params"],
                          "objective": trial["objective"], "n_trades": trial["n_trades"], "metrics": trial["metrics"],
                          "in_sample_objective": out["best"]["objective"]}
    return out


def _run_walk_forward(ev: _Evaluator, rc, data, timeline, log) -> dict[str, Any]:
    try:
        windows = walk_forward_windows(len(timeline), rc["n_windows"], rc["train_ratio"], rc["wf_mode"], rc["purge_bars"])
    except ValueError as exc:
        raise _bad(str(exc)) from exc
    n = len(timeline)
    at = lambda i: timeline[min(i, n - 1)]
    folds, oos_parts = [], []
    for w in windows:
        log(f"Fold {w.index + 1}/{len(windows)}", 10 + int(80 * w.index / len(windows)))
        train = _slice(data, at(w.train_start), timeline[w.train_end] if w.train_end < n else None)
        opt = _optimize(ev, rc, train, lambda *_: None, stats=False)
        fold: dict[str, Any] = {
            "index": w.index, "train_start": _iso(at(w.train_start)), "train_end": _iso(at(w.train_end)),
            "test_start": _iso(at(w.test_start)), "test_end": _iso(at(w.test_end)),
            "best_params": None, "is_objective": None, "oos_objective": None, "oos_metrics": {}, "oos_trades": 0,
        }
        if opt["best"] is not None:
            test = _slice(data, at(w.train_start), timeline[w.test_end] if w.test_end < n else None)
            trial, rets = ev.run(opt["best"]["params"], test, trade_start=at(w.test_start))
            fold.update(best_params=opt["best"]["params"], is_objective=opt["best"]["objective"],
                        oos_objective=trial["objective"], oos_metrics=trial["metrics"], oos_trades=trial["n_trades"])
            oos_parts.append(rets[rets.index >= at(w.test_start)])
        folds.append(fold)

    stitched = pd.concat(oos_parts) if oos_parts else pd.Series(dtype="float64")
    equity = (ev.capital * (1.0 + stitched).cumprod()) if len(stitched) else stitched
    is_vals = [f["is_objective"] for f in folds if f["is_objective"] is not None]
    oos_vals = [f["oos_objective"] for f in folds if f["oos_objective"] is not None]
    mean_is = float(np.mean(is_vals)) if is_vals else None
    mean_oos = float(np.mean(oos_vals)) if oos_vals else None
    summary = {
        "n_folds": len(folds), "mean_is_objective": mean_is, "mean_oos_objective": mean_oos,
        "degradation_ratio": (mean_oos / mean_is) if (mean_is and mean_oos is not None and mean_is > 0) else None,
        "oos_total_return_pct": float((equity.iloc[-1] / ev.capital - 1) * 100) if len(equity) else None,
        "oos_sharpe": float(sharpe_ratio(stitched, mar=_RF_DAILY)) if len(stitched) > 1 else None,
        "profitable_folds": sum(1 for f in folds if (f["oos_metrics"].get("total_return_pct") or 0) > 0),
    }
    stability: dict[str, Any] = {}
    for name in rc["param_ranges"]:
        chosen = [f["best_params"][name] for f in folds if f["best_params"]]
        common = Counter(chosen).most_common(1)
        stability[name] = {
            "values": chosen, "distinct": len(set(chosen)),
            "mode": common[0][0] if common else None, "mode_share": (common[0][1] / len(chosen)) if chosen else None,
        }
    return {"folds": folds, "summary": summary, "param_stability": stability,
            "oos_equity": [[_iso(ts), float(v)] for ts, v in equity.items()]}


# ---- job -------------------------------------------------------------------------------------------


def _research_dir(data_dir: Path) -> Path:
    path = data_dir / "research"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _jsonable(o: Any) -> Any:
    if hasattr(o, "item"):
        return o.item()
    if isinstance(o, (pd.Timestamp, datetime)):
        return o.isoformat()
    raise TypeError(f"not JSON serialisable: {type(o).__name__}")


def run_research(log, params: dict[str, Any]) -> dict[str, Any]:
    """Job fn: validate → load bars once → search → persist a hashed artifact."""
    rc = validate_research_request(params)
    config = rc["base"]
    settings = Settings.load()
    log("Loading bars…", 5)
    db = Database(settings.data_dir / "algo.db")
    if config["fno"]:
        from .app_settings import get_defaults

        config["fno"] = bt.resolve_fno(config["fno"], get_defaults(db)["fno"], settings.data_dir)
    inputs = bt.load_run_inputs(config, settings, db)
    data = inputs.data
    timeline = sorted(set().union(*[set(df.index) for df in data.values()]))
    if len(timeline) < 40:
        raise _bad(f"only {len(timeline)} bars in range; research needs at least 40")

    ev = _Evaluator(config, inputs.instruments, bt.build_cost_model(config), rc["objective"], inputs.settlement_closes,
                    benchmark=bt.load_benchmark(config, settings))
    with bt.backtest_slot():
        body = (_run_optimize if rc["kind"] == "optimize" else _run_walk_forward)(ev, rc, data, timeline, log)

    run_id = str(params.get("run_id") or "").strip() or f"rs-{uuid.uuid4().hex[:12]}"
    result = {
        "run_id": run_id, "kind": rc["kind"], "objective": rc["objective"], "request": rc,
        "config_hash": compute_config_hash(rc), "code_git_hash": get_code_git_hash(),
        "data_version_hash": compute_data_version_hash_v2(data, inputs.settlement_closes), "hash_version": HASH_VERSION,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), **body,
    }
    path = ensure_within(_research_dir(settings.data_dir) / f"{run_id}.json", _research_dir(settings.data_dir))
    path.write_text(json.dumps(result, default=_jsonable, sort_keys=True))
    log("Research complete", 100)
    return json.loads(json.dumps(result, default=_jsonable))


# ---- artifact readers --------------------------------------------------------------------------------


def _artifact_path(data_dir: Path, run_id: str) -> Path:
    base = _research_dir(data_dir)
    try:
        return ensure_within(base / f"{run_id}.json", base)
    except ValueError as exc:
        raise _bad("Invalid run id") from exc


def load_research(data_dir: Path, run_id: str) -> dict[str, Any]:
    path = _artifact_path(data_dir, run_id)
    if not path.exists():
        raise AppError(f"Unknown research run {run_id!r}", error_code="NOT_FOUND", http_status=404)
    return json.loads(path.read_text())


def list_research(data_dir: Path) -> list[dict[str, Any]]:
    rows = []
    for p in sorted(_research_dir(data_dir).glob("*.json")):
        try:
            d = json.loads(p.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        base = d.get("request", {}).get("base", {})
        rows.append({
            "run_id": d.get("run_id"), "kind": d.get("kind"), "objective": d.get("objective"),
            "strategy_id": base.get("strategy_id"), "symbols": [s["symbol"] for s in base.get("symbols", [])],
            "created_at": d.get("created_at"), "config_hash": d.get("config_hash"),
            "best_objective": (d.get("best") or {}).get("objective"),
            "oos_sharpe": (d.get("summary") or {}).get("oos_sharpe"),
        })
    rows.sort(key=lambda r: r["created_at"] or "", reverse=True)
    return rows


def delete_research(data_dir: Path, run_id: str) -> None:
    path = _artifact_path(data_dir, run_id)
    if not path.exists():
        raise AppError(f"Unknown research run {run_id!r}", error_code="NOT_FOUND", http_status=404)
    path.unlink()


# ---- Monte Carlo over a finished backtest -----------------------------------------------------------------


def monte_carlo_for_run(data_dir: Path, run_id: str, req: dict[str, Any]) -> dict[str, Any]:
    """Resample a finished run's returns. `source`: "trades" (net P&L / starting capital per trade) or "daily"."""
    from ..research.montecarlo import METHODS as MC_METHODS
    from ..research.montecarlo import simulate

    manifest = bt.load_manifest(data_dir, run_id)  # 404 for unknown runs
    source = str(req.get("source") or "trades")
    method = str(req.get("method") or "bootstrap")
    if source not in ("trades", "daily"):
        raise _bad("source must be 'trades' or 'daily'")
    if method not in MC_METHODS:
        raise _bad(f"method must be one of {', '.join(MC_METHODS)}")
    capital = float(Decimal(str((manifest.get("config") or {}).get("initial_capital") or "1000000")))
    try:
        if source == "trades":
            frame = pd.read_csv(bt._artifact(data_dir, run_id, "-trades.csv"))
            returns = (frame["net_pnl"].to_numpy(dtype=float) / capital) if "net_pnl" in frame else np.array([])
        else:
            eq = pd.read_csv(bt._artifact(data_dir, run_id, "-equity.csv"), index_col=0, parse_dates=True)["equity"]
            returns = daily_returns(eq, capital).to_numpy(dtype=float)
    except (FileNotFoundError, pd.errors.EmptyDataError):
        returns = np.array([])
    if returns.size < 2:
        raise _bad(f"run {run_id!r} has fewer than 2 {source} to resample")
    try:
        out = simulate(
            returns, method=method, n_sims=int(req.get("n_sims", 1000)), seed=int(req.get("seed", 7)),
            horizon=req.get("horizon"), block=req.get("block"), dd_threshold=float(req.get("dd_threshold", 0.2)),
        )
    except ValueError as exc:
        raise _bad(str(exc)) from exc
    return {"run_id": run_id, "source": source, **out}
