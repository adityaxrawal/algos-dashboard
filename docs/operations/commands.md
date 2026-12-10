# Commands

Run everything from the repository folder. `make help` lists all commands.

## App

| Command | What it does |
|---|---|
| `make setup` | Installs everything: Python environment and packages, frontend packages. First time only (or after pulling new dependencies). |
| `make demo` | Try the app without a Dhan account: the real app against an in-process fake Dhan, with seeded data in a throwaway folder; open http://localhost:5174. Never reads `.env`, never contacts a broker, and uses its own ports (8100, 5174), so it can run beside `make app`. |
| `make app` | Starts the backend and the frontend together; open http://localhost:5173. Ctrl-C stops both. |
| `make api` | Starts only the backend (Python API); its interactive docs are at http://localhost:8000/docs. |
| `make app-dev` / `make api-dev` | Same, but the backend restarts whenever a file under `backend/src/` is saved. A restart marks every active deployment `stopped` (never auto-resumed), so use these only while coding — never with live trading or paper sessions you want counted. |
| `make ui` | Starts only the frontend (dashboard) at http://localhost:5173; it needs the backend running. |

## Database

The database is one SQLite file, `data/algo.db`. There is no separate database server to start.

| Command | What it does |
|---|---|
| `make db-init` | Creates or upgrades the database (the backend also does this when it starts). |
| `make db-status` | Shows the database size, schema version, and NSE download progress by dataset. |
| `make db-shell` | Opens an SQL prompt on the database. `.tables` lists tables, `.quit` leaves. |
| `make db-backup` | Backs up the database and settings to `~/Backups/algo-dashboard` and checks the backup restores. |

## Checks

| Command | What it does |
|---|---|
| `make verify` | Lint + backend tests: before every commit. |
| `make verify-all` | `verify` + frontend build: before merging. |
| `make ui-test` | Frontend unit tests. |
| `make e2e` | Browser tests; starts its own stack against a fake broker. |

## Market data

Every data command is **safe to re-run**: days already stored are skipped and failed or
missing days are retried. Progress is shown on screen and also appended to `data/logs/<command>-<date>.log`; the Mac is kept awake while a
command runs.
`make data-help` prints just this list.

Every data command ends with one of these exit codes (the nightly job counts any non-zero code as a failed step):

| Code | Meaning | What to do |
|---|---|---|
| 0 | Done: everything asked for is stored (or already was). A day NSE has not published (404) is not a failure. | nothing |
| 1 | Partial failure: some days, stocks or files errored (network, upstream, Dhan rate limit). The rest were saved. | run the same command again |
| 2 | Dhan rejected the access token | renew the token, then run again |
| 3 | Busy: another bulk Dhan fetch holds the lock | wait for it to finish |
| 4 | The day's Dhan request budget is used up (shared daily cap or `--max-requests`) | run again tomorrow, or raise the cap |

| Command | What it does | Time |
|---|---|---|
| `make data-update` | Tops up everything for the last 7 days: NSE files, Dhan daily + 5-minute for the indices and NIFTY 500, new press releases. Run any evening after 22:00 IST. | ~10 min |
| `make data-nse` | NSE archives, full history: bhavcopy 1995 → today (with delivery %), delivery file 2002 →, ban list 2008 →, participant OI 2012 →, official index closes 2012 →. | ~10 h |
| `make data-dhan` | Dhan prices for NIFTY, BANKNIFTY, India VIX and the NIFTY 500 stocks: daily (full history, split/bonus-adjusted) and 5-minute (last 5 years). Refreshes the Dhan NSE_EQ instrument list first: Dhan's security id changes when NSE moves a stock between the EQ and BE series. | ~1–2 h |
| `make data-releases` | NSE Indices press releases since 2005, kept as PDF + text: the record of index membership changes. | ~6 h |
| `make data-universe` | Refreshes the Dhan instrument list and today's NIFTY 500 list, then redrafts the NIFTY 500 change log and replays it against today's list (`conflicts.csv`). | ~1 min |
| `algod nse-prices` | Daily bars from NSE bhavcopy for past NIFTY 500 members Dhan has no history for (split/bonus/demerger-adjusted), and repair of breaks in Dhan's daily history. Run at the end of `data-update` and `data-dhan`; idempotent. | ~1 min |
| `make data-check` | Quality report for every NSE dataset, holidays found in the archive, Dhan vs NSE official closes for NIFTY and BANKNIFTY. Writes `data/reports/data-check-<date>.txt`. | ~2 min |
| `make data-fno` | NSE F&O bhavcopies 2021-12 → today (weekly + every expiry day), then checks NIFTY/BANKNIFTY expiry rules, lot sizes and NSE's settlement price against what the backtest uses. Writes `data/reports/fo-reference-check-<date>.json` and `fno-expiry-check-<UNDERLYING>-<date>.json` (the CLI saves them itself; the dashboard's F&O checks panel reads them). Add `algod fno-expiry-check --from 2021-12-01 --dhan` to cache and check Dhan's expiry-day option bars (~5,000 requests, ~30 min). | ~10 min |
| `algod data-sync --once` | One data-sync pass without the server: plans the missing official bars (catalog series, live universe, indices, deployed symbols) and fetches them in the sync budget lane. `--dry-run` only plans. A no-op while a running server leads the sync. Exit 0 done / budget used, 1 failed / network, 2 token. | minutes |
| `algod data-freeze-legacy` | Once, before the first sync: copies the curated daily/5-minute bars to `data/raw/legacy` as generation 0 (sha256-verified). | ~1 min |
| `algod dhan-probe` | On a trading day: measures the Dhan feed and bar facts the data sync settings depend on, `data/reports/dhan-probe-<date>.json`. | trading day |
| `make data-everything` | `data-nse`, `data-dhan`, `data-releases` one after another, then `data-check`. | ~18 h |

## Typical use

- **First time / after a long gap:** open three terminal tabs and run `make data-nse`, `make data-dhan` and
  `make data-releases` at the same time (they call different servers), then `make data-check` when all three finish.
- **Routine:** `make data-update` in the evening, or install the nightly job once (22:00 IST Mon–Fri: the NSE files **and**
  Dhan daily/5-minute bars for the indices and Nifty 500, press-release scan; the Mac is kept awake while it runs):
  `.venv/bin/algod generate-launchd && launchctl load ~/Library/LaunchAgents/com.algod.nightly.plist`
  (replaces the old `com.algod.nse-nightly` job: `launchctl unload` it if you installed that one). `algod nightly` runs the
  same job by hand and writes `data/logs/nightly-status.json` (per-step result) and `data/logs/nightly-<date>.log`; the Dhan
  steps need a valid access token (renew it before it expires, F9). `algod data-health` prints the freshness of every dataset
  and exits 1 when one is red; `--alert` also emails it.
- **After an index rebalance (March / September):** `make data-universe` (redrafts, applies `corrections.csv`,
  checks `changes.csv`), then read the new rows of `data/nse/constituents/nifty500/review.csv` and `conflicts.csv`;
  record each fix in `corrections.csv` (see the [runbook](runbook.md)), re-run
  `.venv/bin/algod constituents-apply nifty500` and `.venv/bin/algod constituents-check nifty500 --file changes.csv`
  (2 known conflicts as of 2026-12-04), then `.venv/bin/algod constituents-build nifty500 --from 2011-03-01`.

## Where things land

| Data | Folder |
|---|---|
| Dhan daily / 5-minute bars | `data/daily/`, `data/5m/` (`<SYMBOL>.parquet`) |
| NSE files (raw + parsed) | `data/nse/<dataset>/raw/`, `data/nse/<dataset>/parsed/` |
| Index lists, change log, press releases | `data/nse/constituents/` |
| Logs and reports | `data/logs/`, `data/reports/` |

## Needs

Dhan credentials in `.env` for `data-dhan`, `data-update` and `data-universe` (read-only history calls).
NSE and NSE Indices files are public. Details and traps: the `quant-data` project skill.
