"""NSE archive commands and the corrected-price rebuild. (fix plan P5-1: moved from the single-file cli.py unchanged.)

Shared helpers (`_client`, `_clock`, ...) are read from the package at call time, so tests can patch `cli._client`."""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta

from .. import cli as _cli
from ..config import Settings
from ..data.layout import DataLayout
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
    from ..data import nse_prices as npx
    from ..services.universes import load_point_in_time

    renames = _cli._symbol_changes(settings)
    members = set(load_point_in_time(settings.data_dir, args.universe).members_over(date(1990, 1, 1), date(2100, 1, 1)))
    res = npx.run(settings.data_dir, members, renames, state_path=DataLayout(settings.data_dir).state("nse_prices.json"),
                  full=getattr(args, "full", False))
    built, repaired, breaks, patched = res["built"], res["repaired"], res["breaks"], res["patched"]
    if res["skipped_unchanged"]:
        print(f"unchanged since the last run, skipped: {res['skipped_unchanged']} symbols (--full rechecks them)")
    no_base, no_data = res["no_base"], res["no_data"]
    print(f"built from NSE: {built} symbols; Dhan series repaired: {repaired} ({breaks} level breaks, {patched} bad days)")
    if no_base:
        print(f"not repaired, no raw fetch or legacy snapshot yet ({len(no_base)}): run `algod data-freeze-legacy` first - "
              + ", ".join(no_base[:20]))
    if no_data:
        print(f"no NSE rows ({len(no_data)}): {' '.join(no_data[:40])}{' ...' if len(no_data) > 40 else ''}")


def cmd_nse_layout(args, settings: Settings) -> None:
    """Fix plan P8-4 (ADR 0013): the parsed NSE files, one per trading day. `status` shows each dataset's layout, `migrate`
    copies the older year files into day files and compares every day, `finalize` moves a verified older file aside (never
    deletes it), `compact` merges a year's day files into one. Exit 1 on a mismatch or a refused year."""
    from ..data import nse_parsed
    from ..data.nse_archives import DATASETS

    root = settings.data_dir / "nse"
    names = args.dataset or [n for n in DATASETS if (root / n / "parsed").exists() or (root / n / "parsed_legacy").exists()]
    out: dict = {}
    failed = False
    for name in names:
        ds_dir = root / name
        pdir = ds_dir / "parsed"
        if args.action == "status":
            out[name] = nse_parsed.status(ds_dir)
        elif args.action == "migrate":
            out[name] = nse_parsed.migrate(pdir, args.year)
            failed |= any(r["mismatched"] for r in out[name])
        elif args.action == "finalize":
            out[name] = nse_parsed.finalize(pdir, args.year)
            failed |= bool(out[name]["refused"])
        else:
            out[name] = nse_parsed.compact(pdir, args.year)
    print(json.dumps(out, indent=2))
    if failed:
        sys.exit(PARTIAL)
