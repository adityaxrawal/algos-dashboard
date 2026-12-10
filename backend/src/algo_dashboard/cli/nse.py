"""NSE archive commands and the corrected-price rebuild. (fix plan P5-1: moved from the single-file cli.py unchanged.)

Shared helpers (`_client`, `_clock`, ...) are read from the package at call time, so tests can patch `cli._client`."""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta

from .. import cli as _cli
from ..config import Settings
from ..data.store import BarStore
from ..exit_codes import PARTIAL


def cmd_nse_fetch(args, settings: Settings) -> None:
    archive = _cli._nse_archive(settings)
    if args.since_last_ok:  # P2-5: per dataset, from its last good day (7..max days back) through tomorrow
        today = _cli._today(args)
        summary = {}
        for dataset in args.datasets:
            start = archive.since_last_ok_start(dataset, today, max_days=args.max_days)
            results = archive.ingest_range(dataset, start, today + timedelta(days=1), force=args.force,
                                           recheck_missing=args.recheck_missing)
            summary[dataset] = {"from": start.isoformat(), **_cli._status_counts(results)}
        print(json.dumps(summary, indent=2))
        if any(c.get("error") for c in summary.values()):
            sys.exit(PARTIAL)
        return
    if args.days is not None:
        # Nightly window: the last N days through tomorrow (tomorrow's ban list is published tonight).
        today = _cli._today(args)
        start, end = today - timedelta(days=args.days), today + timedelta(days=1)
    elif args.from_:
        start, end = _cli._date_range(args)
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
    start, end = _cli._date_range(args)
    report = _cli._nse_archive(settings).quality_report(args.dataset, start, end)
    print(json.dumps(report, indent=2, default=str))


def cmd_nse_holidays(args, settings: Settings) -> None:
    start, end = _cli._date_range(args)
    for d in _cli._nse_archive(settings).derived_holidays(start, end):
        print(d.isoformat())


def cmd_nse_prices(args, settings: Settings) -> None:
    """QS-DATA-02 prices: build daily bars from NSE bhavcopy for universe members Dhan has no history for, and repair
    level breaks / bad days in every Dhan daily series against NSE. Idempotent; run after any Dhan daily fetch."""
    from ..data import curate
    from ..data import nse_prices as npx
    from ..services.universes import load_point_in_time

    store = BarStore(settings.data_dir)
    no_base: list[str] = []
    renames = _cli._symbol_changes(settings)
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
