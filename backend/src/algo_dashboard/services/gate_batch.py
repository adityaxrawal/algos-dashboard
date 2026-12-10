"""M29.2: a batch of §6.2 gate runs as one background job.

A batch names approved strategies (bound to a prereg in `registry.json`); it holds one `gate_runs` row per strategy and
underlying its gate-spec covers (owner Q3: each F&O underlying is its own gate run). The job runs the rows one at a
time, each gate on its own process pool; it stops between grid points when cancelled, and a re-run of the same batch
skips what already finished. A prereg/underlying whose ledger already holds a §6.2 gate row is refused: one gate run
per prereg (a re-run needs a new prereg). The ledger and report file stay the research record; these rows drive the
job, the API and the library screen. Generic: no strategy is named here.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from ..clock import utc_iso
from ..data.layout import DataLayout
from ..errors import AppError
from ..paths import REPO_ROOT
from ..research.binding import GATE_MARK, Registry
from ..research.gate_spec import GateSpecError, load_prereg
from ..research.ledger import ResearchLedger
from . import app_settings

RUNNABLE = ("queued", "running", "cancelled")  # what a (re)run of a batch picks up; done/refused/failed stay
METRIC_KEYS = ("selected", "trials", "missing_symbols", "folds", "grid", "oos_equity", "warnings", "costs", "trades_path")


def _now() -> str:
    return utc_iso()


def default_workers(cores: int | None = None) -> int:
    """Owner Q7: a gate's pool takes at most half the CPU cores (batches may run beside deployments)."""
    return max(1, (cores if cores is not None else (os.cpu_count() or 2)) // 2)


def _bad(msg: str) -> AppError:
    return AppError(msg, error_code="INVALID_PARAMS", http_status=400)


def plan_runs(research_dir: Path, strategy_ids: list[str]) -> list[tuple[str, str, str]]:
    """(strategy, prereg, underlying) rows for a batch; '' = the spec's only underlying or an equity universe."""
    from ..strategies import registry

    registry.discover()
    reg = Registry.load(Path(research_dir) / "prereg" / "registry.json")
    if not strategy_ids:
        raise _bad("a batch needs at least one strategy")
    out: list[tuple[str, str, str]] = []
    for sid in dict.fromkeys(strategy_ids):
        if registry.get(sid) is None:
            raise _bad(f"{sid}: no such strategy plugin")
        b = reg.binding(sid)
        if b is None:
            raise _bad(f"{sid}: no approved prereg in registry.json")
        try:
            spec, _ = load_prereg(research_dir, b.prereg)
        except GateSpecError as exc:
            raise _bad(f"{sid}: {exc}") from exc
        uls = spec.underlyings()
        out += [(sid, b.prereg, u) for u in uls] if len(uls) > 1 else [(sid, b.prereg, "")]
    return out


def ensure_idle(db, except_id: int | None = None) -> None:
    """One batch at a time: two at once could both pass the ledger check and gate the same prereg twice (and would take
    every core). A batch left `running` by a killed CLI process is cleared by resuming it."""
    with db.connection() as conn:
        row = conn.execute("SELECT id, requested_by FROM gate_batches WHERE status IN ('queued', 'running') AND id IS NOT ? "
                           "ORDER BY id LIMIT 1", (except_id,)).fetchone()
    if row is not None:
        raise AppError(f"gate batch {row[0]} is still queued or running: one batch at a time (if its process is gone, "
                       f"resume it with `algod library run --resume {row[0]}`)", error_code="CONFLICT", http_status=409,
                       details={"batch_id": row[0]})


def recover_interrupted(db) -> int:
    """Boot recovery: an API batch left queued/running by a restart becomes cancelled (resumable). CLI batches are left
    alone, since a foreground run may still be alive."""
    now = _now()
    with db.transaction() as conn:
        ids = [r[0] for r in conn.execute(
            "SELECT id FROM gate_batches WHERE status IN ('queued', 'running') AND requested_by IN ('api', 'holdout')")]
        for bid in ids:
            conn.execute("UPDATE gate_runs SET status = 'cancelled', finished_at = ? WHERE batch_id = ? AND status = 'running'",
                         (now, bid))
            conn.execute("UPDATE gate_batches SET status = 'cancelled', finished_at = ?, error = 'interrupted by restart' "
                         "WHERE id = ?", (now, bid))
    return len(ids)


def record_cli_run(db, *, strategy_id: str, prereg: str, underlying: str, out: dict[str, Any], spec, spec_hash: str | None,
                   started_at: str, data_dir: Any = None) -> int:
    """M30: a gate run by `algod strategy-test --prereg` gets the same `gate_runs` row as a batch run (in its own one-run
    "cli" batch with the Settings snapshot), so the library screen shows CLI and UI gates alike."""
    from ..strategies import registry

    snap, digest = app_settings.gate_settings_snapshot(db, data_dir)
    plugin = registry.get(strategy_id)
    try:
        full_runs = estimate_runs(spec)["full_window_runs"]
    except ValueError:  # a window too short to estimate: the run itself is still recorded
        full_runs = None
    with db.transaction() as conn:
        cur = conn.execute(
            "INSERT INTO gate_batches (created_at, requested_by, strategy_ids, settings_json, settings_hash, status, finished_at) "
            "VALUES (?, 'cli', ?, ?, ?, 'done', ?)", (started_at, json.dumps([strategy_id]), json.dumps(snap, sort_keys=True), digest, _now()))
        bid = int(cur.lastrowid)
        cur = conn.execute(
            "INSERT INTO gate_runs (batch_id, strategy_id, prereg, underlying, status, verdict, checks, metrics, prereg_hash, "
            "plugin_version, data_hash, git_commit, report_path, started_at, finished_at) VALUES (?, ?, ?, ?, 'done', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (bid, strategy_id, prereg, underlying or "", out.get("verdict"), json.dumps(out.get("checks"), default=str),
             json.dumps({**{k: out.get(k) for k in METRIC_KEYS}, "full_window_runs": full_runs}, default=str),
             spec_hash, getattr(plugin, "version", None), out.get("data_hash"), _git_commit(), out.get("report"), started_at, _now()))
        return int(cur.lastrowid)


def create_batch(db, research_dir: Path, strategy_ids: list[str], *, requested_by: str) -> int:
    rows = plan_runs(research_dir, strategy_ids)  # validates everything before writing
    ensure_idle(db)
    snap, digest = app_settings.gate_settings_snapshot(db)
    with db.transaction() as conn:
        cur = conn.execute(
            "INSERT INTO gate_batches (created_at, requested_by, strategy_ids, settings_json, settings_hash, status) "
            "VALUES (?, ?, ?, ?, ?, 'queued')",
            (_now(), requested_by, json.dumps(list(dict.fromkeys(strategy_ids))), json.dumps(snap, sort_keys=True), digest))
        bid = int(cur.lastrowid)
        conn.executemany("INSERT INTO gate_runs (batch_id, strategy_id, prereg, underlying, status) VALUES (?, ?, ?, ?, 'queued')",
                         [(bid, sid, pid, u) for sid, pid, u in rows])
    return bid


def already_gated(ledger: ResearchLedger, prereg: str, underlying: str) -> bool:
    """True when the ledger holds a §6.2 gate verdict row for this prereg (and underlying, for a per-underlying run)."""
    for r in ledger.rows(prereg):
        if not r["what_changed"].startswith(GATE_MARK):
            continue
        try:
            cfg = json.loads(r["config"].split(" ", 1)[1])
        except (IndexError, json.JSONDecodeError):
            cfg = {}
        if (cfg.get("underlying") or "") == underlying:
            return True
    return False


def _git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True,
                              timeout=5, check=True).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def _update(db, run_id: int, **cols: Any) -> None:
    keys = ", ".join(f"{k} = ?" for k in cols)
    with db.transaction() as conn:
        conn.execute(f"UPDATE gate_runs SET {keys} WHERE id = ?", (*cols.values(), run_id))  # nosec B608 - placeholders / constant identifiers only


def _set_batch(db, batch_id: int, **cols: Any) -> None:
    keys = ", ".join(f"{k} = ?" for k in cols)
    with db.transaction() as conn:
        conn.execute(f"UPDATE gate_batches SET {keys} WHERE id = ?", (*cols.values(), batch_id))  # nosec B608 - placeholders / constant identifiers only


def _label(r: dict[str, Any]) -> str:
    return f"{r['strategy_id']}{' ' + r['underlying'] if r['underlying'] else ''}"


def _precheck_row(log, db, research: Path, ledger: ResearchLedger, r: dict[str, Any], settings):
    """(spec, digest) when the row may be gated; otherwise the row is recorded as refused / failed and None returned."""
    label = _label(r)
    if already_gated(ledger, r["prereg"], r["underlying"]):
        _update(db, r["id"], status="refused", finished_at=_now(),
                error=f"{r['prereg']}{' ' + r['underlying'] if r['underlying'] else ''} already has a §6.2 gate row "
                      "in the ledger: one gate run per prereg (a re-run needs a new prereg)")
        log(f"{label}: refused (already gated)")
        return None
    try:
        spec, digest = load_prereg(research, r["prereg"])
        spec = spec.for_underlying(r["underlying"] or None)
        gap = data_gaps(spec, settings)
    except Exception as exc:  # noqa: BLE001 - a spec that no longer loads fails its run only
        _update(db, r["id"], status="failed", finished_at=_now(), error=str(exc)[:2000])
        log(f"{label}: failed: {exc}")
        return None
    if gap:
        _update(db, r["id"], status="refused", finished_at=_now(), error=f"data missing, gate not run: {gap}")
        log(f"{label}: refused (data missing: {gap})")
        return None
    return spec, digest


def _gate_row(log, db, research: Path, batch_id: int, r: dict[str, Any], spec, digest: str, gate: Callable,
              settings, workers: int | None) -> tuple[Any, dict[str, Any]] | None:
    """Run the gate for one row: (plugin, gate output), or None when it failed (recorded). A cancel is recorded and
    re-raised."""
    from .. import jobs
    from ..strategies import registry
    from .gate_runner import GateJob

    label = _label(r)
    _update(db, r["id"], status="running", started_at=_now(), finished_at=None, error=None)
    try:
        plugin = registry.get(r["strategy_id"])
        job = GateJob(prereg=r["prereg"], spec=spec, research_dir=research, spec_hash=digest,
                      workers=workers or default_workers(), what_changed=f"batch {batch_id}",
                      cancel_check=jobs.check_cancelled)
        return plugin, gate(job, settings)
    except jobs.JobCancelled:
        _update(db, r["id"], status="cancelled", finished_at=_now())
        _set_batch(db, batch_id, status="cancelled", finished_at=_now())
        log(f"{label}: cancelled")
        raise
    except Exception as exc:  # noqa: BLE001 - one strategy's failure is recorded; the batch carries on
        _update(db, r["id"], status="failed", finished_at=_now(), error=str(exc)[:2000])
        log(f"{label}: failed: {exc}")
        return None


def _record_done(db, r: dict[str, Any], spec, digest: str, plugin, out: dict[str, Any], commit) -> None:
    _update(db, r["id"], status="done", verdict=out.get("verdict"), checks=json.dumps(out.get("checks"), default=str),
            metrics=json.dumps({**{k: out.get(k) for k in METRIC_KEYS},
                                "full_window_runs": estimate_runs(spec)["full_window_runs"]}, default=str),
            prereg_hash=digest, plugin_version=getattr(plugin, "version", None), data_hash=out.get("data_hash"),
            git_commit=commit, report_path=out.get("report"), finished_at=_now())


def run_batch(log: Callable[..., None], *, db, research_dir: Path, batch_id: int, settings=None,
              gate_fn: Callable | None = None, workers: int | None = None) -> dict[str, int]:
    """The job body: gate each runnable row in order. Raises `jobs.JobCancelled` when cancelled (rows left runnable)."""
    from .. import jobs
    from .gate_runner import run_strategy_gate

    gate = gate_fn or run_strategy_gate
    research = Path(research_dir)
    ledger = ResearchLedger(research / "ledger.md")
    with db.connection() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM gate_runs WHERE batch_id = ? ORDER BY id", (batch_id,))]
    if not rows:
        raise _bad(f"no gate batch {batch_id}")
    _set_batch(db, batch_id, status="running", finished_at=None, error=None)
    commit = _git_commit()
    todo = [r for r in rows if r["status"] in RUNNABLE]
    for i, r in enumerate(todo):
        try:
            jobs.check_cancelled()
        except jobs.JobCancelled:
            _set_batch(db, batch_id, status="cancelled", finished_at=_now())
            raise
        ready = _precheck_row(log, db, research, ledger, r, settings)
        if ready is None:
            continue
        spec, digest = ready
        log(f"{_label(r)}: gate {i + 1}/{len(todo)}", int(5 + 90 * i / max(len(todo), 1)))
        gated = _gate_row(log, db, research, batch_id, r, spec, digest, gate, settings, workers)
        if gated is None:
            continue
        plugin, out = gated
        _record_done(db, r, spec, digest, plugin, out, commit)
        log(f"{_label(r)}: {out.get('verdict')}")
    with db.connection() as conn:
        final = [r["status"] for r in conn.execute("SELECT status FROM gate_runs WHERE batch_id = ?", (batch_id,))]
    _set_batch(db, batch_id, status="done", finished_at=_now())
    return {k: final.count(k) for k in ("done", "failed", "refused")}


# ---- the job around run_batch: start, cancel, resume, read (API and CLI) ---------------------------------------------

def _row(conn, sql: str, args: tuple) -> dict[str, Any] | None:
    r = conn.execute(sql, args).fetchone()
    return dict(r) if r is not None else None


def _not_found(what: str) -> AppError:
    return AppError(f"{what} not found", error_code="NOT_FOUND", http_status=404)


SUMMARY = ("id", "strategy_id", "prereg", "underlying", "status", "verdict", "started_at", "finished_at", "error", "report_path")


def get_batch(db, batch_id: int) -> dict[str, Any]:
    with db.connection() as conn:
        b = _row(conn, "SELECT * FROM gate_batches WHERE id = ?", (batch_id,))
        if b is None:
            raise _not_found(f"gate batch {batch_id}")
        runs = [{k: r[k] for k in SUMMARY} for r in conn.execute(
            "SELECT * FROM gate_runs WHERE batch_id = ? ORDER BY id", (batch_id,))]
    b["strategy_ids"] = json.loads(b["strategy_ids"])
    b["settings"] = json.loads(b.pop("settings_json"))
    return {**b, "batch_id": b["id"], "runs": runs}


def list_batches(db, limit: int = 20) -> list[dict[str, Any]]:
    with db.connection() as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM gate_batches ORDER BY id DESC LIMIT ?", (limit,))]
    return [get_batch(db, i) for i in ids]


TRADES_SHOWN = 500


def get_run(db, run_id: int, research_dir: Path, data_dir: Path | None = None) -> dict[str, Any]:
    with db.connection() as conn:
        r = _row(conn, "SELECT * FROM gate_runs WHERE id = ?", (run_id,))
    if r is None:
        raise _not_found(f"gate run {run_id}")
    for k in ("checks", "metrics"):
        r[k] = json.loads(r[k]) if r[k] else None
    r["report_markdown"] = _report_text(r["report_path"], research_dir)
    if data_dir is not None:  # M30.3: the detail page's extras
        r["trades"], r["trades_total"] = _trades((r["metrics"] or {}).get("trades_path"), data_dir)
        pre = Path(research_dir) / "prereg" / f"{r['prereg']}.md"
        r["prereg_markdown"] = pre.read_text(encoding="utf-8") if pre.is_file() else None
        r["ledger"] = ResearchLedger(Path(research_dir) / "ledger.md").rows(r["prereg"])
        r["backtest_config"], r["backtest_config_error"] = backtest_config(db, research_dir, r)
    return r


def backtest_config(db, research_dir: Path, run: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """M30.3 "open in F4": the run's spec (its underlying) with the selected parameters, as a BT-01 request over the
    gate window (never the hold-out). F&O defaults are left to the F4 form, as for any dashboard run."""
    from ..config import Settings
    from .gate_runner import build_config

    selected = (run.get("metrics") or {}).get("selected")
    if not selected:
        return None, "the run has no selected parameters"
    try:
        spec, _ = load_prereg(research_dir, run["prereg"])
        spec = spec.for_underlying(run["underlying"] or None)
        config, _ = build_config(spec, Settings.load(), app_settings.sleeve_capital(db, spec.sleeve))
    except (GateSpecError, AppError, OSError, ValueError) as exc:
        return None, str(exc)
    config["params"] = {**config["params"], **selected}
    if config.get("universe"):  # F4 resolves a universe by name; the member list would be thousands of rows
        config["symbols"] = []
    return json.loads(json.dumps(config, default=str)), None


def _trades(path: str | None, data_dir: Path) -> tuple[list[dict[str, Any]] | None, int | None]:
    """The selected parameters' trades (first TRADES_SHOWN), only from under data/research/gates (the path is data)."""
    import pandas as pd

    if not path:
        return None, None
    base = (Path(data_dir) / "research" / "gates").resolve()
    p = Path(path).resolve()
    if not p.is_relative_to(base) or not p.is_file():
        return None, None
    frame = pd.read_csv(p)
    return json.loads(frame.head(TRADES_SHOWN).to_json(orient="records")), len(frame)


def _report_text(path: str | None, research_dir: Path) -> str | None:
    """The report file, only when it lies under the research reports folder (the path is data, not trusted)."""
    if not path:
        return None
    base = (Path(research_dir) / "reports").resolve()
    p = Path(path)
    p = (p if p.is_absolute() else REPO_ROOT / p).resolve()
    if not p.is_relative_to(base) or not p.is_file():
        return None
    return p.read_text(encoding="utf-8")


def submit(db, research_dir: Path, batch_id: int, jobs_runner) -> dict[str, Any]:
    """Queue the batch's job (a new batch, or a resume of a cancelled one) and record its job id."""
    rec = jobs_runner.submit("gate_batch", lambda log: run_batch(log, db=db, research_dir=research_dir, batch_id=batch_id),
                             dedupe_key=f"gate_batch:{batch_id}", params={"batch_id": batch_id})
    _set_batch(db, batch_id, job_id=rec["job_id"])
    return {**get_batch(db, batch_id), "job_id": rec["job_id"]}


def start_batch(db, research_dir: Path, strategy_ids: list[str], jobs_runner, *, requested_by: str) -> dict[str, Any]:
    return submit(db, research_dir, create_batch(db, research_dir, strategy_ids, requested_by=requested_by), jobs_runner)


def resume_batch(db, research_dir: Path, batch_id: int, jobs_runner) -> dict[str, Any]:
    b = get_batch(db, batch_id)
    if b["status"] in ("queued", "running") and b["requested_by"] == "api":
        return b  # already in this server's queue
    ensure_idle(db, except_id=batch_id)
    return submit(db, research_dir, batch_id, jobs_runner)


def cancel_batch(db, batch_id: int, jobs_runner) -> dict[str, Any]:
    """Ask the job to stop between grid points; a batch whose job is gone (restart) is marked cancelled at once."""
    b = get_batch(db, batch_id)
    if b["status"] not in ("queued", "running"):
        return b
    job = jobs_runner.request_cancel(b["job_id"]) if b["job_id"] else None
    if job is None or job["status"] == "cancelled":
        _set_batch(db, batch_id, status="cancelled", finished_at=_now())
    return get_batch(db, batch_id)


def mark_interrupted(db, batch_id: int) -> None:
    """A foreground run stopped by Ctrl-C: its running row and the batch become cancelled (resumable)."""
    with db.transaction() as conn:
        conn.execute("UPDATE gate_runs SET status = 'cancelled', finished_at = ? WHERE batch_id = ? AND status = 'running'",
                     (_now(), batch_id))
        conn.execute("UPDATE gate_batches SET status = 'cancelled', finished_at = ? WHERE id = ?", (_now(), batch_id))


# ---- M29.6: compute estimate and data pre-check ----------------------------------------------------------------------

EQUITY_MIN_COVERAGE = 0.90  # share of the universe's members over the window that must have bars


def estimate_runs(spec) -> dict[str, Any]:
    """Engine runs one gate makes (full grid; per fold the grid on its training span plus the chosen point on train+test;
    the 2x-cost run; the QS-RISK-06 shocks) and their total length in full-window runs."""
    import pandas as pd

    from ..research.stress import SHOCKS
    from ..research.walkforward import walk_forward_windows

    g = 1
    for values in spec.grid.values():
        g *= len(values)
    n = max(len(pd.bdate_range(spec.from_, spec.to)), 2)
    wins = walk_forward_windows(n, spec.folds, spec.train_ratio, "rolling", spec.purge_bars)
    train = sum(w.train_end - w.train_start + 1 for w in wins) / n
    test = sum(min(w.test_end, n - 1) - w.train_start + 1 for w in wins) / n
    return {"grid_points": g, "engine_runs": g + len(wins) * g + len(wins) + 1 + len(SHOCKS),
            "full_window_runs": round(g + g * train + test + 1 + len(SHOCKS), 6)}


def seconds_per_full_run(db, strategy_id: str) -> float | None:
    """Calibration from the latest finished gate runs of this strategy: wall seconds / full-window runs."""
    with db.connection() as conn:
        rows = conn.execute("SELECT started_at, finished_at, metrics FROM gate_runs WHERE strategy_id = ? AND status = 'done' "
                            "AND started_at IS NOT NULL ORDER BY id DESC LIMIT 5", (strategy_id,)).fetchall()
    rates = []
    for started, finished, metrics in rows:
        units = (json.loads(metrics) if metrics else {}).get("full_window_runs")
        if not units:
            continue
        secs = (datetime.fromisoformat(finished.replace("Z", "+00:00")) - datetime.fromisoformat(started.replace("Z", "+00:00")))
        rates.append(secs.total_seconds() / float(units))
    return sum(rates) / len(rates) if rates else None


def data_gaps(spec, settings) -> str | None:
    """Why this gate cannot run on the data on disk, or None. Checked before the gate so a missing input never costs the
    prereg its one gate row: an options gate needs `algod fno-coverage` for its underlying, every gate needs the signal or
    universe bars of its timeframe."""
    from ..config import Settings
    from ..data.store import BarStore
    from .universes import load_point_in_time

    settings = settings or Settings.load()
    store = BarStore(settings.data_dir)
    if spec.sleeve == "fno":
        return _fno_gaps(spec, settings, store)
    return _equity_gaps(spec, settings, store, load_point_in_time)


def _fno_gaps(spec, settings, store) -> str | None:
    fno = spec.fno or {}
    if fno.get("options", True):
        reports = DataLayout(settings.data_dir).reports()
        missing = [u["symbol"] for u in fno.get("underlyings", [])
                   if not any(reports.glob(f"fno-coverage-{u['symbol']}-*.json"))]
        if missing:
            return (f"no option coverage report for {', '.join(missing)} "
                    f"(run `algod fno-coverage --underlying {missing[0]}` after its back-fill)")
    sym = (spec.signal_symbol or "").upper()
    if sym and not Path(store._path(sym, spec.timeframe)).exists():
        return f"no {spec.timeframe} bars for {sym}"
    return None


def _equity_gaps(spec, settings, store, load_point_in_time) -> str | None:
    try:
        members = sorted(set(load_point_in_time(settings.data_dir, spec.universe).members_over(spec.from_, spec.to)))
    except Exception as exc:  # noqa: BLE001 - a missing universe file is a data gap
        return f"universe {spec.universe}: {exc}"
    have = sum(1 for m in members if Path(store._path(m, spec.timeframe)).exists())
    if not members or have / len(members) < EQUITY_MIN_COVERAGE:
        return f"{spec.timeframe} bars for {have} of {len(members)} {spec.universe} members (need {EQUITY_MIN_COVERAGE:.0%})"
    return None


def estimate_batch(db, research_dir: Path, strategy_ids: list[str], settings) -> list[dict[str, Any]]:
    """Per planned run: engine runs, full-window runs, estimated seconds (None until the strategy has run once) and the
    data gap that would refuse it."""
    out = []
    for sid, pid, ul in plan_runs(research_dir, strategy_ids):
        spec, _ = load_prereg(research_dir, pid)
        spec = spec.for_underlying(ul or None)
        est = estimate_runs(spec)
        rate = seconds_per_full_run(db, sid)
        out.append({"strategy_id": sid, "prereg": pid, "underlying": ul, **est,
                    "est_seconds": None if rate is None else round(rate * est["full_window_runs"], 1),
                    "data_gap": data_gaps(spec, settings)})
    return out
