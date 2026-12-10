"""Command-line interface: `algod <command>`.

Commands:
  fetch-history   Pull daily bars from Dhan into the local parquet store
  instruments     Refresh the instrument master CSV for a segment
  data-report     Coverage and data quality report for stored bars
  nse-fetch       Fetch NSE public archive files (bhavcopy, ban list, participant OI, index close)
  nse-report      Quality report for one NSE archive dataset
  nse-holidays    Weekdays the NSE archive proves were market holidays
  constituents-snapshot  Save today's NSE index constituent list
  constituents-build     Rebuild a point-in-time universe from snapshots + change log
  universe-lock          Mark an existing universe read-only (API/UI cannot replace or delete it)
  dhan-ids               SYMBOL:SECURITY_ID pairs for an index's members (for fetch-history)
  constituents-scan      Download NSE Indices press releases (PDF + text)
  constituents-check     Replay a change log from the latest snapshot; write conflicts.csv
  constituents-extract   Draft an index change log from NSE Indices press releases (for review)
  constituents-apply     Write changes.csv from the draft plus the reviewed corrections.csv
  signal-test     Test a registered signal (IC, decay, spread net of costs, overlap); records the run in the ledger
  signal-accept   Add a signal to the accepted-signal register from its passing research report
  strategy-test   Requirements §6.2 for a strategy over a point-in-time universe (grid, walk-forward, DSR, PBO,
                  2x costs, plateau, sub-periods, drawdown, bets); records every grid point in the ledger
  index-close-check      Compare Dhan's daily index close with NSE's official close
  fo-reference-check     Check expiry rules and lot sizes against the stored NSE F&O bhavcopies (read-only)
  fno-expiry-check       NSE settlement vs official close on every expiry; Dhan expiry-day option bars (gaps, right contract)
  fno-backfill           Bulk-fetch 1-min index option series (every session x ATM±N x CE/PE) into data/fno; resumable, capped
  bars-backfill          Bulk-fetch intraday bars of a point-in-time universe into data/<tf>; resumable, rides out rate limits
  fno-coverage           Option cache coverage per session and per grid-point probe -> data/reports/fno-coverage-<UL>-<date>.json
  fut-continuous         Continuous near-month index future from NSE F&O bhavcopies (roll 3 sessions before expiry) + gap check
  margins-import         Dhan's margin sheet: equity leverage + ASM/GSM/ESM/SMS lists -> data/reference/margins/<date>/ + diff
  data-sync --once       M32.18: one data-sync pass (catch-up plan + fetch); no-op while the server leads the sync
  data-catalog           M32.6: refresh the series catalog (bar_series) from the curated files (--rebuild)
  data-freeze-legacy     M32.4: copy curated daily/5m bars to data/raw/legacy as raw generation 0
  dhan-probe             M32.0: measure Dhan feed and bar facts on a trading day (session, then eod at set times)
  margin-sample          F&O margin rates from Dhan's margin calculator (futures, naked + hedged shorts, NRML and MIS)
                         -> data/reference/margins/fno/<date>.json; backtests, gates and paper use the latest
  option-spreads         Sample index-option bid-ask spreads from Dhan's chain (run in market hours) -> ticks by moneyness
  db-init         Initialize/migrate SQLite WAL database
  preflight       Verify Dhan token, static IP, kill-switch, and live readiness
  backup          Run online SQLite + config/journal backup and restore drill
  eod-report      Run EOD summary report, backup, log rotation, outbox flush
  generate-launchd  Generate macOS LaunchAgents + caffeinate plists
  nightly         The nightly data job: NSE files + Dhan daily/5-min bars; writes data/logs/nightly-status.json
  data-health     Freshness of every dataset (green/amber/red); --alert queues one email per red dataset per day
  data-audit      Holes inside stored bars, NSE archive datasets and the option cache; --fix queues bar repairs
  data-status     data-health + data-report + nse-report + fno-coverage in one report, by section
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import re
import sys
from datetime import date, datetime, timedelta

from .clock import Clock, RealClock, utc_iso
from .config import Settings
from .data.dhan_client import DhanClient
from .data.instruments import InstrumentMaster
from .data.layout import DataLayout
from .data.store import BarStore
from .errors import AppError, sanitize_text
from .exit_codes import BUSY, PARTIAL, for_stop
from .logging_setup import configure_logging

logger = logging.getLogger("algod")


def _client(settings: Settings) -> DhanClient:
    if not settings.has_dhan_credentials:
        sys.exit("Missing DHAN_CLIENT_ID / DHAN_ACCESS_TOKEN — copy .env.example to .env and fill it in.")
    return DhanClient(settings.dhan_client_id, settings.dhan_access_token, settings.api_base)


def _symbol_specs(args) -> list[tuple[str, str]]:
    """Parse symbol specs into (symbol, security_id) pairs.

    Accepted forms per symbol: "SYM" (needs --security-id, single symbol only),
    "SYM:SECURITY_ID", or "SYM=SECURITY_ID". CR-13: one --security-id must not
    silently be reused across distinct symbols.
    """
    pairs: list[tuple[str, str]] = []
    for token in args.symbols:
        for sep in (":", "="):
            if sep in token:
                sym, _, sec = token.partition(sep)
                pairs.append((sym.strip(), sec.strip()))
                break
        else:
            pairs.append((token.strip(), ""))
    missing = [s for s, sec in pairs if not sec]
    if missing:
        if getattr(args, "security_id", None):
            if len(pairs) == 1:
                pairs[0] = (pairs[0][0], args.security_id)
            else:
                sys.exit(
                    f"one --security-id cannot cover multiple symbols {missing}. "
                    f"Use SYMBOL:SECURITY_ID pairs (e.g. TCS:11536 HDFCBANK:1333)."
                )
        else:
            sys.exit(f"missing security ids for {missing}; use SYMBOL:SECURITY_ID or --security-id (single symbol)")
    return pairs


def _clock() -> Clock:
    """The CLI's clock (tests swap it). "Today" is always the IST date from here, never the machine's (rule 7)."""
    return RealClock()


def _today(args=None) -> date:
    """IST today, or `--as-of` where a command offers it (deterministic replays)."""
    as_of = getattr(args, "as_of", None)
    return date.fromisoformat(as_of) if as_of else _clock().today_ist()


def cmd_fetch_history(args, settings: Settings) -> None:
    """Daily or intraday bars for each symbol, through the data-sync queue (fix plan P3-2): each symbol becomes one
    manual `sync_tasks` window worked by the standard worker (lease, budget, raw -> curate -> catalog). A window the
    store already holds is not requested again; `--refetch` asks for it anyway. One failing symbol is reported and the
    rest carry on (exit 1); a token or budget stop ends the run at once (exit 2 / 4). Holds the bulk-fetch lock."""
    import os as _os
    import socket

    from .data.locks import BulkFetchBusy, bulk_fetch_lock
    from .db import Database
    from .exit_codes import AUTH, BUDGET
    from .services import data_sync as ds

    tf = getattr(args, "timeframe", "daily") or "daily"
    if tf != "daily" and tf not in ds._INTERVAL:
        sys.exit(f"invalid timeframe {tf!r}; expected 'daily' or '1m'|'5m'|'15m'|'25m'|'60m'")
    specs = _symbol_specs(args)
    start = date.fromisoformat(args.from_)
    end = date.fromisoformat(args.to) if args.to else RealClock().today_ist()
    db = Database(settings.data_dir / "algo.db")
    store = BarStore(settings.data_dir)
    worker = ds.SyncWorker(db, settings.data_dir, client_factory=lambda: _client(settings), lane="interactive",
                           owner=f"fetch-history:{socket.gethostname()}:{_os.getpid()}")
    failed: list[str] = []
    skipped = 0
    try:
        with bulk_fetch_lock(DataLayout(settings.data_dir).logs(), f"fetch-history {tf}"):
            for symbol, security_id in specs:
                window = ds.manual_window(store, symbol, tf, start, end, refetch=args.refetch)
                if window is None:
                    skipped += 1
                    continue
                (task_id,) = ds.enqueue_manual(db, [{
                    "security_id": security_id, "symbol": symbol, "segment": args.segment, "instrument": args.instrument,
                    "tf": tf, "window_start": window[0], "window_end": end.isoformat(), "kind": window[1],
                    "fresh": args.refetch}])
                try:
                    ds.work_task(worker, task_id)
                except AppError as exc:
                    if exc.error_code == "DHAN_AUTH_ERROR":
                        print(f"fetch-history: Dhan rejected the token ({exc}); renew it, then run the same command "
                              "again", file=sys.stderr)
                        sys.exit(AUTH)
                    if exc.error_code == "BUDGET_EXHAUSTED":
                        print(f"fetch-history: {exc}; the queued tasks continue on the next run", file=sys.stderr)
                        sys.exit(BUDGET)
                    logger.error("fetch-history %s (%s) failed: %s", symbol, tf, exc)
                    failed.append(symbol)
    except BulkFetchBusy as exc:
        print(f"fetch-history: {exc}", file=sys.stderr)
        sys.exit(BUSY)
    if skipped:
        logger.info("fetch-history: %d of %d symbol(s) already stored through %s; nothing requested for them "
                    "(--refetch asks again)", skipped, len(specs), end)
    if failed:
        print(f"fetch-history: {len(failed)} of {len(specs)} symbol(s) failed ({', '.join(failed[:20])}"
              f"{' ...' if len(failed) > 20 else ''}); the rest were saved. Run the same command again to retry them.",
              file=sys.stderr)
        sys.exit(PARTIAL)


def cmd_instruments(args, settings: Settings) -> None:
    master = InstrumentMaster(settings.data_dir / "instruments")
    if not settings.has_dhan_credentials:
        sys.exit("need Dhan credentials to refresh the instrument master")
    frame = master.refresh(args.segment, settings.dhan_access_token, settings.dhan_client_id, base_url=settings.api_base)
    print(f"cached {len(frame)} instruments for {args.segment} -> {settings.data_dir}/instruments/{args.segment}.csv")


def cmd_data_report(args, settings: Settings) -> None:
    store = BarStore(settings.data_dir)
    symbols = args.symbols if args.symbols else None
    reports = store.quality_report(symbols=symbols, timeframe=args.timeframe, as_of_date=_today(args))
    payload = [r.as_dict() for r in reports]
    print(json.dumps(payload, indent=2))


def _nse_archive(settings: Settings):
    from .data.nse_archives import NSEArchive
    from .db import Database

    return NSEArchive(settings.data_dir, Database(settings.data_dir / "algo.db"))


def _date_range(args) -> tuple[date, date]:
    end = date.fromisoformat(args.to) if args.to else _today()
    return date.fromisoformat(args.from_), end


def _status_counts(results) -> dict[str, int]:
    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    return counts


def cmd_nse_fetch(args, settings: Settings) -> None:
    archive = _nse_archive(settings)
    if args.since_last_ok:  # P2-5: per dataset, from its last good day (7..max days back) through tomorrow
        today = _today(args)
        summary = {}
        for dataset in args.datasets:
            start = archive.since_last_ok_start(dataset, today, max_days=args.max_days)
            results = archive.ingest_range(dataset, start, today + timedelta(days=1), force=args.force,
                                           recheck_missing=args.recheck_missing)
            summary[dataset] = {"from": start.isoformat(), **_status_counts(results)}
        print(json.dumps(summary, indent=2))
        if any(c.get("error") for c in summary.values()):
            sys.exit(PARTIAL)
        return
    if args.days is not None:
        # Nightly window: the last N days through tomorrow (tomorrow's ban list is published tonight).
        today = _today(args)
        start, end = today - timedelta(days=args.days), today + timedelta(days=1)
    elif args.from_:
        start, end = _date_range(args)
    else:
        sys.exit("nse-fetch needs --from or --days")
    summary = {}
    for dataset in args.datasets:
        results = archive.ingest_range(dataset, start, end, force=args.force, recheck_missing=args.recheck_missing)
        counts: dict[str, int] = {}
        for r in results:
            counts[r.status] = counts.get(r.status, 0) + 1
        summary[dataset] = counts
    print(json.dumps(summary, indent=2))
    if any(c.get("error") for c in summary.values()):  # not_published (404) is not a failure: not out yet / holiday
        sys.exit(PARTIAL)


def cmd_nse_report(args, settings: Settings) -> None:
    start, end = _date_range(args)
    report = _nse_archive(settings).quality_report(args.dataset, start, end)
    print(json.dumps(report, indent=2, default=str))


def cmd_nse_holidays(args, settings: Settings) -> None:
    start, end = _date_range(args)
    for d in _nse_archive(settings).derived_holidays(start, end):
        print(d.isoformat())


def cmd_constituents_snapshot(args, settings: Settings) -> None:
    from .data.constituents import ConstituentStore

    today = _today()  # a snapshot is today's live list: no --as-of (it cannot be fetched for another day)
    frame = ConstituentStore(settings.data_dir).fetch_snapshot(args.index, today)
    print(json.dumps({"index": args.index, "as_of": today.isoformat(), "members": len(frame)}))


def cmd_constituents_build(args, settings: Settings) -> None:
    from .data.constituents import ConstituentStore, missing_history
    from .services.universes import save_universe

    start, end = _date_range(args)
    build = ConstituentStore(settings.data_dir).build_universe(args.index, start, end, _symbol_changes(settings))
    name = args.name or f"{args.index}-pit"
    out = io.StringIO()
    build.write_to(out)
    save_universe(settings.data_dir, name, out.getvalue(), generated_by="algod constituents-build")
    print(
        json.dumps(
            {
                "universe": name,
                "windows": len(build.frame),
                "symbols": int(build.frame["symbol"].nunique()),
                "coverage_from": build.coverage_from.isoformat(),
                "inferred": build.inferred,
                "warnings": build.warnings,
                "missing_daily_history": missing_history(build.frame, BarStore(settings.data_dir)),
            },
            indent=2,
            default=str,
        )
    )


def cmd_universe_lock(args, settings: Settings) -> None:
    from .services.universes import lock_universe

    print(json.dumps(lock_universe(settings.data_dir, args.name, generated_by=args.generated_by), indent=2))


def cmd_dhan_ids(args, settings: Settings) -> None:
    from .data.constituents import ConstituentStore, dhan_security_ids

    pairs, missing = dhan_security_ids(
        ConstituentStore(settings.data_dir), args.index, settings.data_dir / "instruments" / "NSE_EQ.csv"
    )
    if missing:
        print(f"no Dhan id for: {' '.join(missing)}", file=sys.stderr)
    print(" ".join(pairs))


def cmd_constituents_scan(args, settings: Settings) -> None:
    from .data.constituents import scan_press_releases

    start, end = _date_range(args)
    out = settings.data_dir / "nse" / "constituents" / "press_releases"
    counts = scan_press_releases(out, start, end, clock=_clock(), recheck=args.recheck)
    print(json.dumps(counts, indent=2))
    if counts["errors"]:
        sys.exit(PARTIAL)


def cmd_constituents_apply(args, settings: Settings) -> None:
    """changes.csv = changes_draft.csv - corrections ``drop`` rows + corrections ``add`` rows. Corrections that no
    longer match the draft (a re-extract now reads them) are listed as ``stale`` so the owner can retire them."""
    import pandas as pd

    base = settings.data_dir / "nse" / "constituents" / args.index
    key = ["effective_date", "symbol", "action"]
    draft = pd.read_csv(base / "changes_draft.csv", dtype=str).fillna("")
    fixes = pd.read_csv(base / "corrections.csv", dtype=str).fillna("")
    in_draft = set(map(tuple, draft[key].values))
    stale: list[str] = []
    drops, adds = set(), []
    for fx in fixes.to_dict("records"):
        k = (fx["effective_date"], fx["symbol"], fx["action"])
        label = f"{fx['op']} {' '.join(k)}"
        if fx["op"] == "drop" and k in in_draft:
            drops.add(k)
        elif fx["op"] == "drop":
            stale.append(f"{label}: not in the draft")
        elif fx["op"] == "add" and k in in_draft:
            stale.append(f"{label}: already in the draft")
        elif fx["op"] == "add":
            adds.append(fx)
        else:
            raise SystemExit(f"corrections.csv: unknown op {fx['op']!r} (use add or drop)")
    kept = draft[[tuple(r) not in drops for r in draft[key].values]][[*key, "source"]]
    out = pd.concat([kept, pd.DataFrame(adds, columns=fixes.columns)[[*key, "source"]]], ignore_index=True)
    out = out.drop_duplicates(key).sort_values(["effective_date", "action", "symbol"], ascending=[True, False, True])
    out.to_csv(base / "changes.csv", index=False)
    print(json.dumps({"index": args.index, "changes": len(out), "dropped": len(drops), "added": len(adds),
                      "stale": stale, "file": str(base / "changes.csv")}, indent=2))


def cmd_signal_test(args, settings: Settings) -> None:
    """Research run (default) or the one final hold-out run of a registered signal over a point-in-time universe."""
    from pathlib import Path as _Path

    import pandas as pd

    from .clock import RealClock
    from .data.store import BarStore
    from .research import signals as sg
    from .research.holdout import Holdout
    from .research.ledger import ResearchLedger
    from .research.panel import load_daily_panel
    from .research.register import SignalRegister
    from .research.signal_eval import SignalTestContext, run_signal_test
    from .services.universes import load_point_in_time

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


# strategy-test flags a gate-spec owns (M27.5): with a spec they must not be given, so a run cannot drift from the prereg
_SPEC_FLAGS = {"strategy": "strategy", "universe": "--universe", "from_": "--from", "to": "--to",
               "holdout_start": "--holdout-start", "grid": "--grid", "params": "--params", "benchmark": "--benchmark",
               "slippage_bps": "--slippage-bps", "folds": "--folds", "train_ratio": "--train-ratio",
               "purge_bars": "--purge-bars", "min_bets": "--min-bets", "bet_days": "--bet-days"}
_SPEC_REQUIRED = ("strategy", "universe", "from_", "to", "holdout_start", "grid")
_SPEC_DEFAULTS = {"params": "{}", "benchmark": "NIFTY", "slippage_bps": 5.0, "folds": 5, "train_ratio": 0.7,
                  "purge_bars": 21, "min_bets": 200, "bet_days": 21}


def _gate_spec_from(args, research):
    """(spec, hash) from the prereg's gate-spec, refusing flags the spec owns; for an old prose-only prereg a spec built
    from the flags (which are then required) and hash None. An invalid spec stops with the field's name."""
    from .research.gate_spec import GateSpec, GateSpecError, load_prereg

    try:
        spec, digest = load_prereg(research, args.prereg)
    except GateSpecError as exc:
        if "no ```gate-spec block" not in str(exc):
            raise SystemExit(f"{args.prereg}: {exc}") from exc
        missing = [_SPEC_FLAGS[k] for k in _SPEC_REQUIRED if getattr(args, k) is None]
        if missing:
            raise SystemExit(f"{args.prereg}: {exc}; without one the run needs {', '.join(missing)}") from exc
        try:
            grid = json.loads(args.grid)
        except json.JSONDecodeError:
            grid = None
        if not isinstance(grid, dict) or not grid or not all(isinstance(v, list) and v for v in grid.values()):
            raise SystemExit("--grid must be a JSON object of non-empty lists, e.g. '{\"n_names\": [8, 10, 12]}'") from None
        vals = {k: (getattr(args, k) if getattr(args, k) is not None else v) for k, v in _SPEC_DEFAULTS.items()}
        try:
            spec = GateSpec.model_validate({
                "strategy": args.strategy, "version": "flags", "sleeve": "equity", "universe": args.universe,
                "timeframe": "daily", "from": args.from_, "to": args.to, "holdout_start": args.holdout_start,
                "fixed_params": json.loads(vals["params"]), "grid": grid, "folds": vals["folds"],
                "train_ratio": vals["train_ratio"], "purge_bars": vals["purge_bars"], "min_bets": vals["min_bets"],
                "bet_days": vals["bet_days"], "capital_source": "sleeve", "benchmark": vals["benchmark"] or None,
                "slippage_bps": vals["slippage_bps"]})
        except Exception as exc2:
            raise SystemExit(f"{args.prereg}: {exc2}") from exc2
        return spec, None
    given = [flag for k, flag in _SPEC_FLAGS.items()
             if getattr(args, k) is not None and not (k == "strategy" and args.strategy == spec.strategy)]
    if args.capital is not None:
        given.append("--capital")
    if given:
        raise SystemExit(f"{args.prereg}: {', '.join(given)} given, but the prereg's gate-spec decides "
                         f"{'it' if len(given) == 1 else 'them'}; change the prereg (a new prereg or a ledger row), not the command")
    return spec, digest


def cmd_strategy_test(args, settings: Settings) -> None:
    """§6.2 research run of a registered strategy; never reads the hold-out (QS-VAL-01/03/04, QS-SIG-05)."""
    from decimal import Decimal
    from pathlib import Path as _Path

    from .services.gate_runner import GateJob, run_strategy_gate

    research = _Path(args.research_dir)
    if not (research / "prereg" / f"{args.prereg}.md").exists():
        raise SystemExit(f"no pre-registration {research / 'prereg' / (args.prereg + '.md')}: write and commit it first")
    spec, digest = _gate_spec_from(args, research)
    from .research.gate_spec import GateSpecError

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
        from .db import Database
        from .services.gate_batch import record_cli_run

        try:
            run_id = record_cli_run(Database(settings.data_dir / "algo.db"), strategy_id=spec.strategy, prereg=args.prereg,
                                    underlying=spec.underlying or "", out=out, spec=spec, spec_hash=digest, started_at=started,
                                    data_dir=settings.data_dir)
            out = {**out, "gate_run_id": run_id}
        except Exception as exc:  # noqa: BLE001 - the ledger and report already hold the verdict
            logger.warning("gate ran but its gate_runs row was not written (%s); `algod library import-reports` can add it", exc)
    print(json.dumps({k: v for k, v in out.items() if k not in ("folds", "grid", "oos_equity")}, indent=2, default=str))


def cmd_library(args, settings: Settings) -> None:
    """M29.5: the strategy library and gate batches from the shell (the same rows the dashboard shows)."""
    from pathlib import Path as _Path

    from .db import Database
    from .research.binding import Registry
    from .services import gate_batch
    from .services.library import library_catalog

    research, db = _Path(args.research_dir), Database(settings.data_dir / "algo.db")
    if args.library_cmd == "holdout":
        from .services import holdout_run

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
        from .services.gate_import import import_gate_reports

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

    from .research import signals as sg
    from .research.register import SignalRegister
    from .research.signal_eval import Verdict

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


def _symbol_changes(settings: Settings) -> list:
    """NSE symbol renames, downloaded once to data/nse/reference/symbolchange.csv."""
    from .data.constituents import parse_symbol_changes
    from .data.nse_archives import HttpFetcher

    ref = settings.data_dir / "nse" / "reference" / "symbolchange.csv"
    if not ref.exists():
        status, raw = HttpFetcher().get("https://nsearchives.nseindia.com/content/equities/symbolchange.csv")
        if status != 200:
            raise SystemExit(f"could not fetch NSE symbol changes (HTTP {status})")
        ref.parent.mkdir(parents=True, exist_ok=True)
        ref.write_bytes(raw)
    return parse_symbol_changes(ref.read_bytes())


def cmd_nse_prices(args, settings: Settings) -> None:
    """QS-DATA-02 prices: build daily bars from NSE bhavcopy for universe members Dhan has no history for, and repair
    level breaks / bad days in every Dhan daily series against NSE. Idempotent; run after any Dhan daily fetch."""
    from .data import curate
    from .data import nse_prices as npx
    from .services.universes import load_point_in_time

    store = BarStore(settings.data_dir)
    no_base: list[str] = []
    renames = _symbol_changes(settings)
    members = set(load_point_in_time(settings.data_dir, args.universe).members_over(date(1990, 1, 1), date(2100, 1, 1)))
    daily_dir = settings.data_dir / "daily"
    on_disk = {p.stem for p in daily_dir.glob("*.parquet")} if daily_dir.exists() else set()
    rows = npx.load_bhavcopy(settings.data_dir)
    built = repaired = breaks = patched = 0
    no_data = []
    for symbol in sorted(members | on_disk):
        existing = store.load_raw(symbol, "daily") if symbol in on_disk else None
        from_dhan = existing is not None and existing["source"].astype(str).str.contains("dhan").any()
        raw = npx.raw_daily(rows, symbol, renames)
        if from_dhan:
            if len(raw) < 2 * npx.BREAK_WINDOW + 1:
                continue  # an index, or a symbol NSE's equity files never had
            _, report = npx.repair_dhan(existing, raw, symbol)
            if report["breaks"] or report["patched_days"]:
                # M32.5: no in-place repair - keep the NSE reference, rebuild the curated series from raw + repair
                curate.save_repair_ref(settings.data_dir, symbol, raw)
                done = curate.rebuild(settings.data_dir, symbol, "daily")
                if not done["written"]:
                    no_base.append(symbol)
                    continue
                repaired += 1
                breaks += report["breaks"]
                patched += report["patched_days"]
            continue
        if symbol not in members:
            continue
        bars = npx.nse_bars(rows, symbol, renames)
        if bars is None:
            no_data.append(symbol)
            continue
        store.save(symbol, bars, "daily", source="nse", adjusted=True)
        built += 1
    print(f"built from NSE: {built} symbols; Dhan series repaired: {repaired} ({breaks} level breaks, {patched} bad days)")
    if no_base:
        print(f"not repaired, no raw fetch or legacy snapshot yet ({len(no_base)}): run `algod data-freeze-legacy` first - "
              + ", ".join(no_base[:20]))
    if no_data:
        print(f"no NSE rows ({len(no_data)}): {' '.join(no_data[:40])}{' ...' if len(no_data) > 40 else ''}")


def cmd_constituents_check(args, settings: Settings) -> None:
    import csv as _csv

    import pandas as pd

    from .data.constituents import (
        ConstituentStore,
        _normalise_changes,
        replay_check,
    )

    store = ConstituentStore(settings.data_dir)
    snaps = store.snapshots(args.index)
    if not snaps:
        raise SystemExit(f"no snapshots for {args.index}; run `algod constituents-snapshot {args.index}` first")
    as_of = max(snaps)
    base = settings.data_dir / "nse" / "constituents" / args.index
    frame = _normalise_changes(pd.read_csv(base / args.file, dtype=str).fillna(""))
    changes = [c for c in frame.to_dict("records") if c["effective_date"] <= as_of]
    res = replay_check(snaps[as_of], changes, _symbol_changes(settings))
    with (base / "conflicts.csv").open("w", newline="") as fh:
        w = _csv.DictWriter(fh, fieldnames=["effective_date", "symbol", "action", "problem", "source", "company"],
                            extrasaction="ignore")
        w.writeheader()
        w.writerows({**c, "effective_date": c["effective_date"].isoformat()} for c in res.conflicts)
    print(json.dumps({"index": args.index, "file": args.file, "snapshot": as_of.isoformat(),
                      "changes": len(changes), "conflicts": len(res.conflicts),
                      "earliest": res.earliest.isoformat() if res.earliest else None,
                      "members_at_start": len(res.members_at_start),
                      "conflicts_file": str(base / "conflicts.csv")}, indent=2))


def cmd_constituents_extract(args, settings: Settings) -> None:
    import csv as _csv

    from .data.constituents import extract_press_release_changes

    src = settings.data_dir / "nse" / "constituents" / "press_releases"
    changes, review = [], []
    for path in sorted(src.glob("ind_prs*.txt")):
        res = extract_press_release_changes(path.read_text(), tuple(args.names), source=f"{path.stem}.pdf")
        changes += res.changes
        if res.review:
            review.append({"source": f"{path.stem}.pdf", "note": res.review})
    def _release_order(r: dict) -> tuple:  # ind_prsDDMMYYYY[_N].pdf -> (YYYY, MM, DD, N)
        m = re.search(r"(\d{2})(\d{2})(\d{4})(?:_(\d+))?", r["source"])
        return (m.group(3), m.group(2), m.group(1), int(m.group(4) or 0)) if m else ("", "", "", 0)

    # NSE sometimes repeats a review in a later release: keep each change once, from its first announcement.
    changes.sort(key=_release_order)
    seen: set[tuple] = set()
    changes = [c for c in changes if (k := (c["effective_date"], c["symbol"], c["action"])) not in seen and not seen.add(k)]
    changes.sort(key=lambda c: (c["effective_date"], c["action"] != "remove", _release_order(c)))
    base = settings.data_dir / "nse" / "constituents" / args.index
    base.mkdir(parents=True, exist_ok=True)
    with (base / "changes_draft.csv").open("w", newline="") as fh:
        w = _csv.DictWriter(fh, fieldnames=["effective_date", "symbol", "action", "source", "company"])
        w.writeheader()
        w.writerows({**c, "effective_date": c["effective_date"].isoformat()} for c in changes)
    review.sort(key=_release_order)
    with (base / "review.csv").open("w", newline="") as fh:
        w = _csv.DictWriter(fh, fieldnames=["source", "note"])
        w.writeheader()
        w.writerows(review)
    print(json.dumps({"index": args.index, "releases_read": len(list(src.glob("ind_prs*.txt"))),
                      "changes": len(changes), "review": len(review),
                      "draft": str(base / "changes_draft.csv"), "review_file": str(base / "review.csv")}, indent=2))


def cmd_index_close_check(args, settings: Settings) -> None:
    from .data.index_close_check import compare_index_close

    start, end = _date_range(args)
    rep = compare_index_close(
        BarStore(settings.data_dir), _nse_archive(settings), args.symbol, tuple(args.index), start, end
    )
    print(json.dumps(rep, indent=2))


def _save_report(settings: Settings, name: str, report: dict):
    """Write `data/reports/<name>-<IST date>.json` so the dashboard's F&O CHECKS panel can show the latest result."""
    from .clock import RealClock

    out = DataLayout(settings.data_dir).reports()
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{name}-{RealClock().today_ist().isoformat()}.json"
    path.write_text(json.dumps(report, indent=2, default=str))
    return path


def _missing_fo_days(archive, days) -> list[date]:
    """Days whose F&O bhavcopy is not stored (no final `ok` / `no_session` row in nse_ingests)."""
    from .data.nse_archives import fo_bhavcopy_dataset

    out = []
    for d in sorted(set(days)):
        row = archive._log_row(fo_bhavcopy_dataset(d), d)
        if row is None or row["status"] not in ("ok", "no_session"):
            out.append(d)
    return out


def _fail_missing_fo(missing: list[date]) -> None:
    from .data.nse_archives import fo_bhavcopy_dataset

    spans: dict[str, list[date]] = {}
    for d in missing:
        spans.setdefault(fo_bhavcopy_dataset(d), []).append(d)
    cmds = [f"algod nse-fetch {ds} --from {min(v)} --to {max(v)}" for ds, v in spans.items()]
    shown = ", ".join(d.isoformat() for d in missing[:20]) + (" ..." if len(missing) > 20 else "")
    print(f"fo-reference-check: {len(missing)} F&O bhavcopy day(s) not stored ({shown}). It reads stored files only "
          f"(fix plan P3-6); fetch them first:\n  " + "\n  ".join(cmds), file=sys.stderr)
    sys.exit(PARTIAL)


def cmd_fo_reference_check(args, settings: Settings) -> None:
    """Expiry rules and lot sizes against the stored NSE F&O bhavcopies. Read-only (fix plan P3-6): a day not stored
    fails the check with the `nse-fetch` command that fills it."""
    from .data import fo_reference_check as frc
    from .data.fno_reference import FnoReference
    from .db import Database

    start, end = _date_range(args)
    archive = _nse_archive(settings)
    samples = frc.weekly_sample_dates(start, end)
    ref = FnoReference(Database(settings.data_dir / "algo.db"))
    missing = _missing_fo_days(archive, samples)
    if missing:
        _fail_missing_fo(missing)
    frame = frc.load_index_fo(archive, start, end)
    report: dict = {"from": start.isoformat(), "to": end.isoformat(), "weekly_files": len(samples), "underlyings": {}}
    covered_from = samples[0] if samples else start
    for u in args.underlying:
        listed = frc.actual_expiries(frame, u, start, end)
        generated = sorted(set(ref.expiries(u, "weekly", start, end)) | set(ref.expiries(u, "monthly", start, end)))
        if args.expiry_days:  # every candidate day must be stored: what NSE listed and what our rules say
            missing = _missing_fo_days(archive, sorted(set(listed) | set(generated)))
            if missing:
                _fail_missing_fo(missing)
        entry = {"listed": frc.compare_expiries(listed, generated, covered_from, end),
                 "lot_sizes": frc.lot_changes(frc.observed_lot_sizes(frame, u))}
        if args.expiry_days:
            entry["settled"] = frc.compare_expiries(frc.settled_expiries(frame, u), generated, covered_from, end)
            entry["settled_lots"] = frc.check_settled_lots(frame, u, lambda d, u=u: (ref.lot_size_on(u, d) or (None,))[0])
        report["underlyings"][u] = entry
    report["fetched"] = {}  # kept for the report's shape (the F&O checks screen); nothing is fetched since P3-6
    _save_report(settings, "fo-reference-check", report)
    print(json.dumps(report, indent=2))


class _CacheOnly:
    """A client for FnoDataService that never sends a request (fix plan P3-7): a series not in the option cache comes
    back as missing (FnoDataService records it and caches nothing), to be filled by `algod fno-backfill`."""

    def rolling_option(self, *a, **k):
        from .data.dhan_client import DhanAPIError

        raise DhanAPIError("not in the option cache (read-only check): run algod fno-backfill")

    def historical_daily(self, *a, **k):
        from .data.dhan_client import DhanAPIError

        raise DhanAPIError("read-only check: no request")


def cmd_fno_expiry_check(args, settings: Settings) -> None:
    """Every settled expiry in [from, to] (stored NSE F&O bhavcopies; `make data-fno` fetches them first)."""
    from .data import fo_reference_check as frc
    from .data.expiry_check import check_settlement, nse_settlement_prices, run
    from .data.fno_data import FnoDataService
    from .data.fno_reference import FnoReference
    from .data.index_settlement import official_closes
    from .data.instruments import INDEX_SEEDS
    from .db import Database

    start, end = _date_range(args)
    archive = _nse_archive(settings)
    frame = frc.load_index_fo(archive, start, end)
    u = args.underlying.upper()
    expiries = frc.settled_expiries(frame, u)
    if not expiries:
        sys.exit(f"No settled {u} expiries stored for {start}..{end}: run `make data-fno` (nse-fetch fo_bhavcopy*) first")
    closes = official_closes(archive, [u], start, end).get(u, {})
    report: dict = {"underlying": u, "from": start.isoformat(), "to": end.isoformat(), "settled_expiries": len(expiries),
                    "settlement": check_settlement(nse_settlement_prices(frame, u), closes)}
    if args.dhan:
        ref = FnoReference(Database(settings.data_dir / "algo.db"))
        svc = FnoDataService(_CacheOnly(), settings.data_dir, ref)  # P3-7: the cache backtests read; no request
        offsets = list(range(-args.strikes, args.strikes + 1))
        report["dhan"] = run(svc, ref, closes, u, INDEX_SEEDS[u].security_id, expiries, offsets, interval=args.interval)
        report["dhan"]["fill_with"] = f"algod fno-backfill --underlying {u} (fills the gaps listed as missing)"
        if not args.full:
            report["dhan"]["per_expiry"] = [r for r in report["dhan"]["per_expiry"]
                                            if r["missing"] or r["thin"] or r["ends_early"] or r["not_this_expiry"]]
    _save_report(settings, f"fno-expiry-check-{u}", report)
    print(json.dumps(report, indent=2, default=str))


def cmd_fno_backfill(args, settings: Settings) -> None:
    """M25.2: every session x offset x type for one underlying, into the cache backtests read. Safe to re-run."""
    from .clock import RealClock
    from .data.fno_backfill import pending_requests, run_backfill
    from .data.fno_reference import FnoReference
    from .data.instruments import INDEX_SEEDS
    from .db import Database

    u = args.underlying.upper()
    if u not in INDEX_SEEDS:
        sys.exit(f"{u} is not a known index ({', '.join(INDEX_SEEDS)})")
    ref = FnoReference(Database(settings.data_dir / "algo.db"))
    start = date.fromisoformat(args.from_)
    end = date.fromisoformat(args.to) if args.to else ref.cal.prev_trading_day(RealClock().today_ist())  # options of today are not expired yet
    if args.dry_run:
        todo = pending_requests(ref, DataLayout(settings.data_dir).fno(), u, start, end, args.offsets, args.interval, args.retry_missing)
        days = sorted({r.day for r in todo})
        print(json.dumps({"underlying": u, "from": start.isoformat(), "to": end.isoformat(), "requests": len(todo),
                          "sessions": len(days), "first": days[0].isoformat() if days else None,
                          "hours_at_4_5_per_s": round(len(todo) / 4.5 / 3600, 1),
                          "runs_needed": -(-len(todo) // args.max_requests) if todo else 0}, indent=2))
        return
    client = _client(settings)
    if args.rate is not None:
        try:
            client.rate_limiter.throttle("data", args.rate)
        except ValueError as exc:
            sys.exit(str(exc))
    from .data.locks import BulkFetchBusy

    try:
        res = run_backfill(client, ref, settings.data_dir, underlying=u, security_id=INDEX_SEEDS[u].security_id,
                           start=start, end=end, offsets=args.offsets, interval=args.interval,
                           max_requests=args.max_requests, retry_missing=args.retry_missing)
    except BulkFetchBusy as exc:
        print(f"fno-backfill: {exc}", file=sys.stderr)
        sys.exit(BUSY)
    if res.stopped:
        sys.exit(for_stop(res.stopped))


def cmd_bars_backfill(args, settings: Settings) -> None:
    """Every member of a point-in-time universe, intraday bars into the BarStore. Safe to re-run: skips what is on disk."""
    from .clock import RealClock
    from .data.bars_backfill import (
        INTERVALS,
        chunks,
        plan_jobs,
        run_bars_backfill,
        universe_targets,
    )
    from .data.calendar import NSECalendar
    from .data.dhan_client import INTRADAY_MAX_HISTORY_YEARS

    if args.timeframe not in INTERVALS:
        sys.exit(f"--timeframe must be one of {', '.join(INTERVALS)}")
    today = RealClock().today_ist()
    oldest = today.replace(year=today.year - INTRADAY_MAX_HISTORY_YEARS, day=min(today.day, 28)) + timedelta(days=1)
    start = max(date.fromisoformat(args.from_), oldest) if args.from_ else oldest  # Dhan serves 5 years of minute bars
    end = date.fromisoformat(args.to) if args.to else NSECalendar().prev_trading_day(today)  # today's session is not over
    try:
        targets, unresolved = universe_targets(settings.data_dir, args.universe, start, end)
    except (FileNotFoundError, ValueError) as exc:
        sys.exit(f"bars-backfill: {exc}")
    store = BarStore(settings.data_dir)
    if args.dry_run:
        jobs, skipped = plan_jobs(store, targets, args.timeframe, start, end)
        requests = sum(len(chunks(j.start, j.end)) for j in jobs)
        rate = args.rate or 4.5
        print(json.dumps({"universe": args.universe, "timeframe": args.timeframe, "from": start.isoformat(),
                          "to": end.isoformat(), "members": len(targets) + len(unresolved), "stocks_to_fetch": len(jobs),
                          "already_on_disk": skipped, "requests": requests,
                          "minutes_at_rate": round(requests / rate / 60, 1), "unresolved": unresolved}, indent=2))
        return
    client = _client(settings)
    if args.rate is not None:
        try:
            client.rate_limiter.throttle("data", args.rate)
        except ValueError as exc:
            sys.exit(str(exc))
    if unresolved:
        print(f"{len(unresolved)} member(s) have no single Dhan id and are left out (see the report): "
              f"{', '.join(sorted(unresolved)[:15])}{' ...' if len(unresolved) > 15 else ''}")
    from .data.locks import BulkFetchBusy

    try:
        res = run_bars_backfill(client, store, settings.data_dir, targets, timeframe=args.timeframe, start=start,
                                end=end, workers=args.workers, max_requests=args.max_requests)
    except BulkFetchBusy as exc:
        print(f"bars-backfill: {exc}", file=sys.stderr)
        sys.exit(BUSY)
    if res.stopped:
        sys.exit(for_stop(res.stopped))
    if res.failures:
        sys.exit(PARTIAL)


def _margin_fetcher():
    from .data.broker_margins import HttpFetcher

    return HttpFetcher()


def cmd_margins_import(args, settings: Settings) -> None:
    """M26.1: import Dhan's public margin sheet (id from Settings > Margins unless --sheet-id) and print the diff."""
    from .data.broker_margins import MarginSheetError, import_margin_sheet
    from .db import Database
    from .services.app_settings import get_defaults

    db = Database(settings.data_dir / "algo.db")
    sheet_id = args.sheet_id or get_defaults(db)["margins"]["sheet_id"]
    try:
        res = import_margin_sheet(_margin_fetcher(), sheet_id, settings.data_dir, db=db)
    except MarginSheetError as exc:
        sys.exit(f"margins-import failed: {exc}")
    report = {"day": res.day, "previous": res.previous, "leverage_rows": res.leverage_rows,
              "surveillance_rows": res.surveillance_rows, "path": res.path, "diff": res.diff}
    saved = _save_report(settings, "margins-import", report)
    print(res.summary())
    for part in ("leverage", "surveillance"):
        d = res.diff.get(part)
        if d:
            for kind in ("added", "removed", "changed"):
                for item in d[kind][:20]:
                    print(f"  {part} {kind}: {item}")
                if len(d[kind]) > 20:
                    print(f"  {part} {kind}: ... {len(d[kind]) - 20} more")
    print(f"report: {saved}")


def cmd_fno_coverage(args, settings: Settings) -> None:
    """M25.4: what the option cache can price, per session and per probe; read by the gate (M27.7)."""
    from .clock import RealClock
    from .data.fno_coverage import DEFAULT_PROBES, coverage_report, load_probes
    from .data.fno_reference import FnoReference
    from .db import Database

    u = args.underlying.upper()
    ref = FnoReference(Database(settings.data_dir / "algo.db"))
    start = date.fromisoformat(args.from_)
    end = date.fromisoformat(args.to) if args.to else ref.cal.prev_trading_day(RealClock().today_ist())
    report = coverage_report(DataLayout(settings.data_dir).fno(), ref, u, start, end, offsets=args.offsets, interval=args.interval,
                             probes=load_probes(args.probes or DEFAULT_PROBES))
    path = _save_report(settings, f"fno-coverage-{u}", report)
    s = report["sessions"]
    print(f"{u} {start}..{end}: {s['written']:,}/{s['expected']:,} series written ({s['written_pct']}%), "
          f"{s['empty']:,} empty at Dhan, {s['not_fetched']:,} not fetched; {s['incomplete_count']} incomplete sessions")
    for r in report["probes"]:
        flag = "  BELOW" if r["id"] in report["below_threshold"] else ""
        print(f"  {r['id']:<52} covered {r['covered']:>5}/{r['entries']:<5} {r['covered_pct']}%  "
              f"priceable {r['priceable_pct']}%{flag}")
    print(f"report: {path}")


def cmd_fut_continuous(args, settings: Settings) -> None:
    """M25.5: stitch NSE's daily index-future rows into one near-month series; writes data/futures/ and a gap report."""
    import pandas as pd

    from .data.calendar import NSECalendar
    from .data.continuous import (
        build_continuous_futures,
        continuous_gaps,
        contracts_from_fo_bhavcopy,
    )
    from .data.fo_reference_check import load_index_fo

    u = args.underlying.upper()
    start, end = _date_range(args)
    archive = _nse_archive(settings)
    parts = []
    for year in range(start.year, end.year + 1):  # a year at a time: the files are mostly option rows
        f = load_index_fo(archive, max(start, date(year, 1, 1)), min(end, date(year, 12, 31)))
        if not f.empty:
            parts.append(f[(f["instrument"] == "FUTIDX") & (f["symbol"] == u)])
    frame = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    contracts = contracts_from_fo_bhavcopy(frame, u)
    if not contracts:
        sys.exit(f"No {u} index-future rows stored for {start}..{end}: run nse-fetch fo_bhavcopy_legacy / fo_bhavcopy first")
    cal = NSECalendar()
    res = build_continuous_futures(contracts, roll_days_before_expiry=args.roll_days, calendar=cal)
    from .data.store import atomic_write_parquet

    out = DataLayout(settings.data_dir).futures()
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{u}_near_continuous_1d.parquet"
    atomic_write_parquet(res.bars, path)
    first, last = res.bars.index.min().date(), res.bars.index.max().date()
    report = {"underlying": u, "from": first.isoformat(), "to": last.isoformat(), "bars": len(res.bars),
              "contracts": len(contracts), "roll_days_before_expiry": args.roll_days, "rolls": len(res.rolls),
              "gaps": continuous_gaps(res.bars, first, last, cal), "file": str(path),
              "roll_dates": [{"date": r.roll_date.isoformat(), "from": r.from_contract, "to": r.to_contract} for r in res.rolls]}
    saved = _save_report(settings, f"fut-continuous-{u}", report)
    g = report["gaps"]
    print(f"{u} near-month future {first}..{last}: {len(res.bars):,} bars, {len(res.rolls)} rolls; "
          f"{len(g['missing'])} missing sessions, longest gap {g['max_gap']}. Series: {path}; report: {saved}")


def cmd_margin_sample(args, settings: Settings) -> None:
    """M26.5 / OPS-3: read-only margin-calculator calls for each underlying; the dated snapshot overrides Settings' F&O
    margins in backtests, gates and paper deployments (a run's own values still win)."""
    from .clock import RealClock
    from .data.calendar import NSECalendar
    from .data.fno_margin_sample import run_margin_sample, summary_lines
    from .data.instruments import INDEX_SEEDS, InstrumentMaster
    from .execution.fno_live import prepare_master

    now = RealClock().now_ist()
    window = NSECalendar().session_window(now.date())
    in_session = window is not None and window[0] <= now.time() <= window[1]
    if not in_session:
        msg = f"{now:%Y-%m-%d %H:%M} IST is outside market hours: margins would be priced off the last traded prices"
        if not args.force:
            sys.exit(msg + " (use --force to sample anyway)")
        logger.warning(msg)
    unknown = [u for u in args.underlying if u.upper() not in INDEX_SEEDS]
    if unknown:
        sys.exit(f"margin-sample covers index underlyings only ({', '.join(INDEX_SEEDS)}); not: {', '.join(unknown)}")
    try:
        master = prepare_master(InstrumentMaster(settings.data_dir / "instruments")._load("NSE_FNO"))
    except FileNotFoundError:
        sys.exit("No cached NSE_FNO instrument master - sync instruments (F3, or `algod instruments`) first")
    try:
        path, body = run_margin_sample(
            _client(settings), master, settings.data_dir, now.date(), args.underlying,
            index_ids={u: s.security_id for u, s in INDEX_SEEDS.items()}, sampled_at=now.isoformat(), in_session=in_session,
            wings=args.wings, deltas=args.deltas)
    except ValueError as exc:
        sys.exit(f"margin-sample failed: {exc}")
    for line in summary_lines(body):
        print(line)
    print(f"saved: {path}")


def cmd_dhan_probe(args, settings: Settings) -> None:
    """M32.0: measure the Dhan facts M32 rests on; merges a section into data/reports/dhan-probe-<date>.json (no token)."""
    from websockets.sync.client import connect

    from .clock import RealClock
    from .data import dhan_probe as dp
    from .data.bars_backfill import universe_targets
    from .data.calendar import NSECalendar
    from .data.instruments import INDEX_SEEDS

    client = _client(settings)
    secrets = [settings.dhan_access_token, settings.dhan_client_id]
    now = RealClock().now_ist()
    cal = NSECalendar()
    budget = dp.Budget(cap=args.max_requests)
    if args.step == "session":
        window = cal.session_window(now.date())
        if (window is None or not window[0] <= now.time() <= window[1]) and not args.force:
            sys.exit(f"{now:%Y-%m-%d %H:%M} IST is outside market hours: the session step needs live trading (--force to run anyway)")
        targets, unresolved = universe_targets(settings.data_dir, args.universe, now.date(), now.date())
        inst = dp.live_instruments(targets, [s.security_id for s in INDEX_SEEDS.values()], args.instruments)
        url = dp.FEED_URL.format(token=settings.dhan_access_token, client_id=settings.dhan_client_id)
        print(f"V1/V2/V7: WebSocket, {len(inst)} instruments, listening {args.seconds:g} s …")
        ws = dp.ws_probe(url, inst, seconds=args.seconds, connect=connect)
        print("V3/V5/V6: REST checks …")
        rest = dp.rest_session_checks(client, budget, symbols=dp.rest_symbols(targets), index_id=INDEX_SEEDS["NIFTY"].security_id,
                                      now=now, polls=args.polls)
        body = {"run_at": now.isoformat(), "unresolved_members": len(unresolved), "v1_v2_v7_websocket": ws, **rest,
                "rest_requests": budget.used}
        section = "session"
    else:
        session = dp.eod_session(now, cal)
        targets, _ = universe_targets(settings.data_dir, args.universe, session, session)
        label = now.strftime("%Y%m%d-%H%M")
        folder = DataLayout(settings.data_dir).reports() / "dhan-probe" / session.isoformat()
        body = {"run_at": now.isoformat(), **dp.eod_snapshot(client, budget, symbols=dp.rest_symbols(targets), session=session,
                                                             folder=folder, label=label), "rest_requests": budget.used}
        section = f"v4_eod_{label}"
        now = datetime.combine(session, now.time())  # file the snapshot under its session's report
    path = dp.merge_report(settings.data_dir, now.date(), section, body, secrets)
    print(f"{section}: {budget.used} REST request(s) · report {path}")


def cmd_data_freeze_legacy(args, settings: Settings) -> None:
    """M32.4: copy today's curated bars to data/raw/legacy as generation 0 (run once, by the owner)."""
    from .data.legacy_freeze import freeze_legacy

    rep = freeze_legacy(settings.data_dir, timeframes=tuple(args.timeframes), progress=print)
    print(f"copied {rep['copied']} file(s) ({rep['bytes'] / 1e9:.2f} GB), already frozen {rep['already']}, "
          f"mismatched {len(rep['mismatched'])} · report {rep['report']}")
    if rep["mismatched"]:
        print("mismatched (left as they are): " + ", ".join(rep["mismatched"][:20]))


def cmd_data_sync(args, settings: Settings) -> None:
    """M32.18: one sync pass (what the server runs, for the nightly job and by hand); a no-op when a server leads."""
    import os as _os
    import socket

    from .db import Database
    from .services import data_sync as ds

    if not args.once:
        sys.exit("data-sync: only --once is supported (the server runs the continuous sync)")
    from .data.locks import BulkFetchBusy, bulk_fetch_lock

    db = Database(settings.data_dir / "algo.db")
    overrides: dict = {}  # P3-4: this run's planning only (make data-dhan, D-13); the stored settings are untouched
    if args.backfill_cap is not None:
        overrides["backfill_cap"] = args.backfill_cap
    if args.timeframes:
        overrides["timeframes"] = [t.strip() for t in args.timeframes.split(",") if t.strip()]

    def run() -> tuple[int, dict]:
        return ds.sync_once(db, settings.data_dir, client_factory=ds.dhan_client_factory,
                            owner=f"cli:{socket.gethostname()}:{_os.getpid()}", dry_run=args.dry_run,
                            after_run=ds.fno_step(db, settings.data_dir), overrides=overrides)

    if args.dry_run:
        rc, rep = run()
    else:
        try:  # P2-1: no manual fetch-history / bars-backfill / fno-backfill writes the same files meanwhile
            with bulk_fetch_lock(DataLayout(settings.data_dir).logs(), "data-sync --once"):
                rc, rep = run()
        except BulkFetchBusy as exc:
            print(f"data-sync: {exc}", file=sys.stderr)
            sys.exit(BUSY)
    print(json.dumps(rep, indent=2))
    if rc:
        sys.exit(rc)


def cmd_data_catalog(args, settings: Settings) -> None:
    """M32.6: fill / refresh the series catalog (bar_series) from the curated files."""
    from .data import catalog
    from .db import Database

    rep = catalog.refresh(Database(settings.data_dir / "algo.db"), settings.data_dir, full=args.rebuild)
    print(" · ".join(f"{k} {v}" for k, v in rep.items()))


def cmd_option_spreads(args, settings: Settings) -> None:
    """Sample the nearest expiry's chain for each underlying `--samples` times, `--interval` seconds apart, and report the
    bid-ask spread in ticks by moneyness. Raw rows go to data/reports/option-spreads-<date>.jsonl (appended)."""
    import time as _time

    from .clock import RealClock
    from .data.calendar import NSECalendar
    from .data.instruments import INDEX_SEEDS
    from .data.option_spreads import chain_rows, summarise

    clock, cal = RealClock(), NSECalendar()
    now = clock.now_ist()
    window = cal.session_window(now.date())
    if window is None or not (window[0] <= now.time() <= window[1]):
        msg = f"{now:%Y-%m-%d %H:%M} IST is outside market hours: the chain has no live bid/ask"
        if not args.force:
            sys.exit(msg + " (use --force to sample anyway)")
        logger.warning(msg)
    client = _client(settings)
    out_dir = DataLayout(settings.data_dir).reports()
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_path = out_dir / f"option-spreads-{now:%Y%m%d}.jsonl"
    rows: list[dict] = []
    skipped = 0
    expiries: dict[str, str] = {}
    for i in range(args.samples):
        for u in args.underlying:
            seed = INDEX_SEEDS[u.upper()]
            if u not in expiries:
                listed = sorted(client.option_chain_expiries(seed.security_id, seed.segment.value))
                if not listed:
                    sys.exit(f"Dhan lists no option expiries for {u}")
                expiries[u] = listed[0]
            chain = client.option_chain(seed.security_id, seed.segment.value, expiries[u])  # 1 request / 3 s, enforced
            got, bad = chain_rows(u.upper(), chain, steps_each_side=args.strikes, at=clock.now_ist())
            for r in got:
                r["expiry"] = expiries[u]
            rows += got
            skipped += bad
        if i < args.samples - 1:
            _time.sleep(args.interval)
    with raw_path.open("a") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    report = {"sampled_at": now.isoformat(), "samples": args.samples, "interval_s": args.interval, "expiries": expiries,
              "quotes_skipped_one_sided_or_crossed": skipped, "raw": str(raw_path), "spread_ticks": summarise(rows)}
    print(json.dumps(report, indent=2))


def _status_counts(results) -> dict[str, int]:
    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    return counts


def cmd_db_init(args, settings: Settings) -> None:
    from .db import Database, current_schema_version

    db = Database(settings.data_dir / "algo.db")
    with db.connection() as conn:
        ver = current_schema_version(conn)
    print(json.dumps({"db": str(settings.data_dir / "algo.db"), "schema_version": ver, "journal_mode": "WAL"}, indent=2))


def cmd_preflight(args, settings: Settings) -> None:
    from .ops import run_live_preflight

    rep = run_live_preflight(settings, require_static_ip=not args.skip_ip_check)
    print(json.dumps(rep.as_dict(), indent=2))
    if not rep.passed:
        sys.exit(1)


def cmd_backup(args, settings: Settings) -> None:
    from pathlib import Path as _Path

    from .ops import create_backup, verify_backup_restore

    snap = create_backup(
        settings.data_dir,
        _Path("config"),
        backup_root=_Path(args.target) if args.target else None,
        retention=args.retention,
    )
    out = {"backup": snap}
    if args.restore_check:
        out["restore_check"] = verify_backup_restore(_Path(snap["snapshot_dir"]))
    print(json.dumps(out, indent=2))
    if args.restore_check and not out["restore_check"]["passed"]:
        sys.exit(1)


def cmd_new_strategy(args, settings: Settings | None) -> None:
    from pathlib import Path

    from . import scaffold

    written = scaffold.write_files(args.name, args.kind, root=Path(args.root) if args.root else None, dry_run=args.dry_run)
    verb = "Would write" if args.dry_run else "Wrote"
    print(f"{verb} {len(written)} files for strategy '{args.name}' ({args.kind}):")
    for path in written:
        print(f"  {path}")
    if not args.dry_run:
        mod = scaffold.module_name(args.name)
        print(f"\nNext: 1) write the HYPOTHESIS in strategies/{mod}/strategy.py  2) implement/tune the rules"
              f"  3) hand-verify tests/fixtures/golden_{mod}_expected.json and set hand_verified=true"
              f"  4) `make verify`  — then backtest in F4 and research in F12.")


def cmd_report(args, settings: Settings) -> None:
    from datetime import date as _date

    from .clock import RealClock
    from .db import Database
    from .services import reports

    db = Database(settings.data_dir / "algo.db")
    day = _date.fromisoformat(args.date) if args.date else RealClock().today_ist()
    if args.send:
        out = reports.send_report(db, settings, day, args.period)
        if args.flush:
            from .execution.email_outbox import AlertOutbox

            out["flush"] = AlertOutbox(db, settings).flush()
        print(json.dumps(out, indent=2))
    else:
        print(reports.render_text(reports.build_report(db, day, args.period)))


def _health_alerts(settings: Settings, *, flush: bool) -> dict:
    """Compute data health and queue one email per red dataset (or failed nightly run) per day; optionally deliver."""
    from .data.calendar import NSECalendar
    from .data.token_expiry import token_facts
    from .db import Database
    from .execution.email_outbox import AlertOutbox
    from .services import data_health

    db = Database(settings.data_dir / "algo.db")
    now = _clock().now_utc()
    health = data_health.compute(settings.data_dir, db, NSECalendar(), now,
                                 token=token_facts(settings.dhan_access_token, now))  # P2-7: no network call
    outbox = AlertOutbox(db, settings)
    queued = data_health.queue_alerts(db, outbox, health, now)
    sent = outbox.flush() if flush else None
    return {"summary": health["summary"], "queued": queued, "flush": sent}


def cmd_eod_report(args, settings: Settings) -> None:
    from .ops import run_daily_maintenance

    rep = run_daily_maintenance(settings, flush_alerts=args.flush_alerts)
    # A nightly run that never happened or failed shows up here by mid-afternoon, not only when the dashboard is open.
    rep["data_health"] = _health_alerts(settings, flush=args.flush_alerts)
    print(json.dumps(rep, indent=2))


def cmd_nightly(args, settings: Settings) -> None:
    from pathlib import Path as _Path

    from .clock import RealClock
    from .ops.nightly import SubprocessRunner, run_nightly

    clock = RealClock()
    sibling = _Path(sys.executable).parent / "algod"
    from .data.token_expiry import token_expiry

    status = run_nightly(
        settings.data_dir, str(sibling if sibling.exists() else "algod"), SubprocessRunner(),
        now=clock.now_utc, today=clock.today_ist(), token_expires_at=token_expiry(settings.dhan_access_token),
        only=[n.strip() for n in args.only.split(",") if n.strip()] if args.only else None,
    )
    if status["state"] == "busy":  # P2-2: another run holds logs/nightly.lock; it sends the alerts
        print(json.dumps(status, indent=2))
        sys.exit(BUSY)
    try:
        alerts = _health_alerts(settings, flush=True)
    except Exception as exc:  # noqa: BLE001 — the fetch result matters more than the alert plumbing
        alerts = {"error": sanitize_text(str(exc))}
    print(json.dumps({"state": status["state"], "steps": status["steps"], "alerts": alerts}, indent=2))
    if status["exit_code"]:
        sys.exit(status["exit_code"])


def cmd_data_audit(args, settings: Settings) -> None:
    """Fix plan P4-2: holes per dataset. Read-only unless --fix (queues bar repairs for the data sync). Exit 0 when the
    audit ran, holes or not (D-19); the last line is the totals object the nightly records."""
    from .clock import RealClock
    from .db import Database
    from .services import data_audit as da

    report = da.run_audit(Database(settings.data_dir / "algo.db"), settings.data_dir, now=RealClock().now_utc(),
                          fix=args.fix, archive=_nse_archive(settings))
    path = _save_report(settings, "data-audit", report)
    if args.json:
        print(json.dumps(report, indent=2, default=str))
        return
    s = report["summary"]
    if s["catalog_empty"]:
        print("bars: the series catalog is empty: run `algod data-catalog --rebuild` first, then audit again")
    else:
        print(f"bars: {s['bars_series']} series; {s['bars_holes']} hole(s), {s['bars_missing_days']} missing day(s); "
              f"{s['bars_beyond_window']} beyond Dhan's window; {s['bars_unverifiable']} unverifiable day(s); "
              f"{s['bars_behind']} series behind (the next data-sync fills them)")
    with_holes = [r for r in report["bars"]["series"] if r["holes"]]
    for r in with_holes[:30]:
        h = r["holes"][0]
        more = f" (+{len(r['holes']) - 1} more hole(s))" if len(r["holes"]) > 1 else ""
        print(f"  {r['symbol']} {r['tf']}: {h['days']} day(s) {h['from']}..{h['to']}{more}")
    if len(with_holes) > 30:
        print(f"  ... {len(with_holes) - 30} more series (see the report)")
    if "queued" in s:
        print(f"queued {s['queued']} repair task(s): `algod data-sync --once` works them (the nightly does too)")
    elif s["bars_holes"]:
        print("fill: `algod data-audit --fix` queues the repairs, then `algod data-sync --once`")
    for name, v in report["nse"].items():
        if v["holes"] or v["missing_at_source"]:
            print(f"nse {name}: {len(v['holes'])} hole(s), {v['missing_days']} day(s); "
                  f"{len(v['missing_at_source'])} missing at source")
            for cmd in v["fill"][:3]:
                print(f"  fill: {cmd}")
    for u, v in report["fno"].items():
        if v["not_fetched"]:
            print(f"fno {u}: {v['not_fetched']} series not fetched in {v['sessions_not_fetched']} session(s); fill: {v['fill']}")
    print(f"report: {path}")
    print(json.dumps(s))


def cmd_data_status(args, settings: Settings) -> None:
    """Fix plan P4-3: freshness and quality of every dataset in one schema, by section, always computed in full (D-26).
    Exit 1 when a monitored dataset is red, as data-health (D-29)."""
    from .data.token_expiry import token_facts
    from .db import Database
    from .services import data_status

    now = _clock().now_utc()
    sections = tuple(args.section) if args.section else data_status.SECTIONS
    report = data_status.compose(settings.data_dir, Database(settings.data_dir / "algo.db"), now,
                                 token=token_facts(settings.dhan_access_token, now), sections=sections,
                                 archive=_nse_archive(settings))
    path = _save_report(settings, "data-status", report)
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        for name, sec in report["sections"].items():
            if name == "nightly":
                failed = [s["name"] for s in sec.get("steps") or [] if s.get("rc")]
                audit = next((s.get("summary") for s in sec.get("steps") or [] if s.get("name") == "data-audit"), None)
                print(f"== nightly: {sec['state']} (installed: {sec.get('installed')})"
                      + (f"; failed steps: {', '.join(failed)}" if failed else "")
                      + (f"; holes: {audit.get('holes')}" if isinstance(audit, dict) and "holes" in audit else ""))
                tok = sec["token"]
                if tok.get("configured"):
                    left = tok.get("hours_left")
                    print("  token: " + ("unreadable" if left is None else "expired" if left <= 0 else f"{left:.1f} h left"))
                continue
            print(f"== {name}: {sec['status']}")
            for d in sec["datasets"]:
                lag = "" if d["lag_days"] is None else f" lag {d['lag_days']}d"
                print(f"  {d['status']:<8}{d['id']:<18} last {d['last_date'] or '-':<11}expected {d['expected_date'] or '-'}{lag}")
            for tf, q in (sec.get("quality") or {}).items() if name == "bars" else ():
                print(f"  quality {tf}: {q['series']} series, {q['failed']} failing; duplicates {q['duplicate_timestamps']}, "
                      f"OHLC {q['ohlc_inconsistencies']}, missing days {q['missing_trading_days']}")
            for ds_name, q in (sec.get("quality") or {}).items() if name == "nse" else ():
                print(f"  quality {ds_name}: ok {q['counts']['ok']}, errors {q['errors']}, not attempted {q['not_attempted']}, "
                      f"duplicates {q['duplicates']}, violations {q['violations']}")
            for u, c in (sec.get("coverage") or {}).items():
                below = f"; probes below threshold: {', '.join(c['below_threshold'])}" if c["below_threshold"] else ""
                print(f"  coverage {u}: {c['written']:,}/{c['expected']:,} series ({c['written_pct']}%), "
                      f"{c['not_fetched']:,} not fetched{below}")
        print(f"summary: {report['summary']['status']}"
              + (f" (red: {', '.join(report['summary']['red'])})" if report["summary"]["red"] else ""))
        print(f"report: {path}")
    if report["summary"]["red"]:
        sys.exit(1)


def cmd_data_health(args, settings: Settings) -> None:
    from .data.calendar import NSECalendar
    from .data.token_expiry import token_facts
    from .db import Database
    from .services import data_health

    db = Database(settings.data_dir / "algo.db")
    now = _clock().now_utc()
    tok = token_facts(settings.dhan_access_token, now)  # P2-7: read from the JWT, never printed
    health = data_health.compute(settings.data_dir, db, NSECalendar(), now, token=tok)
    for d in health["datasets"]:
        lag = "" if d["lag_days"] is None else f" lag {d['lag_days']}d"
        print(f"{d['status']:<8}{d['id']:<18} last {d['last_date'] or '-':<11}expected {d['expected_date'] or '-'}{lag}")
    print(f"nightly: {health['nightly']['state']} (installed: {health['nightly']['installed']})  summary: {health['summary']['status']}")
    if tok["configured"]:
        left = tok["hours_left"]
        state = "unreadable" if left is None else "expired" if left <= 0 else f"{left:.1f} h left"
        print(f"token: {state}" + (f" (expires {tok['expires_at']})" if tok["expires_at"] else ""))
    if args.alert:
        print(json.dumps(_health_alerts(settings, flush=True)))
    if health["summary"]["red"]:
        sys.exit(1)


def cmd_generate_launchd(args, settings: Settings) -> None:
    from pathlib import Path as _Path

    from .ops import install_launchd_plists

    written = install_launchd_plists(
        repo_dir=_Path.cwd(),
        target_dir=_Path(args.out_dir) if args.out_dir else None,
    )
    print(json.dumps({"written": [str(p) for p in written]}, indent=2))


def _add_instrument_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--lot-size", type=int, default=1, help="instrument lot size (F&O)")
    p.add_argument("--margin-pct", type=float, default=1.0, help="capital fraction per notional (0.12 for index futures)")
    p.add_argument("--segment", default="NSE_EQ", choices=["NSE_EQ", "NSE_FNO", "IDX_I"], help="exchange segment")
    p.add_argument(
        "--instrument", default="EQUITY", choices=["EQUITY", "FUTIDX", "OPTIDX", "FUTSTK", "OPTSTK"],
        help="instrument type for cost model",
    )


class _Parser(argparse.ArgumentParser):
    """A rejected command line exits 1, not argparse's 2: exit 2 means only "renew the token" (`exit_codes.AUTH`).
    Subparsers inherit this class, so a bad subcommand flag exits 1 too."""

    def error(self, message: str):
        from .exit_codes import PARTIAL

        self.print_usage(sys.stderr)
        self.exit(PARTIAL, f"{self.prog}: error: {message}\n")


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="algod", description="Indian market algo toolkit")
    sub = parser.add_subparsers(dest="command", required=True)

    common = {
        "symbols": {"nargs": "+", "help": "symbol labels to store data under"},
        "security-id": {"help": "Dhan securityId"},
        "segment": {"default": "NSE_EQ", "help": "NSE_EQ | NSE_FNO | IDX_I"},
        "instrument": {"default": "EQUITY", "help": "EQUITY | FUTIDX | OPTIDX | FUTSTK | OPTSTK"},
    }

    p = sub.add_parser("fetch-history", help="fetch daily or intraday bars into the parquet store")
    for name, kw in common.items():
        p.add_argument(f"--{name}", **kw)
    p.add_argument("--from", dest="from_", default="2022-01-01")
    p.add_argument("--to", default=None)
    p.add_argument("--timeframe", default="daily", help="daily | 1m | 5m | 15m | 25m | 60m")
    p.add_argument("--refetch", action="store_true", help="request the window again even when the store holds it")
    p.set_defaults(func=cmd_fetch_history)

    p = sub.add_parser("instruments", help="refresh the instrument master")
    p.add_argument("--segment", default="NSE_FNO")
    p.set_defaults(func=cmd_instruments)

    p = sub.add_parser("data-report", help="coverage and data quality report for stored bars")
    p.add_argument("--timeframe", default="daily")
    p.add_argument("--symbols", nargs="+", default=None)
    p.add_argument("--as-of", default=None, help="YYYY-MM-DD to judge freshness against (default: today, IST)")
    p.set_defaults(func=cmd_data_report)

    from .data.nse_archives import DATASETS

    p = sub.add_parser("nse-fetch", help="fetch NSE public archive files for a date range (1 request/s)")
    p.add_argument("datasets", nargs="+", choices=sorted(DATASETS))
    p.add_argument("--from", dest="from_", default=None)
    p.add_argument("--days", type=int, default=None, help="instead of --from: the last N days through tomorrow")
    p.add_argument("--to", default=None)
    p.add_argument("--force", action="store_true", help="re-fetch dates already stored (and weekend dates)")
    p.add_argument("--recheck-missing", action="store_true",
                   help="ask again for weekdays recorded as holidays from a 404 (if the calendar was wrong)")
    p.add_argument("--since-last-ok", action="store_true",
                   help="instead of --from/--days: per dataset, from its last stored day (at least 7 days back) through tomorrow")
    p.add_argument("--max-days", type=int, default=60, help="with --since-last-ok: never reach back further than this")
    p.add_argument("--as-of", default=None, help="with --days: count the window back from this YYYY-MM-DD (default: today, IST)")
    p.set_defaults(func=cmd_nse_fetch)

    p = sub.add_parser("nse-report", help="quality report for one NSE archive dataset")
    p.add_argument("dataset", choices=sorted(DATASETS))
    p.add_argument("--from", dest="from_", required=True)
    p.add_argument("--to", default=None)
    p.set_defaults(func=cmd_nse_report)

    p = sub.add_parser("nse-holidays", help="weekdays the NSE bhavcopy archive proves were holidays")
    p.add_argument("--from", dest="from_", required=True)
    p.add_argument("--to", default=None)
    p.set_defaults(func=cmd_nse_holidays)

    p = sub.add_parser("constituents-snapshot", help="save today's NSE constituent list for an index (e.g. nifty500)")
    p.add_argument("index", help="NSE list slug: nifty50, nifty100, nifty200, nifty500, ...")
    p.set_defaults(func=cmd_constituents_snapshot)

    p = sub.add_parser("constituents-build", help="rebuild a point-in-time universe from snapshots + change log")
    p.add_argument("index")
    p.add_argument("--from", dest="from_", required=True)
    p.add_argument("--to", default=None)
    p.add_argument("--name", default=None, help="universe name (default <index>-pit)")
    p.set_defaults(func=cmd_constituents_build)

    p = sub.add_parser("universe-lock", help="mark a stored universe read-only: the dashboard API can no longer replace or delete it")
    p.add_argument("name")
    p.add_argument("--generated-by", default="algod universe-lock (marked read-only by the owner)", help="provenance note shown in the UI")
    p.set_defaults(func=cmd_universe_lock)

    p = sub.add_parser("dhan-ids", help="print SYMBOL:SECURITY_ID pairs for an index's latest constituent list")
    p.add_argument("index", help="constituent slug, e.g. nifty500")
    p.set_defaults(func=cmd_dhan_ids)

    p = sub.add_parser("constituents-scan", help="download NSE Indices press releases (PDF + text) for a date range")
    p.add_argument("--from", dest="from_", required=True)
    p.add_argument("--to", default=None)
    p.add_argument("--recheck", action="store_true",
                   help="ask again for days scanned.txt marks as done (repairs days marked before a release appeared)")
    p.set_defaults(func=cmd_constituents_scan)

    p = sub.add_parser("constituents-check", help="replay a change log back from the latest snapshot; list conflicts")
    p.add_argument("index", help="constituent slug, e.g. nifty500")
    p.add_argument("--file", default="changes_draft.csv", help="change log in the index folder (default the draft)")
    p.set_defaults(func=cmd_constituents_check)

    p = sub.add_parser("constituents-apply", help="write changes.csv from changes_draft.csv plus corrections.csv")
    p.add_argument("index", help="constituent slug, e.g. nifty500")
    p.set_defaults(func=cmd_constituents_apply)

    p = sub.add_parser("nse-prices", help="build past members' daily bars from NSE; repair Dhan daily series")
    p.add_argument("--universe", default="nifty500-pit", help="point-in-time universe whose members need bars")
    p.set_defaults(func=cmd_nse_prices)

    p = sub.add_parser("signal-test", help="test a registered signal; every run is recorded in the research ledger")
    p.add_argument("signal", help="registered signal id (see strategies/_shared/signals)")
    p.add_argument("--prereg", required=True, help="pre-registration id (docs/research/prereg/<id>.md)")
    p.add_argument("--universe", required=True, help="point-in-time universe name, e.g. nifty500-pit")
    p.add_argument("--from", dest="from_", required=True)
    p.add_argument("--to", default=None)
    p.add_argument("--holdout-start", default=None, help="first locked date (default: the last 12 months)")
    p.add_argument("--final", action="store_true", help="the one final run on the hold-out (refused if done)")
    p.add_argument("--what-changed", default="", help="ledger note: what differs from the previous run")
    p.add_argument("--research-dir", default="docs/research", help="ledger, register and reports folder")
    p.set_defaults(func=cmd_signal_test)

    p = sub.add_parser("strategy-test", help="requirements §6.2 for a strategy; every grid point lands in the ledger")
    p.add_argument("strategy", nargs="?", default=None,
                   help="registered strategy id (from the prereg's gate-spec when it has one)")
    p.add_argument("--prereg", required=True, help="pre-registration id (docs/research/prereg/<id>.md must exist); "
                   "with a ```gate-spec block it defines the run and the flags below marked [spec] must be left out")
    p.add_argument("--universe", help="[spec] point-in-time universe name, e.g. nifty500-pit")
    p.add_argument("--from", dest="from_", help="[spec]")
    p.add_argument("--to", help="[spec] last research date (before --holdout-start)")
    p.add_argument("--holdout-start", help="[spec] first locked date")
    p.add_argument("--grid", help='[spec] JSON: parameter -> list of values, e.g. \'{"n_names": [8, 10, 12]}\'')
    p.add_argument("--params", help="[spec] JSON: fixed parameters (not searched); default {}")
    p.add_argument("--capital", default=None,
                   help="rupees (prose-only preregs only); default: the sleeve's capital in Settings")
    p.add_argument("--benchmark", help="[spec] default NIFTY")
    p.add_argument("--slippage-bps", type=float, help="[spec] default 5")
    p.add_argument("--folds", type=int, help="[spec] default 5")
    p.add_argument("--train-ratio", type=float, help="[spec] default 0.7")
    p.add_argument("--purge-bars", type=int, help="[spec] default 21")
    p.add_argument("--prior-trials", type=int, default=0, help="trials outside this prereg's ledger rows (e.g. signal stage)")
    p.add_argument("--dd-limit", type=float, default=None,
                   help="max drawdown %% of capital; default ⅔ of the sleeve stop in Settings")
    p.add_argument("--sleeve-stop", type=float, default=None,
                   help="sleeve stop %% for the stress replay (QS-RISK-06); default the sleeve stop in Settings")
    p.add_argument("--min-bets", type=int, help="[spec] default 200")
    p.add_argument("--bet-days", type=int, help="[spec] trading days per position-period; default 21")
    p.add_argument("--underlying", default=None,
                   help="F&O spec over several underlyings: the one this gate run covers (each is its own run)")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--what-changed", default="", help="ledger note")
    p.add_argument("--research-dir", default="docs/research")
    p.set_defaults(func=cmd_strategy_test)

    p = sub.add_parser("library", help="the strategy library and §6.2 gate batches (M29)")
    lib = p.add_subparsers(dest="library_cmd", required=True)
    q = lib.add_parser("list", help="every strategy plugin, its prereg, gate status and stage")
    q.add_argument("--research-dir", default="docs/research")
    q.set_defaults(func=cmd_library)
    q = lib.add_parser("run", help="gate strategies as one batch, one run at a time, in the foreground")
    q.add_argument("strategies", nargs="*", help="strategy ids (each needs an approved prereg in registry.json)")
    q.add_argument("--all-approved", action="store_true", help="every strategy bound in registry.json")
    q.add_argument("--resume", type=int, default=None, metavar="BATCH_ID", help="continue a cancelled/interrupted batch")
    q.add_argument("--estimate", action="store_true", help="print the engine runs, time and data gaps per run; run nothing")
    q.add_argument("--workers", type=int, default=None, help="processes per gate; default half the CPU cores")
    q.add_argument("--research-dir", default="docs/research")
    q.set_defaults(func=cmd_library)
    q = lib.add_parser("holdout", help="the one §6.3 hold-out run of a strategy that passed §6.2 (M31.2)")
    q.add_argument("strategy")
    q.add_argument("--underlying", default=None, help="for a spec over several underlyings (each has its own run)")
    q.add_argument("--confirm", action="store_true", help="run it (without: show what would run)")
    q.add_argument("--research-dir", default="docs/research")
    q.set_defaults(func=cmd_library)
    q = lib.add_parser("import-reports", help="once: add gate_runs rows for §6.2 verdicts gated by the CLI before M30")
    q.add_argument("--dry-run", action="store_true", help="list what would be imported; write nothing")
    q.add_argument("--research-dir", default="docs/research")
    q.set_defaults(func=cmd_library)
    q = lib.add_parser("show", help="one gate run: verdict, checks, report path")
    q.add_argument("run_id", type=int)
    q.add_argument("--research-dir", default="docs/research")
    q.set_defaults(func=cmd_library)

    p = sub.add_parser("signal-accept", help="add a signal to the register from its passing research report")
    p.add_argument("report", help="report written by signal-test (docs/research/reports/...)")
    p.add_argument("--research-dir", default="docs/research", help="folder holding signals.md")
    p.set_defaults(func=cmd_signal_accept)

    p = sub.add_parser("constituents-extract", help="draft an index change log from stored NSE Indices press releases")
    p.add_argument("index", help="constituent slug, e.g. nifty500")
    p.add_argument("--names", nargs="+", required=True, help="the index's names over time, e.g. 'Nifty 500' 'CNX 500'")
    p.set_defaults(func=cmd_constituents_extract)

    p = sub.add_parser("fo-reference-check", help="check expiry rules and lot sizes against NSE's F&O bhavcopies")
    p.add_argument("--underlying", nargs="+", default=["NIFTY", "BANKNIFTY"])
    p.add_argument("--from", dest="from_", required=True)
    p.add_argument("--to", default=None)
    p.add_argument("--expiry-days", action="store_true", help="also check each expiry day (its file must be stored)")
    p.set_defaults(func=cmd_fo_reference_check)

    p = sub.add_parser("fno-expiry-check", help="NSE settlement vs official close; Dhan expiry-day option bars")
    p.add_argument("--underlying", default="NIFTY")
    p.add_argument("--from", dest="from_", required=True)
    p.add_argument("--to", default=None)
    p.add_argument("--dhan", action="store_true", help="also check Dhan's expired-option bars in the cache (no request; gaps: fno-backfill)")
    p.add_argument("--strikes", type=int, default=2, help="strike offsets each side of ATM")
    p.add_argument("--interval", type=int, default=1, help="bar minutes")
    p.add_argument("--full", action="store_true", help="list every expiry, not just those with findings")
    p.set_defaults(func=cmd_fno_expiry_check)

    p = sub.add_parser("fno-backfill", help="bulk-fetch 1-min index option series into data/fno (resumable, capped per day)")
    p.add_argument("--underlying", required=True, help="NIFTY or BANKNIFTY")
    p.add_argument("--from", dest="from_", default="2021-12-01")
    p.add_argument("--to", default=None, help="default: the last completed session")
    p.add_argument("--offsets", type=int, default=10, help="strike offsets each side of ATM (Dhan: up to 10 for near expiry)")
    p.add_argument("--interval", type=int, default=1, help="bar minutes")
    p.add_argument("--max-requests", type=int, default=83_000, help="requests per IST day, shared by every run that day")
    p.add_argument("--retry-missing", action="store_true", help="ask again for series Dhan answered empty before")
    p.add_argument("--rate", type=float, default=None,
                   help="data requests per second (default Dhan's 5 less 10%%); e.g. 2.5 while the dashboard runs in market hours")
    p.add_argument("--dry-run", action="store_true", help="count the requests still needed; fetch nothing")
    p.set_defaults(func=cmd_fno_backfill)

    p = sub.add_parser("bars-backfill", help="bulk-fetch intraday bars of a point-in-time universe (resumable, rides out rate limits)")
    p.add_argument("--universe", required=True, help="point-in-time universe name, e.g. nifty500-pit")
    p.add_argument("--timeframe", default="5m", help="1m | 5m | 15m | 25m | 60m")
    p.add_argument("--from", dest="from_", default=None, help="default: Dhan's oldest (5 years back)")
    p.add_argument("--to", default=None, help="default: the last completed session")
    p.add_argument("--workers", type=int, default=3, help="stocks fetched at once (requests in flight)")
    p.add_argument("--rate", type=float, default=2.5,
                   help="data requests per second across all workers (Dhan publishes 5; 2.5 has stayed clear of its 429s)")
    p.add_argument("--max-requests", type=int, default=83_000, help="requests per IST day, shared with fno-backfill")
    p.add_argument("--dry-run", action="store_true", help="count the stocks and requests still needed; fetch nothing")
    p.set_defaults(func=cmd_bars_backfill)

    p = sub.add_parser("margins-import", help="Dhan's margin sheet: leverage + surveillance lists, dated snapshot + diff")
    p.add_argument("--sheet-id", default=None, help="default: Settings > Margins > sheet_id")
    p.set_defaults(func=cmd_margins_import)

    p = sub.add_parser("fno-coverage", help="option cache coverage per session and per grid-point probe")
    p.add_argument("--underlying", required=True)
    p.add_argument("--from", dest="from_", default="2021-12-01")
    p.add_argument("--to", default=None, help="default: the last completed session")
    p.add_argument("--offsets", type=int, default=10)
    p.add_argument("--interval", type=int, default=1)
    p.add_argument("--probes", default=None, help="probe JSON (default: strategies/_shared/coverage_probes.json)")
    p.set_defaults(func=cmd_fno_coverage)

    p = sub.add_parser("fut-continuous", help="continuous near-month index future from NSE F&O bhavcopies + gap check")
    p.add_argument("--underlying", default="NIFTY")
    p.add_argument("--from", dest="from_", default="2011-01-01")
    p.add_argument("--to", default=None)
    p.add_argument("--roll-days", type=int, default=3, help="roll this many sessions before expiry, at the close")
    p.set_defaults(func=cmd_fut_continuous)

    p = sub.add_parser("margin-sample", help="F&O margin rates from Dhan's margin calculator -> dated snapshot (trading day)")
    p.add_argument("--underlying", nargs="+", default=["NIFTY", "BANKNIFTY"])
    p.add_argument("--wings", nargs="+", type=int, default=[2, 3, 4, 6, 8], help="hedge wing widths in strike steps")
    p.add_argument("--deltas", nargs="+", type=float, default=[0.15, 0.20, 0.25], help="|delta| of condor / put-spread shorts")
    p.add_argument("--force", action="store_true", help="sample even outside market hours")
    p.set_defaults(func=cmd_margin_sample)

    p = sub.add_parser("data-sync", help="M32.18: one data-sync pass (plan + fetch); a no-op while a server runs the sync")
    p.add_argument("--once", action="store_true", help="plan, work the queue until empty or a stop, then exit")
    p.add_argument("--dry-run", action="store_true", help="print the plan; fetch nothing")
    p.add_argument("--backfill-cap", type=int, default=None,
                   help="this run only: new full-history series it may start (default: the data_sync setting)")
    p.add_argument("--timeframes", default=None, help="this run only: e.g. daily,5m (default: the data_sync setting)")
    p.set_defaults(func=cmd_data_sync)
    p = sub.add_parser("data-catalog", help="M32.6: refresh the series catalog (bar_series) from data/<tf>/*.parquet")
    p.add_argument("--rebuild", action="store_true", help="re-read every file, not only changed ones")
    p.set_defaults(func=cmd_data_catalog)

    p = sub.add_parser("data-freeze-legacy", help="M32.4: copy curated daily/5m bars to data/raw/legacy (generation 0, sha256-verified)")
    p.add_argument("--timeframes", nargs="+", default=["daily", "5m"])
    p.set_defaults(func=cmd_data_freeze_legacy)

    p = sub.add_parser("dhan-probe", help="M32.0: measure Dhan feed/bar facts on a trading day -> data/reports/dhan-probe-<date>.json")
    p.add_argument("step", choices=["session", "eod"], help="session: during market hours (V1-V3, V5-V7); eod: at 15:35, 16:00, 16:30, 18:00 and next 08:30 (V4)")
    p.add_argument("--universe", default="nifty500-pit")
    p.add_argument("--instruments", type=int, default=510, help="instruments to subscribe on the WebSocket (indices first)")
    p.add_argument("--seconds", type=float, default=120.0, help="how long to listen to the WebSocket")
    p.add_argument("--polls", type=int, default=2, help="intraday-API polls one minute apart (V3)")
    p.add_argument("--max-requests", type=int, default=300, help="REST request cap for this run")
    p.add_argument("--force", action="store_true", help="run the session step outside market hours")
    p.set_defaults(func=cmd_dhan_probe)

    p = sub.add_parser("option-spreads", help="sample index-option bid-ask spreads from Dhan's chain (market hours)")
    p.add_argument("--underlying", nargs="+", default=["NIFTY", "BANKNIFTY"])
    p.add_argument("--samples", type=int, default=20, help="chain snapshots per underlying")
    p.add_argument("--interval", type=float, default=60.0, help="seconds between snapshots")
    p.add_argument("--strikes", type=int, default=5, help="strike steps each side of ATM")
    p.add_argument("--force", action="store_true", help="sample even outside market hours")
    p.set_defaults(func=cmd_option_spreads)

    p = sub.add_parser("index-close-check", help="compare Dhan's daily index close with NSE's official close")
    p.add_argument("--symbol", default="NIFTY", help="stored daily bar series (Dhan)")
    p.add_argument("--index", nargs="+", default=["Nifty 50", "CNX Nifty", "S&P CNX Nifty"],
                   help="the index's names in the NSE index_close archive, old names included")
    p.add_argument("--from", dest="from_", required=True)
    p.add_argument("--to", default=None)
    p.set_defaults(func=cmd_index_close_check)

    p = sub.add_parser("db-init", help="initialize/migrate SQLite WAL database")
    p.set_defaults(func=cmd_db_init)

    p = sub.add_parser("preflight", help="verify Dhan token, static IP, kill-switch, and live readiness")
    p.add_argument("--skip-ip-check", action="store_true", help="skip egress IP vs registered IP comparison")
    p.set_defaults(func=cmd_preflight)

    p = sub.add_parser("backup", help="run online SQLite + config/journal backup and optional restore drill")
    p.add_argument("--target", default=None, help="backup root directory (default ~/Backups/algo-dashboard)")
    p.add_argument("--retention", type=int, default=30)
    p.add_argument("--restore-check", action="store_true", help="verify SHA256 checksums and SQLite integrity")
    p.set_defaults(func=cmd_backup)

    p = sub.add_parser("new-strategy", help="generate a strategy plugin (params model, hypothesis block, golden-fixture test)")
    p.add_argument("name", help="strategy id, e.g. vwap-fade (lowercase, hyphens)")
    p.add_argument("--kind", default="blank", choices=["blank", "mean-reversion", "momentum"])
    p.add_argument("--root", default=None, help="repository root to write into (default: this checkout)")
    p.add_argument("--dry-run", action="store_true", help="list the files without writing them")
    p.set_defaults(func=cmd_new_strategy)

    p = sub.add_parser("report", help="print the daily/weekly report, or --send it as an HTML email")
    p.add_argument("--period", default="daily", choices=["daily", "weekly"])
    p.add_argument("--date", default=None, help="YYYY-MM-DD (default today IST)")
    p.add_argument("--send", action="store_true", help="queue as an HTML email through the SMTP outbox")
    p.add_argument("--flush", action="store_true", help="with --send: deliver the outbox immediately")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("eod-report", help="run EOD summary report, backup, log rotation, and optional outbox flush")
    p.add_argument("--flush-alerts", action="store_true", help="deliver pending SMTP alerts in SQLite outbox")
    p.set_defaults(func=cmd_eod_report)

    p = sub.add_parser("nightly", help="nightly data job: NSE files + Dhan daily/5-min bars; records data/logs/nightly-status.json")
    p.add_argument("--only", default=None, help="comma-separated steps, e.g. nse-fetch,data-sync (recorded to "
                   "data/logs/nightly-partial-status.json)")
    p.set_defaults(func=cmd_nightly)

    p = sub.add_parser("data-health", help="freshness of every dataset; exit 1 when one is red")
    p.add_argument("--alert", action="store_true", help="queue (and send) one email per red dataset per day")
    p.set_defaults(func=cmd_data_health)

    p = sub.add_parser("data-audit", help="holes inside stored bars, NSE datasets and the option cache (read-only)")
    p.add_argument("--fix", action="store_true", help="queue a repair task per bar hole (worked by data-sync)")
    p.add_argument("--json", action="store_true", help="print the whole report as JSON")
    p.set_defaults(func=cmd_data_audit)

    p = sub.add_parser("data-status", help="every dataset's freshness and quality in one report; exit 1 when one is red")
    p.add_argument("--section", nargs="+", choices=("bars", "nse", "fno", "press", "margins", "reference", "nightly"),
                   help="only these sections (each is computed in full)")
    p.add_argument("--json", action="store_true", help="print the whole report as JSON")
    p.set_defaults(func=cmd_data_status)

    p = sub.add_parser("generate-launchd", help="generate macOS LaunchAgents + caffeinate plists")
    p.add_argument("--out-dir", default=None, help="target directory (default ~/Library/LaunchAgents)")
    p.set_defaults(func=cmd_generate_launchd)

    return parser


def main(argv: list[str] | None = None) -> None:
    configure_logging()
    args = build_parser().parse_args(argv)
    try:
        settings = Settings.load()
        from .data import dhan_budget

        dhan_budget.configure_for(settings, "bulk")  # M32.2: CLI fetches share the account budget with the dashboard
        args.func(args, settings)
    except KeyboardInterrupt:
        print("Interrupted", file=sys.stderr)
        sys.exit(130)
    except AppError as exc:
        logger.error("[%s] %s", exc.error_code, exc.message)
        print(f"Error [{exc.error_code}]: {exc.message}", file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        logger.exception("Command %s failed", getattr(args, "command", "algod"))
        print(f"Error ({type(exc).__name__}): {sanitize_text(str(exc))}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
