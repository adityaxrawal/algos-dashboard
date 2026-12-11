"""Operations: database, backup, reports, the nightly job and launchd. (fix plan P5-1: moved from the single-file cli.py unchanged.)

Shared helpers (`_client`, `_clock`, ...) are read from the package at call time, so tests can patch `cli._client`."""

from __future__ import annotations

import json
import sys

from .. import cli as _cli
from ..config import Settings
from ..errors import sanitize_text
from ..exit_codes import BUSY


def cmd_db_init(args, settings: Settings) -> None:
    from ..db import Database, current_schema_version

    db = Database(settings.data_dir / "algo.db")
    with db.connection() as conn:
        ver = current_schema_version(conn)
    print(json.dumps({"db": str(settings.data_dir / "algo.db"), "schema_version": ver, "journal_mode": "WAL"}, indent=2))


def cmd_preflight(args, settings: Settings) -> None:
    from ..ops import run_live_preflight

    rep = run_live_preflight(settings, require_static_ip=not args.skip_ip_check)
    print(json.dumps(rep.as_dict(), indent=2))
    if not rep.passed:
        sys.exit(1)


def cmd_backup(args, settings: Settings) -> None:
    from pathlib import Path as _Path

    from ..ops import backup as bk
    from ..ops import create_backup, verify_backup_restore

    if args.data:  # P8-2: incremental checksummed copy of data/ (the SQLite online backup is the plain `backup`)
        root = (_Path(args.target) if args.target else bk.default_backup_root()) / "data"
        rep = bk.backup_data(settings.data_dir, root, keep=args.keep)
        out = {"data_backup": rep}
        if args.restore_check:
            out["restore_check"] = bk.verify_data_backup(rep["snapshot_dir"])
        print(json.dumps(out, indent=2))
        if args.restore_check and not out["restore_check"]["passed"]:
            sys.exit(1)
        return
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

    from .. import scaffold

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

    from ..clock import RealClock
    from ..db import Database
    from ..services import reports

    db = Database(settings.data_dir / "algo.db")
    day = _date.fromisoformat(args.date) if args.date else RealClock().today_ist()
    if args.send:
        out = reports.send_report(db, settings, day, args.period)
        if args.flush:
            from ..execution.email_outbox import AlertOutbox

            out["flush"] = AlertOutbox(db, settings).flush()
        print(json.dumps(out, indent=2))
    else:
        print(reports.render_text(reports.build_report(db, day, args.period)))


def cmd_eod_report(args, settings: Settings) -> None:
    from ..ops import run_daily_maintenance

    rep = run_daily_maintenance(settings, flush_alerts=args.flush_alerts)
    # A nightly run that never happened or failed shows up here by mid-afternoon, not only when the dashboard is open.
    rep["data_health"] = _cli._health_alerts(settings, flush=args.flush_alerts)
    print(json.dumps(rep, indent=2))


def cmd_nightly(args, settings: Settings) -> None:
    from pathlib import Path as _Path

    from ..clock import RealClock
    from ..ops.nightly import SubprocessRunner, run_nightly

    clock = RealClock()
    sibling = _Path(sys.executable).parent / "algod"
    from ..data.token_expiry import token_expiry

    status = run_nightly(
        settings.data_dir, str(sibling if sibling.exists() else "algod"), SubprocessRunner(),
        now=clock.now_utc, today=clock.today_ist(), token_expires_at=token_expiry(settings.dhan_access_token),
        only=[n.strip() for n in args.only.split(",") if n.strip()] if args.only else None,
    )
    if status["state"] == "busy":  # P2-2: another run holds logs/nightly.lock; it sends the alerts
        print(json.dumps(status, indent=2))
        sys.exit(BUSY)
    try:
        alerts = _cli._health_alerts(settings, flush=True)
    except Exception as exc:  # noqa: BLE001 — the fetch result matters more than the alert plumbing
        alerts = {"error": sanitize_text(str(exc))}
    print(json.dumps({"state": status["state"], "steps": status["steps"], "alerts": alerts}, indent=2))
    if status["exit_code"]:
        sys.exit(status["exit_code"])


def cmd_generate_launchd(args, settings: Settings) -> None:
    from pathlib import Path as _Path

    from ..ops import install_launchd_plists

    out_dir = _Path(args.out_dir) if args.out_dir else None
    written = install_launchd_plists(
        repo_dir=_Path.cwd(),
        target_dir=out_dir,
        bin_dir=out_dir / "bin" if out_dir else None,  # a preview keeps its launchers beside it
    )
    # P8-1 (ADR 0011): wake the Mac for the nightly. Printed, never run: it needs sudo.
    print(json.dumps({"written": [str(p) for p in written],
                      "pmset": "sudo pmset repeat wakeorpoweron MTWRF 21:55:00"}, indent=2))
