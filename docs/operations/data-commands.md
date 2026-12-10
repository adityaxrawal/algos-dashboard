# Data commands — complete reference

> Every command's arguments: [data-commands-reference.md](data-commands-reference.md), generated from the parser (`python backend/scripts/gen_command_docs.py`; a test fails when it is stale).

Every command in the repo that fetches, stores, checks or reports on market data. Built from `Makefile`,
`backend/src/algo_dashboard/cli/` (`algod`), `backend/scripts/`, and `ops/nightly.py` / `ops/launchd.py`.
Run from the repository root. `make algod ARGS="<subcommand> ..."` runs any `algod` command without activating the venv.

Needs: Dhan credentials in `.env` for anything marked **Dhan**; NSE / NSE Indices files are public (**NSE**).
All fetch commands are safe to re-run (stored days are skipped, failed days retried).

---

## 1. `make` targets (market data)

| Command | What it runs | Source | ~Time |
|---|---|---|---|
| `make data-help` | Prints the data commands | – | instant |
| `make data-update` | `algod nightly` (P3-5: the one step list in `ops/nightly.py` — instruments, `nse-fetch --since-last-ok`, `data-sync --once`, `nse-prices`, `constituents-scan`, `margins-import`, `backup --data`, read-only `data-reconcile` and `data-audit`; writes `data/logs/nightly-status.json`). For part of it: `algod nightly --only nse-fetch,data-sync` (recorded to `nightly-partial-status.json`) | NSE + Dhan | ~10 min |
| `make data-nse` | `nse-fetch` for index_close (2012-06-01→), participant_oi (2012-01-01→), bhavcopy (2019-10-01→), delivery_mto (2002→), fo_ban (2008→tomorrow), bhavcopy_legacy (1995→2024-07-05), fo_bhavcopy_legacy (2011→2024-07-05), fo_bhavcopy (2024-07-08→); then `fut-continuous --underlying NIFTY` | NSE | ~10 h |
| `make data-dhan [BACKFILL_CAP=1100]` | `instruments --segment NSE_EQ` → `data-sync --once --backfill-cap 1100 --timeframes daily,5m` (P3-4: every data-sync target — the live universe's members, the indices, deployed instruments — daily from 2000 and 5m for 5 years; at most 1,100 new full-history series this run, D-13) → `nse-prices`. A rerun continues from the queue and sends nothing for what is stored | Dhan | ~1 h first run |
| `make data-releases` | `constituents-scan --from 2005-01-01 --to <today>` | NSE Indices | ~6 h |
| `make data-universe` | `instruments --segment NSE_EQ` → `constituents-snapshot nifty500` → `dhan-ids nifty500` → `constituents-extract nifty500 --names "Nifty 500" "CNX 500" "S&P CNX 500"` → `constituents-check nifty500` → (if `corrections.csv` exists) `constituents-apply nifty500` + `constituents-check nifty500 --file changes.csv` → same for `nifty50` → `constituents-build nifty50 --from 2011-03-01` | NSE + Dhan | ~1 min |
| `make data-check` | `nse-report <dataset> --from 1995-01-01 --to <today>` for all 8 datasets → `nse-holidays --from 2001-01-01` → `index-close-check` for NIFTY and BANKNIFTY. Writes `data/reports/data-check-<date>.txt` | local | ~2 min |
| `make data-fno` | `nse-fetch fo_bhavcopy_legacy` (2021-12-01→2024-07-05) and `fo_bhavcopy` (2024-07-08→) → `fo-reference-check --underlying NIFTY BANKNIFTY --from 2021-12-01 --expiry-days` (read-only since P3-6) → `fno-expiry-check` (NIFTY, BANKNIFTY) → `fno-coverage` (NIFTY, BANKNIFTY) | NSE | ~10 min (first run longer: every day's file) |
| `make data-fno-backfill UL=NIFTY [RATE=2.5]` | `fno-backfill --underlying $UL --dry-run`, then the real run (1-min options, ATM±10, CE+PE). Re-run to resume | Dhan | ~5 h/run |
| `make data-bars-backfill [UNIVERSE=nifty500-pit] [TF=5m]` | `bars-backfill --universe $UNIVERSE --timeframe $TF --dry-run`, then the real run | Dhan | ~1–3 h |
| `make data-everything` | `data-nse` → `data-dhan` → `data-releases` → `data-check` | all | ~18 h |

Logs: `data/logs/<target>-<date>.log`. Reports: `data/reports/`.

Not duplicates (fix plan P3-8, audit O9): `instruments` → `constituents-snapshot` → `dhan-ids` → `make data-universe`
is a chain — each step needs the one before. `make data-universe` and `make data-dhan` both start with `instruments`;
running it twice is cheap (one request) and keeps the Dhan ids current.

### Database targets (data storage)

| Command | What it does |
|---|---|
| `make db-init` | Create / migrate `data/algo.db` (`algod db-init`) |
| `make db-status` | DB size, schema version, table count, NSE download progress by dataset/status (`sqlite3` queries on `nse_ingests`) |
| `make db-shell` | SQL prompt on `data/algo.db` |
| `make db-backup` | `algod backup --restore-check` (an alias kept on purpose: P3-8, audit O8) |

---

## 2. `algod` data subcommands

### 2.1 Dhan price data (**Dhan**)

| Command | Purpose | Key flags |
|---|---|---|
| `algod fetch-history` | Daily or intraday bars, through the data-sync queue (P3-2): one manual `sync_tasks` window per symbol, worked by the sync worker (raw → curate → catalog). Starts at the last stored session; a window already stored sends no request | `--symbols SYM:ID ...` (or `--security-id` for a single symbol), `--segment NSE_EQ\|NSE_FNO\|IDX_I`, `--instrument EQUITY\|FUTIDX\|OPTIDX\|FUTSTK\|OPTSTK\|INDEX`, `--from` (default 2022-01-01), `--to`, `--timeframe daily\|1m\|5m\|15m\|25m\|60m`, `--refetch` (ask again for the whole window; also the way to reach bars before the first stored one). |
| `algod instruments` | Refresh the Dhan instrument master | `--segment` (default NSE_FNO) |
| `algod bars-backfill` | Bulk, resumable intraday backfill for a point-in-time universe, through the data-sync queue (P3-3: one task per 90-day request; tail and missing head) | `--universe` (required), `--timeframe`, `--from`, `--to`, `--workers 3`, `--rate 2.5`, `--max-requests 83000`, `--dry-run` |
| `algod fno-backfill` | Bulk 1-min index-option series into `data/fno` (resumable, daily request cap) | `--underlying` (required), `--from 2021-12-01`, `--to`, `--offsets 10`, `--interval 1`, `--max-requests 83000`, `--retry-missing`, `--rate`, `--dry-run` |
| `algod data-sync` | One data-sync pass: plan missing official bars and fetch them. No-op while a server leads the sync. Exit 0 done / 1 failed / 2 token / 3 busy / 4 budget | `--once`, `--dry-run`, `--backfill-cap N` and `--timeframes daily,5m` (this run only, never stored; P3-4), `--workers 1..4` (P8-3: Dhan requests in flight, sharing the budget lanes; the report gives `seconds` and `tasks_per_minute`; see ADR 0013 for the benchmark) |
| `algod data-catalog` | Refresh the series catalog (`bar_series`) from `data/<tf>/*.parquet` | `--rebuild` |
| `algod data-freeze-legacy` | Once: copy curated daily/5m bars to `data/raw/legacy` (sha256-verified) | `--timeframes daily 5m` |
| `algod dhan-probe {session\|eod}` | Measure Dhan feed / bar facts on a trading day → `data/reports/dhan-probe-<date>.json` | `--universe`, `--instruments 510`, `--seconds 120`, `--polls 2`, `--max-requests 300`, `--force` |
| `algod option-spreads` | Sample index-option bid-ask spreads from Dhan's chain (market hours) | `--underlying`, `--samples 20`, `--interval 60`, `--strikes 5`, `--force` |
| `algod margins-import` | Dhan margin sheet: leverage + surveillance lists, dated snapshot + diff | `--sheet-id` |
| `algod margin-sample` | F&O margin rates from Dhan's margin calculator → dated snapshot (trading day) | `--underlying`, `--wings 2 3 4 6 8`, `--deltas 0.15 0.20 0.25`, `--force` |

### 2.2 NSE archive data (**NSE**)

| Command | Purpose | Key flags |
|---|---|---|
| `algod nse-fetch <datasets...>` | Download NSE public archive files (1 request/s) | datasets: `bhavcopy`, `bhavcopy_legacy`, `delivery_mto`, `fo_ban`, `participant_oi`, `index_close`, `fo_bhavcopy_legacy`, `fo_bhavcopy`; `--from`, `--to` (default today, IST), `--days N` (with `--as-of YYYY-MM-DD` to replay another day), `--since-last-ok [--max-days 60]` (per dataset from its last stored day), `--force`, `--recheck-missing` (ask again for weekdays recorded as holidays) |
| `algod nse-layout <status\|migrate\|finalize\|compact>` | Fix plan P8-4 (ADR 0013): the parsed NSE files are one per trading day (`parsed/<year>/<date>.parquet`); the older year files stay readable. `migrate` copies and compares every day, `finalize` moves a verified older file to `parsed_legacy/` (never deletes), `compact` merges a year's day files. Exit 1 on a mismatch or a refused year | `--dataset ...`, `--year ...` |
| `algod nse-prices` | Build past members' daily bars from NSE bhavcopy; repair breaks in Dhan's daily series. Fix plan P8-5: skips symbols whose NSE rows and stored daily file are unchanged since their last pass (`data/state/nse_prices.json`); the nightly passes `--full` on Fridays | `--universe nifty500-pit`, `--full` |
| `algod fut-continuous` | Continuous near-month index future from F&O bhavcopies + gap check | `--underlying NIFTY`, `--from 2011-01-01`, `--to`, `--roll-days 3` |
| `algod constituents-snapshot <index>` | Save today's NSE constituent list (`nifty50`, `nifty100`, `nifty200`, `nifty500`, ...) | – |
| `algod constituents-scan` | Download NSE Indices press releases (PDF + text). A day with no release is recorded as done only once it is 7 days old, so late releases are still picked up | `--from` (required), `--to`, `--recheck` (ignore `scanned.txt` for the range) |
| `algod constituents-extract <index>` | Draft an index change log from stored press releases | `--names ...` (required) |
| `algod constituents-apply <index>` | Write `changes.csv` from `changes_draft.csv` + `corrections.csv` | – |
| `algod constituents-check <index>` | Replay a change log back from the latest snapshot; list conflicts | `--file changes_draft.csv` |
| `algod constituents-build <index>` | Rebuild a point-in-time universe from snapshots + change log | `--from` (required), `--to`, `--name` |
| `algod universe-lock <name>` | Mark a stored universe read-only | `--generated-by` |
| `algod dhan-ids <index>` | Print `SYMBOL:SECURITY_ID` pairs for an index's latest constituent list | – |

### 2.3 Data checks and reports (read local data)

| Command | Purpose | Key flags |
|---|---|---|
| `algod data-report` | Coverage and quality report for stored bars (JSON) | `--timeframe daily`, `--symbols ...`, `--as-of YYYY-MM-DD` |
| `algod data-health` | Freshness of every dataset; exit 1 if any is red | `--alert` (email per red dataset per day) |
| `algod data-audit` | Holes (fix plan P4): missing sessions strictly inside each stored Dhan bar series, inside each NSE archive dataset's stored span (never fetched or an error; final 404s listed as missing at source), and option-cache series never fetched (NIFTY, BANKNIFTY since 2021-12-01). Prints the fill command per dataset, saves `data/reports/data-audit-<date>.json`, and ends with a one-line totals JSON. Exit 0 when it ran, holes or not. Needs the series catalog: `algod data-catalog --rebuild` once | `--fix` (queue one repair task per bar hole; `algod data-sync --once` or the nightly works them), `--json` (the whole report) |
| `algod data-reconcile` | Fix plan P6-3: Dhan daily closes vs NSE's official ones over the last 30 days: NIFTY and BANKNIFTY index closes exactly (options settle on them) and a sample of 25 equities against the bhavcopy `EQ` close within 1%. Read-only; writes `data/reports/reconcile-<date>.json`; exit 0 when it ran. `data-health` shows a `reconciliation` row: red on an index mismatch, amber on an equity mismatch or a stale report. A nightly step before `data-audit` | `--days 30`, `--as-of` |
| `algod data-runs [name]` | Fix plan P5-3: the last runs of the data commands from the `data_runs` ledger (migration 34): command, args hash, start/end, exit code and the uniform summary (`requests`, `written`, `skipped`, `failed`, `holes`). `main` writes a row for every fetcher, `nightly` and `data-audit`; a ledger error never changes the command | `--limit 20`, `--json` |
| `algod data-verify` | Fix plan P6-2: re-hashes every raw NSE file against `nse_ingests` and every raw Dhan bar file against its manifest; lists changed and missing files, ends with a totals JSON, exit 1 on any. Raw Dhan manifest lines also carry `data_run` (the `data_runs` id of the CLI command that fetched them; absent for the server's sync) | – |
| `algod data-status` | Fix plan P4-3: `data-health`, `data-report`, `nse-report` and `fno-coverage` in one report, by section (bars, nse, fno, press, margins, reference, nightly); each section is computed in full; exit 1 when a monitored dataset is red. The older commands stay. `make data-check` runs it | `--section ...`, `--json` |
| `algod nse-report <dataset>` | Quality report for one NSE dataset | `--from` (required), `--to` |
| `algod nse-holidays` | Weekdays the bhavcopy archive proves were holidays | `--from` (required), `--to` |
| `algod index-close-check` | Dhan daily index close vs NSE official close | `--symbol NIFTY`, `--index "Nifty 50" ...`, `--from` (required), `--to` |
| `algod fo-reference-check` | Expiry rules and lot sizes vs the stored NSE F&O bhavcopies (read-only, P3-6: a day not stored fails with the `nse-fetch` command) | `--underlying`, `--from` (required), `--to`, `--expiry-days` |
| `algod fno-expiry-check` | NSE settlement vs official close; optional Dhan expiry-day option bars from the cache (read-only, P3-7: gaps listed, filled by `fno-backfill`) | `--underlying`, `--from` (required), `--to`, `--dhan`, `--strikes 2`, `--interval 1`, `--full` |
| `algod fno-coverage` | Option cache coverage per session and per probe | `--underlying` (required), `--from`, `--to`, `--offsets 10`, `--interval 1`, `--probes` |

### 2.4 Jobs, storage and scheduling

| Command | Purpose |
|---|---|
| `algod nightly` | The nightly data job (see section 3); writes `data/logs/nightly-status.json` and `data/logs/nightly-<date>.log` |
| `algod generate-launchd [--out-dir DIR]` | Write the macOS LaunchAgents/caffeinate plists (nightly data job at 22:00 IST Mon–Fri) |
| `algod db-init` | Initialize / migrate the SQLite database |
| `algod backup [--target DIR] [--retention 30] [--restore-check]` | Back up DB + config/journal; optional restore drill |
| `algod backup --data [--target DIR] [--keep 14] [--restore-check]` | Fix plan P8-2 (ADR 0011): a dated snapshot of `data/` under `<target>/data/data-<UTC stamp>`; unchanged files are hard-linked to the previous snapshot, `manifest.json` has size, mtime and sha256 per file; skips logs, quarantine, `state/`, `algo.db*` (the plain `backup` covers the DB) and lock/tmp files; keeps the newest N; `--restore-check` re-hashes a random sample. A nightly step; `data-health` shows the newest snapshot's age (amber after 3 days) |
| `algod preflight [--skip-ip-check]` | Verify Dhan token, static IP, kill-switch and live readiness |

---

## 3. Scheduled / indirect data commands

**`algod nightly`** runs these steps in order (`ops/nightly.py`):

1. `algod instruments --segment NSE_EQ` and `--segment NSE_FNO` (Dhan ids change on EQ↔BE moves)
2. `algod nse-fetch <NIGHTLY_NSE_DATASETS> --since-last-ok` (per dataset from its last stored day; at least 7, at most 60 days)
3. `algod data-sync --once`
4. `algod nse-prices`
5. `algod constituents-scan --from <60 days ago> --to <today>` (scanned days cost no request)
6. `algod margins-import`

One run at a time; each step has a timeout and one retry (see the runbook, "Nightly job hardening").

**`algod generate-launchd`** installs `com.algod.nightly` (`caffeinate -is algod nightly`, 22:00 Mon–Fri) and `com.algod.morning-check` (`algod data-health --alert`, 08:00 Mon–Fri; red and emailed when last night's run was missed or interrupted, ADR 0009). Load it with:

```
.venv/bin/algod generate-launchd && launchctl load ~/Library/LaunchAgents/com.algod.nightly.plist
```

It also writes `com.algod.scheduler` (`algod eod-report --flush-alerts`, 15:40 Mon–Fri), `com.algod.api` and `com.algod.caffeinate`.

## 4. Wrapper scripts (`backend/scripts/`)

| Script | Equivalent |
|---|---|
| `python backend/scripts/fetch_history.py <args>` | `algod fetch-history <args>` |
| `python backend/scripts/e2e_server.py [port]` | Seeded fake-broker API with throwaway data (used by `make demo` / `make e2e`; no real fetching) |

## 5. Examples

```bash
# a single symbol
algod fetch-history --symbols NIFTY --security-id 13 --segment IDX_I --instrument INDEX --from 2020-01-01
algod fetch-history --symbols TCS:11536 HDFCBANK:1333 --timeframe 5m --from 2021-01-01

# after an index rebalance
make data-universe
algod constituents-apply nifty500
algod constituents-check nifty500 --file changes.csv
algod constituents-build nifty500 --from 2011-03-01

# via make, without activating the venv
make algod ARGS="option-spreads --underlying NIFTY BANKNIFTY"
```

## 6. Out of scope (not data fetching)

`make setup|app|api|ui|demo|verify|lint|test|e2e|doctor|typecheck`, and the `algod` subcommands `signal-test`, `strategy-test`,
`library`, `signal-accept`, `new-strategy`, `report`, `eod-report`. These consume stored data but do not fetch or maintain it.

## Tunables (fix plan P5-5)

The nightly's limits live in `ops/data_settings.py` (`DataCommandSettings`); the defaults are the values the code used
before. Override in `.env` or the environment: `ALGOD_NIGHTLY_STEP_TIMEOUT_S` (1800), `ALGOD_NIGHTLY_NSE_TIMEOUT_S` (7200),
`ALGOD_NIGHTLY_SYNC_TIMEOUT_S` (21600), `ALGOD_NIGHTLY_CATCH_UP_DAYS` (60), `ALGOD_NIGHTLY_RETRY_WAIT_S` (300),
`ALGOD_NIGHTLY_TOKEN_HORIZON_HOURS` (3), `ALGOD_NIGHTLY_NSE_DATASETS` (comma list). A bad value fails the nightly at start.

## Data contracts (fix plan P6-1)

`data/contracts.py` declares per NSE dataset the required columns, the unique key, a plausible row-count range and a
freshness SLA (sessions). The CLI's archive checks every parsed day at ingest: a file that breaks its contract is
written to `data/quarantine/<dataset>/<date>.csv` with a `<date>.reason.txt`, recorded as an `error` for that date
(`contract: ...`, retried next run, listed by `data-audit`), and never overwrites stored data or stops the range. Switch
off with `ALGOD_NSE_CONTRACTS=off` (for example when NSE changes a file's shape and you have checked the quarantine).
