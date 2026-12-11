# Data commands

How to fetch, store, check and back up market data. Run everything from the repository root; `make algod ARGS="<command> ..."`
runs any `algod` command without activating the venv.

- Every flag of every command: [data-commands-reference.md](data-commands-reference.md) (generated from the parser; a test fails when it is stale).
- The complete flow as an interactive diagram: [data-commands-flow.html](data-commands-flow.html) (Archify; open in a browser).
- Decisions behind the design: ADRs 0009–0013 in `docs/architecture/decisions/`.

Sources: **Dhan** needs the credentials in `.env`; **NSE** archives and NSE Indices files are public. Every fetch command is safe to
run again: stored days are skipped and failed days are retried.

---

## 0. What runs by itself

Everything below runs on this Mac through **macOS launchd** (user LaunchAgents in `~/Library/LaunchAgents/`, no cron, no server).
Times are IST, Monday to Friday (NSE holidays are not skipped by launchd; the commands themselves handle a day with no data).

| Time | Job (Login Items name) | launchd label | Runs | Purpose |
|---|---|---|---|---|
| 08:00 | `algod-morning-check` | `com.algod.morning-check` | `algod data-health --alert` | Emails when last night's run was missed or interrupted, or a dataset is red |
| 08:45 | `algod-keep-awake` | `com.algod.caffeinate` | `caffeinate -dimsu -t 25200` | Keeps the Mac awake until 15:45 for paper/live trading and live capture |
| 15:40 | `algod-eod-report` | `com.algod.scheduler` | `algod eod-report --flush-alerts` | End-of-day report and sends queued alert emails |
| 22:00 | `algod-nightly` | `com.algod.nightly` | `algod nightly` (12 steps, section 5) | Fetches and checks all data, backs up `data/` (about 10 min when caught up) |
| always on | `algod-server` | `com.algod.api` | `uvicorn algo_dashboard.api:app` on 127.0.0.1:8000 | Dashboard backend; restarted by launchd if it stops |

**How it is deployed.** `algod generate-launchd` writes five launcher scripts to `~/Library/Application Support/algo-dashboard/bin/`
(named after the job, which is what Login Items shows) and five plists to `~/Library/LaunchAgents/`. Each plist runs one launcher
with the repo as working directory and logs to `~/Library/Logs/algo-dashboard/<job>.{out,err}.log`. The launchers call the
repo's `.venv`. Install and reload steps are in section 5.

**Limits.** The Mac must be on and logged in. If the Mac is asleep at 22:00, launchd runs the job when it wakes (that can be next morning); if it is powered off, the run is
skipped. The 08:00 check reports a skipped night as `missed`. The optional wake-up (`sudo pmset repeat wakeorpoweron MTWRF 21:55:00`)
is **not set** at the moment (`pmset -g sched` is empty). Everything else (backfills, `nse-layout`, `fno-backfill`, probes) is manual.

---

## 1. Which command do I want?

Every command below can also be started from the dashboard: **F6 → COMMANDS** (section 9).

| I want to… | Run |
|---|---|
| Top up everything after market close | `make data-update` (the same steps as the nightly job) |
| See whether the data is healthy | `algod data-status` (one report) or `algod data-health` (freshness only) |
| Find holes in what is stored | `algod data-audit` |
| Know what the last runs did | `algod data-runs` |
| Load NSE history from scratch | `make data-nse` (about 10 h, resumes where it stopped) |
| Load Dhan prices from scratch | `make data-dhan` (about 1 h per run, capped at 1100 requests per day) |
| Add one symbol by hand | `algod fetch-history --symbols TCS:11536 --from 2020-01-01` |
| Refresh the NIFTY 500 universe after a rebalance | `make data-universe`, then `algod constituents-apply nifty500` |
| Take a snapshot of `data/` | `algod backup --data --restore-check` |
| Check raw files were not altered | `algod data-verify` |

---

## 2. `make` targets

| Target | What it does | Source | Time |
|---|---|---|---|
| `make data-help` | List the data targets | – | instant |
| `make data-update` | `algod nightly`: instruments, NSE files since last stored day, `data-sync --once`, `nse-prices`, press-release scan, margins, `backup --data`, `data-reconcile`, `data-audit` | all | ~10 min |
| `make data-nse` | `nse-fetch` for all eight NSE datasets, full history | NSE | ~10 h |
| `make data-dhan [BACKFILL_CAP=1100]` | `instruments`, then `data-sync --once --timeframes daily,5m` for the live universe, indices and deployed instruments | Dhan | ~1 h |
| `make data-releases` | `constituents-scan` for NSE Indices press releases since 2005 | NSE Indices | ~6 h |
| `make data-universe` | Refresh the NIFTY 500 list and Dhan ids, redraft the change log, check it | NSE, Dhan | ~1 min |
| `make data-check` | `algod data-status` (every dataset), holiday check, index-close checks for NIFTY and BANKNIFTY, continuous-future gap check, NIFTY 50 change-log check; writes `data/reports/data-check-<date>.txt` | local | ~2 min |
| `make data-fno` | F&O bhavcopies, expiry rules, lot sizes, settlement checks | NSE | ~10 min |
| `make data-fno-backfill UL=NIFTY [RATE=2.5]` | Dry run, then 1-minute index options (ATM ±10, CE and PE). Run again to resume | Dhan | ~5 h per run |
| `make data-bars-backfill [UNIVERSE=nifty500-pit] [TF=5m]` | Dry run, then intraday bars for a point-in-time universe | Dhan | 1–3 h |
| `make data-everything` | `data-nse`, `data-dhan`, `data-releases`, `data-check` in turn | all | ~18 h |
| `make db-init`, `db-status`, `db-shell`, `db-backup` | Create or migrate `data/algo.db`; size and ingest progress; SQL prompt; `algod backup --restore-check` | local | instant |

Logs are in `data/logs/<target>-<date>.log`, reports in `data/reports/`.

---

## 3. `algod` commands

### 3.1 Dhan prices (Dhan)

| Command | Purpose | Automated |
|---|---|---|
| `algod instruments` | Refresh the Dhan instrument master (ids change when a stock moves between EQ and BE) | Nightly 22:00 (step 1–2) |
| `algod data-sync` | The main fetcher. Plans what is missing for the configured universe and fetches it through a resumable queue. `--once`, `--dry-run`, `--backfill-cap`, `--timeframes`, `--workers 1..4` | Nightly 22:00 (step 4, `--once`) |
| `algod fetch-history` | Bars for symbols you name, queued as manual tasks on the same worker | – |
| `algod bars-backfill` | Intraday bars for a point-in-time universe, one task per 90-day request | – |
| `algod fno-backfill` | 1-minute index-option series into `data/fno`, with a daily request cap and `--dry-run` | – |
| `algod data-catalog` | Rebuild the series catalog (`bar_series`) from the stored files | – |
| `algod data-freeze-legacy` | Once: copy curated bars to `data/raw/legacy`, checksum-verified | – |
| `algod dhan-probe` | Measure feed and bar facts on a trading day | – |
| `algod option-spreads` | Sample index-option bid-ask spreads (market hours) | – |
| `algod margins-import` | Dhan's margin sheet: leverage and surveillance lists, dated snapshot and diff | Nightly 22:00 (step 9) |
| `algod margin-sample` | F&O margin rates from Dhan's margin calculator (trading day) | – |

### 3.2 NSE archives and universes (NSE)

| Command | Purpose | Automated |
|---|---|---|
| `algod nse-fetch <datasets>` | Download archive files at one request per second. Datasets: `bhavcopy`, `bhavcopy_legacy`, `delivery_mto`, `fo_ban`, `participant_oi`, `index_close`, `fo_bhavcopy_legacy`, `fo_bhavcopy`. `--since-last-ok` resumes from each dataset's last stored day | Nightly 22:00 (step 3, `--since-last-ok`) |
| `algod nse-layout <status\|migrate\|finalize\|compact>` | Parsed NSE files as one file per trading day; moves the older year files over safely (section 6) | – |
| `algod nse-prices` | Build past index members' daily bars from bhavcopy and repair breaks in Dhan's series. Skips unchanged symbols; `--full` rechecks all | Nightly 22:00 (step 5) |
| `algod fut-continuous` | Continuous near-month index future from the F&O bhavcopies | – |
| `algod constituents-snapshot <index>` | Save today's constituent list | – |
| `algod constituents-scan` | Download NSE Indices press releases | Nightly 22:00 (step 6) |
| `algod constituents-extract <index>` | Draft the index change log from press releases | – |
| `algod constituents-apply <index>` | Write `changes.csv` from the draft plus `corrections.csv` | – |
| `algod constituents-check <index>` | Replay the change log back from the latest snapshot and list conflicts | – |
| `algod constituents-build <index>` | Rebuild a point-in-time universe | Nightly 22:00 (steps 7–8, NIFTY 500 and NIFTY 50) |
| `algod universe-lock <name>` | Make a stored universe read-only | – |
| `algod dhan-ids <index>` | Print `SYMBOL:SECURITY_ID` pairs for an index | – |

### 3.3 Checks and reports (read local data only)

| Command | Purpose | Automated |
|---|---|---|
| `algod data-status` | Freshness and quality of every dataset in one report, by section (`bars`, `nse`, `fno`, `press`, `margins`, `reference`, `nightly`). Exit 1 when a monitored dataset is red. `--section`, `--json` | – |
| `algod data-health` | Freshness only; exit 1 when a dataset is red. `--alert` emails once per red dataset per day | Daily 08:00 Mon–Fri (`--alert`) |
| `algod data-audit` | Holes: missing sessions inside stored bar series, inside each NSE dataset's stored span, and option-cache series never fetched | Nightly 22:00 (step 12) |
| `algod data-reconcile` | Dhan closes against NSE's official ones over the last 30 days (NIFTY and BANKNIFTY exactly, 25 equities within 1%) | Nightly 22:00 (step 11) |
| `algod data-verify` | Re-hash raw NSE and Dhan files against their ledgers; exit 1 on any mismatch | – |
| `algod data-runs [name]` | The last runs of the data commands from the `data_runs` ledger | – |
| `algod data-report` | Coverage and quality for stored bars (JSON) | – |
| `algod nse-report <dataset>` | Quality report for one NSE dataset | – |
| `algod nse-holidays` | Weekdays the bhavcopy archive proves were holidays | – |
| `algod index-close-check` | Dhan index close against NSE's official close | – |
| `algod fo-reference-check` | Expiry rules and lot sizes against the stored F&O bhavcopies | – |
| `algod fno-expiry-check` | NSE settlement against official close; Dhan expiry-day option bars | – |
| `algod fno-coverage` | Option cache coverage per session and per probe | – |

### 3.4 Jobs, backup and scheduling

| Command | Purpose | Automated |
|---|---|---|
| `algod nightly` | The nightly job (section 5); writes `data/logs/nightly-status.json` | Daily 22:00 Mon–Fri |
| `algod generate-launchd` | Write the macOS LaunchAgents and print the `pmset` wake line | – |
| `algod backup [--restore-check]` | Back up the database, config and journal | – |
| `algod backup --data [--keep 14]` | Incremental, checksummed snapshot of `data/` (unchanged files are hard-linked) | Nightly 22:00 (step 10) |
| `algod db-init` | Create or migrate the SQLite database | – |
| `algod preflight` | Verify the Dhan token, static IP, kill switch and live readiness | – |

Not data commands: `signal-test`, `strategy-test`, `library`, `signal-accept`, `new-strategy`, `report`, `eod-report`, and the
`make` targets for app, tests and lint.

---

## 4. Exit codes

Every data command uses one table (`exit_codes.py`); the nightly treats any non-zero code as a failed step.

| Code | Meaning | What to do |
|---|---|---|
| 0 | Everything asked for is stored (or already was) | – |
| 1 | Some items failed: network, upstream, rate limit | Run the same command again |
| 2 | Dhan rejected the token | Renew the token, run again |
| 3 | Another bulk fetch holds the lock | Wait for it to finish |
| 4 | The day's Dhan request budget is used up | Rerun after IST midnight, or raise the cap |

---

## 5. The nightly job

`algod nightly` runs these steps in order, Monday to Friday at 22:00 IST (`make data-update` runs the same list by hand). One run at
a time; each step has a timeout and one retry.

| # | Step | Command |
|---|---|---|
| 1–2 | `instruments-eq`, `instruments-fno` | `instruments --segment NSE_EQ` / `NSE_FNO` |
| 3 | `nse-fetch` | `nse-fetch <datasets> --since-last-ok` (at least 7, at most 60 days back) |
| 4 | `data-sync` | `data-sync --once` |
| 5 | `nse-prices` | `nse-prices` (`--full` on Fridays) |
| 6 | `constituents-scan` | `constituents-scan` over the last 60 days |
| 7–8 | `universe-nifty500`, `universe-nifty50` | `constituents-build <index> --from 2011-03-01 --to <today>`: a point-in-time universe ends on its build date, so it is rebuilt each night from the reviewed `changes.csv` (new releases change membership only after review). Data health shows one row per universe |
| 9 | `margins-import` | `margins-import` |
| 10 | `data-backup` | `backup --data` |
| 11 | `data-reconcile` | `data-reconcile` |
| 12 | `data-audit` | `data-audit` |

Install it once:

```bash
.venv/bin/algod generate-launchd && launchctl load ~/Library/LaunchAgents/com.algod.nightly.plist
```

This also installs `com.algod.morning-check` (08:00 IST, `data-health --alert`: emails when last night's run was missed or
interrupted), `com.algod.scheduler`, `com.algod.api` and `com.algod.caffeinate`. To wake a sleeping Mac for the 22:00 run, run
the `sudo pmset repeat wakeorpoweron MTWRF 21:55:00` line that `generate-launchd` prints.

Each agent runs a launcher script in `~/Library/Application Support/algo-dashboard/bin/`, named after its job, so
System Settings → General → Login Items shows what each one is (the launchd labels stay `com.algod.*`):

| Login Items name | launchd label | What it does |
|---|---|---|
| `algod-server` | `com.algod.api` | The dashboard backend on 127.0.0.1:8000, always on (restarted if it stops) |
| `algod-keep-awake` | `com.algod.caffeinate` | Keeps the Mac awake 08:45–15:45 IST on weekdays (paper/live, live capture) |
| `algod-nightly` | `com.algod.nightly` | The nightly data job, 22:00 IST on weekdays |
| `algod-morning-check` | `com.algod.morning-check` | `data-health --alert` at 08:00 IST on weekdays |
| `algod-eod-report` | `com.algod.scheduler` | `eod-report --flush-alerts` at 15:40 IST on weekdays (sends queued alert emails) |

After `generate-launchd`, reload an agent so macOS picks up the change:
`launchctl unload ~/Library/LaunchAgents/<label>.plist && launchctl load ~/Library/LaunchAgents/<label>.plist`
(reloading `com.algod.api` restarts the backend, which stops active deployments).

---

## 6. One-time steps for the two optional speed-ups

Both are off until you run them; the details and the rollback are in ADR 0013.

**Per-day NSE storage** (`nse-layout`). Take `algod backup --data` first, then:

```bash
algod nse-layout status      # which datasets still use the older year files
algod nse-layout migrate     # copy into day files and compare every day; the old files are untouched
algod nse-layout finalize    # move each verified old file to parsed_legacy/ (never deletes)
algod nse-layout compact     # merge each past year's day files into one file for faster reads
algod data-verify
```

**Parallel Dhan fetch** (`--workers`). The default stays 1. To benchmark on a cold queue, run the same capped job at each setting
and compare `tasks_per_minute` and any `network` results in the report:

```bash
algod data-sync --once --backfill-cap 50 --workers 1
algod data-sync --once --backfill-cap 50 --workers 2
algod data-sync --once --backfill-cap 50 --workers 3
```

---

## 7. Settings and switches

| Setting | Default | Effect |
|---|---|---|
| `ALGOD_NIGHTLY_STEP_TIMEOUT_S` | 1800 | Timeout for an ordinary nightly step |
| `ALGOD_NIGHTLY_NSE_TIMEOUT_S` | 7200 | Timeout for `nse-fetch`, `data-backup`, `data-audit` |
| `ALGOD_NIGHTLY_SYNC_TIMEOUT_S` | 21600 | Timeout for `data-sync` |
| `ALGOD_NIGHTLY_CATCH_UP_DAYS` | 60 | How far back the nightly looks for missed days |
| `ALGOD_NIGHTLY_RETRY_WAIT_S` | 300 | Wait before a step's one retry |
| `ALGOD_NIGHTLY_TOKEN_HORIZON_HOURS` | 3 | Warn when the Dhan token expires within this time |
| `ALGOD_NIGHTLY_NSE_DATASETS` | all eight | Comma list of datasets the nightly fetches |
| `ALGOD_NIGHTLY_PIT_UNIVERSES` | `nifty500:2011-03-01,nifty50:2011-03-01` | Universes rebuilt to today each night, as `<index>:<from>` |
| `ALGOD_NSE_CONTRACTS` | on | `off` stops the ingest checks (row count, duplicate keys, columns). A file that breaks them goes to `data/quarantine/` instead. Switch off only after checking what is quarantined |

A bad value fails the nightly at start. Set them in `.env` or the environment.

---

## 8. Troubleshooting

| You see | Likely cause | Do |
|---|---|---|
| `data-sync` exits 2 | Dhan token expired | Renew the token, rerun |
| `data-sync` exits 3 | A server or another bulk fetch holds the lock | Wait, or stop the other fetch |
| `data-sync` exits 4 | Daily request budget used up | Rerun after IST midnight |
| A dataset is red in `data-health` | Two or more sessions behind, or an ingest error | `algod nse-fetch <dataset> --since-last-ok`, then `data-status` |
| A day is missing in `nse-report` | NSE answered 404: not out yet, or a holiday | Wait, or `nse-fetch --recheck-missing` |
| An NSE day shows `contract:` in `data-audit` | The file broke an ingest check | Look in `data/quarantine/<dataset>/<date>.reason.txt` |
| The nightly shows `missed` | The Mac was asleep or the agent unloaded | Check `launchctl list \| grep algod`, run `make data-update` |
| `data-verify` lists a changed file | A raw file differs from its recorded hash | Restore it from the last `backup --data` snapshot |

---

## 9. From the dashboard (F6 → COMMANDS)

Every data command in section 3 and every `make data-*` recipe in section 2 can be started from **F6 → COMMANDS**
(M33; API `CMD-01..07` in the [API reference](../api/reference.md)). The form is generated from the `algod` parser, so
it has the same arguments, defaults and help as the terminal; the line under the form is the exact command that will
run.

**What happens when you press RUN.** The server starts `algod <command> <arguments>` itself, as its own process group,
with no shell: each value is one argument, checked first (type, range, `YYYY-MM-DD` dates, allowed choices; nothing that
starts with `-` or holds a shell or control character). Output goes to `data/logs/ui/<command>-<UTC time>.log` (deleted by the daily maintenance once a
run's files are 90 days old) and is shown live in the run console (the last 64 KiB; tokens are redacted). The run writes its `data_runs` row like a terminal
run, so it shows in `algod data-runs` and in the history under the console. A recipe runs its steps in order as one run;
a failing step does not stop the later ones (as `make` does), and `data-check` also saves the log as
`data/reports/data-check-<today>.txt`.

**The run does not depend on the dashboard.** Closing the browser does nothing to it. While it runs the Mac is kept awake
(`caffeinate -is`, as the `make data-*` recipes do), so a long run started in the evening does not stall on sleep. If the server restarts, it
re-attaches to runs that are still going and keeps showing their output; a run that finished meanwhile shows its result.
If the Mac restarts, the run is marked **interrupted**; run it again and it resumes (stored days are skipped). **CANCEL**
sends SIGTERM to the run's process group and SIGKILL 20 s later if it is still there.

**What is refused, and why** (the same things would make the command itself stop):

| Refused when | Because |
|---|---|
| The same command (or recipe) is already running from the dashboard | One run of each at a time |
| The nightly run is in progress, unless the command only reads local data | The nightly holds `nightly.lock` and writes the same files |
| Another process holds the Dhan bulk-fetch lock (`data-sync`, `fetch-history`, `bars-backfill`, `fno-backfill`), or a dashboard run of one of them (or a recipe with one) is still going; the holder is named | The command would exit 3 |
| `option-spreads`, `margin-sample`, `dhan-probe session` outside market hours, unless `force` is ticked | They sample live prices |
| A Dhan command with no token, or an expired one | The command would exit 2 |
| A risky command without its name typed (`data-freeze-legacy`, `nse-layout migrate/finalize/compact`, `constituents-apply`, `universe-lock`, `generate-launchd`, and the `data-universe` recipe) | It changes stored data or files outside `data/`; these runs are written to the audit log |

A **DRY RUN** button appears for commands that have `--dry-run`; a dry run skips the lock checks.

**Not in the dashboard:** `db-init` (it would migrate the database under the running server; the server migrates at
start), `sudo pmset` (needs root), `db-shell` (interactive), `launchctl` for `com.algod.api` (would stop the server that
issued it), and the non-data commands (`signal-test`, `strategy-test`, `library`, `report`, …), which have their own
screens.

**Shortcuts from F6 → HEALTH.** A red or amber dataset has **FIX**: it opens COMMANDS with the command that refreshes it
filled in (for example `nse-fetch bhavcopy --since-last-ok`, `data-sync --once --timeframes daily`, `margins-import`,
`constituents-build nifty500`); check it and press RUN. The nightly card has **RUN NOW** (the whole nightly, disabled
while one runs) and **RERUN** per step (`nightly --only <step>`).

