# Command reference (generated)

Generated from the `algod` argument parser by `backend/scripts/gen_command_docs.py`; do not edit by hand. A pytest fails
when this file differs from the parser. Purpose, duration and examples are in [data-commands.md](data-commands.md).

## `algod backup`

run online SQLite + config/journal backup and optional restore drill

| Argument | Meaning |
|---|---|
| `--target TARGET` | backup root directory (default ~/Backups/algo-dashboard) |
| `--retention RETENTION` |  (default 30) |
| `--data` | instead: an incremental, checksum-manifested snapshot of data/ under <target>/data (ADR 0011) |
| `--keep KEEP` | with --data: how many snapshots to keep (default 14) |
| `--restore-check` | verify SHA256 checksums and SQLite integrity |

## `algod bars-backfill`

bulk-fetch intraday bars of a point-in-time universe (resumable, rides out rate limits)

| Argument | Meaning |
|---|---|
| `--universe UNIVERSE` | point-in-time universe name, e.g. nifty500-pit |
| `--timeframe TIMEFRAME` | 1m \| 5m \| 15m \| 25m \| 60m (default 5m) |
| `--from FROM_` | default: Dhan's oldest (5 years back) |
| `--to TO` | default: the last completed session |
| `--workers WORKERS` | stocks fetched at once (requests in flight) (default 3) |
| `--rate RATE` | data requests per second across all workers (Dhan publishes 5; 2.5 has stayed clear of its 429s) (default 2.5) |
| `--max-requests MAX_REQUESTS` | requests per IST day, shared with fno-backfill (default 83000) |
| `--dry-run` | count the stocks and requests still needed; fetch nothing |

## `algod constituents-apply`

write changes.csv from changes_draft.csv plus corrections.csv

| Argument | Meaning |
|---|---|
| `<index>` | constituent slug, e.g. nifty500 |

## `algod constituents-build`

rebuild a point-in-time universe from snapshots + change log

| Argument | Meaning |
|---|---|
| `<index>` |  |
| `--from FROM_` |  |
| `--to TO` |  |
| `--name NAME` | universe name (default <index>-pit) |

## `algod constituents-check`

replay a change log back from the latest snapshot; list conflicts

| Argument | Meaning |
|---|---|
| `<index>` | constituent slug, e.g. nifty500 |
| `--file FILE` | change log in the index folder (default the draft) (default changes_draft.csv) |

## `algod constituents-extract`

draft an index change log from stored NSE Indices press releases

| Argument | Meaning |
|---|---|
| `<index>` | constituent slug, e.g. nifty500 |
| `--names NAMES` | the index's names over time, e.g. 'Nifty 500' 'CNX 500' |

## `algod constituents-scan`

download NSE Indices press releases (PDF + text) for a date range

| Argument | Meaning |
|---|---|
| `--from FROM_` |  |
| `--to TO` |  |
| `--recheck` | ask again for days scanned.txt marks as done (repairs days marked before a release appeared) |

## `algod constituents-snapshot`

save today's NSE constituent list for an index (e.g. nifty500)

| Argument | Meaning |
|---|---|
| `<index>` | NSE list slug: nifty50, nifty100, nifty200, nifty500, ... |

## `algod data-audit`

holes inside stored bars, NSE datasets and the option cache (read-only)

| Argument | Meaning |
|---|---|
| `--fix` | queue a repair task per bar hole (worked by data-sync) |
| `--json` | print the whole report as JSON |

## `algod data-catalog`

M32.6: refresh the series catalog (bar_series) from data/<tf>/*.parquet

| Argument | Meaning |
|---|---|
| `--rebuild` | re-read every file, not only changed ones |

## `algod data-freeze-legacy`

M32.4: copy curated daily/5m bars to data/raw/legacy (generation 0, sha256-verified)

| Argument | Meaning |
|---|---|
| `--timeframes TIMEFRAMES` |  (default ['daily', '5m']) |

## `algod data-health`

freshness of every dataset; exit 1 when one is red

| Argument | Meaning |
|---|---|
| `--alert` | queue (and send) one email per red dataset per day |

## `algod data-reconcile`

Dhan daily closes vs NSE's: NIFTY/BANKNIFTY exactly, an equity sample by tolerance

| Argument | Meaning |
|---|---|
| `--days DAYS` | how many calendar days back to compare (default 30) |
| `--as-of AS_OF` | IST date to treat as today (YYYY-MM-DD) |

## `algod data-report`

coverage and data quality report for stored bars

| Argument | Meaning |
|---|---|
| `--timeframe TIMEFRAME` |  (default daily) |
| `--symbols SYMBOLS` |  |
| `--as-of AS_OF` | YYYY-MM-DD to judge freshness against (default: today, IST) |

## `algod data-runs`

the last data command runs (the data_runs ledger)

| Argument | Meaning |
|---|---|
| `<name>` | only this command |
| `--limit LIMIT` |  (default 20) |
| `--json` |  |

## `algod data-status`

every dataset's freshness and quality in one report; exit 1 when one is red

| Argument | Meaning |
|---|---|
| `--section SECTION` | only these sections (each is computed in full) |
| `--json` | print the whole report as JSON |

## `algod data-sync`

M32.18: one data-sync pass (plan + fetch); a no-op while a server runs the sync

| Argument | Meaning |
|---|---|
| `--once` | plan, work the queue until empty or a stop, then exit |
| `--dry-run` | print the plan; fetch nothing |
| `--backfill-cap BACKFILL_CAP` | this run only: new full-history series it may start (default: the data_sync setting) |
| `--timeframes TIMEFRAMES` | this run only: e.g. daily,5m (default: the data_sync setting) |
| `--workers WORKERS` | Dhan requests in flight at once (1..4; every worker shares the account's budget lanes; ADR 0013) (default 1) |

## `algod data-verify`

re-hash raw NSE and Dhan files against their ledger; exit 1 on a mismatch

## `algod db-init`

initialize/migrate SQLite WAL database

## `algod dhan-ids`

print SYMBOL:SECURITY_ID pairs for an index's latest constituent list

| Argument | Meaning |
|---|---|
| `<index>` | constituent slug, e.g. nifty500 |

## `algod dhan-probe`

M32.0: measure Dhan feed/bar facts on a trading day -> data/reports/dhan-probe-<date>.json

| Argument | Meaning |
|---|---|
| `<step> {session,eod}` | session: during market hours (V1-V3, V5-V7); eod: at 15:35, 16:00, 16:30, 18:00 and next 08:30 (V4) |
| `--universe UNIVERSE` |  (default nifty500-pit) |
| `--instruments INSTRUMENTS` | instruments to subscribe on the WebSocket (indices first) (default 510) |
| `--seconds SECONDS` | how long to listen to the WebSocket (default 120.0) |
| `--polls POLLS` | intraday-API polls one minute apart (V3) (default 2) |
| `--max-requests MAX_REQUESTS` | REST request cap for this run (default 300) |
| `--force` | run the session step outside market hours |

## `algod eod-report`

run EOD summary report, backup, log rotation, and optional outbox flush

| Argument | Meaning |
|---|---|
| `--flush-alerts` | deliver pending SMTP alerts in SQLite outbox |

## `algod fetch-history`

fetch daily or intraday bars into the parquet store

| Argument | Meaning |
|---|---|
| `--symbols SYMBOLS` | symbol labels to store data under |
| `--security-id SECURITY_ID` | Dhan securityId |
| `--segment SEGMENT` | NSE_EQ \| NSE_FNO \| IDX_I (default NSE_EQ) |
| `--instrument INSTRUMENT` | EQUITY \| FUTIDX \| OPTIDX \| FUTSTK \| OPTSTK (default EQUITY) |
| `--from FROM_` |  (default 2022-01-01) |
| `--to TO` |  |
| `--timeframe TIMEFRAME` | daily \| 1m \| 5m \| 15m \| 25m \| 60m (default daily) |
| `--refetch` | request the window again even when the store holds it |

## `algod fno-backfill`

bulk-fetch 1-min index option series into data/fno (resumable, capped per day)

| Argument | Meaning |
|---|---|
| `--underlying UNDERLYING` | NIFTY or BANKNIFTY |
| `--from FROM_` |  (default 2021-12-01) |
| `--to TO` | default: the last completed session |
| `--offsets OFFSETS` | strike offsets each side of ATM (Dhan: up to 10 for near expiry) (default 10) |
| `--interval INTERVAL` | bar minutes (default 1) |
| `--max-requests MAX_REQUESTS` | requests per IST day, shared by every run that day (default 83000) |
| `--retry-missing` | ask again for series Dhan answered empty before |
| `--rate RATE` | data requests per second (default Dhan's 5 less 10%%); e.g. 2.5 while the dashboard runs in market hours |
| `--dry-run` | count the requests still needed; fetch nothing |

## `algod fno-coverage`

option cache coverage per session and per grid-point probe

| Argument | Meaning |
|---|---|
| `--underlying UNDERLYING` |  |
| `--from FROM_` |  (default 2021-12-01) |
| `--to TO` | default: the last completed session |
| `--offsets OFFSETS` |  (default 10) |
| `--interval INTERVAL` |  (default 1) |
| `--probes PROBES` | probe JSON (default: strategies/_shared/coverage_probes.json) |

## `algod fno-expiry-check`

NSE settlement vs official close; Dhan expiry-day option bars

| Argument | Meaning |
|---|---|
| `--underlying UNDERLYING` |  (default NIFTY) |
| `--from FROM_` |  |
| `--to TO` |  |
| `--dhan` | also check Dhan's expired-option bars in the cache (no request; gaps: fno-backfill) |
| `--strikes STRIKES` | strike offsets each side of ATM (default 2) |
| `--interval INTERVAL` | bar minutes (default 1) |
| `--full` | list every expiry, not just those with findings |

## `algod fo-reference-check`

check expiry rules and lot sizes against NSE's F&O bhavcopies

| Argument | Meaning |
|---|---|
| `--underlying UNDERLYING` |  (default ['NIFTY', 'BANKNIFTY']) |
| `--from FROM_` |  |
| `--to TO` |  |
| `--expiry-days` | also check each expiry day (its file must be stored) |

## `algod fut-continuous`

continuous near-month index future from NSE F&O bhavcopies + gap check

| Argument | Meaning |
|---|---|
| `--underlying UNDERLYING` |  (default NIFTY) |
| `--from FROM_` |  (default 2011-01-01) |
| `--to TO` |  |
| `--roll-days ROLL_DAYS` | roll this many sessions before expiry, at the close (default 3) |

## `algod generate-launchd`

generate macOS LaunchAgents + caffeinate plists

| Argument | Meaning |
|---|---|
| `--out-dir OUT_DIR` | target directory (default ~/Library/LaunchAgents; launchers in ~/Library/Application Support/algo-dashboard/bin, or <out-dir>/bin) |

## `algod index-close-check`

compare Dhan's daily index close with NSE's official close

| Argument | Meaning |
|---|---|
| `--symbol SYMBOL` | stored daily bar series (Dhan) (default NIFTY) |
| `--index INDEX` | the index's names in the NSE index_close archive, old names included (default ['Nifty 50', 'CNX Nifty', 'S&P CNX Nifty']) |
| `--from FROM_` |  |
| `--to TO` |  |

## `algod instruments`

refresh the instrument master

| Argument | Meaning |
|---|---|
| `--segment SEGMENT` |  (default NSE_FNO) |

## `algod library`

the strategy library and §6.2 gate batches (M29)

## `algod library holdout`

the one §6.3 hold-out run of a strategy that passed §6.2 (M31.2)

| Argument | Meaning |
|---|---|
| `<strategy>` |  |
| `--underlying UNDERLYING` | for a spec over several underlyings (each has its own run) |
| `--confirm` | run it (without: show what would run) |
| `--research-dir RESEARCH_DIR` |  (default docs/research) |

## `algod library import-reports`

once: add gate_runs rows for §6.2 verdicts gated by the CLI before M30

| Argument | Meaning |
|---|---|
| `--dry-run` | list what would be imported; write nothing |
| `--research-dir RESEARCH_DIR` |  (default docs/research) |

## `algod library list`

every strategy plugin, its prereg, gate status and stage

| Argument | Meaning |
|---|---|
| `--research-dir RESEARCH_DIR` |  (default docs/research) |

## `algod library run`

gate strategies as one batch, one run at a time, in the foreground

| Argument | Meaning |
|---|---|
| `<strategies>` | strategy ids (each needs an approved prereg in registry.json) |
| `--all-approved` | every strategy bound in registry.json |
| `--resume BATCH_ID` | continue a cancelled/interrupted batch |
| `--estimate` | print the engine runs, time and data gaps per run; run nothing |
| `--workers WORKERS` | processes per gate; default half the CPU cores |
| `--research-dir RESEARCH_DIR` |  (default docs/research) |

## `algod library show`

one gate run: verdict, checks, report path

| Argument | Meaning |
|---|---|
| `<run_id>` |  |
| `--research-dir RESEARCH_DIR` |  (default docs/research) |

## `algod margin-sample`

F&O margin rates from Dhan's margin calculator -> dated snapshot (trading day)

| Argument | Meaning |
|---|---|
| `--underlying UNDERLYING` |  (default ['NIFTY', 'BANKNIFTY']) |
| `--wings WINGS` | hedge wing widths in strike steps (default [2, 3, 4, 6, 8]) |
| `--deltas DELTAS` | \|delta\| of condor / put-spread shorts (default [0.15, 0.2, 0.25]) |
| `--force` | sample even outside market hours |

## `algod margins-import`

Dhan's margin sheet: leverage + surveillance lists, dated snapshot + diff

| Argument | Meaning |
|---|---|
| `--sheet-id SHEET_ID` | default: Settings > Margins > sheet_id |

## `algod new-strategy`

generate a strategy plugin (params model, hypothesis block, golden-fixture test)

| Argument | Meaning |
|---|---|
| `<name>` | strategy id, e.g. vwap-fade (lowercase, hyphens) |
| `--kind KIND` |  (default blank) |
| `--root ROOT` | repository root to write into (default: this checkout) |
| `--dry-run` | list the files without writing them |

## `algod nightly`

nightly data job: NSE files + Dhan daily/5-min bars; records data/logs/nightly-status.json

| Argument | Meaning |
|---|---|
| `--only ONLY` | comma-separated steps, e.g. nse-fetch,data-sync (recorded to data/logs/nightly-partial-status.json) |

## `algod nse-fetch`

fetch NSE public archive files for a date range (1 request/s)

| Argument | Meaning |
|---|---|
| `<datasets> {bhavcopy,bhavcopy_legacy,delivery_mto,fo_ban,fo_bhavcopy,fo_bhavcopy_legacy,index_close,participant_oi}` |  |
| `--from FROM_` |  |
| `--days DAYS` | instead of --from: the last N days through tomorrow |
| `--to TO` |  |
| `--force` | re-fetch dates already stored (and weekend dates) |
| `--recheck-missing` | ask again for weekdays recorded as holidays from a 404 (if the calendar was wrong) |
| `--since-last-ok` | instead of --from/--days: per dataset, from its last stored day (at least 7 days back) through tomorrow |
| `--max-days MAX_DAYS` | with --since-last-ok: never reach back further than this (default 60) |
| `--as-of AS_OF` | with --days: count the window back from this YYYY-MM-DD (default: today, IST) |

## `algod nse-holidays`

weekdays the NSE bhavcopy archive proves were holidays

| Argument | Meaning |
|---|---|
| `--from FROM_` |  |
| `--to TO` |  |

## `algod nse-layout`

parsed NSE files, one per trading day: status | migrate | finalize | compact (ADR 0013)

| Argument | Meaning |
|---|---|
| `<action> {status,migrate,finalize,compact}` |  |
| `--dataset DATASET` | only these datasets (default: every one with parsed files) |
| `--year YEAR` | only these years |

## `algod nse-prices`

build past members' daily bars from NSE; repair Dhan daily series

| Argument | Meaning |
|---|---|
| `--universe UNIVERSE` | point-in-time universe whose members need bars (default nifty500-pit) |
| `--full` | recheck every symbol, not only those whose NSE rows or stored series changed |

## `algod nse-report`

quality report for one NSE archive dataset

| Argument | Meaning |
|---|---|
| `<dataset> {bhavcopy,bhavcopy_legacy,delivery_mto,fo_ban,fo_bhavcopy,fo_bhavcopy_legacy,index_close,participant_oi}` |  |
| `--from FROM_` |  |
| `--to TO` |  |

## `algod option-spreads`

sample index-option bid-ask spreads from Dhan's chain (market hours)

| Argument | Meaning |
|---|---|
| `--underlying UNDERLYING` |  (default ['NIFTY', 'BANKNIFTY']) |
| `--samples SAMPLES` | chain snapshots per underlying (default 20) |
| `--interval INTERVAL` | seconds between snapshots (default 60.0) |
| `--strikes STRIKES` | strike steps each side of ATM (default 5) |
| `--force` | sample even outside market hours |

## `algod preflight`

verify Dhan token, static IP, kill-switch, and live readiness

| Argument | Meaning |
|---|---|
| `--skip-ip-check` | skip egress IP vs registered IP comparison |

## `algod report`

print the daily/weekly report, or --send it as an HTML email

| Argument | Meaning |
|---|---|
| `--period PERIOD` |  (default daily) |
| `--date DATE` | YYYY-MM-DD (default today IST) |
| `--send` | queue as an HTML email through the SMTP outbox |
| `--flush` | with --send: deliver the outbox immediately |

## `algod signal-accept`

add a signal to the register from its passing research report

| Argument | Meaning |
|---|---|
| `<report>` | report written by signal-test (docs/research/reports/...) |
| `--research-dir RESEARCH_DIR` | folder holding signals.md (default docs/research) |

## `algod signal-test`

test a registered signal; every run is recorded in the research ledger

| Argument | Meaning |
|---|---|
| `<signal>` | registered signal id (see strategies/_shared/signals) |
| `--prereg PREREG` | pre-registration id (docs/research/prereg/<id>.md) |
| `--universe UNIVERSE` | point-in-time universe name, e.g. nifty500-pit |
| `--from FROM_` |  |
| `--to TO` |  |
| `--holdout-start HOLDOUT_START` | first locked date (default: the last 12 months) |
| `--final` | the one final run on the hold-out (refused if done) |
| `--what-changed WHAT_CHANGED` | ledger note: what differs from the previous run (default ) |
| `--research-dir RESEARCH_DIR` | ledger, register and reports folder (default docs/research) |

## `algod strategy-test`

requirements §6.2 for a strategy; every grid point lands in the ledger

| Argument | Meaning |
|---|---|
| `<strategy>` | registered strategy id (from the prereg's gate-spec when it has one) |
| `--prereg PREREG` | pre-registration id (docs/research/prereg/<id>.md must exist); with a ```gate-spec block it defines the run and the flags below marked [spec] must be left out |
| `--universe UNIVERSE` | [spec] point-in-time universe name, e.g. nifty500-pit |
| `--from FROM_` | [spec] |
| `--to TO` | [spec] last research date (before --holdout-start) |
| `--holdout-start HOLDOUT_START` | [spec] first locked date |
| `--grid GRID` | [spec] JSON: parameter -> list of values, e.g. '{"n_names": [8, 10, 12]}' |
| `--params PARAMS` | [spec] JSON: fixed parameters (not searched); default {} |
| `--capital CAPITAL` | rupees (prose-only preregs only); default: the sleeve's capital in Settings |
| `--benchmark BENCHMARK` | [spec] default NIFTY |
| `--slippage-bps SLIPPAGE_BPS` | [spec] default 5 |
| `--folds FOLDS` | [spec] default 5 |
| `--train-ratio TRAIN_RATIO` | [spec] default 0.7 |
| `--purge-bars PURGE_BARS` | [spec] default 21 |
| `--prior-trials PRIOR_TRIALS` | trials outside this prereg's ledger rows (e.g. signal stage) |
| `--dd-limit DD_LIMIT` | max drawdown %% of capital; default ⅔ of the sleeve stop in Settings |
| `--sleeve-stop SLEEVE_STOP` | sleeve stop %% for the stress replay (QS-RISK-06); default the sleeve stop in Settings |
| `--min-bets MIN_BETS` | [spec] default 200 |
| `--bet-days BET_DAYS` | [spec] trading days per position-period; default 21 |
| `--underlying UNDERLYING` | F&O spec over several underlyings: the one this gate run covers (each is its own run) |
| `--workers WORKERS` |  (default 4) |
| `--what-changed WHAT_CHANGED` | ledger note (default ) |
| `--research-dir RESEARCH_DIR` |  (default docs/research) |

## `algod universe-lock`

mark a stored universe read-only: the dashboard API can no longer replace or delete it

| Argument | Meaning |
|---|---|
| `<name>` |  |
| `--generated-by GENERATED_BY` | provenance note shown in the UI (default algod universe-lock (marked read-only by the owner)) |
