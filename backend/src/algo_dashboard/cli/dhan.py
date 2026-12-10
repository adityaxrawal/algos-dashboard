"""Dhan-fed commands: bar history, backfills, option cache, margins, data sync and catalog. (fix plan P5-1: moved from the single-file cli.py unchanged.)

Shared helpers (`_client`, `_clock`, ...) are read from the package at call time, so tests can patch `cli._client`."""

from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta

from .. import cli as _cli
from ..clock import RealClock
from ..config import Settings
from ..data.instruments import InstrumentMaster
from ..data.layout import DataLayout
from ..data.store import BarStore
from ..errors import AppError
from ..exit_codes import BUSY, PARTIAL, for_stop


def cmd_fetch_history(args, settings: Settings) -> None:
    """Daily or intraday bars for each symbol, through the data-sync queue (fix plan P3-2): each symbol becomes one
    manual `sync_tasks` window worked by the standard worker (lease, budget, raw -> curate -> catalog). A window the
    store already holds is not requested again; `--refetch` asks for it anyway. One failing symbol is reported and the
    rest carry on (exit 1); a token or budget stop ends the run at once (exit 2 / 4). Holds the bulk-fetch lock."""
    import os as _os
    import socket

    from ..data.locks import BulkFetchBusy, bulk_fetch_lock
    from ..db import Database
    from ..exit_codes import AUTH, BUDGET
    from ..services import data_sync as ds

    tf = getattr(args, "timeframe", "daily") or "daily"
    if tf != "daily" and tf not in ds._INTERVAL:
        sys.exit(f"invalid timeframe {tf!r}; expected 'daily' or '1m'|'5m'|'15m'|'25m'|'60m'")
    specs = _cli._symbol_specs(args)
    start = date.fromisoformat(args.from_)
    end = date.fromisoformat(args.to) if args.to else RealClock().today_ist()
    db = Database(settings.data_dir / "algo.db")
    store = BarStore(settings.data_dir)
    worker = ds.SyncWorker(db, settings.data_dir, client_factory=lambda: _cli._client(settings), lane="interactive",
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
                    _cli.logger.error("fetch-history %s (%s) failed: %s", symbol, tf, exc)
                    failed.append(symbol)
    except BulkFetchBusy as exc:
        print(f"fetch-history: {exc}", file=sys.stderr)
        sys.exit(BUSY)
    if skipped:
        _cli.logger.info("fetch-history: %d of %d symbol(s) already stored through %s; nothing requested for them "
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
    reports = store.quality_report(symbols=symbols, timeframe=args.timeframe, as_of_date=_cli._today(args))
    payload = [r.as_dict() for r in reports]
    print(json.dumps(payload, indent=2))


def cmd_dhan_ids(args, settings: Settings) -> None:
    from ..data.constituents import ConstituentStore, dhan_security_ids

    pairs, missing = dhan_security_ids(
        ConstituentStore(settings.data_dir), args.index, settings.data_dir / "instruments" / "NSE_EQ.csv"
    )
    if missing:
        print(f"no Dhan id for: {' '.join(missing)}", file=sys.stderr)
    print(" ".join(pairs))


def cmd_fno_backfill(args, settings: Settings) -> None:
    """M25.2: every session x offset x type for one underlying, into the cache backtests read. Safe to re-run."""
    from ..clock import RealClock
    from ..data.fno_backfill import pending_requests, run_backfill
    from ..data.fno_reference import FnoReference
    from ..data.instruments import INDEX_SEEDS
    from ..db import Database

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
    client = _cli._client(settings)
    if args.rate is not None:
        try:
            client.rate_limiter.throttle("data", args.rate)
        except ValueError as exc:
            sys.exit(str(exc))
    from ..data.locks import BulkFetchBusy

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
    from ..clock import RealClock
    from ..data.bars_backfill import (
        INTERVALS,
        chunks,
        plan_jobs,
        run_bars_backfill,
        universe_targets,
    )
    from ..data.calendar import NSECalendar
    from ..data.dhan_client import INTRADAY_MAX_HISTORY_YEARS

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
    client = _cli._client(settings)
    if args.rate is not None:
        try:
            client.rate_limiter.throttle("data", args.rate)
        except ValueError as exc:
            sys.exit(str(exc))
    if unresolved:
        print(f"{len(unresolved)} member(s) have no single Dhan id and are left out (see the report): "
              f"{', '.join(sorted(unresolved)[:15])}{' ...' if len(unresolved) > 15 else ''}")
    from ..data.locks import BulkFetchBusy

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


def cmd_margins_import(args, settings: Settings) -> None:
    """M26.1: import Dhan's public margin sheet (id from Settings > Margins unless --sheet-id) and print the diff."""
    from ..data.broker_margins import MarginSheetError, import_margin_sheet
    from ..db import Database
    from ..services.app_settings import get_defaults

    db = Database(settings.data_dir / "algo.db")
    sheet_id = args.sheet_id or get_defaults(db)["margins"]["sheet_id"]
    try:
        res = import_margin_sheet(_cli._margin_fetcher(), sheet_id, settings.data_dir, db=db)
    except MarginSheetError as exc:
        sys.exit(f"margins-import failed: {exc}")
    report = {"day": res.day, "previous": res.previous, "leverage_rows": res.leverage_rows,
              "surveillance_rows": res.surveillance_rows, "path": res.path, "diff": res.diff}
    saved = _cli._save_report(settings, "margins-import", report)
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
    from ..clock import RealClock
    from ..data.fno_coverage import DEFAULT_PROBES, coverage_report, load_probes
    from ..data.fno_reference import FnoReference
    from ..db import Database

    u = args.underlying.upper()
    ref = FnoReference(Database(settings.data_dir / "algo.db"))
    start = date.fromisoformat(args.from_)
    end = date.fromisoformat(args.to) if args.to else ref.cal.prev_trading_day(RealClock().today_ist())
    report = coverage_report(DataLayout(settings.data_dir).fno(), ref, u, start, end, offsets=args.offsets, interval=args.interval,
                             probes=load_probes(args.probes or DEFAULT_PROBES))
    path = _cli._save_report(settings, f"fno-coverage-{u}", report)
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

    from ..data.calendar import NSECalendar
    from ..data.continuous import (
        build_continuous_futures,
        continuous_gaps,
        contracts_from_fo_bhavcopy,
    )
    from ..data.fo_reference_check import load_index_fo

    u = args.underlying.upper()
    start, end = _cli._date_range(args)
    archive = _cli._nse_archive(settings)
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
    from ..data.store import atomic_write_parquet

    out = DataLayout(settings.data_dir).futures()
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{u}_near_continuous_1d.parquet"
    atomic_write_parquet(res.bars, path)
    first, last = res.bars.index.min().date(), res.bars.index.max().date()
    report = {"underlying": u, "from": first.isoformat(), "to": last.isoformat(), "bars": len(res.bars),
              "contracts": len(contracts), "roll_days_before_expiry": args.roll_days, "rolls": len(res.rolls),
              "gaps": continuous_gaps(res.bars, first, last, cal), "file": str(path),
              "roll_dates": [{"date": r.roll_date.isoformat(), "from": r.from_contract, "to": r.to_contract} for r in res.rolls]}
    saved = _cli._save_report(settings, f"fut-continuous-{u}", report)
    g = report["gaps"]
    print(f"{u} near-month future {first}..{last}: {len(res.bars):,} bars, {len(res.rolls)} rolls; "
          f"{len(g['missing'])} missing sessions, longest gap {g['max_gap']}. Series: {path}; report: {saved}")


def cmd_margin_sample(args, settings: Settings) -> None:
    """M26.5 / OPS-3: read-only margin-calculator calls for each underlying; the dated snapshot overrides Settings' F&O
    margins in backtests, gates and paper deployments (a run's own values still win)."""
    from ..clock import RealClock
    from ..data.calendar import NSECalendar
    from ..data.fno_margin_sample import run_margin_sample, summary_lines
    from ..data.instruments import INDEX_SEEDS, InstrumentMaster
    from ..execution.fno_live import prepare_master

    now = RealClock().now_ist()
    window = NSECalendar().session_window(now.date())
    in_session = window is not None and window[0] <= now.time() <= window[1]
    if not in_session:
        msg = f"{now:%Y-%m-%d %H:%M} IST is outside market hours: margins would be priced off the last traded prices"
        if not args.force:
            sys.exit(msg + " (use --force to sample anyway)")
        _cli.logger.warning(msg)
    unknown = [u for u in args.underlying if u.upper() not in INDEX_SEEDS]
    if unknown:
        sys.exit(f"margin-sample covers index underlyings only ({', '.join(INDEX_SEEDS)}); not: {', '.join(unknown)}")
    try:
        master = prepare_master(InstrumentMaster(settings.data_dir / "instruments")._load("NSE_FNO"))
    except FileNotFoundError:
        sys.exit("No cached NSE_FNO instrument master - sync instruments (F3, or `algod instruments`) first")
    try:
        path, body = run_margin_sample(
            _cli._client(settings), master, settings.data_dir, now.date(), args.underlying,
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

    from ..clock import RealClock
    from ..data import dhan_probe as dp
    from ..data.bars_backfill import universe_targets
    from ..data.calendar import NSECalendar
    from ..data.instruments import INDEX_SEEDS

    client = _cli._client(settings)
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
    from ..data.legacy_freeze import freeze_legacy

    rep = freeze_legacy(settings.data_dir, timeframes=tuple(args.timeframes), progress=print)
    print(f"copied {rep['copied']} file(s) ({rep['bytes'] / 1e9:.2f} GB), already frozen {rep['already']}, "
          f"mismatched {len(rep['mismatched'])} · report {rep['report']}")
    if rep["mismatched"]:
        print("mismatched (left as they are): " + ", ".join(rep["mismatched"][:20]))


def cmd_data_sync(args, settings: Settings) -> None:
    """M32.18: one sync pass (what the server runs, for the nightly job and by hand); a no-op when a server leads."""
    import os as _os
    import socket

    from ..db import Database
    from ..services import data_sync as ds

    if not args.once:
        sys.exit("data-sync: only --once is supported (the server runs the continuous sync)")
    if not 1 <= args.workers <= ds.MAX_WORKERS:
        sys.exit(f"data-sync: --workers must be 1..{ds.MAX_WORKERS}")
    from ..data.locks import BulkFetchBusy, bulk_fetch_lock

    db = Database(settings.data_dir / "algo.db")
    overrides: dict = {}  # P3-4: this run's planning only (make data-dhan, D-13); the stored settings are untouched
    if args.backfill_cap is not None:
        overrides["backfill_cap"] = args.backfill_cap
    if args.timeframes:
        overrides["timeframes"] = [t.strip() for t in args.timeframes.split(",") if t.strip()]

    def run() -> tuple[int, dict]:
        return ds.sync_once(db, settings.data_dir, client_factory=ds.dhan_client_factory,
                            owner=f"cli:{socket.gethostname()}:{_os.getpid()}", dry_run=args.dry_run,
                            after_run=ds.fno_step(db, settings.data_dir), overrides=overrides,
                            workers=args.workers)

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
    from ..data import catalog
    from ..db import Database

    rep = catalog.refresh(Database(settings.data_dir / "algo.db"), settings.data_dir, full=args.rebuild)
    print(" · ".join(f"{k} {v}" for k, v in rep.items()))


def cmd_option_spreads(args, settings: Settings) -> None:
    """Sample the nearest expiry's chain for each underlying `--samples` times, `--interval` seconds apart, and report the
    bid-ask spread in ticks by moneyness. Raw rows go to data/reports/option-spreads-<date>.jsonl (appended)."""
    import time as _time

    from ..clock import RealClock
    from ..data.calendar import NSECalendar
    from ..data.instruments import INDEX_SEEDS
    from ..data.option_spreads import chain_rows, summarise

    clock, cal = RealClock(), NSECalendar()
    now = clock.now_ist()
    window = cal.session_window(now.date())
    if window is None or not (window[0] <= now.time() <= window[1]):
        msg = f"{now:%Y-%m-%d %H:%M} IST is outside market hours: the chain has no live bid/ask"
        if not args.force:
            sys.exit(msg + " (use --force to sample anyway)")
        _cli.logger.warning(msg)
    client = _cli._client(settings)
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
