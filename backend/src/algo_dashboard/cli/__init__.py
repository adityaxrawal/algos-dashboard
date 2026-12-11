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
  data-reconcile  Dhan daily closes vs NSE's official ones (read-only; feeds data-health)
  data-runs       The last data command runs from the data_runs ledger (what ran, exit code, requests, written, failed)
  data-verify     Re-hash the raw NSE and Dhan files against their ledger/manifest (exit 1 on a mismatch)
  data-status     data-health + data-report + nse-report + fno-coverage in one report, by section
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import date

from ..clock import Clock, RealClock
from ..config import Settings
from ..data.dhan_client import DhanClient
from ..data.layout import DataLayout
from ..errors import AppError, sanitize_text
from ..exit_codes import PARTIAL
from ..logging_setup import configure_logging
from . import job

logger = logging.getLogger("algod")

# handlers live in the sibling modules; re-exported so `algo_dashboard.cli.cmd_*` keeps working
from .checks import (
    cmd_data_audit,
    cmd_data_health,
    cmd_data_reconcile,
    cmd_data_runs,
    cmd_data_status,
    cmd_data_verify,
    cmd_fno_expiry_check,
    cmd_fo_reference_check,
    cmd_index_close_check,
)
from .constituents import (
    cmd_constituents_apply,
    cmd_constituents_build,
    cmd_constituents_check,
    cmd_constituents_extract,
    cmd_constituents_scan,
    cmd_constituents_snapshot,
    cmd_universe_lock,
)
from .dhan import (
    cmd_bars_backfill,
    cmd_data_catalog,
    cmd_data_freeze_legacy,
    cmd_data_report,
    cmd_data_sync,
    cmd_dhan_ids,
    cmd_dhan_probe,
    cmd_fetch_history,
    cmd_fno_backfill,
    cmd_fno_coverage,
    cmd_fut_continuous,
    cmd_instruments,
    cmd_margin_sample,
    cmd_margins_import,
    cmd_option_spreads,
)
from .nse import (
    cmd_nse_fetch,
    cmd_nse_holidays,
    cmd_nse_layout,
    cmd_nse_prices,
    cmd_nse_report,
)
from .ops import (
    cmd_backup,
    cmd_db_init,
    cmd_eod_report,
    cmd_generate_launchd,
    cmd_new_strategy,
    cmd_nightly,
    cmd_preflight,
    cmd_report,
)
from .research import (
    cmd_library,
    cmd_signal_accept,
    cmd_signal_test,
    cmd_strategy_test,
)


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








def _nse_archive(settings: Settings):
    from ..data.nse_archives import NSEArchive
    from ..db import Database

    return NSEArchive(settings.data_dir, Database(settings.data_dir / "algo.db"), enforce_contracts=os.environ.get("ALGOD_NSE_CONTRACTS", "on").strip().lower() != "off")  # P6-1


def _date_range(args) -> tuple[date, date]:
    end = date.fromisoformat(args.to) if args.to else _today()
    return date.fromisoformat(args.from_), end


def _status_counts(results) -> dict[str, int]:
    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    return counts






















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
    from ..research.gate_spec import GateSpec, GateSpecError, load_prereg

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








def _symbol_changes(settings: Settings) -> list:
    """NSE symbol renames, downloaded once to data/nse/reference/symbolchange.csv."""
    from ..data.constituents import parse_symbol_changes
    from ..data.nse_archives import HttpFetcher

    ref = settings.data_dir / "nse" / "reference" / "symbolchange.csv"
    if not ref.exists():
        status, raw = HttpFetcher().get("https://nsearchives.nseindia.com/content/equities/symbolchange.csv")
        if status != 200:
            raise SystemExit(f"could not fetch NSE symbol changes (HTTP {status})")
        ref.parent.mkdir(parents=True, exist_ok=True)
        ref.write_bytes(raw)
    return parse_symbol_changes(ref.read_bytes())










def _save_report(settings: Settings, name: str, report: dict):
    """Write `data/reports/<name>-<IST date>.json` so the dashboard's F&O CHECKS panel can show the latest result."""
    from ..clock import RealClock

    out = DataLayout(settings.data_dir).reports()
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{name}-{RealClock().today_ist().isoformat()}.json"
    path.write_text(json.dumps(report, indent=2, default=str))
    return path


def _missing_fo_days(archive, days) -> list[date]:
    """Days whose F&O bhavcopy is not stored (no final `ok` / `no_session` row in nse_ingests)."""
    from ..data.nse_archives import fo_bhavcopy_dataset

    out = []
    for d in sorted(set(days)):
        row = archive._log_row(fo_bhavcopy_dataset(d), d)
        if row is None or row["status"] not in ("ok", "no_session"):
            out.append(d)
    return out


def _fail_missing_fo(missing: list[date]) -> None:
    from ..data.nse_archives import fo_bhavcopy_dataset

    spans: dict[str, list[date]] = {}
    for d in missing:
        spans.setdefault(fo_bhavcopy_dataset(d), []).append(d)
    cmds = [f"algod nse-fetch {ds} --from {min(v)} --to {max(v)}" for ds, v in spans.items()]
    shown = ", ".join(d.isoformat() for d in missing[:20]) + (" ..." if len(missing) > 20 else "")
    print(f"fo-reference-check: {len(missing)} F&O bhavcopy day(s) not stored ({shown}). It reads stored files only "
          f"(fix plan P3-6); fetch them first:\n  " + "\n  ".join(cmds), file=sys.stderr)
    sys.exit(PARTIAL)




class _CacheOnly:
    """A client for FnoDataService that never sends a request (fix plan P3-7): a series not in the option cache comes
    back as missing (FnoDataService records it and caches nothing), to be filled by `algod fno-backfill`."""

    def rolling_option(self, *a, **k):
        from ..data.dhan_client import DhanAPIError

        raise DhanAPIError("not in the option cache (read-only check): run algod fno-backfill")

    def historical_daily(self, *a, **k):
        from ..data.dhan_client import DhanAPIError

        raise DhanAPIError("read-only check: no request")








def _margin_fetcher():
    from ..data.broker_margins import HttpFetcher

    return HttpFetcher()




















def _status_counts(results) -> dict[str, int]:
    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    return counts












def _health_alerts(settings: Settings, *, flush: bool) -> dict:
    """Compute data health and queue one email per red dataset (or failed nightly run) per day; optionally deliver."""
    from ..data.calendar import NSECalendar
    from ..data.token_expiry import token_facts
    from ..db import Database
    from ..execution.email_outbox import AlertOutbox
    from ..services import data_health

    db = Database(settings.data_dir / "algo.db")
    now = _clock().now_utc()
    health = data_health.compute(settings.data_dir, db, NSECalendar(), now,
                                 token=token_facts(settings.dhan_access_token, now))  # P2-7: no network call
    outbox = AlertOutbox(db, settings)
    queued = data_health.queue_alerts(db, outbox, health, now)
    sent = outbox.flush() if flush else None
    return {"summary": health["summary"], "queued": queued, "flush": sent}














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
        from ..exit_codes import PARTIAL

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

    from ..data.nse_archives import DATASETS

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

    p = sub.add_parser("nse-layout", help="parsed NSE files, one per trading day: status | migrate | finalize | compact (ADR 0013)")
    p.add_argument("action", choices=("status", "migrate", "finalize", "compact"))
    p.add_argument("--dataset", nargs="+", default=None, help="only these datasets (default: every one with parsed files)")
    p.add_argument("--year", nargs="+", type=int, default=None, help="only these years")
    p.set_defaults(func=cmd_nse_layout)

    p = sub.add_parser("nse-prices", help="build past members' daily bars from NSE; repair Dhan daily series")
    p.add_argument("--universe", default="nifty500-pit", help="point-in-time universe whose members need bars")
    p.add_argument("--full", action="store_true", help="recheck every symbol, not only those whose NSE rows or stored series changed")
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
    p.add_argument("--workers", type=int, default=1,
                   help="Dhan requests in flight at once (1..4; every worker shares the account's budget lanes; ADR 0013)")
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
    p.add_argument("--data", action="store_true",
                   help="instead: an incremental, checksum-manifested snapshot of data/ under <target>/data (ADR 0011)")
    p.add_argument("--keep", type=int, default=14, help="with --data: how many snapshots to keep")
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

    p = sub.add_parser("data-reconcile", help="Dhan daily closes vs NSE's: NIFTY/BANKNIFTY exactly, an equity sample by tolerance")
    p.add_argument("--days", type=int, default=30, help="how many calendar days back to compare")
    p.add_argument("--as-of", default=None, help="IST date to treat as today (YYYY-MM-DD)")
    p.set_defaults(func=cmd_data_reconcile)

    p = sub.add_parser("data-runs", help="the last data command runs (the data_runs ledger)")
    p.add_argument("name", nargs="?", help="only this command")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_data_runs)

    p = sub.add_parser("data-verify", help="re-hash raw NSE and Dhan files against their ledger; exit 1 on a mismatch")
    p.set_defaults(func=cmd_data_verify)

    p = sub.add_parser("data-status", help="every dataset's freshness and quality in one report; exit 1 when one is red")
    p.add_argument("--section", nargs="+", choices=("bars", "nse", "fno", "press", "margins", "reference", "nightly"),
                   help="only these sections (each is computed in full)")
    p.add_argument("--json", action="store_true", help="print the whole report as JSON")
    p.set_defaults(func=cmd_data_status)

    p = sub.add_parser("generate-launchd", help="generate macOS LaunchAgents + caffeinate plists")
    p.add_argument("--out-dir", default=None, help="target directory (default ~/Library/LaunchAgents; launchers in ~/Library/Application Support/algo-dashboard/bin, or <out-dir>/bin)")
    p.set_defaults(func=cmd_generate_launchd)

    return parser


def main(argv: list[str] | None = None) -> None:
    configure_logging()
    args = build_parser().parse_args(argv)
    try:
        settings = Settings.load()
        from ..data import dhan_budget

        dhan_budget.configure_for(settings, "bulk")  # M32.2: CLI fetches share the account budget with the dashboard
        command = getattr(args, "command", None)
        if command in job.DATA_COMMANDS:
            job.run_recorded(command, list(argv if argv is not None else sys.argv[1:]), settings,
                             lambda: args.func(args, settings))
        else:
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
