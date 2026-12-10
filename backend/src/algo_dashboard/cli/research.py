"""Research gates and the strategy library. (fix plan P5-1: moved from the single-file cli.py unchanged.)

Shared helpers (`_client`, `_clock`, ...) are read from the package at call time, so tests can patch `cli._client`."""

from __future__ import annotations

import json
import re
import sys
from datetime import date

from .. import cli as _cli
from ..clock import utc_iso
from ..config import Settings


def cmd_signal_test(args, settings: Settings) -> None:
    """Research run (default) or the one final hold-out run of a registered signal over a point-in-time universe."""
    from pathlib import Path as _Path

    import pandas as pd

    from ..clock import RealClock
    from ..data.store import BarStore
    from ..research import signals as sg
    from ..research.holdout import Holdout
    from ..research.ledger import ResearchLedger
    from ..research.panel import load_daily_panel
    from ..research.register import SignalRegister
    from ..research.signal_eval import SignalTestContext, run_signal_test
    from ..services.universes import load_point_in_time

    sg.discover()
    cls = sg.get(args.signal)
    if cls is None:
        raise SystemExit(f"unknown signal {args.signal!r}; registered: {', '.join(sg.ids()) or 'none'}")
    start = date.fromisoformat(args.from_)
    end = date.fromisoformat(args.to) if args.to else RealClock().today_ist()
    loaded = load_daily_panel(BarStore(settings.data_dir), load_point_in_time(settings.data_dir, args.universe),
                              start, end)
    if loaded.panel["close"].empty:
        raise SystemExit(f"no daily bars for any member of {args.universe} between {start} and {end}")
    holdout = (Holdout(date.fromisoformat(args.holdout_start)) if args.holdout_start
               else Holdout.last_months(loaded.panel["close"].index, 12))
    research = _Path(args.research_dir)
    ledger = ResearchLedger(research / "ledger.md")
    ctx = SignalTestContext(ledger=ledger, register=SignalRegister(research / "signals.md"), holdout=holdout,
                            reports_dir=research / "reports")
    res = run_signal_test(
        cls(), loaded.panel, prereg=args.prereg, ctx=ctx, final=args.final, what_changed=args.what_changed,
        universe=loaded.universe, params={"universe": args.universe, "from": str(start), "to": str(end)},
    )
    rep = res.report

    def num(x):
        return None if x is None or pd.isna(x) else round(float(x), 6)

    print(json.dumps({
        "signal": args.signal, "prereg": args.prereg, "run": "final" if args.final else "research",
        "holdout_start": holdout.start.isoformat(),
        "window": {"start": rep.window_start.date().isoformat(), "end": rep.window_end.date().isoformat()},
        "ic_mean": num(rep.ic_mean), "t_stat": num(rep.t_stat), "half_life": num(rep.half_life),
        "folds_same_sign": num(rep.folds_same_sign), "net_spread": num(rep.net_spread), "turnover": num(rep.turnover),
        "coverage": num(rep.coverage), "overlaps": res.overlaps, "passed": res.verdict.passed,
        "failures": res.verdict.failures, "trials": ledger.trials(args.prereg),
        "missing_history": loaded.missing, "report": str(res.report_path.relative_to(research)),
    }, indent=2))


def cmd_strategy_test(args, settings: Settings) -> None:
    """§6.2 research run of a registered strategy; never reads the hold-out (QS-VAL-01/03/04, QS-SIG-05)."""
    from decimal import Decimal
    from pathlib import Path as _Path

    from ..services.gate_runner import GateJob, run_strategy_gate

    research = _Path(args.research_dir)
    if not (research / "prereg" / f"{args.prereg}.md").exists():
        raise SystemExit(f"no pre-registration {research / 'prereg' / (args.prereg + '.md')}: write and commit it first")
    spec, digest = _cli._gate_spec_from(args, research)
    from ..research.gate_spec import GateSpecError

    try:
        spec = spec.for_underlying(args.underlying)  # M28: several underlyings = one gate run each (owner Q3)
    except GateSpecError as exc:
        raise SystemExit(f"{args.prereg}: {exc}") from exc
    job = GateJob(prereg=args.prereg, spec=spec, research_dir=research, spec_hash=digest,
                  capital=Decimal(args.capital) if args.capital is not None else None,
                  dd_limit_pct=args.dd_limit, sleeve_stop_pct=args.sleeve_stop, prior_trials=args.prior_trials,
                  workers=args.workers, what_changed=args.what_changed)

    started = utc_iso()
    try:
        out = run_strategy_gate(job, settings)
    except ValueError as exc:
        raise SystemExit(f"{args.prereg}: {exc}") from exc
    if digest:  # M30: a prereg-spec gate is also a `gate_runs` row, so the library screen lists it like a batch run
        from ..db import Database
        from ..services.gate_batch import record_cli_run

        try:
            run_id = record_cli_run(Database(settings.data_dir / "algo.db"), strategy_id=spec.strategy, prereg=args.prereg,
                                    underlying=spec.underlying or "", out=out, spec=spec, spec_hash=digest, started_at=started,
                                    data_dir=settings.data_dir)
            out = {**out, "gate_run_id": run_id}
        except Exception as exc:  # noqa: BLE001 - the ledger and report already hold the verdict
            _cli.logger.warning("gate ran but its gate_runs row was not written (%s); `algod library import-reports` can add it", exc)
    print(json.dumps({k: v for k, v in out.items() if k not in ("folds", "grid", "oos_equity")}, indent=2, default=str))


def cmd_library(args, settings: Settings) -> None:
    """M29.5: the strategy library and gate batches from the shell (the same rows the dashboard shows)."""
    from pathlib import Path as _Path

    from ..db import Database
    from ..research.binding import Registry
    from ..services import gate_batch
    from ..services.library import library_catalog

    research, db = _Path(args.research_dir), Database(settings.data_dir / "algo.db")
    if args.library_cmd == "holdout":
        from ..services import holdout_run

        plan = holdout_run.preflight(research, args.strategy, args.underlying)
        label = f"{plan.strategy_id}{' ' + plan.key if plan.key else ''} ({plan.prereg})"
        print(f"{label}: one-time §6.3 hold-out run from {plan.holdout_start} with {plan.selected}")
        if not args.confirm:
            print("not run: add --confirm (the hold-out run can never be repeated)")
            return
        out = holdout_run.run_holdout(db, research, args.strategy, args.underlying, settings,
                                      log=lambda msg, *_: print(msg, file=sys.stderr))
        for c in out["checks"].values():
            print(f"  {c['label']}: {c['value']} ({c['threshold']}) {'pass' if c['passed'] else 'FAIL'}")
        print(f"{label}: {out['verdict']} over {out['window']}; report {out['report']}; gate run {out['run_id']}")
        return
    if args.library_cmd == "import-reports":
        from ..services.gate_import import import_gate_reports

        for item in import_gate_reports(db, research, dry_run=args.dry_run):
            label = f"{item['strategy_id']}{' ' + item['underlying'] if item['underlying'] else ''} ({item['prereg']})"
            what = (f"{'would import' if args.dry_run else 'imported'} {item['verdict']} from {_Path(item['report']).name}"
                    if item["action"] == "import" else f"skipped: {item['why']}")
            print(f"{label}: {what}")
        return
    if args.library_cmd == "list":
        print(f"{'strategy':<22} {'stage':<14} {'prereg':<16} {'gate':<8} trials")
        for r in library_catalog(db, research_dir=research):
            pre = (r.get("prereg") or {}).get("id") or "-"
            gate = (r.get("gate") or {}).get("status") or "-"
            print(f"{r['strategy_id']:<22} {r['stage']:<14} {pre:<16} {gate:<8} {r['trials']}")
        return
    if args.library_cmd == "show":
        run = gate_batch.get_run(db, args.run_id, research)
        print(f"run {run['id']} (batch {run['batch_id']}): {run['strategy_id']} {run['underlying'] or ''} "
              f"[{run['status']}] {run['verdict'] or ''}".rstrip())
        for name, c in (run["checks"] or {}).items():
            print(f"  {name:<18} {c.get('value')!s:<12} {'pass' if c.get('passed') else 'FAIL' if c.get('passed') is False else 'n/t'}")
        print(f"  report: {run['report_path'] or '-'}" + (f"\n  error: {run['error']}" if run["error"] else ""))
        return
    # run
    if args.resume is not None:
        if args.strategies or args.all_approved:
            raise SystemExit("--resume takes no strategy ids")
        bid = args.resume
        gate_batch.get_batch(db, bid)
        gate_batch.ensure_idle(db, except_id=bid)
    else:
        if bool(args.strategies) == bool(args.all_approved):
            raise SystemExit("give strategy ids or --all-approved (not both)")
        ids = args.strategies or sorted(Registry.load(research / "prereg" / "registry.json").bindings)
        est = gate_batch.estimate_batch(db, research, ids, settings)
        for e in est:
            when = "no calibration yet" if e["est_seconds"] is None else f"~{e['est_seconds'] / 60:.0f} min"
            print(f"  {e['strategy_id']:<18} {e['underlying'] or '-':<10} {e['engine_runs']:>4} engine runs "
                  f"({e['full_window_runs']:.1f} full-window), {when}" + (f"; REFUSED: {e['data_gap']}" if e["data_gap"] else ""))
        if args.estimate:
            return
        bid = gate_batch.create_batch(db, research, ids, requested_by="cli")
    print(f"batch {bid}: running one gate at a time (Ctrl-C stops; resume with `algod library run --resume {bid}`)")
    try:
        out = gate_batch.run_batch(lambda msg, progress=None: print(f"  {msg}", file=sys.stderr), db=db,
                                   research_dir=research, batch_id=bid, settings=settings, workers=args.workers)
    except KeyboardInterrupt:
        gate_batch.mark_interrupted(db, bid)
        raise
    b = gate_batch.get_batch(db, bid)
    for r in b["runs"]:
        print(f"  run {r['id']:<4} {r['strategy_id']:<18} {r['underlying'] or '-':<10} {r['status']:<9} {r['verdict'] or ''}")
    print(f"batch {bid}: {out}")


def cmd_signal_accept(args, settings: Settings) -> None:
    """Owner's decision: register a signal whose research report (written by signal-test) passed §6.1."""
    from pathlib import Path as _Path

    from ..research import signals as sg
    from ..research.register import SignalRegister
    from ..research.signal_eval import Verdict

    research = _Path(args.research_dir)
    report = _Path(args.report)
    text = report.read_text(encoding="utf-8") if report.exists() else ""
    head = re.match(r"# \S+ run \d+: (\S+) v(\d+) \((research|final)\)", text)
    if not head:
        raise SystemExit(f"{report} is not a signal-test report")
    sid, version, run = head.group(1), int(head.group(2)), head.group(3)
    if run != "research":
        raise SystemExit("acceptance is judged on a research-window run (§6.1), not the final hold-out run")
    if "## Verdict (requirements §6.1): PASS" not in text:
        raise SystemExit(f"{report.name} did not pass §6.1; it cannot be accepted")
    sg.discover()
    cls = sg.get(sid)
    if cls is None or cls.spec.version != version:
        raise SystemExit(f"{sid} v{version} is not the registered version of that signal")
    try:
        evidence = str(report.resolve().relative_to(research.resolve()))
    except ValueError:
        evidence = str(report)
    try:
        SignalRegister(research / "signals.md").accept(cls.spec, evidence=evidence, verdict=Verdict(True, []))
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    print(json.dumps({"accepted": sid, "version": version, "evidence": evidence}, indent=2))
