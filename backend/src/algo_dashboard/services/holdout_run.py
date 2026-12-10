"""M31.2 — the §6.3 hold-out run (requirements §6.3; owner decisions 2026-12-09, plan §2).

Once per prereg **and underlying**, and only after that underlying passed §6.2: the gate's selected parameters run over
the locked window. Bars before `holdout_start` only warm the strategy up (the engine's `trade_start`); Sharpe, drawdown
and trades are judged from `holdout_start` to the latest stored data. Pass = Sharpe > 0 and drawdown within the §6.2
limit (⅔ of the sleeve stop). The result is the ledger's `final` row (the run can never be repeated), a report under
`docs/research/reports/` and a `gate_runs` row in a "holdout" batch, so the library shows it beside the gate run.

Data is checked first (it would cost the one run): the §6.2 data gaps, plus bars that reach the present.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

from ..clock import utc_iso
from ..data.layout import DataLayout
from ..errors import AppError
from ..research.binding import GATE_MARK, Registry, row_underlying, underlying_states
from ..research.gate_spec import GateSpec, GateSpecError, load_prereg
from ..research.ledger import ResearchLedger
from . import app_settings

HOLDOUT_MARK = "§6.3 hold-out run"
FRESH_DAYS = 7  # the stored bars must reach within this many days of today: a hold-out run judges the present too
REQUESTED_BY = "holdout"


def _refuse(msg: str) -> AppError:
    return AppError(msg, error_code="HOLDOUT_REFUSED", http_status=409)


@dataclass(frozen=True)
class HoldoutPlan:
    strategy_id: str
    prereg: str
    key: str  # '' = the spec's only underlying (or an equity universe)
    spec: GateSpec  # for this underlying, gate window unchanged
    holdout_start: date
    selected: dict[str, Any]
    capital: str | None  # the gate's capital (the ledger row's), None = Settings sleeve capital
    gate_config: dict[str, Any]


def _gate_row(ledger: ResearchLedger, prereg: str, key: str) -> dict[str, Any] | None:
    rows = [r for r in ledger.rows(prereg) if r["what_changed"].startswith(GATE_MARK) and r["decision"] == "pass"
            and row_underlying(r) == key]
    return rows[-1] if rows else None


def resolve_line(research_dir: Path | str, strategy_id: str, underlying: str | None, what: str = "hold-out run"):
    """(binding, spec, key, label) of one gated line: a multi-underlying spec needs the underlying; a single-underlying
    (or equity) spec is gated, and recorded, without one (key '')."""
    research = Path(research_dir)
    b = Registry.load(research / "prereg" / "registry.json").binding(strategy_id)
    if b is None:
        raise _refuse(f"{strategy_id} has no approved prereg in registry.json")
    try:
        spec, _ = load_prereg(research, b.prereg)
    except GateSpecError as exc:
        raise _refuse(f"{b.prereg}: {exc}") from exc
    uls = spec.underlyings() if spec.sleeve == "fno" else []
    key = (underlying or "").upper()
    if len(uls) > 1:
        if not key:
            raise _refuse(f"{b.prereg} covers {', '.join(uls)}: choose the underlying (each has its own {what})")
        if key not in uls:
            raise _refuse(f"{key} is not one of {b.prereg}'s underlyings {', '.join(uls)}")
    else:
        if key and key not in uls:
            raise _refuse(f"{b.prereg} has no underlying {key}")
        key = ""
    return b, spec, key, f"{b.prereg}{' ' + key if key else ''}"


def gate_pass(research_dir: Path | str, prereg: str, key: str, label: str) -> tuple[str, dict[str, Any]]:
    """(config hash, config) of the line's latest §6.2 pass row; refused when it names no selected parameters."""
    row = _gate_row(ResearchLedger(Path(research_dir) / "ledger.md"), prereg, key)
    try:
        cfg = json.loads(row["config"].split(" ", 1)[1]) if row else {}
    except (IndexError, ValueError):
        cfg = {}
    if not isinstance(cfg.get("params"), dict):
        raise _refuse(f"{label}: the §6.2 pass row in the ledger has no selected parameters")
    return row["config"].split(" ", 1)[0], cfg


def preflight(research_dir: Path | str, strategy_id: str, underlying: str | None) -> HoldoutPlan:
    """Everything that decides whether the run may happen, from the files alone (no data loaded)."""
    research = Path(research_dir)
    b, spec, key, label = resolve_line(research, strategy_id, underlying)
    state = underlying_states(ResearchLedger(research / "ledger.md"), b.prereg).get(key, {"gate": None, "final": None})
    if state["final"]:
        raise _refuse(f"{label} already had its hold-out run ({state['final']}); it is never repeated — a new attempt "
                      "needs a new prereg with a later hold-out")
    if state["gate"] is None:
        raise _refuse(f"{label} has no §6.2 verdict yet: the hold-out run comes after a §6.2 pass")
    if state["gate"] == "fail":
        raise _refuse(f"{label} failed §6.2 and is closed; there is no hold-out run")
    _, cfg = gate_pass(research, b.prereg, key, label)
    return HoldoutPlan(strategy_id, b.prereg, key, spec.for_underlying(key or None), b.holdout_start, dict(cfg["params"]),
                       str(cfg["capital"]) if cfg.get("capital") else None, cfg)


# ---- data: the gate's gaps, plus bars that reach today ------------------------------------------------------------------

def _last_bar(path: Path) -> date | None:
    try:
        frame = pd.read_parquet(path, columns=[])
    except Exception:  # noqa: BLE001 - an unreadable file counts as missing
        return None
    if len(frame.index) == 0:  # no columns read: `.empty` would be True even with an index
        return None
    idx = pd.DatetimeIndex(frame.index)
    last = idx.max()
    return (last.tz_convert("Asia/Kolkata") if last.tzinfo else last).date()


_OPTION_FILE = re.compile(r"_(\d{4}-\d{2}-\d{2})_\d+m\.parquet$")


def _last_option_day(data_dir: Path, underlying: str) -> date | None:
    folder = DataLayout(data_dir).fno()
    if not folder.is_dir():
        return None
    best = None
    with os.scandir(folder) as it:
        for e in it:
            if e.name.startswith(f"{underlying}_"):
                m = _OPTION_FILE.search(e.name)
                if m and (best is None or m.group(1) > best):
                    best = m.group(1)
    return date.fromisoformat(best) if best else None


def data_gap(spec: GateSpec, settings, today: date) -> str | None:
    """Why the hold-out run cannot run on the data on disk (None = it can): the §6.2 checks over the hold-out window,
    and the bars must reach within FRESH_DAYS of today."""
    from ..data.store import BarStore
    from .gate_batch import EQUITY_MIN_COVERAGE, data_gaps

    gap = data_gaps(spec, settings)
    if gap:
        return gap
    store, oldest = BarStore(settings.data_dir), today - timedelta(days=FRESH_DAYS)
    if spec.sleeve == "fno":
        return _fno_staleness(spec, settings, store, oldest, today)
    return _equity_staleness(spec, settings, store, oldest, today, EQUITY_MIN_COVERAGE)


def _fno_staleness(spec: GateSpec, settings, store, oldest: date, today: date) -> str | None:
    """The signal's bars, then each underlying's option files (when the spec trades options), must reach `oldest`."""
    sym = (spec.signal_symbol or "").upper()
    last = _last_bar(Path(store._path(sym, spec.timeframe)))
    if last is None or last < oldest:
        return f"{spec.timeframe} bars for {sym} end on {last}: refresh them first (the run must reach {today})"
    for u in spec.underlyings() if (spec.fno or {}).get("options", True) else []:
        day = _last_option_day(settings.data_dir, u)
        if day is not None and day < oldest:
            return f"{u} option bars end on {day}: run the F&O back-fill to the present first"
    return None


def _equity_staleness(spec: GateSpec, settings, store, oldest: date, today: date, min_share: float) -> str | None:
    """At least `min_share` of the universe's members over the hold-out must have bars reaching `oldest`."""
    from .universes import load_point_in_time

    members = sorted(set(load_point_in_time(settings.data_dir, spec.universe).members_over(spec.holdout_start, today)))
    fresh = sum(1 for m in members if (d := _last_bar(Path(store._path(m, spec.timeframe)))) and d >= oldest)
    if not members or fresh / len(members) < min_share:
        return (f"{spec.timeframe} bars reach {oldest} for {fresh} of {len(members)} {spec.universe} members "
                f"(need {min_share:.0%}): refresh them first")
    return None


# ---- judging --------------------------------------------------------------------------------------------------------------

def judge(equity: pd.Series, start: pd.Timestamp, *, capital: float, dd_limit_pct: float) -> dict[str, Any]:
    """§6.3 on the equity from `start` (the bars before it are the warm-up): Sharpe > 0 on one return per IST session
    and max drawdown % of the equity at `start` within the §6.2 limit."""
    from ..backtest.metrics import max_drawdown
    from ..research.strategy_gate import _sharpe, session_returns

    before = equity[equity.index < start]
    base = float(before.iloc[-1]) if len(before) else float(capital)
    eq = equity[equity.index >= start].astype(float)
    if eq.empty:
        raise _refuse(f"no bars on or after the hold-out start {start.date()}")
    sharpe = _sharpe(session_returns(eq, base))
    dd = abs(max_drawdown(eq, base)[0])
    ret = float(eq.iloc[-1] / base - 1.0) * 100
    checks = {
        "holdout_sharpe": {"label": "Hold-out net Sharpe (one return per session)", "value": round(sharpe, 4),
                           "threshold": "> 0", "passed": sharpe > 0, "note": f"return {ret:+.1f} %"},
        "holdout_drawdown": {"label": "Hold-out max drawdown % (from the hold-out start)", "value": round(dd, 4),
                             "threshold": f"≤ {dd_limit_pct:g} %", "passed": dd <= dd_limit_pct, "note": ""},
    }
    return {"verdict": "PASS" if all(c["passed"] for c in checks.values()) else "FAIL", "checks": checks,
            "sharpe": sharpe, "max_dd_pct": dd, "return_pct": ret, "base": base}


# ---- the run --------------------------------------------------------------------------------------------------------------

def _now() -> str:
    return utc_iso()


def _report(plan: HoldoutPlan, out: dict[str, Any], capital: Decimal, dd_limit: float, research: Path) -> Path:
    name = f"{plan.prereg}-holdout{'-' + plan.key if plan.key else ''}.md"
    path = research / "reports" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [f"| {c['label']} | {c['value']} | {c['threshold']} | {'pass' if c['passed'] else '**FAIL**'} | {c['note']} |"
            for c in out["checks"].values()]
    path.write_text("\n".join([
        f"# {plan.prereg}: {plan.strategy_id}{' ' + plan.key if plan.key else ''} — §6.3 hold-out run", "",
        (f"- Window {out['window']} (bars before {plan.holdout_start} only warm the strategy up); capital ₹{capital}; "
         f"drawdown limit {dd_limit:g} % (⅔ of the sleeve stop)"),
        f"- Selected parameters (from the §6.2 pass): `{json.dumps(plan.selected, sort_keys=True)}`",
        (f"- Trades in the window: {out['costs']['trades']}; gross ₹{out['costs']['gross_pnl']}, costs "
         f"₹{out['costs']['costs']}, net ₹{out['costs']['net_pnl']}"),
        "- One run only: this result is final for this prereg and underlying.", "",
        "| check | value | threshold | result | note |", "|---|---|---|---|---|", *rows, "",
        f"## Verdict (requirements §6.3): {out['verdict']}", ""]), encoding="utf-8")
    return path


def _execute(plan: HoldoutPlan, db, settings, today: date) -> tuple[dict[str, Any], Decimal, float, Any]:
    from .gate_runner import (
        DD_SHARE_OF_STOP,
        TRADE_COLUMNS,
        build_config,
        equity_points,
    )
    from .strategy_test import StrategyRunner

    spec = plan.spec.model_copy(update={"to": today})
    gap = data_gap(spec, settings, today)
    if gap:
        raise _refuse(f"data missing, hold-out run not started (it can only run once): {gap}")
    capital = Decimal(plan.capital) if plan.capital else app_settings.sleeve_capital(db, spec.sleeve)
    dd_limit = round(app_settings.sleeve_stop_pct(db, spec.sleeve) * DD_SHARE_OF_STOP, 4)
    config, _ = build_config(spec, settings, capital, fno_defaults=app_settings.get_defaults(db)["fno"])
    config["params"] = {**config["params"], **plan.selected}
    timeline_symbol = (spec.signal_symbol or "").upper() if spec.sleeve == "fno" else None
    runner = StrategyRunner(config, settings, timeline_symbol=timeline_symbol)
    tz = runner.timeline.tz
    start = pd.Timestamp(plan.holdout_start)
    start = start.tz_localize(tz) if tz is not None else start
    result = runner.full_result(plan.selected, trade_start=start)
    out = judge(result.equity.astype(float), start, capital=float(capital), dd_limit_pct=dd_limit)
    trades = result.trades
    if len(trades):
        trades = trades[pd.to_datetime(trades["entry_ts"]) >= start]

    def total(col: str) -> float:
        return round(float(trades[col].sum()), 2) if col in trades.columns and len(trades) else 0.0

    last = pd.Timestamp(runner.timeline[-1]) if len(runner.timeline) else start
    out.update({"window": f"{plan.holdout_start}..{last.date()}", "warnings": list(runner.warnings),
                "costs": {"trades": len(trades), "gross_pnl": total("gross_pnl"), "costs": total("costs"),
                          "net_pnl": total("net_pnl")}})
    eq = result.equity.astype(float)
    eq = eq[eq.index >= start]
    out["oos_equity"] = equity_points(eq.pct_change().fillna(eq.iloc[0] / out["base"] - 1.0), out["base"])
    return out, capital, dd_limit, (trades, [c for c in TRADE_COLUMNS if c in trades.columns])


def run_holdout(db, research_dir: Path | str, strategy_id: str, underlying: str | None, settings=None, *,
                today: date | None = None, run_id: int | None = None, log: Callable[..., None] | None = None) -> dict[str, Any]:
    """Run, judge and record the one hold-out run. `run_id` = the queued `gate_runs` row of an API job; without it the
    run gets its own one-run "holdout" batch (the CLI)."""
    from ..clock import RealClock
    from ..config import Settings
    from . import gate_batch

    settings = settings or Settings.load()
    research = Path(research_dir)
    today = today or RealClock().today_ist()
    plan = preflight(research, strategy_id, underlying)
    label = f"{strategy_id}{' ' + plan.key if plan.key else ''}"
    (log or (lambda *_a, **_k: None))(f"{label}: hold-out run from {plan.holdout_start} with {plan.selected}", 10)
    started = _now()
    if run_id is None:
        gate_batch.ensure_idle(db)
        run_id = _new_run(db, plan, requested_by=f"{REQUESTED_BY}-cli", data_dir=settings.data_dir)
    gate_batch._update(db, run_id, status="running", started_at=started, error=None)
    try:
        out, capital, dd_limit, (trades, cols) = _execute(plan, db, settings, today)
    except AppError as exc:  # refused before the window was judged: nothing is spent, the batch is finished
        gate_batch._update(db, run_id, status="refused", finished_at=_now(), error=exc.message[:2000])
        _close_batch(db, run_id)
        raise
    except Exception as exc:
        gate_batch._update(db, run_id, status="failed", finished_at=_now(), error=str(exc)[:2000])
        _close_batch(db, run_id, status="failed", error=str(exc)[:2000])
        raise
    report = _report(plan, out, capital, dd_limit, research)
    folder = Path(settings.data_dir) / "research" / "gates" / report.stem
    folder.mkdir(parents=True, exist_ok=True)
    trades[cols].to_csv(folder / "trades.csv", index=False)
    ResearchLedger(research / "ledger.md").record(
        plan.prereg, {**plan.gate_config, "params": plan.selected, "holdout_window": out["window"]},
        f"{HOLDOUT_MARK} (requirements §6.3; selected params of the §6.2 pass)", out["window"],
        "; ".join(f"{k} {c['value']} ({'pass' if c['passed'] else 'FAIL'})" for k, c in out["checks"].items())
        + f"; report {report.name}", out["verdict"].lower(), final=True)
    metrics = {"selected": plan.selected, "window": out["window"], "return_pct": round(out["return_pct"], 4),
               "oos_equity": out["oos_equity"], "warnings": out["warnings"], "costs": out["costs"],
               "trades_path": str(folder / "trades.csv"), "capital": str(capital), "dd_limit_pct": dd_limit, "holdout": True}
    gate_batch._update(db, run_id, status="done", verdict=out["verdict"], checks=json.dumps(out["checks"]),
                       metrics=json.dumps(metrics, default=str), report_path=str(report), finished_at=_now())
    _close_batch(db, run_id)
    return {**out, "run_id": run_id, "report": str(report), "prereg": plan.prereg, "underlying": plan.key}


def _new_run(db, plan: HoldoutPlan, *, requested_by: str, data_dir: Any = None) -> int:
    snap, digest = app_settings.gate_settings_snapshot(db, data_dir)
    with db.transaction() as conn:
        bid = int(conn.execute(
            "INSERT INTO gate_batches (created_at, requested_by, strategy_ids, settings_json, settings_hash, status) "
            "VALUES (?, ?, ?, ?, ?, 'queued')",
            (_now(), requested_by, json.dumps([plan.strategy_id]), json.dumps(snap, sort_keys=True), digest)).lastrowid)
        return int(conn.execute("INSERT INTO gate_runs (batch_id, strategy_id, prereg, underlying, status) "
                                "VALUES (?, ?, ?, ?, 'queued')", (bid, plan.strategy_id, plan.prereg, plan.key)).lastrowid)


def _close_batch(db, run_id: int, status: str = "done", error: str | None = None) -> None:
    with db.transaction() as conn:
        conn.execute("UPDATE gate_batches SET status = ?, finished_at = ?, error = ? WHERE id = "
                     "(SELECT batch_id FROM gate_runs WHERE id = ?)", (status, _now(), error, run_id))


def start(db, research_dir: Path | str, strategy_id: str, underlying: str | None, jobs_runner) -> dict[str, Any]:
    """LIB-09: queue the hold-out run as a job (one heavy job at a time, like a gate batch)."""
    from ..config import Settings
    from . import gate_batch

    plan = preflight(research_dir, strategy_id, underlying)  # refuse before anything is written
    gate_batch.ensure_idle(db)
    settings = Settings.load()
    run_id = _new_run(db, plan, requested_by=REQUESTED_BY, data_dir=settings.data_dir)
    with db.connection() as conn:
        batch_id = int(conn.execute("SELECT batch_id FROM gate_runs WHERE id = ?", (run_id,)).fetchone()[0])

    def body(log):
        gate_batch._set_batch(db, batch_id, status="running")
        return run_holdout(db, research_dir, strategy_id, plan.key, settings, run_id=run_id, log=log)

    rec = jobs_runner.submit("holdout_run", body, dedupe_key=f"holdout:{plan.prereg}:{plan.key}",
                             params={"strategy_id": strategy_id, "underlying": plan.key, "batch_id": batch_id})
    gate_batch._set_batch(db, batch_id, job_id=rec["job_id"])
    return {**gate_batch.get_batch(db, batch_id), "job_id": rec["job_id"], "run_id": run_id}
