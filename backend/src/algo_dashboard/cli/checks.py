"""Read-only checks and health reports over stored data. (fix plan P5-1: moved from the single-file cli.py unchanged.)

Shared helpers (`_client`, `_clock`, ...) are read from the package at call time, so tests can patch `cli._client`."""

from __future__ import annotations

import json
import sys

from .. import cli as _cli
from ..config import Settings
from ..data.store import BarStore


def cmd_index_close_check(args, settings: Settings) -> None:
    from ..data.index_close_check import compare_index_close

    start, end = _cli._date_range(args)
    rep = compare_index_close(
        BarStore(settings.data_dir), _cli._nse_archive(settings), args.symbol, tuple(args.index), start, end
    )
    print(json.dumps(rep, indent=2))


def cmd_fo_reference_check(args, settings: Settings) -> None:
    """Expiry rules and lot sizes against the stored NSE F&O bhavcopies. Read-only (fix plan P3-6): a day not stored
    fails the check with the `nse-fetch` command that fills it."""
    from ..data import fo_reference_check as frc
    from ..data.fno_reference import FnoReference
    from ..db import Database

    start, end = _cli._date_range(args)
    archive = _cli._nse_archive(settings)
    samples = frc.weekly_sample_dates(start, end)
    ref = FnoReference(Database(settings.data_dir / "algo.db"))
    missing = _cli._missing_fo_days(archive, samples)
    if missing:
        _cli._fail_missing_fo(missing)
    frame = frc.load_index_fo(archive, start, end)
    report: dict = {"from": start.isoformat(), "to": end.isoformat(), "weekly_files": len(samples), "underlyings": {}}
    covered_from = samples[0] if samples else start
    for u in args.underlying:
        listed = frc.actual_expiries(frame, u, start, end)
        generated = sorted(set(ref.expiries(u, "weekly", start, end)) | set(ref.expiries(u, "monthly", start, end)))
        if args.expiry_days:  # every candidate day must be stored: what NSE listed and what our rules say
            missing = _cli._missing_fo_days(archive, sorted(set(listed) | set(generated)))
            if missing:
                _cli._fail_missing_fo(missing)
        entry = {"listed": frc.compare_expiries(listed, generated, covered_from, end),
                 "lot_sizes": frc.lot_changes(frc.observed_lot_sizes(frame, u))}
        if args.expiry_days:
            entry["settled"] = frc.compare_expiries(frc.settled_expiries(frame, u), generated, covered_from, end)
            entry["settled_lots"] = frc.check_settled_lots(frame, u, lambda d, u=u: (ref.lot_size_on(u, d) or (None,))[0])
        report["underlyings"][u] = entry
    report["fetched"] = {}  # kept for the report's shape (the F&O checks screen); nothing is fetched since P3-6
    _cli._save_report(settings, "fo-reference-check", report)
    print(json.dumps(report, indent=2))


def cmd_fno_expiry_check(args, settings: Settings) -> None:
    """Every settled expiry in [from, to] (stored NSE F&O bhavcopies; `make data-fno` fetches them first)."""
    from ..data import fo_reference_check as frc
    from ..data.expiry_check import check_settlement, nse_settlement_prices, run
    from ..data.fno_data import FnoDataService
    from ..data.fno_reference import FnoReference
    from ..data.index_settlement import official_closes
    from ..data.instruments import INDEX_SEEDS
    from ..db import Database

    start, end = _cli._date_range(args)
    archive = _cli._nse_archive(settings)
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
        svc = FnoDataService(_cli._CacheOnly(), settings.data_dir, ref)  # P3-7: the cache backtests read; no request
        offsets = list(range(-args.strikes, args.strikes + 1))
        report["dhan"] = run(svc, ref, closes, u, INDEX_SEEDS[u].security_id, expiries, offsets, interval=args.interval)
        report["dhan"]["fill_with"] = f"algod fno-backfill --underlying {u} (fills the gaps listed as missing)"
        if not args.full:
            report["dhan"]["per_expiry"] = [r for r in report["dhan"]["per_expiry"]
                                            if r["missing"] or r["thin"] or r["ends_early"] or r["not_this_expiry"]]
    _cli._save_report(settings, f"fno-expiry-check-{u}", report)
    print(json.dumps(report, indent=2, default=str))


def cmd_data_audit(args, settings: Settings) -> None:
    """Fix plan P4-2: holes per dataset. Read-only unless --fix (queues bar repairs for the data sync). Exit 0 when the
    audit ran, holes or not (D-19); the last line is the totals object the nightly records."""
    from ..clock import RealClock
    from ..db import Database
    from ..services import data_audit as da

    report = da.run_audit(Database(settings.data_dir / "algo.db"), settings.data_dir, now=RealClock().now_utc(),
                          fix=args.fix, archive=_cli._nse_archive(settings))
    path = _cli._save_report(settings, "data-audit", report)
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
    from ..data.token_expiry import token_facts
    from ..db import Database
    from ..services import data_status

    now = _cli._clock().now_utc()
    sections = tuple(args.section) if args.section else data_status.SECTIONS
    report = data_status.compose(settings.data_dir, Database(settings.data_dir / "algo.db"), now,
                                 token=token_facts(settings.dhan_access_token, now), sections=sections,
                                 archive=_cli._nse_archive(settings))
    path = _cli._save_report(settings, "data-status", report)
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
    from ..data.calendar import NSECalendar
    from ..data.token_expiry import token_facts
    from ..db import Database
    from ..services import data_health

    db = Database(settings.data_dir / "algo.db")
    now = _cli._clock().now_utc()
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
        print(json.dumps(_cli._health_alerts(settings, flush=True)))
    if health["summary"]["red"]:
        sys.exit(1)


def cmd_data_runs(args, settings: Settings) -> None:
    """Fix plan P5-3: the last data command runs from the `data_runs` ledger (read-only)."""
    from ..db import Database
    from ..services import data_runs

    rows = data_runs.recent(Database(settings.data_dir / "algo.db"), args.name, limit=args.limit)
    if args.json:
        print(json.dumps(rows, indent=2))
        return
    for r in rows:
        state = "running" if r["ended_at"] is None else f"exit {r['exit_code']}"
        print(f"{r['id']:>6}  {r['started_at'][:19]}  {r['command']:<22}{state:<10}"
              f"req {r['requests']} wrote {r['written']} skipped {r['skipped']} failed {r['failed']} holes {r['holes']}"
              + (f"  [{r['error']}]" if r["error"] else ""))


def cmd_data_verify(args, settings: Settings) -> None:
    """Fix plan P6-2: re-hash raw NSE and Dhan files against their ledger/manifest; exit 1 on any mismatch."""
    from ..db import Database
    from ..services import data_verify

    rep = data_verify.verify_all(settings.data_dir, Database(settings.data_dir / "algo.db"))
    for area in ("nse", "raw"):
        for kind in ("bad", "missing"):
            for item in rep[area][kind][:50]:
                print(f"{area} {kind}: {item}")
    print(json.dumps(rep))
    if not rep["ok"]:
        sys.exit(1)


def cmd_data_reconcile(args, settings: Settings) -> None:
    """Fix plan P6-3: Dhan daily closes against NSE's (indices exactly, an equity sample by tolerance). Read-only; exit 0
    when it ran, mismatches or not: data-health turns them amber/red."""
    from ..data.layout import DataLayout
    from ..services import reconcile

    today = _cli._today(args)
    rep = reconcile.run(settings.data_dir, _cli._nse_archive(settings), today, window_days=args.days)
    out = DataLayout(settings.data_dir).reports()
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"reconcile-{rep['as_of']}.json"  # named by the compared day, so `--as-of` replays are deterministic
    path.write_text(json.dumps(rep, indent=2, default=str))
    for sym, r in rep["index"].items():
        for m in r["mismatches"][:20]:
            print(f"index {sym} {m['date']}: dhan {m['dhan']} nse {m['nse']}")
    for m in rep["equity"]["mismatches"][:20]:
        print(f"equity {m['symbol']} {m['date']}: dhan {m['dhan']} nse {m['nse']} ({m['rel_diff']:+.2%})")
    print(f"report: {path}")
    print(json.dumps({"compared": rep["compared"], "index_mismatches": rep["index_mismatches"],
                      "equity_mismatches": rep["equity_mismatches"]}))
