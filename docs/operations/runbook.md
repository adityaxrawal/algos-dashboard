# Runbook

For whoever operates the platform. Commands run from the repo root with the venv active.

## Configuration (`.env`, never committed; see `.env.example`)

| Variable | Meaning |
|---|---|
| `DHAN_CLIENT_ID`, `DHAN_ACCESS_TOKEN` | broker credentials (also writable from F9; never read back) |
| `LIVE_TRADING_ENABLED` | `true` unlocks creating/starting live deployments (default off) |
| `ALGO_DATA_DIR` | SQLite + parquet root (default `data/`) |
| `ALGO_API_TOKEN` | if set, every non-GET API call and the WebSocket need it |
| `PAPER_CAPITAL` | default paper capital |
| `MAX_CONCURRENT_BACKTESTS` | simultaneous backtests (default 2) |
| `PROMOTION_MIN_SESSIONS` / `PROMOTION_MIN_SESSION_MINUTES` | live promotion gate (20 / 120) |
| `SMTP_HOST/PORT/USER/PASSWORD`, `SMTP_TO` | email alerts (Gmail app password); recipients can also be set on F8 |
| `DEPLOYMENT_ISOLATION` | `process` (default since 2026-12-02) or `thread`: with `process` every paper/live deployment runs its strategy loop in its **own OS process** (see below) |
| `SIMULATED_FEED` | demo only: random-walk quotes + always-in-session clock — **never** with real money |

## Start / stop

> **Localhost-only assumption (ARC-4):** The API and UI assume local loopback binding (`127.0.0.1`, as configured in `Makefile`). Read endpoints (`GET`) and `/ws/telemetry` do not enforce `ALGO_API_TOKEN`, and `VITE_ALGO_API_TOKEN` is inlined into the frontend bundle. Before any LAN/VPS exposure, move to cookie/session or token auth on all HTTP methods and WS first-message auth.

Short form: `make app` (backend + frontend), `make api`, `make ui`, `make db-status` — see [commands](commands.md).

```bash
uvicorn algo_dashboard.api:app --port 8000        # API + OpenAPI at /docs
cd frontend && npm run dev                        # UI at http://localhost:5173 (proxies /api and the WebSocket)
algod db-init                                      # migrate the database explicitly (the API also migrates on start)
algod generate-launchd                             # macOS LaunchAgents + caffeinate for unattended running
```
On restart every active deployment is marked `stopped` ("interrupted by restart") and nothing resumes by itself —
which is why auto-reload is only in `make api-dev` / `make app-dev`: never use those with live trading or paper
sessions you want counted.

Upgrading a database (or restoring a backup) from before schema v23: v23 allows one active-or-**errored** deployment
per strategy and mode. If the old database holds an errored deployment next to an active one, the upgrade keeps the
active one and marks the older errored rows `stopped` (error text "stopped by migration 23 repair", audit action
`deployment.migration_repair`) instead of failing to start.

## Daily routine (trading days)

1. F9: token valid for the whole session, static IP matches, reconciliation `match`.
2. F5: global limits set; kill switch off. F10: no failed jobs; RT LIVE in the top bar.
3. F1: start deployments (paper: START; live: GO LIVE flow). Watch heartbeat age and the log tab.
4. After the close: F5 events, F7 alert history, `algod eod-report` (summary, backup, log rotation).
5. With the data sync on: the top-bar `SYNC` chip reads `CURRENT` before 09:15 (yesterday's official bars are in) and,
   with live capture on, `LIVE n/m · HH:MM` keeps moving during the session. Anything else: see the next section.

## Dhan token renewal (OPS-5)

A Dhan access token generated on web.dhan.co lasts **24 hours** from the moment it is generated. Owner decision
(2026-12-08, Q6): it is renewed **by hand**; the app warns but never renews it. When it lapses: paper/live deployments
pause ("broker auth failed"), the data sync and live capture park (`SYNC WAITING TOKEN`), and the nightly job's Dhan
steps fail with `DH-901` (the NSE steps still run). That happened on 2026-12-09 at 22:00.

**When:** every trading day **between 08:00 and 09:00 IST**. A token made then covers the session (live pre-flight
needs ≥ 2 h left), the 22:00 nightly run and the next morning's catch-up, and lapses before the next renewal is due.
Renewing later in the day moves the expiry into the next session. F9 shows the expiry; RT-01 alerts 60 and 15 minutes
before it. Without the dashboard (fix plan P2-7): `algod data-health` reads the expiry from the token itself (no network
call, the token is never printed), turning amber under 6 h and red once expired; the 08:00 morning check emails it, and
`algod nightly` logs a warning at its start when the token will lapse within 3 h.

**Steps:**
1. [web.dhan.co](https://web.dhan.co) → **Profile → Trading & Data APIs → Generate Access Token** (24 h). Leave the
   postback URL empty. Copy the token; do not paste it anywhere else (chat, notes, shell history).
2. Dashboard **F9 → credentials**: paste the token (client id unchanged) and save. It is written to `.env` and applied
   to the running API at once; it is never shown again.
3. F9 shows `valid` and an expiry about 24 h ahead. The sync and live capture resume by themselves.
4. A deployment paused by the old token stays paused: **F1 → RESUME** (the live pre-flight runs again).
5. If last night's nightly run failed on the token (F6 `nightly: failed`; `data/logs/nightly-<date>.log` shows
   `DH-901`), run it again once: `make algod ARGS="nightly"`.
6. A long CLI job (`fno-backfill`, `bars-backfill`) stops on an expired token; re-run the same command after step 2,
   because it skips what is already on disk.

Dhan also offers `GET /v2/RenewToken`, which extends a still-valid web token by 24 h. The app does not call it (Q6);
automating it would be a new owner decision.

## Data sync and live capture (M32)

One backend per data directory: the server takes `data/state/server.lock` at start, and a second one refuses with
"another algo-dashboard backend already uses this data directory (…pid … on …)". Inside it:

- **Sync** (`data_sync.enabled`): on start and after each session's EOD-ready time (16:15 IST by default) it plans the
  missing official bars of every series in the catalog plus the live universe, indices and deployed symbols, queues them
  in `sync_tasks`, and a worker fetches them (raw → curate → catalog) in its own budget lane (≤ 3 req/s, 15,000 requests
  a day by default, new full-history backfills capped at 50 series a day). A Mac asleep at 16:15 runs it on wake.
- **Live capture** (`data_sync.live_capture`): trading days from 08:45 IST (universe refresh, renames, subscribe) to
  five minutes after the close, the Dhan WebSocket feed is turned into provisional 1-minute bars in `data/state/live.db`.
  The EOD sync waits for the last bar, then replaces the day with official bars and records how well they agreed.

**Switching on** (both are off by default). First, once: the M25 downloads have finished (they use the old limiter;
both together could exceed Dhan's 5 req/s), and `algod data-freeze-legacy` has been run (without it, increments of a
series with no raw history are refused, see the table). The M32.0 probe (`algod dhan-probe` on a trading day) decides the
probe-dependent settings. Then F6 → DATA SYNC → `AUTO-SYNC ON`, `LIVE CAPTURE ON` (or `PUT /api/v1/settings/data-sync`).
Changes apply within 30 s; no restart.

**Without the server** (cron, or the server stopped): `algod data-sync --once` plans and works the queue once (the
nightly job and `make data-update` use it); `--dry-run` only plans. Exit code 0 = done or today's budget is used up (the
next run continues), 1 = failed tasks or network, 2 = token. While a server leads the sync it is a no-op with a note.

**Token**: when Dhan refuses the token, the sync parks after one failed request and live capture stops reconnecting. A
red banner on every screen says so and the chip turns red. Save a new token in F9: both resume by themselves within a
minute (no restart, no retry storm).

| Chip / state | Meaning | Do |
|---|---|---|
| `SYNC OFF` | auto-sync off and nothing failed | nothing, or switch it on (above) |
| `SYNC CURRENT` | every series has the last official session | — |
| `SYNC 1,204/3,812` (syncing) | tasks done today / total, worker running | wait; F6 shows per-timeframe progress |
| `SYNC WAITING TOKEN` (red, banner) | Dhan refused the token | F9: renew or replace the token |
| `SYNC BUDGET USED` | the day's sync allotment is spent | nothing: the rest runs tomorrow; or raise `daily_allotment` in F6 (≤ 98,000) |
| `SYNC COOLDOWN` | Dhan answered 429 or similar; every caller backs off until the time in the tooltip | nothing; if it repeats, lower `background_rate` |
| `SYNC n FAILED` (error) | tasks failed (also shown with auto-sync off) | F6 → failed tasks: read the error, RETRY. "run algod data-freeze-legacy" → run it once, then RETRY |
| `SYNC PAUSED` | paused from F6 | RESUME (a manual `--once` still runs while paused) |
| `LIVE n/m · HH:MM` | m instruments subscribed, n have ticked today, last finished minute | — |
| `LIVE DOWN · HH:MM` | the feed dropped and is reconnecting (backoff 6 s → 2 min) | wait; with `intraday_gap_fill` on the missed minutes are fetched after the reconnect, otherwise they stay a visible gap until the EOD replacement |

| Alert / event | Meaning | Do |
|---|---|---|
| `LIVE_FEED_COOLDOWN` | Dhan closed the feed with 805 (too many connections) | the feed waits 5 min and retries; check no other app or session uses the same Dhan feed |
| `LIVE_FEED_WAITING_TOKEN` | the feed was refused (807–809, 401/403) | F9: renew the token |
| `data_sync.rebase` (F6 REBASES) | the overlap session changed by a constant ratio: a split/bonus or a re-adjustment | nothing: the series is refetched in full as a new generation; backtests pinned to the old generation stay reproducible |
| official 1-min fetch failed (F6 provisional days, "official failed") | the day keeps its provisional bars, flagged | nothing: the next catch-up retries; RETRY in F6 to do it now |

On 1-minute charts, today's provisional minutes are drawn hollow amber until the official bars replace them; F6 lists the
provisional days and the live-vs-official agreement (share of minutes whose close is within one tick, volume ratio).
`live.db` keeps ten trading days. A symbol renamed by NSE keeps its history (files renamed, `data/reference/symbol_renames.jsonl`).

## Data commands from the dashboard (M33)

F6 → COMMANDS starts the same `algod` commands as the terminal ([data commands §9](data-commands.md)).
- **Where a run's output is:** the run console, and the full log in `data/logs/ui/<command>-<UTC time>.log` (the console
  shows the last 64 KiB). Each run is also a row in `algod data-runs` when it is a data command.
- **Cancel:** CANCEL in the console = SIGTERM to the run's process group, SIGKILL after 20 s. From a terminal:
  `kill -TERM -<pid>` (`pid` from `GET /api/v1/data/commands/runs/<job id>`; the minus sends it to the whole group).
- **Server restart:** runs keep going. On start the server re-attaches to `command` jobs still marked running: a live
  process is followed again, a finished one gets its exit code from `<log>.exit.json`.
- **Mac restart or a killed run:** no exit file → the run is marked **interrupted**. Run the same command again; data
  commands skip what is stored.
- **Refused with 409/412:** the message names the reason (nightly running, the bulk-lock holder, market closed, token).
  Wait for the other run or renew the token; a read-only check may run while the nightly does.



Short form: [data commands](commands.md) (`make data-help`). The commands below are what they run.

- NSE archives, after 22:00 IST on trading days (1 request/s; re-runs skip stored days):
  `algod nse-fetch bhavcopy fo_ban participant_oi index_close --from <last run>`; check with
  `algod nse-report <dataset> --from ...`. Back-fill from 2021-01-01 takes ~25 min per dataset.
- Intraday bars of a point-in-time universe: `algod bars-backfill --universe nifty500-pit --timeframe 5m --dry-run`
  (stocks and requests left), then the same without `--dry-run`. Since P3-3 each 90-day request is a manual
  `sync_tasks` row worked by the sync worker (`bulk` budget lane), so the files go raw -> curated -> catalog like
  `data-sync`. Resumable: a stock on disk to the last session is skipped, a part-fetched one gets only its tail, and an
  earlier `--from` fetches the missing head. A retryable error (a 429, a 5xx) is asked again until the worker's
  circuit opens (5 failures in a row), which stops the run (exit 1); a stock with a non-retryable error is skipped and
  listed in `data/logs/bars-backfill-<tf>-<stamp>.json`; it also stops on an expired token or the daily request cap it
  shares with `fno-backfill`. Defaults
  `--workers 3 --rate 2.5`. Members Dhan no longer lists (delisted, renamed) are printed and left out.
  `make data-bars-backfill` runs the dry run and then the fetch.
- **Nightly job hardening (fix plan P2-2/P2-3).** One run at a time (`data/logs/nightly.lock`; `algod nightly` exits 3
  while another runs). A run that died shows as `interrupted` (red, alerted) until the next run starts. Each step has a
  timeout (NSE 2 h, `data-sync` 6 h, others 30 min; a timed-out step exits 124) and one retry 5 minutes later, except
  exit 2 (renew the token) and 4 (budget used up). `nightly-status.json` lists every attempt per step.
- **Hole audit (fix plan P4-2).** The nightly ends with a read-only `algod data-audit` (2 h timeout: it reads the
  whole option cache); its totals (`holes`, `bars_holes`, `nse_holes`, `fno_not_fetched`, ...) are that step's
  `summary` in `nightly-status.json`. To fill bar holes: `algod data-audit --fix`, then `algod data-sync --once`. A
  day Dhan answers with no bar is recorded in `series_no_data` and never asked again. The audit reads the series
  catalog, so run `algod data-catalog --rebuild` once first.
- **One bulk Dhan fetch at a time (enforced since 2026-12-09).** `fno-backfill`, `bars-backfill`, `fetch-history` and
  (since fix plan P2-1) `data-sync --once`, so the nightly, take `data/logs/dhan-bulk-fetch.lock`; a second one exits at once (code 3) naming the one running. The request rate
  itself is shared across processes since M32.2 (`data/state/dhan_budget.db`); the lock keeps two bulk writers apart. The OS releases the lock if the
  process dies. The per-day request count in `data/logs/fno-backfill-budget.json` is shared and re-read on every add.
- `fno-backfill` now waits out a Dhan 429 the same way (60 s doubling to 5 min, ~22 min in all) and asks for the same
  series again; if the 429s outlast that it stops (`rate-limit`, exit 1) and prints where to resume. Option files are
  written atomically, so a run killed mid-write never leaves a half file that would count as fetched.
- `fetch-history` with many symbols skips a symbol that errors, carries on, and exits non-zero at the end listing the
  failed ones (re-run to retry them); an expired token stops it at once. `make data-*` targets run every step even if
  one fails and then exit non-zero (pipefail now works on macOS's Make 3.81, which ignored `.SHELLFLAGS`).
- India VIX: `algod fetch-history --symbols INDIAVIX --security-id 21 --segment IDX_I --instrument INDEX --from 2010-01-04`.
- Constituents: `algod constituents-snapshot nifty500` after each index rebalance (and monthly), then
  `algod constituents-extract`, `algod constituents-apply nifty500` and
  `algod constituents-check nifty500 --file changes.csv` (all in `make data-universe`). A change the extractor misses
  or misreads goes in `data/nse/constituents/<slug>/corrections.csv` (`op,effective_date,symbol,action,source,note`;
  `op` is `add` or `drop`) with its release, never straight into `changes.csv`, which `apply` overwrites; keep
  `docs/reference/nifty500-corrections.csv` in step. Retire corrections `apply` lists as `stale`. Then
  `algod constituents-build nifty500 --from 2011-03-01`; resolve every `inferred` entry and `warnings` line it prints.
- Before trusting F&O settlement: `algod index-close-check --from 2021-01-01`.
- F&O reference data (M19): `algod fo-reference-check --from 2021-12-01 --fetch --expiry-days` downloads the NSE F&O bhavcopies
  (weekly + every candidate expiry day) and checks expiry rules and lot sizes against what settled; then
  `algod fno-expiry-check --from 2021-12-01` (NSE settlement vs official close) and, with `--dhan`, Dhan's expiry-day option bars
  (cached for backtests). Re-run after each NSE lot or expiry change.
- Option spread (QS-STR-08, needs a trading day, 09:30–15:15 IST): `algod option-spreads --samples 20 --interval 60`
  (~25 min, NIFTY + BANKNIFTY, ATM±5). Run it at about 10:00, 12:30 and 14:45 on one day, then set Settings → F&O
  "NIFTY spread" and "BANKNIFTY spread" from each underlying's median at ATM±2 over all samples (owner 2026-12-10). The
  global "option spread" is the fallback for any other underlying; a run with several underlyings uses the widest.
- F&O margin rates (M26.5 / OPS-3, trading day, 09:30–15:15 IST): `make algod ARGS="margin-sample"` (≈ 110 read-only
  margin-calculator calls + 2 option chains; < 1 min). It writes `data/reference/margins/fno/<date>.json` and prints, per
  underlying, futures and naked-short rates for NRML and MIS ("MIS = NRML" or "MIS differs") and the hedged structures
  (Dhan's basket margin vs the engine's strike-gap figure). From then on backtests, gates and paper deployments use the
  latest sample for NIFTY/BANKNIFTY (a run's own margin values still win; Settings → F&O shows the sample). Re-run after
  an NSE/SEBI margin change. Needs the cached F&O master (F3 → sync instruments).

## Going live (first time, and for every new strategy)

1. The strategy has ≥ 20 paper sessions and an approved review (F2 shows `LIVE ALLOWED`).
2. `LIVE_TRADING_ENABLED=true`, restart the API. Dhan: static IP whitelisted, token ≥ 2 h, account kill switch inactive.
3. F5: set max daily loss and max open positions. Live orders are capped at 1 lot / ₹50,000 until `max_position_value` is
   raised — keep that for the first sessions.
4. F1: create a **live** deployment → GO LIVE → every check must be green → type `<strategy> LIVE` within the 60 s window.
5. Stay on F1/F5 for the first session; know where `KILL ALL` is.

## Process isolation (`DEPLOYMENT_ISOLATION=process`, the default)
Each deployment's strategy loop runs in a child process (`python -m algo_dashboard.execution.isolated`). The **parent API process keeps the real broker, the
credentials, the Dhan rate limiter and the quote feed**; the child sends every order and data request to the parent over an authenticated local socket.
- **What it protects:** a strategy that crashes, leaks memory or hangs takes down only its own child — the API, the kill switch and the other deployments keep
  running. A crashed child shows up as an `errored` deployment (heartbeat stops), exactly like a dead thread.
- **What it does not change:** one broker connection and one rate-limit budget (so the Dhan limits are still enforced in one place), the same risk gate on every order,
  and the same database. The global concentration cap works across processes because it reads the shared database.
- **Orphans:** if the API process is killed hard, each child notices its parent has gone and stops itself (without placing orders). If you ever find stray
  `algo_dashboard.execution.isolated` processes, they are safe to kill.
- **Status:** built and tested against the fake Dhan only (full browser suite passes in both modes). Try it on paper before live. Strategy plugins must live inside the
  package (`strategies/<plugin>/`) so the child can import them.

## F&O deployments (paper and live)
Before starting one: sync instruments (F3) so `data/instruments/NSE_FNO.csv` exists, and add each F&O underlying (e.g. NIFTY) to the deployment's instruments —
pre-flight shows `fno_master` and `fno_underlyings` and blocks the start if either fails.
- Live prices come from the normal quote feed; OI/IV come from Dhan's option-chain API (one request per 3 s per expiry, polled by the feed process, cached for the loop).
- Option orders use product MARGIN; paper opens shorts against the % of the underlying you set (F8 → FNO or the deployment), live asks Dhan's margin calculator.
- **Restart caveat:** after a restart the loop re-adopts broker positions, but a held contract that has drifted outside the current strike window is not in the
  loaded chain; reconciliation then treats it as an unknown position (entries halt until you acknowledge it). Close such positions at the broker or widen `offsets`.
- First live use of this path should be paper first, then 1 lot (the Phase-1 live size cap still applies): it was verified against the fake Dhan only.

## Kill switch

| Situation | Action |
|---|---|
| Something is wrong, stop trading | F5 or top-bar **KILL ALL** (layer 1): all deployments pause, entries blocked, intraday positions flattened |
| Positions or orders remain at the broker | engage with layer 2 (typed `KILL`): cancels all working orders, closes all positions via the API |
| Must stop the whole account for the day | layer 3 (only when flat): Dhan account kill switch |
| Resuming | F5 RELEASE (typed `RELEASE`; live exposure also needs a clean reconciliation), then resume each deployment on F1 |

## Incident playbook

| Symptom | Meaning | Do |
|---|---|---|
| Deployment `paused`, "broker auth failed" | Dhan rejected the token | F9: renew/replace the token, then RESUME on F1 (the live gate re-runs) |
| Deployment `paused`, "reconciliation mismatch" | broker and local positions differ | F9 → reconcile, read the diff table; flatten at the broker or acknowledge with a written reason; then resume |
| Deployment `errored` ("worker exited unexpectedly") | the worker thread died | read its logs (F1 → LOGS) and F5 events, STOP to clean up, fix, start again |
| Deployment `failed` at start | pre-flight failed | the error lists the checks; fix and RETRY |
| Start refused with `412` | a gate failed | `details.checks` (and the GO LIVE dialog) say which, with the remedy |
| `RT OFF` in the top bar | WebSocket down | the UI reconnects with backoff and resumes; REST data stays correct |
| Alerts not arriving | SMTP not configured / failing | F8 → Alerts (status chip, send test); F7 shows attempts and the last error |
| Unknown working broker orders | orders the platform does not know | cancel them at the broker; they cannot be acknowledged |
| Backend refuses to start: "another algo-dashboard backend already uses this data directory" | a second server on the same `data/` | stop the other one (pid/host in the message), or set `ALGO_DATA_DIR` |
| Red "DHAN TOKEN REFUSED" banner | data sync and/or live capture waiting for a token | F9: renew the token; both resume by themselves |
| `SYNC n FAILED` chip | sync tasks failed | F6 → failed tasks, read the error, RETRY (see "Data sync and live capture") |

## Backup and restore

`algod backup` (SQLite online backup + config/journal, optional restore drill) and `algod eod-report` (adds log
rotation). Back up `data/`, `config/` and `.env` (`backend/tests/` and `docs/` are tracked in git: ADR 0010).
Restore: stop the API, replace `data/algo.db*`, start; boot recovery marks active deployments `stopped`.

## Verifying a change before deploying it

`make verify-all` → `cd frontend && npm test && npm run test:e2e`. The Playwright stack uses a fake Dhan and a throwaway
data directory and never reads `.env`.
