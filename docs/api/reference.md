# API reference

Status: **built** — every endpoint below is implemented under `backend/src/algo_dashboard/api_v1/`
(`backend/tests/test_api_contract.py` fails if one is missing; `frontend/openapi.json` + `schema.gen.ts` are generated from it).
Interactive docs: `/docs`. The legacy `/api/*` bridge (health, kill-switch layers 2/3 shims, audit, reports/reconcile,
ops/preflight) still exists for the few screens not yet moved to `/api/v1`.

## 4.1 Conventions

- **Versioning**: everything under `/api/v1`. JSON request/response bodies.
  Pydantic v2 models define the schemas; OpenAPI is generated from code and
  served at `/api/v1/openapi.json` (interactive `/api/v1/docs`).
- **Error envelope** — one shape everywhere (HTTP status carries the class):

  ```json
  { "error": { "code": "INVALID_PARAMS", "message": "human readable",
               "details": { "field": "risk_per_trade" },
               "request_id": "9f2c…"} }
  ```

  `code` is a stable SCREAMING_SNAKE enum (`NOT_FOUND`, `CONFLICT`,
  `INVALID_PARAMS`, `UNAUTHORIZED`, `FORBIDDEN`, `PRECONDITION_FAILED`,
  `RATE_LIMITED`, `UPSTREAM_ERROR`, `INTERNAL_ERROR`); `request_id` echoes the
  `x-request-id` header (generated if absent) and appears in structured logs.
- **Pagination**: cursor-based for all lists. Request `?limit=50&cursor=<opaque>`;
  response `{ "items": [...], "next_cursor": "…"|null, "has_more": bool }`.
  The cursor encodes the sort key (usually `(created_at, id)`); never offset.
- **Timestamps**: ISO 8601, stored and transported in **UTC** in one fixed-width form
  `YYYY-MM-DDTHH:MM:SS.ffffffZ` (`2026-11-30T07:28:12.334000Z`; M32.9 — text order is time order); the UI renders
  IST. Server never sends naive timestamps. Rows written before migration v31 were normalised to this form.
- **Money**: decimal **strings** (`"18450.55"`), never floats. Quantities are
  integers. Prices are decimal strings with the instrument's tick scale.
- **Long-running work**: `POST` that starts work returns **202** with
  `{ "job_id": "job_…", "status": "queued" }`. Progress is delivered on
  `RT-01` channel `jobs` and pollable at `SYS-04`.
- **Idempotency**: every order/deployment mutating request
  (`DEP-04..06`, `ORD-03/04`, `RSK-03/04`) requires an `Idempotency-Key`
  header (UUID v4). Replay within 24 h returns the original response
  (`200` + `Idempotency-Replayed: true`); a different body under the same key
  → `409 CONFLICT`.
- **Security**: the server binds `127.0.0.1` by default and requires a local
  API token (`Authorization: Bearer <ALGO_API_TOKEN>` or `x-algo-token`) for
  **all non-GET** routes; GETs are open only on loopback. CORS is restricted
  to the Vite dev origin (`http://localhost:5173`) and same-origin prod.
  **No endpoint ever returns secrets** — credential values are write-only;
  responses contain only presence/masked metadata.
- **Dhan traffic**: all Dhan calls (REST + WS) go through **one central
  rate limiter and queue** (`data/rate_limiter.py` today; `adapters/dhan/`
  in the target layout). Verified limits — source: DhanHQ official docs
  vendored at `docs/dhan-api-docs.md` §"Rate Limits" (lines 9904–9932;
  re-verify online when web access is available, M1 task):

  | Category | Rate | Per-request cap | Daily |
  |---|---|---|---|
  | Order APIs | 10 req/s | — | 7,000 |
  | Data APIs | 5 req/s | — | 100,000 |
  | Market Quote | 1 req/s | 1,000 instruments | — |
  | Option Chain | 1 req / 3 s **and** 10 unique scrips / 8 s | 1 scrip | — |
  | Non-trading | 20 req/s | — | unlimited |

  Exceeding → Dhan `DH-904` / HTTP `429`-class (`805`); the client-side
  limiter pre-empts with token buckets per category, exponential backoff with
  jitter on retries, and surfaces `RATE_LIMITED` to callers.

## 4.2 Endpoint groups

Legend: **Sync** = plain request/response; **Async** = 202 + job.

### System (`SYS-*`)

| ID | Method & path | Purpose | Request → Response | Errors | Sync/Async |
|---|---|---|---|---|---|
| SYS-01 | GET `/api/v1/health` | liveness + basic state (no auth) | — → `HealthResponse{status, utc_time, db_ok, version}` | — | Sync |
| SYS-02 | GET `/api/v1/system/status` | rich status: API, DB, feed, workers, kill-switch, outbox, token state; `deployments.stream_states` = the deployment states whose positions/P&L the UI fetches and the stream snapshots (includes `errored`) | — → `SystemStatusResponse` | — | Sync |
| SYS-03 | GET `/api/v1/system/jobs` | list jobs (cursor) `?status=&kind=` | — → `CursorPage[JobRecord]` | — | Sync |
| SYS-04 | GET `/api/v1/system/jobs/{id}` | job detail + progress + result/error | — → `JobRecord{job_id, kind, status, progress_pct, params, result, error, created_at, updated_at}` | `NOT_FOUND` | Sync |
| SYS-05 | POST `/api/v1/system/jobs/{id}/cancel` | cancel queued/running job (cooperative) | `{reason?}` → `JobRecord` (status→`cancelled`; running jobs show `cancel_requested: true` until the worker exits) | `NOT_FOUND`, `CONFLICT` (already terminal) | Sync |
| SYS-06 | POST `/api/v1/system/jobs/{id}/resume` | resume a **cancelled ingest** (idempotent re-fetch of the same range) | `{}` → `202 {job_id, status, resumed_from}` | `NOT_FOUND`, `CONFLICT` (not cancelled), `INVALID_PARAMS` (not ingest) | Async |
| SYS-07 | POST `/api/v1/system/jobs/{id}/retry` | retry a **failed** job with its stored params | `{}` → `202 {job_id, status, retried_from}` | `NOT_FOUND`, `CONFLICT` (not failed), `INVALID_PARAMS` (no stored params) | Async |

### Broker (`BRK-*`)

| ID | Method & path | Purpose | Request → Response | Errors | Sync/Async |
|---|---|---|---|---|---|
| BRK-01 | GET `/api/v1/broker/status` | client id (masked), token issued/expiry/scopes, last validation, API health, data plan | — → `BrokerStatusResponse` | — | Sync |
| BRK-02 | PUT `/api/v1/broker/credentials` | **write-only** credential store (env/keyring; never echoed) | `{client_id, access_token}` → `204` | `INVALID_PARAMS`, `UNAUTHORIZED` | Sync |
| BRK-03 | POST `/api/v1/broker/token/renew` | revalidate the stored token against Dhan's profile (tokens are renewed by hand, owner Q6: generated on web.dhan.co, valid 24 h; Dhan's `GET /v2/RenewToken` is not called; install a new one via BRK-02) | `{}` → `BrokerStatusResponse` | `UPSTREAM_ERROR`, `PRECONDITION_FAILED` (no creds) | Sync |
| BRK-04 | GET `/api/v1/broker/ip-status` | static-IP whitelist verdict — prefers Dhan's own `detectedIP`/`ipMatchStatus`/`ordersAllowed` (live-verified 2026-11-30), falls back to local egress-vs-registered comparison | — → `IpStatusResponse{current_ip, dhan_detected_ip, ip_match_status, orders_allowed, registered_ips, whitelisted, checked_at}` | `UPSTREAM_ERROR`, `PRECONDITION_FAILED` | Sync |

### Account (`ACC-*`)

All account responses are **broker-sourced** with `synced_at` + `source`
metadata; `ACC-06` refreshes the local cache.

| ID | Method & path | Purpose | Request → Response | Errors | Sync/Async |
|---|---|---|---|---|---|
| ACC-01 | GET `/api/v1/account/funds` | margins, cash, opening balance | — → `FundsResponse` | `UPSTREAM_ERROR` | Sync |
| ACC-02 | GET `/api/v1/account/holdings` | holdings | — → `CursorPage[Holding]` | `UPSTREAM_ERROR` | Sync |
| ACC-03 | GET `/api/v1/account/positions` | positions (broker) | — → `CursorPage[Position]` | `UPSTREAM_ERROR` | Sync |
| ACC-04 | GET `/api/v1/account/orders` | broker orders | `?cursor&limit` → `CursorPage[Order]` | `UPSTREAM_ERROR` | Sync |
| ACC-05 | GET `/api/v1/account/trades` | broker trades | `?cursor&limit` → `CursorPage[Trade]` | `UPSTREAM_ERROR` | Sync |
| ACC-06 | POST `/api/v1/account/sync` | pull all of the above into local cache | `{}` → `202 {job_id}` | `RATE_LIMITED` | Async |

### Instruments & watchlists (`INS-*`)

| ID | Method & path | Purpose | Request → Response | Errors | Sync/Async |
|---|---|---|---|---|---|
| INS-01 | POST `/api/v1/instruments/sync` | refresh instrument master per segment | `{segments:[...]}` → `202 {job_id}` | `RATE_LIMITED`, `UPSTREAM_ERROR` | Async |
| INS-02 | GET `/api/v1/instruments` | search/list `?q&segment&type&cursor&limit` | — → `CursorPage[Instrument]` | — | Sync |
| INS-03 | GET `/api/v1/instruments/{id}` | instrument detail (security_id, lot, tick, expiry…) | — → `Instrument` | `NOT_FOUND` | Sync |
| INS-04 | GET `/api/v1/watchlists` | list watchlists | — → `CursorPage[Watchlist]` | — | Sync |
| INS-05 | POST `/api/v1/watchlists` | create | `{name, instrument_ids?}` → `Watchlist` (201) | `INVALID_PARAMS`, `CONFLICT` (dup name) | Sync |
| INS-06 | GET `/api/v1/watchlists/{id}` | detail with instruments | — → `Watchlist` | `NOT_FOUND` | Sync |
| INS-07 | PUT `/api/v1/watchlists/{id}` | rename / reorder / replace members | `{name?, instrument_ids?}` → `Watchlist` | `NOT_FOUND`, `INVALID_PARAMS` | Sync |
| INS-08 | DELETE `/api/v1/watchlists/{id}` | delete | — → `204` | `NOT_FOUND` | Sync |

### Market data (`MD-*`)

| ID | Method & path | Purpose | Request → Response | Errors | Sync/Async |
|---|---|---|---|---|---|
| MD-01 | GET `/api/v1/market-data/coverage` | instrument × timeframe coverage matrix (counts, first/last ts, completeness %) | `?instrument_ids&timeframe` → `CoverageResponse{cells:[...]}` | — | Sync |
| MD-02 | POST `/api/v1/market-data/ingest` | start an ingest job | `{instrument_ids, timeframe, from, to, on_gap: fill\|skip}` → `202 {job_id}` | `INVALID_PARAMS` (range/type), `CONFLICT` (duplicate active job — see race notes) | Async |
| MD-03 | GET `/api/v1/market-data/ingest/{job_id}` | ingest progress (alias of SYS-04 scoped to ingest) | — → `JobRecord{progress, rate, eta, stage}` | `NOT_FOUND` | Sync |
| MD-04 | GET `/api/v1/market-data/candles` | candles for chart/backtest input | `?instrument_id&timeframe&from&to&limit` → `CursorPage[Candle]` | `INVALID_PARAMS` | Sync |
| MD-05 | GET `/api/v1/market-data/gaps` | detected gaps | `?instrument_id&timeframe` → `CursorPage[Gap]` | — | Sync |
| MD-06 | GET `/api/v1/market-data/quality` | quality checks (zero-volume, OHLC violations, dup/out-of-order stamps) | `?check&severity` → `CursorPage[QualityFinding]` | — | Sync |
| MD-07 | POST `/api/v1/market-data/corporate-actions` | record a split/bonus so DAILY volume is re-based in backtests (`factor` = new shares per old: 10:1 split = 10, 1:1 bonus = 2) | `{symbol, ex_date, kind: split\|bonus, factor, note?}` → `CorporateAction` (201) | `INVALID_PARAMS`, `CONFLICT` (same symbol/date/kind) | Sync |
| MD-08 | GET `/api/v1/market-data/corporate-actions` | recorded actions `?symbol` | — → `{items:[CorporateAction]}` | — | Sync |
| MD-09 | DELETE `/api/v1/market-data/corporate-actions/{id}` | delete a recorded action | — → `204` | `NOT_FOUND` | Sync |
| MD-10 | GET `/api/v1/market-data/volume-anomalies` | suggestions: persistent steps in RAW daily volume that look like an unrecorded split/bonus `?symbol&window=10&min_ratio=1.8`; each item has `ratio`, `suggested_factor` (nearest common factor or null) and `already_recorded`. A step can also be genuine news/index inclusion — confirm before recording | — → `{symbol, items}` | `NOT_FOUND` (no daily bars) | Sync |

### Data sync (`SYN-*`, M32)

Background sync of Dhan bars (planner → `sync_tasks` queue → worker) and the provisional live capture (`live.db`). Both are off by default (`data_sync.enabled`, `data_sync.live_capture` in SET-*).

| ID | Method & path | Purpose | Request → Response | Errors | Sync/Async |
|---|---|---|---|---|---|
| SYN-01 | GET `/api/v1/data/sync` | sync state and progress | — → `{state: off\|current\|syncing\|paused\|waiting_token\|cooldown\|budget_exhausted\|error, enabled, live_capture, paused, leader, tasks:{queued, leased, done, failed, waiting_token, cancelled}, progress:{done_today, open, total}, budget:{used, allotment, left, day}, cooldown_until, cooldown_reason, last_eod_date, last_universe_refresh, last_run:{trigger, started_at, finished_at, planned, done, failed, state, note}\|null, live:{running, day?, feed?, connected?, instruments?, seen?, last_bar?, late_ticks?, last_refresh}, timeframes:[{tf, series, last_official, open, failed, done_today}], rebases:[{id, symbol, tf, state, updated_at}] (newest 10), provisional_days:[{day, series, bars, official_failed, gaps}], agreement:[{day, series, both_bars, close_within_tick, live_bars, official_bars, live_volume, official_volume, close_match_pct, volume_ratio}]}`. `state` precedence: paused › waiting_token › cooldown › budget_exhausted / syncing (only while a process works the queue: auto-sync on or a leader holds the lease) › error (any failed task, also when off) › off › current | — | Sync |
| SYN-02 | POST `/api/v1/data/sync/run` | catch up now; header `Idempotency-Key`. The leading server plans at once (`mode: planned`); with no leader a one-shot pass starts in the background (`mode: started`) | — → `{mode, leader}` | `INVALID_PARAMS` (no key), `CONFLICT` (paused; another process holds the sync lease; key reused) | Async |
| SYN-03 | POST `/api/v1/data/sync/pause` | stop leasing tasks and skip the EOD/start trigger (a task in flight finishes; `algod data-sync --once` still runs); header `Idempotency-Key` | — → `{paused: true}` | `INVALID_PARAMS` (no key) | Sync |
| SYN-04 | POST `/api/v1/data/sync/resume` | undo a pause; header `Idempotency-Key` | — → `{paused: false}` | `INVALID_PARAMS` (no key) | Sync |
| SYN-05 | GET `/api/v1/data/sync/tasks` | queue rows, newest first `?state&limit` (≤ 500) | — → `{items:[{id, security_id, symbol, segment, instrument, tf, window_start, window_end, kind, priority, state, attempts, last_error, created_at, updated_at}]}` | `INVALID_PARAMS` (unknown state) | Sync |
| SYN-06 | POST `/api/v1/data/sync/tasks/{id}/retry` | a failed, cancelled or token-parked task back to `queued` | — → `{id, state: "queued"}` | `NOT_FOUND`, `CONFLICT` (task not retryable) | Sync |
| SYN-07 | GET `/api/v1/data/live/bars` | today's 1-minute bars `?symbol&from` (ISO; naive = IST): official where published, else provisional | — → `{symbol, security_id, items:[{time (UTC Z), open, high, low, close, volume, source: official\|intraday_fetch\|ws, provisional, gap_before, official_failed}]}` | `NOT_FOUND` (unknown symbol), `INVALID_PARAMS` (bad `from`) | Sync |
| SYN-08 | GET `/api/v1/settings/data-sync` | the `data_sync` settings | — → `{settings:{enabled, live_capture, eod_ready_time, intraday_gap_fill, fno_same_day, ltt_epoch, background_rate, daily_allotment, live_universe, timeframes, backfill_cap}, defaults:{…same keys}}` | — | Sync |
| SYN-09 | PUT `/api/v1/settings/data-sync` | change some of them (partial body); the worker, scheduler and live capture follow at their next tick (≤ 30 s) | `{enabled?: bool, …}` → as SYN-08 | `INVALID_PARAMS` (unknown key; bool not true/false; `eod_ready_time` outside 15:30–23:59; `background_rate` outside 0.1–3; `daily_allotment` outside 0–98,000; `backfill_cap` outside 0–2,000; `timeframes` not a non-empty subset of daily/5m/1m; `ltt_epoch` not ist_as_utc/utc; bad universe name) | Sync |

### Market display (`MKT-*`)

| ID | Endpoint | Purpose | Request → Response | Errors | Mode |
|---|---|---|---|---|---|
| MKT-01 | GET `/api/v1/market/indices` | NIFTY / BANKNIFTY / INDIA VIX for the UI index strip, from Dhan `marketfeed/ohlc` on `IDX_I` (security ids 13 / 25 / 21 from the instrument master). Read-only display data. Cached 5 s server-side because Dhan allows 1 req/s and the engine's quote feed shares it. `ltp`, `prev_close`, `change`, `change_pct` are decimal strings or `null` when Dhan returned nothing for that index (never `0`) | — → `{items:[{symbol, name, security_id, ltp, prev_close, change, change_pct}], as_of, source:"dhan"}` | `PRECONDITION_FAILED` (412, no credentials), Dhan upstream errors per `BRK-*` mapping | Sync |
| MKT-02 | GET `/api/v1/market/session?date=` | The NSE session of an IST date (default today) from the calendar: holidays, weekends, special sessions (Muhurat). `state` (`PRE-OPEN`/`OPEN`/`CLOSED`) is set only for today, else `null`. The Monitor's market-hours panel uses it and falls back to weekday rules (marked "calendar unavailable") if the call fails | — → `{date, is_trading_day, special, reason, pre_open, open, close, state}` (times `HH:MM` IST or `null`) | `BAD_DATE` (400) | Sync |
| DHL-01 | GET `/api/v1/data/health` | Is the data current? Per dataset (Dhan daily / 5-min bars, each NSE archive, press releases, F&O minute cache): last date stored, expected last trading day, lag in trading days, errors in the last 30 days of the ingest log. `status`: green = current, amber = 1 trading day behind, red = 2+ behind or an ingest error, missing = nothing stored, info = not date-comparable. Dhan stores use the date half the symbols have reached (a partial fetch reads stale), plus `newest_date`, `behind`, `symbols`, `rows`, `first_date` (the bar-store inventory). `monitored` = refreshed by the nightly job; only monitored datasets turn `summary` red/amber. `nightly` = last `algod nightly` run (state, steps, log tail, next run, LaunchAgent installed); `token` = Dhan token validity; `report` = latest `data-check-*.txt`. Read-only; the bar-store scan is cached per file | — → `{as_of, datasets[], nightly, token, report, summary:{status, red[], amber[]}}` | — | Sync |
| DHL-02 | GET `/api/v1/data/health/{dataset}?days=60` | Coverage calendar of one NSE archive dataset (per day: `ok`/`no_session`/`not_published`/`error`/`missing` = trading day never fetched/`closed`) plus status counts, errors, duplicate keys and per-row quality flags | — → `{dataset, start, end, coverage[], counts, errors[], duplicates, violations[], rows, last_fetch}` | `NOT_FOUND` (404, unknown dataset) | Sync |
| DHL-03 | GET `/api/v1/data/reports/{name}` | Text of one `data-check-YYYY-MM-DD.txt` report (name is validated; nothing else is served) | — → text/plain | `NOT_FOUND` (404) | Sync |
| DHL-04 | GET `/api/v1/data/metrics?days=7` | What the data commands did lately, from the `data_runs` ledger: per command runs, failed runs, requests, rows written, failed items, last exit code, mean duration; `totals`; and `lag[]` (every dataset's status and lag in trading days) for the lag-SLO view. Read-only | — → `{window_days, since, by_command[], totals, lag[]}` | — | Sync |

### Data commands (`CMD-*`, M33)

The F6 COMMANDS tab. A run is `algod <command> <argv>` (or a `make data-*` recipe: its steps in order) started by the
server as its **own process group**, no shell, argv built only from validated fields; output goes to
`data/logs/ui/<command>-<utc>.log`. It is a job of kind `command` (pid, argv and log path in the job's params) and
**survives a server restart**: on start the server re-attaches to runs still marked `running` (process alive → keeps
tailing; gone → result from the run's exit file; no exit file → `interrupted`). Pre-checks refuse a run the command
would refuse anyway: the same command already running from the dashboard, any non-read-only command while the nightly
runs, a bulk-lock command while another process holds the Dhan bulk-fetch lock (holder named), a market-hours command
outside the session unless `force` is set, a Dhan command with no or an expired token. A dry run skips the lock checks.
Risky commands (`data-freeze-legacy`, `nse-layout migrate|finalize|compact`, `constituents-apply`, `universe-lock`,
`generate-launchd`, and recipes containing one) need `confirm` = the command's name and are written to `audit_log`
(`data_command.run`). Run fields: `{job_id, command, recipe, argv[][], preview[], fields, risky, status:
queued|running|completed|failed|cancelled|interrupted, progress, created_at, finished_at, error, cancel_requested,
exit_code, meaning, summary:{requests, written, skipped, failed, holes}|null, steps:[{argv, pid, exit_code, started_at,
ended_at}]|null, log_file, pid}` (`pid` = the run's process-group leader).

| ID | Endpoint | Purpose | Request → Response | Errors | Mode |
|---|---|---|---|---|---|
| CMD-01 | GET `/api/v1/data/commands` | Every runnable command: schema from the `algod` parser (`args:[{name, flag, kind: str\|int\|float\|bool\|date\|choice, help, choices, default, required, multiple, positional, min, max}]`) and catalog facts (group, source, typical duration, automated-by, needs token, lock, read-only, market hours, risk, dry run), its newest run from the `data_runs` ledger or a dashboard job, and its active dashboard run; the recipes; what is excluded and why; the pre-check facts | — → `{groups[], commands:[{name, help, group, source, duration, automated, needs_token, lock, read_only, market_hours, market_hours_when, risk, risk_when, dry_run, args[], last_run:{started_at, ended_at, exit_code, state, source: ledger\|dashboard, job_id}\|null, active_job}], recipes:[{name, help, duration, report, steps[], risky, last_run, active_job}], excluded:[{name, reason}], context:{market_open, nightly_running, bulk_lock_holder, token, active}}` | — | Sync |
| CMD-02 | POST `/api/v1/data/commands/{name}/runs` | Start a command, detached; header `Idempotency-Key` | `{fields?: {<arg name>: value}, confirm?: string}` → run | `INVALID_PARAMS` (no key; unknown field or body key; bad type, range, date or choice; a value starting with `-` or holding a shell or control character; risky without `confirm`), `NOT_FOUND` (not in the catalog), `CONFLICT` (409: already running, nightly running, bulk lock held, key reused), `PRECONDITION_FAILED` (412: market closed, token missing or expired) | Async |
| CMD-03 | GET `/api/v1/data/commands/runs?command&state&limit` | Dashboard runs, newest first (≤ 500), each with `ledger[]` = its steps' `data_runs` rows (matched by pid); with `command` also `ledger[]` = that command's last 20 ledger rows from any origin | — → `{items:[run + ledger[]], ledger[]}` | `INVALID_PARAMS` (unknown state) | Sync |
| CMD-04 | GET `/api/v1/data/commands/runs/{job_id}?offset` | One run with at most 64 KiB of its log: the end, or from `offset` (`next_offset` pages on); secrets redacted | — → run + `log:{offset, next_offset, size, truncated, text}` | `NOT_FOUND` | Sync |
| CMD-05 | POST `/api/v1/data/commands/runs/{job_id}/cancel` | SIGTERM to the run's process group; SIGKILL after 20 s; the run ends `cancelled` | — → run | `NOT_FOUND`, `CONFLICT` (finished) | Sync |
| CMD-06 | GET `/api/v1/data/status?section` | `algod data-status --json`: every dataset's freshness and quality by section (repeat `section` for several) | — → `{as_of, summary, sections:{bars\|nse\|fno\|press\|margins\|reference\|nightly: …}}` | `INVALID_PARAMS` (unknown section) | Sync |
| CMD-07 | POST `/api/v1/data/recipes/{name}/runs` | Run a recipe (`data-update` = `nightly`, `data-nse`, `data-dhan`, `data-releases`, `data-check` (log copied to `data/reports/data-check-<today>.txt`), `data-fno`, `data-universe`, `data-everything`) as one job; a failing step does not stop the later ones; header `Idempotency-Key` | `{confirm?}` → run | as CMD-02 | Async |

### Strategies (`STR-*`)

| ID | Method & path | Purpose | Request → Response | Errors | Sync/Async |
|---|---|---|---|---|---|
| STR-01 | GET `/api/v1/strategies` | registered plugins (metadata only) | — → `CursorPage[StrategySummary]` (`{strategy_id, name, version, summary, has_params_schema, timeframes}`; `timeframes` [] = any) | — | Sync |
| STR-02 | GET `/api/v1/strategies/{id}` | detail | — → `StrategyDetail` | `NOT_FOUND` | Sync |
| STR-03 | GET `/api/v1/strategies/{id}/schema` | **JSON Schema (draft 2020-12)** of the parameter model + ui hints | — → `{schema: {...}, defaults: {...}, version}` | `NOT_FOUND` | Sync |
| STR-04 | GET `/api/v1/strategies/{id}/presets` | list presets | — → `CursorPage[Preset]` | `NOT_FOUND` | Sync |
| STR-05 | POST `/api/v1/strategies/{id}/presets` | save preset | `{name, params}` → `Preset` (201) | `INVALID_PARAMS` (schema validation), `CONFLICT` | Sync |
| STR-06 | PUT `/api/v1/strategies/{id}/presets/{preset_id}` | update | `{name?, params?}` → `Preset` | `NOT_FOUND`, `INVALID_PARAMS` | Sync |
| STR-07 | DELETE `/api/v1/strategies/{id}/presets/{preset_id}` | delete | — → `204` | `NOT_FOUND` | Sync |

### Backtests (`BT-*`)

| ID | Method & path | Purpose | Request → Response | Errors | Sync/Async |
|---|---|---|---|---|---|
| BT-01 | POST `/api/v1/backtests` | queue a backtest (full config, schema-validated) | `BacktestRequest` (incl. `to` optional — default the last session whose official bars are settled (M32.7: today from 16:15 IST, else the previous trading day); `include_provisional` default false: live provisional bars are opt-in and never used by gate runs; `sizing`, `fill_model`, `adjust_volume` default true: re-base daily volume for recorded corporate actions; `universe` `{name?, min_adv_inr, min_price, adv_window}`: restrict tradable symbols by a stored point-in-time universe and/or liquidity floors; `fno` block below; `symbols` may be empty when `fno` or `universe.name` is present — a universe then expands to every member over the window, at most 1,000 (a hand-picked list: 200); each symbol's segment is resolved from the instrument master, keeping the requested segment when the master has it) → `202 {run_id, job_id}` | `INVALID_PARAMS` (field errors in `details`), `PRECONDITION_FAILED` (no data), `HOLDOUT_LOCKED` (409: a pre-registered strategy's window reaches its locked hold-out before the prereg passed §6.2) | Async |
| BT-02 | GET `/api/v1/backtests` | run history `?strategy&status&cursor` | — → `CursorPage[BacktestRunSummary]` | — | Sync |
| BT-03 | GET `/api/v1/backtests/{id}` | run detail incl. **stored input config, data_version_hash, code_git_hash** | — → `BacktestRunDetail` | `NOT_FOUND` | Sync |
| BT-04 | GET `/api/v1/backtests/{id}/trades` | trade list `?cursor` | — → `CursorPage[BacktestTrade]` | `NOT_FOUND` | Sync |
| BT-05 | GET `/api/v1/backtests/{id}/equity` | equity curve points | `?timeframe=1d` → `CursorPage[EquityPoint]` | `NOT_FOUND` | Sync |
| BT-06 | GET `/api/v1/backtests/{id}/metrics` | metrics + breakdowns (year/month/dow/IS-OOS) | — → `MetricsResponse` | `NOT_FOUND` | Sync |
| BT-07 | GET `/api/v1/backtests/{id}/export` | CSV export (`trades\|equity\|metrics`) | `?what=trades` → `text/csv` (streamed) | `NOT_FOUND` | Sync |
| BT-08 | POST `/api/v1/backtests/{id}/clone` | clone with param overrides → new run | `BacktestRequest` (partial overrides) → `202 {run_id, job_id}` | `NOT_FOUND`, `INVALID_PARAMS` | Async |
| BT-09 | GET `/api/v1/backtests/compare` | side-by-side metrics `?ids=a,b,c` (≤ 6) | — → `{runs:[{id, config, metrics}]}` | `INVALID_PARAMS` | Sync |
| BT-10 | DELETE `/api/v1/backtests/{id}` | delete run + artifacts | — → `204` | `NOT_FOUND` | Sync |
| BT-11 | POST `/api/v1/backtests/{id}/monte-carlo` | resample a finished run (`method` shuffle\|bootstrap\|block, `source` trades\|daily, `n_sims`, `seed`, `dd_threshold`) | `MonteCarloRequest` → final-return and max-drawdown percentiles, `prob_loss`, `prob_drawdown_exceeds` | `NOT_FOUND`, `INVALID_PARAMS` (< 2 returns, bad method) | Sync |
| BT-12 | GET `/api/v1/backtests/{id}/analytics` | post-run analytics `?window=63` (2–500 days): `rolling` Sharpe/vol, `benchmark` (beta, alpha, correlation, tracking error, information ratio, up/down capture; needs the run's `benchmark`), `regimes` (trend bull/bear and volatility high/low from the benchmark, else the first traded symbol), `excursions` (MAE/MFE/capture per trade + summary), `costs` (ideal → slippage → charges → net) | — → analytics JSON | `NOT_FOUND`, `INVALID_PARAMS` | Sync |

### Research runs (`RES-*`)

**Research discipline (BT-01, BT-08, RES-01).** `docs/research/prereg/registry.json` maps a strategy to its prereg and hold-out start. For a registered strategy a run whose `to` reaches the hold-out is refused with `HOLDOUT_LOCKED` unless the prereg has a recorded §6.2 pass and no final run (the read is then logged as `ui-holdout-read`); a failed or spent prereg stays locked. Every accepted run appends one research-ledger row (`run=ui`) per distinct configuration (same hash as the CLI), so dashboard runs count as trials for the Deflated Sharpe; a repeat adds none. A strategy without a prereg is not blocked, but a run that reaches the default hold-out is flagged in its warnings; the 202 body carries `holdout_read`.

Optimisation and walk-forward reuse the BT-01 request (`base`) so costs, sizing, fill model and risk match a normal backtest. Artifacts live in `<data_dir>/research/<run_id>.json` with config/code/data hashes; the same `seed` re-runs identically. Significance statistics use returns **in excess of the platform risk-free proxy**, the same basis as the Sharpe objective.

| ID | Method & path | Purpose | Request → Response | Errors | Sync/Async |
|---|---|---|---|---|---|
| RES-01 | POST `/api/v1/research` | queue a run: `kind` optimize\|walk_forward, `base`, `param_ranges` (`{min,max,step}` or `{values}`), `method` grid\|random, `max_iterations`, `objective` sharpe\|sortino\|total_return\|calmar\|profit_factor\|expectancy, `seed`, optimize: `holdout_pct` (< 50); walk-forward: `n_windows` 2–20, `train_ratio` 0.3–0.9, `wf_mode` rolling\|anchored, `purge_bars` | `ResearchRequest` → `202 {run_id, job_id}` | `INVALID_PARAMS` (unknown param, bad range/objective), `PRECONDITION_FAILED` (unknown strategy, no data), `HOLDOUT_LOCKED` (409, pre-registered strategy over its locked hold-out) | Async |
| RES-02 | GET `/api/v1/research` | history, newest first | — → `{items:[{run_id, kind, strategy_id, symbols, objective, best_objective, oos_sharpe, created_at}]}` | — | Sync |
| RES-03 | GET `/api/v1/research/{id}` | optimize: `trials`, `best`, `overfitting` (`deflated_sharpe`, `psr_vs_zero`, `expected_max_sharpe`, `pbo`, `plateau_score`), `sensitivity`, `holdout`; walk-forward: `folds`, `summary` (`degradation_ratio`, `oos_sharpe`, …), `param_stability`, `oos_equity` | — → artifact JSON | `NOT_FOUND` | Sync |
| RES-04 | DELETE `/api/v1/research/{id}` | delete artifact | — → `204` | `NOT_FOUND` | Sync |
| RES-05 | GET `/api/v1/research/binding` | the strategy's pre-registration binding: `?strategy_id` → `{prereg, holdout_start, status (open\|passed\|failed\|spent), trials_recorded}` (nulls when unregistered) | — → object | — | Sync |
| RES-06 | POST `/api/v1/research/trial-preview` | what submitting a request would do, before submit: `{kind: backtest\|research, request}` → `{prereg, status, holdout_start, reads_holdout, locked, reason, trials_recorded, new_trials}` | `INVALID_PARAMS` | Sync |
| RES-07 | GET `/api/v1/research/preregs` | The research pipeline, read from the files that hold it (no second source of truth): one card per `docs/research/prereg/<id>.md` (title, owner approval date, kind `signal`/`strategy`, outcome `draft`/`open`/`passed`/`accepted`/`failed`/`spent`, stage steps, ledger trial count, §6.1 result, the §6.2 checks of the latest report as value vs bar, linked reports), the accepted-signal register (`signals.md`) and the hold-out status per bound strategy (`registry.json` + ledger). Read-only | — → `{preregs[], register[], holdout:{default_start, strategies[]}}` | — | Sync |
| RES-08 | GET `/api/v1/research/preregs/{prereg}/document` | A prereg rendered to HTML (everything escaped; only headings, lists, tables, code, bold/italic and http(s) links are produced; relative links are text) | — → `{id, title, html}` | `NOT_FOUND` (404) | Sync |
| RES-09 | GET `/api/v1/research/ledger?prereg=` | Ledger rows (config hash, not the config), counts by decision, `trials` (distinct configurations) for the prereg or `trials_by_prereg` | — → `{rows[], total, by_decision, trials?, trials_by_prereg?}` | — | Sync |
| RES-10 | GET `/api/v1/research/reports/{name}` | One `docs/research/reports/<name>.md` rendered as in RES-08; the name must be a plain `.md` file name | — → `{name, title, html}` | `INVALID_PARAMS` (400), `NOT_FOUND` (404) | Sync |

### Deployments — paper & live (`DEP-*`)

| ID | Method & path | Purpose | Request → Response | Errors | Sync/Async |
|---|---|---|---|---|---|
| DEP-01 | POST `/api/v1/deployments` | create deployment | `{strategy_id, mode: paper\|live, params, instrument_ids \| universe, capital, session, risk, sizing, fno?, allow_overnight?, timeframe?, source_run_id?}` → `Deployment` (201). `timeframe` (M31.3): one of the plugin's `timeframes` (`daily`, `1m`/`5m`/`15m`/`25m`/`60m`); omitted = its only one, else `5m`; the loop runs at it (`daily` = one decision a day on daily bars). `universe` = today's NSE_EQ members of a point-in-time universe. `source_run_id` links a backtest run; the deployment's `config_hash` is that run's (a hash sent by the client is ignored; only the gated path, LIB-10, stamps a §6.2 hash), and `tested` = the hash is a §6.2 pass of an underlying whose hold-out passed. `fno` is the same block as BT-01 (underlyings, options/futures, expiry_kind, expiry_code = nearest N expiries, offsets = strikes either side of ATM, allow_shorts, margins, exit days) and turns on the live option chain; each underlying must also be one of `instrument_ids`. `allow_overnight` (default false) lets CNC/MARGIN positions stay past square-off. `risk` takes the BT-01 risk fields, including `max_loss_per_structure_inr` (QS-RISK-05: the risk gate refuses a whole F&O leg group whose max loss at expiry — wing width × qty net of the credit — exceeds it, and any undefined-risk group while it is set; 0/unset = no cap; same rule in backtests). Alternatively `universe: "<name>"` with no `instrument_ids` takes today's members' NSE_EQ instruments | `INVALID_PARAMS` (strategy schema), `PRECONDITION_FAILED` (live blocked) | Sync |
| DEP-02 | GET `/api/v1/deployments` | list `?mode&status` | — → `CursorPage[Deployment]` | — | Sync |
| DEP-03 | GET `/api/v1/deployments/{id}` | detail (state, config, heartbeat, risk snapshot) | — → `Deployment` | `NOT_FOUND` | Sync |
| DEP-04 | POST `/api/v1/deployments/{id}/start` | start (live = pre-flight + confirm token); also resumes a paused one | paper: `{}`; live: `{confirm_token}`; a **resume** also needs `{reason}` (M23.3, ≥ 5 chars, else `400 INVALID_PARAMS`) → `Deployment` | `PRECONDITION_FAILED` (pre-flight fail / stale token), `CONFLICT` (already running), `FORBIDDEN` (live disabled) | Sync (worker start is async internally) |
| DEP-05 | POST `/api/v1/deployments/{id}/pause` | pause new entries; keep managing open positions | `{reason}` (M23.3: required, ≥ 5 chars; stored in the journal and `audit_log`) → `Deployment` | `NOT_FOUND`, `CONFLICT` (not running) | Sync |
| DEP-06 | POST `/api/v1/deployments/{id}/stop` | stop worker (square-off per config) | `{square_off?: bool, reason}` (M23.3: reason required) → `Deployment` | `NOT_FOUND`, `CONFLICT` | Sync |
| DEP-07 | GET `/api/v1/deployments/{id}/preflight` | checklist: token, IP, funds, risk limits, market open, kill switch | — → `PreflightResponse{checks:[{id, passed, detail}]}` | `NOT_FOUND` | Sync |
| DEP-08 | GET `/api/v1/deployments/{id}/orders` | orders for this deployment `?cursor` | — → `CursorPage[Order]` | `NOT_FOUND` | Sync |
| DEP-09 | GET `/api/v1/deployments/{id}/positions` | positions snapshot | — → `Position[]` | `NOT_FOUND` | Sync |
| PAR-6 | GET `/api/v1/deployments/{id}/structures` | open F&O leg groups (`leg_group_id`) parsed from the platform contract symbols (`NIFTY-29DEC2026-24000-CE`, `NIFTY-FUT-29DEC2026`): net credit, payoff max profit/loss (`null` = unbounded), breakevens, DTE, net Greeks (Black-Scholes with each leg's implied vol solved from its LTP; a leg with no usable LTP assumes 15 % and `greeks_basis` says `assumed`/`mixed`), `max_loss_cap`/`over_cap` from the deployment's `max_loss_per_structure_inr` | — → `{items: Structure[]}` | `NOT_FOUND` | Sync |
| PAR-6 | POST `/api/v1/deployments/{id}/structures/{group_id}/flatten` | close every leg of a group through the worker (risk gate, journal); short legs are bought back first and, if one fails, the long hedges are kept on; audited `structure.flatten` | — → `{group_id, symbols, results[]}` | `NOT_FOUND` (no open legs), `CONFLICT` (not running), `UPSTREAM_ERROR` 502 (some legs failed; `details.results`) | Sync |
| DEP-10 | GET `/api/v1/deployments/{id}/pnl` | intraday P&L series + lifetime and **today (IST)** figures (`today_realized`, `trading_day`) | `?since` → `PnlResponse` | `NOT_FOUND` | Sync |
| DEP-11 | GET `/api/v1/deployments/{id}/logs` | log tail `?cursor&level` | — → `CursorPage[LogEntry]` | `NOT_FOUND` | Sync |

Live confirmation flow (DEP-04, live): `GET DEP-07` → all checks pass →
`POST /api/v1/deployments/{id}/confirmations` (returns one-time
`confirm_token`, TTL 60 s, recorded in audit log) → `POST DEP-04` with token.
Both steps require `Idempotency-Key`.

### Orders & positions (`ORD-*`)

| ID | Method & path | Purpose | Request → Response | Errors | Sync/Async |
|---|---|---|---|---|---|
| ORD-01 | GET `/api/v1/orders` | unified blotter across modes `?mode&status&symbol&from&to&cursor` | — → `CursorPage[Order]` | — | Sync |
| ORD-02 | GET `/api/v1/orders/{id}` | detail incl. transition timeline | — → `OrderDetail` | `NOT_FOUND` | Sync |
| ORD-03 | POST `/api/v1/orders/{id}/cancel` | cancel a working order | `{}` → `Order` | `NOT_FOUND`, `CONFLICT` (terminal), `UPSTREAM_ERROR` | Sync |
| ORD-04 | POST `/api/v1/positions/flatten` | market-flatten position(s) | `{position_ids[], confirm: "SYMBOL"}` → `202 {job_id}` | `INVALID_PARAMS`, `CONFLICT` | Async |
| ORD-05 | GET `/api/v1/orders/count` | exact order count `?mode&status&deployment_id&from&to` (the page endpoint caps at 200 rows) | — → `{count, rejected}` | `INVALID_PARAMS` | Sync |

### Risk (`RSK-*`)

| ID | Method & path | Purpose | Request → Response | Errors | Sync/Async |
|---|---|---|---|---|---|
| RSK-01 | GET `/api/v1/risk/limits` | current limits + usage | — → `RiskLimits` | — | Sync |
| RSK-02 | PUT `/api/v1/risk/limits` | update limits (all modes): `max_daily_loss`, `max_open_positions`, `max_orders_per_day`, `max_position_value`, plus the **portfolio limits** `max_total_capital` (sum of the capital of active deployments; a start that would exceed it is refused with `PRECONDITION_FAILED` before any state change) and `max_symbol_concentration_pct` (gross value in one symbol across ALL active deployments, as % of their combined capital; enforced on every exposure-increasing order by each deployment's risk gate, reads the other deployments' recorded positions from the database, never blocks a reducing order); `usage` reports `active_deployments` and `committed_capital` | `RiskLimitsRequest` → `RiskLimits` | `INVALID_PARAMS` | Sync |
| RSK-03 | POST `/api/v1/risk/kill-switch/engage` | engage global kill switch | `{reason}` → `RiskState` | `INVALID_PARAMS` (reason required) | Sync |
| RSK-04 | POST `/api/v1/risk/kill-switch/release` | release (requires reason; audited) | `{reason}` → `RiskState` | `PRECONDITION_FAILED` (live release blocked without pre-flight re-check) | Sync |
| RSK-05 | GET `/api/v1/risk/events` | kill-switch trips, limit breaches, risk rejects `?type&cursor` | — → `CursorPage[RiskEvent]` | — | Sync |
| RSK-08 | GET `/api/v1/risk/breakers` | M21 drawdown breakers from peak equity (`deployment_pnl`) of **live** deployments only (paper never trips or is blocked): `account` 15 %, `equity` sleeve 15 %, `fno` sleeve 20 %. Also evaluated every 15 s by the deployment monitor: a trip queues one alert and **pauses every running live deployment in its scope** (account = all live); live start/resume is refused (`412`) while tripped | — → `{items: [{scope, label, limit_pct, peak_equity, peak_date, current_equity, drawdown_pct, inr_to_stop, tripped, tripped_at, release_phrase}]}` | — | Sync |
| RSK-09 | POST `/api/v1/risk/breakers/{scope}/release` | release a tripped breaker; peak resets to current equity; audited `breaker.release`; paused deployments stay paused until resumed | `{typed: "RELEASE-<SCOPE>", reason (≥ 10 chars)}` → breaker | `INVALID_PARAMS`, `NOT_FOUND` (scope), `CONFLICT` (not tripped) | Sync |
| RSK-07 | GET `/api/v1/risk/daily` | today's (IST) P&L per streamed-state deployment and the **worst single loss** — what the DAILY LOSS gauge compares with `max_daily_loss` (the engine enforces that limit per deployment: realized-today + unrealized) | — → `{trading_day, worst_loss, worst_deployment_id, deployments[]}` | — | Sync |

### Settings & alerts (`SET-*`, `ALR-01`)

| ID | Method & path | Purpose | Request → Response | Errors | Sync/Async |
|---|---|---|---|---|---|
| SET-01 | GET `/api/v1/settings` | sanitized settings (secrets masked or absent) + defaults + calendar slice + `fno_margin_sample` (latest Dhan F&O margin sample: date, per-underlying rates by product, or null; M26.5) | — → `SettingsResponse` | — | Sync |
| SET-02 | PUT `/api/v1/settings` | update defaults (timezone display, capital, session defaults) | `SettingsRequest` → `SettingsResponse` | `INVALID_PARAMS` | Sync |
| SET-03 | GET `/api/v1/settings/cost-model` | per-segment charge schedule | — → `CostModelResponse` | — | Sync |
| SET-04 | PUT `/api/v1/settings/cost-model/{segment}` | update one segment's charges | `CostSegmentRequest` → `CostSegment` | `INVALID_PARAMS` | Sync |
| SET-05 | DELETE `/api/v1/settings/cost-model/{segment}` | reset segment to defaults | — → `CostSegment` | `NOT_FOUND` | Sync |
| SET-06 | GET `/api/v1/settings/alerts` | alert config | — → `AlertSettings` | — | Sync |
| SET-07 | PUT `/api/v1/settings/alerts` | update alert config | `AlertSettingsRequest` → `AlertSettings` | `INVALID_PARAMS` | Sync |
| SET-08 | POST `/api/v1/settings/alerts/test` | send test email | `{recipient?}` → `{sent_at}` | `UPSTREAM_ERROR` (SMTP) | Async (job) |
| ALR-01 | GET `/api/v1/alerts` | alert history `?status&severity&cursor` | — → `CursorPage[AlertRecord]` | — | Sync |

### Additions made while building (not in the original plan)

| ID | Method & path | Purpose |
|---|---|---|
| DEP-12 | POST `/api/v1/deployments/{id}/confirmations` | live step 2: body `{typed: "<strategy_id> LIVE"}` → one-time `confirm_token` (60 s, audited). Requires a green pre-flight; `Idempotency-Key` |
| DEP-13 | GET `/api/v1/deployments/{id}/drift` | compare a paper/live deployment with a finished backtest over the deployment's own calendar window: `live` and `backtest` metrics (trades, win rate, avg net P&L, avg charges, avg slippage bps, trades/day) and `flags` (`slippage`, `costs`, `trade_count`, `win_rate`, `expectancy`, `strategy`; levels info/warn/bad; fewer than 5 live trades → a single `sample` info flag) | `?run_id=` (required) → `{comparable, reason, window, live, backtest, flags}` | `NOT_FOUND` (deployment or run) | Sync |
| DEP-14 | POST `/api/v1/deployments/{id}/size` | M23.3: set the **size factor** (0, 1] that scales new entries (whole lots, rounded down; under one lot → skipped and journaled); exits and the closing part of a reversal are never cut. Read by the running loop within 10 s | `{size_factor, reason}` (Idempotency-Key) → `Deployment` (`size_factor`) | `400 INVALID_PARAMS` (no reason / factor outside (0, 1]), `NOT_FOUND` | Sync |
| (M23.1) | `Deployment` fields | `size_factor` (1 unless reduced) and `edge`: the edge-decay monitor's last judgement — `{status: no_band\|warming\|inside\|above\|below, sessions, cum_return?, p5?, p95?, breaches?, halved_on?, stopped_on?, judged_session}` (null until a session is judged). Halving and stopping are audited as `deployment.size_factor` / `deployment.stop` with actor `edge-monitor` | — | — | — |
| DEP-04 (live) | POST `/api/v1/deployments/{id}/start` | body `{confirm_token}`; errors: `403 FORBIDDEN` (live flag off), `412` (any gate failed — `details.checks` lists them), `409` (already active). Resuming a paused live deployment re-runs the gates, not the token |
| DEP-06 (stop) | POST `.../stop` | body `{square_off?: bool, reason}` — `false` leaves positions open (paper restores them on restart; live leaves them at the broker) |
| RSK-03/04 | kill switch | engage body `{reason, layers?: [1,2,3], confirm?: "KILL"}`; release body `{reason, confirm?: "RELEASE"}` — with live exposure release needs `RELEASE` and a clean fresh reconciliation (`412` otherwise) |
| RSK-05 | GET `/api/v1/risk/events` | `type` ∈ `kill_switch`, `limit_breach` (daily/weekly loss, order caps, max positions, rate, per-trade, live caps), `risk_reject` |
| REC-01 | GET `/api/v1/broker/reconciliation` | live reconciliation state `match\|mismatch\|acknowledged\|pending` + `stale` (> 5 min) |
| REC-02 | POST `/api/v1/broker/reconciliation/run` | pull broker positions/orders now and diff against local live deployments |
| REC-03 | POST `/api/v1/broker/reconciliation/acknowledge` | body `{actor, note ≥ 10 chars}`; accepts exactly the current diff set (audited, invalidated by any change); unknown working broker orders cannot be acknowledged |
| STR-08 | GET `/api/v1/strategies/{id}/promotion` | `{sessions, untested_sessions, required_sessions, min_session_minutes, review, passed, paper_checks}`; `paper_checks` (M31.4): `{applies, deployments:[{deployment_id, gate, trades, measured_fills, window, baseline:{run_id, job_id, window, state}, paper_slippage_bps, model_slippage_bps, slippage_ratio, flags, blocked}], blocked, bad_flags, needs_explanation, slippage_limit, min_trades, explanation_min}` — `applies` false for a strategy without a prereg; `review` carries `drift_explanation` and the `paper_checks` summary recorded with it |
| STR-11 | POST `/api/v1/strategies/{id}/promotion/baseline` | M31.4: queue the baseline backtest (the gated config over the paper window, warmed up on earlier bars via BT `trade_start`) of each gated paper deployment whose baseline is missing, failed or stale → 202 `{items:[{deployment_id, queued, run_id?, job_id?, window?, why?}]}`; 409 `HOLDOUT_LOCKED` while the prereg's hold-out is still locked |
| STR-09 | POST `/api/v1/strategies/{id}/promotion/review` | `{decision: approve\|reject, reviewer, notes ≥ 10, drift_explanation?}`; approve needs the required sessions (`412`) and, for a strategy with a prereg (M31.4), its paper checks: ≥ 5 paper trades and measured (quote-touch) fills on the newest gated deployment of each line, average measured slippage ≤ 1.5× the baseline's modelled slippage, a finished baseline covering the paper window (`412` with `details.blocked`); a 'bad' drift flag needs `drift_explanation` ≥ 20 characters (`412` with `details.bad_flags`), stored with the review |
| ORD-04 | POST `/api/v1/positions/flatten` | `position_ids` = `"<deployment_id>:<symbol>"`; `confirm` = the symbol (one position) or `ALL` (several) |

Order fills expose `ref_price`, `slippage` and `slippage_bps` (positive = worse than the price when the order was sent).
`GET /api/v1/orders` covers paper and live (backtest orders are `BT-04` artifacts). `SET-08` returns `412` without SMTP credentials.

### Real-time (`RT-01`)

**RT-01** — `WS /api/v1/ws/stream?channels=jobs,deployment,positions,pnl,orders,market,system`

- Every frame: `{ "seq": 18421, "channel": "positions", "ts": "…Z", "type": "snapshot|delta|heartbeat", "data": {...} }`.
- **Gap detection**: client remembers last `seq`; a jump → send
  `{ "op": "resume", "from_seq": 18421 }` → server replays from its ring buffer
  (2 000 frames) or sends `type:"snapshot"` for that channel if too old.
- **Heartbeat**: server ping every 15 s (`type:"heartbeat"`, `channel:"all"`,
  `seq` = current without consuming it); client treats
  > 45 s silence as dead and reconnects with exponential backoff
  (1 s → 2 s → 4 s … max 30 s, jitter ±20 %), resuming from last `seq`.
- **Market ticks** are best-effort (droppable); `positions/orders/system`
  are never silently dropped (resume guarantees).
- Auth: first frame or query param carries the local API token.
- **Channel payloads (as built, M5):** `deployment` → `{deployment}` (full row on every state change);
  `positions` → `{deployment_id, positions[]}` (the **full** list, so frames are idempotent); `pnl` →
  `{deployment_id, realized, unrealized, equity, ts}`; `orders` → `{deployment_id, order}`. Snapshots:
  `deployment` `{items}`, `positions`/`pnl` `{by_deployment}`, `orders` `{items}`. Client rule: a snapshot
  sets the watermark; apply a delta only if `seq` > watermark (replay after a snapshot may carry older frames).
- **Summary streams (M32.26):** `system` carries `data_sync` → `{tasks:{state:n}, open, paused, last:{id, state, symbol?, tf?, kind?}|null}`;
  `market` carries `live_feed` → `{state, reason?, …}` (feed connection) and `live_capture` → `{event, …, status}` (`status` as
  SYN-01 `live`). Each stream sends at most **one delta per second** (latest wins; the last message of a burst follows within
  1 s), and the resume ring keeps only each stream's newest frame, so summary traffic can never push `orders` / `positions` /
  `deployment` deltas out of the 2 000-frame window. Snapshots: `system` adds `data_sync` (as above); `market` is
  `{live, feed}`. Because summary frames are coalesced, a client subscribed to them sees `seq` jumps that a resume answers
  with no extra frames — that is not data loss.
- **M1 note:** job progress is delivered by polling `SYS-03/04` (TanStack
  refetch while a job is active); `RT-01` itself lands with M2. The frame
  contract above still applies when it does.

## 4.3 Strategy plugin contract

See [Strategy plugins](../guides/strategy-plugins.md).

## 4.4 State machines (persisted, crash recovery on restart)

All four are stored in SQLite so a crash/restart reconstructs state; the
recovery routine on boot is specified per machine.

### Job (table `jobs`)

```
queued ──► running ──► completed
   │          ├──────► failed
   │          └──────► cancelled   (via SYS-05)
   └──────────────────► cancelled  (queued + cancel)
```
- The state is spelled `completed` in the code/API (not `succeeded`).
- Invariants: terminal states are absorbing; `progress_pct` monotonic 0→100;
  exactly one `started_at`, one terminal transition (guarded by a conditional
  `UPDATE … WHERE status='running'`).
- Recovery: on boot, `running` jobs whose worker lease is dead → `failed`
  with `error= "interrupted by restart"` (or requeued if `retryable=true`).
- Kind `command` (CMD-*, M33) runs in its own process and is not failed on boot: it is re-attached (still running) or
  settled from its exit file; with no exit file it ends `interrupted` (a sixth, terminal state used only by this kind).

### Backtest run (`backtest_runs.status` + job)

```
queued → running → completed | failed | cancelled
```
- Invariants: a run row exists before its job starts; artifacts written
  before status flips to `completed` (status is the commit point); a run whose
  job failed has no readable artifacts (best-effort cleanup).
- Recovery: job recovery above drives run status; `completed` runs are immutable.

### Deployment (`deployments.state`)

```
created ──► preflight ──► running ──► pausing ──► paused ──► stopping ──► stopped
   │            │            │                       │            │
   │            ▼            ▼                       ▼            ▼
   │        (failed)      errored ◄──────────────────────────────┘
   └──────────────────────────────────────────► stopped (never started)
```
- Allowed transitions: `created→preflight`, `preflight→running|failed`,
  `running→pausing|stopping|errored`, `pausing→paused|errored`,
  `paused→running|stopping`, `stopping→stopped|errored`,
  `errored→stopping|stopped` (cleanup), `stopped→preflight` (restart),
  `failed→preflight` (retry after fixing the pre-flight cause; decided 2026-12-01),
  `created|errored→stopped` (never started / cleanup).
- Invariants: live deployments only enter `running` from `preflight` with all
  checks passed + valid confirm token; at most one `running|pausing` deployment
  per `(strategy, mode)` (DB lease lock); kill switch forces
  `running→pausing` regardless of state machine input.
- Recovery on boot (paper, as built): any active deployment becomes `stopped` with
  `error="interrupted by restart"`; the operator presses Start (never auto-resumes).
  Spec for live (M6): any `running|pausing|stopping` deployment with a dead
  worker lease → reconcile positions vs broker first (see race notes), then
  state := `errored` with `error="restart reconciliation pending"`, and the
  operator (or auto-policy) drives it to `stopping`.

### Order (`orders.state` — FSM already exists in `execution/order_fsm.py`)

```
new ──► submitted ──► partially_filled ──► filled
 │          │               │
 │          ├──────────────► rejected
 │          ├──────────────► cancelled
 │          └──────────────► expired
 └──────────────────────────► rejected (pre-trade risk)
```
- Invariants: transitions only forward except `partially_filled → cancelled`
  (leaves `filled_qty` as truth); every transition writes an
  `order_transitions` row (who/why/when); `filled` is absorbing;
  sum of fill quantities == `filled_qty` always.
- Recovery: on boot, orders in `new|submitted|partially_filled` are re-queried
  from Dhan by `broker_order_id`/`correlation_id` and forced to the broker's
  truth (never guessed).

## 4.6 Architecture & quality requirements

### Backend layers (as built — see [architecture overview](../architecture/overview.md))

`api_v1/` thin routers → `services/` use-cases → `execution/`, `backtest/`, `data/`, `db/`; strategies only in
`strategies/`. Paper = `PaperBroker` + live quotes; live = `DhanBroker` through the shared rate limiter; backtest =
the engine. The strategy never sees which.

### Frontend requirements

- Server state: **TanStack Query** only (cache, invalidation, background
  refetch with staleness). No duplicated server state in the store.
- UI state: one small Zustand store (workspace, modals, toasts). Filters live
  in the **URL** (shareable backtest/blotter views).
- Typed API client **generated from OpenAPI** (`openapi-typescript`, `npm run gen:api`);
  forms generated from JSON Schema (`STR-03`) with a schema-form renderer.
- Error boundaries per route; every mutation surfaces `error.code` +
  `request_id`; global toast de-dupes by `request_id`.

### Race conditions addressed explicitly

| Race | Rule |
|---|---|
| Double start of a deployment | DB lease lock per `(strategy, mode)` (`run_locks`) + in-process `_starting` guard + idempotency key replay; transition table rejects `running→running` |
| Kill switch vs in-flight order | Single-writer order path: all order IO goes through one worker thread per deployment; kill-switch sets a checked *before* submit and a cancel sweep after; risk gate re-checked under the same lock as submit |
| Token expiry mid-session | BRK status watcher pushes `system` alert pre-expiry; worker enters `pausing` on `UNAUTHORIZED` from Dhan instead of retrying; orders blocked until token renewed |
| WS reconnect / duplicate ticks | `seq` + resume op; clients dedupe by `(channel, seq)`; market ticks idempotent by `(instrument, ts)` |
| Partial fills | Order FSM (above) — `filled_qty` is authoritative; P&L recomputed from fills table, never from intent |
| Restart reconciliation vs broker | Boot routine: pull broker positions/orders → diff local → reconcile before any deployment may start (DEP-07 includes "reconciled" check) |
| Clock / timezone / holidays | Single `Clock` port (UTC in, IST helpers); all session logic consults `data/calendar` (NSE calendar incl. half-days/special sessions); no `datetime.now()` in domain code; DST-free because IST has no DST but the rule is "never assume" |
| Duplicate ingest jobs | Unique partial index on active ingest `(instrument_ids_hash, timeframe, from, to) WHERE status IN (queued, running)` → second POST returns `CONFLICT` + existing `job_id` |
| Concurrent backtests | Global semaphore (default 2, `settings.max_concurrent_backtests`) + queue; `BT-01` returns 202 with queue position |
| Single writer for orders | One order-writer thread per deployment + `run_locks` lease; API-side cancels are enqueued as commands (`commands` table) consumed by the writer — never sent from request handlers directly |

### Security

- Secrets only in environment or OS keyring — never in DB, never in API
  responses, redacted in logs (`errors.sanitize_text` already strips known
  secret shapes; extend to structured redaction).
- Validate all input with Pydantic (422 → field errors); parameterised SQL
  everywhere (existing repos use bound params); file paths confined with
  `ensure_within` (exists today — keep).
- Dependency audit: `pip-audit` + `npm audit` in CI (CI, advisory).
- Audit log for **every live action**: start/stop/flatten/cancel/kill/limits
  changes (`audit_log` table exists — wire `RSK/DEP/ORD` mutations to it).
- **Static IP**: Dhan requires a static IP whitelist for order APIs — on a
  home PC this means a VPN/static-IP plan or allowlisting a dynamic IP
  (risky). The UI surfaces this on pages 1 and 8; `algod preflight` /
  `BRK-04` check it; live mode refuses to start when not whitelisted.

### Testing strategy

1. **Unit tests** — domain (FSM transitions, risk rules, calendar/session,
   metrics) with no I/O.
2. **Property tests** — engine invariants (no lookahead: strategy output for
   prefix P(n) unchanged when future bars change; equity = cash + margin +
   unrealised after every fill; fills never outside bar range; costs ≥ 0).
3. **Golden backtests** — tiny hand-verifiable datasets (2 symbols × 30 bars)
   with expected trades/equity committed as fixtures.
4. **API contract tests** — schema assertions against the generated OpenAPI.
5. **Recorded Dhan fixtures** — `backend/tests/fixtures/dhan_samples/` (exists today)
   replayed through a fake server (`testing/fake_dhan.py` exists today).
6. **End-to-end** — Playwright against an isolated seeded stack (see [testing](../development/testing.md)).

### Observability

- Structured JSON logs (existing `logging_setup.py`) with mandatory context
  keys: `request_id`, `job_id`, `deployment_id`, `run_id`, `worker_id`, `seq`.
- One log line per state-machine transition (who/why).
- Metrics (not built): queue depth, Dhan limiter wait time, WS
  reconnects, order round-trip latency.


## Sizing object (`sizing` on BT-01 and DEP-01)

`{mode, value, max_position_pct = 100, vol_lookback = 20}`; absent = `{mode: fixed_qty, value: 1}`. Strategies read it through
`ctx.size(symbol, stop=None)`; the platform applies the mode, then the `max_position_pct` cap, free cash/margin and lot flooring.

| mode | `value` |
|---|---|
| `fixed_qty` | units (lot-floored; 0 = no entries) |
| `fixed_notional` | ₹ per position |
| `pct_equity` | % of current equity, `0 < v <= 100` |
| `vol_target` | annualised vol contribution as % of equity (needs daily history) |
| `risk_per_trade` | % of equity lost at `stop`, `0 < v <= 100` (strategy passes `stop`; no stop → 0) |

Invalid objects return `400 INVALID_PARAMS` with `details.field = "sizing"`. The normalised object is part of `config_hash`.


## Fill model object (`fill_model` on BT-01, backtest only)

All fields optional; absent = the historical behaviour (next-bar open, no extra costs). Normalised object is part of `config_hash`.

| field | meaning |
|---|---|
| `fill_price` | `open` (default) or `close` — market orders fill at the next bar's open/close |
| `latency_bars` | 0–10 whole bars an order waits before it can fill (order TTL grows by the same amount) |
| `spread_bps` | 0–1000, full spread; half is paid adversely on every fill |
| `slippage_vol_mult` | 0–10, extra adverse slippage = mult × mean (high−low)/close of the **prior** 20 bars |
| `max_participation` | 0–1 share of the fill bar's volume one order may take; excess dropped and counted as `capped_fills` |

Invalid → `400 INVALID_PARAMS`, `details.field = "fill_model"`.

## Universes (`UNI-*`)

A universe is a CSV `symbol,valid_from,valid_to` (point-in-time index membership; build it from NSE's historical
constituent changes — the platform enforces the file, you maintain it). A backtest's `universe` block intersects it with
liquidity floors: **ADV ₹** = mean(close × volume) over the `adv_window` trading days before the evaluation date (volume re-based
for corporate actions), **price** = previous close. Eligibility is refreshed once per ISO week from data before that Monday
(no lookahead, no flicker); the engine force-closes a position when its symbol leaves the universe.

| ID | Method & path | Purpose | Request → Response | Errors | Sync/Async |
|---|---|---|---|---|---|
| UNI-01 | GET `/api/v1/universes` | stored universes | — → `{items:[{name, n_rows, n_symbols, from, to, read_only, generated_by, content_hash, built_at}]}` (`read_only` = generated by `algod constituents-build` or locked with `algod universe-lock`; `content_hash` identifies the version) | — | Sync |
| UNI-02 | PUT `/api/v1/universes/{name}` | create/replace from CSV text | `{csv}` → `{name, n_rows, n_symbols, read_only, …}` | `INVALID_PARAMS` (name, header, dates, empty), `UNIVERSE_READ_ONLY` (409, generated universe) | Sync |
| UNI-03 | GET `/api/v1/universes/{name}` | rows | — → `{name, rows, read_only, generated_by, content_hash, built_at}` | `NOT_FOUND` | Sync |
| UNI-04 | DELETE `/api/v1/universes/{name}` | delete | — → `204` | `NOT_FOUND`, `UNIVERSE_READ_ONLY` (409) | Sync |
| UNI-05 | GET `/api/v1/universes/scan` | which candidates pass on a date and why not: `?symbols=A,B&as_of&name&min_adv_inr&min_price&window` | — → `{as_of, items:[{symbol, eligible, reason, adv_inr, last_close}], n_eligible}` | `INVALID_PARAMS` | Sync |

## F&O backtests (`fno` block, FNO-*)

`fno` on BT-01/RES-01: `{underlyings:[{symbol, security_id, kind: index|stock}], options: true, futures: false, expiry_kind: weekly|monthly,
expiry_code: 1-3, offsets: 0-10, types: [CE,PE], interval: 1|5|15|25|60, allow_shorts: true, short_option_margin_pct?, futures_margin_pct?,
expiry_exit_days?, index_expiry_exit_days?, option_spread_ticks?}`. Unset margin/exit/spread fields come from Settings (`fno` defaults, edit in F8) and the run records the
**effective** values (so they are part of `config_hash`). An unset spread takes Settings' `fno.option_spread_ticks_by_underlying` entry for the run's underlying (the widest when several), else `fno.option_spread_ticks`; SET-02 merges that map (`{SYMBOL: ticks 0-100 | null}`, null removes one). Unknown underlyings default to `kind: stock` (the safer settlement assumption).

- **Data** is fetched on demand from Dhan and cached per day. Options: expired rolling series regrouped into fixed-strike contracts
  `UNDERLYING-DDMMMYYYY-STRIKE-CE|PE`; only strikes inside the fetched ATM±`offsets` window have bars (Dhan: ±10 near-expiry index options, ±3 otherwise).
  **Futures are daily only** (Dhan's expired intraday endpoint takes no expiry code): `UNDERLYING-FUT-DDMMMYYYY`, near-month series split at each expiry.
- **Strategies** use `ctx.contracts` (`spot`, `chain`, `atm(underlying, 'CE'|'PE', expiry?, offset?)`, `by_delta(underlying, 'CE'|'PE', target, expiry?)`,
  `nearest_expiry`) and trade the returned symbols. Each chain quote has `delta`: Black-Scholes from the bar's `spot` and Dhan's `iv`, zero rate, time to
  15:30 IST on expiry day; `None` without IV.
- **Margin (backtest):** an editable approximation — short options tie up `short_option_margin_pct` × the *underlying's* value, futures `futures_margin_pct` × notional;
  long options pay the premium. **Hedged spreads (QS-STR-09):** a short option covered by a long option of the same underlying, expiry and type that is
  ALREADY held ties up at most the strike gap per unit (the spread's worst case) for the covered units; uncovered units stay at the naked rate; a long covers
  one short only. Enter the hedge first: a hedge bought after the short does not lower its margin. Selling the hedge first moves the short back to naked
  margin; a strategy order to do so is refused (`rejected_margin`) if cash cannot cover the difference. **Live/paper entries** are checked against Dhan's
  margin calculator before the order is sent (risk-reducing orders are never blocked; if the calculator is unreachable the entry is refused).
- **Multi-leg orders (QS-STR-06):** intents sharing `meta["leg_group"]` are one order. Backtest: queued whole or not at all (`multileg_rejected`), BUY legs
  (hedges) first, filled on one bar on which every leg can fill (otherwise all wait; all expire together), and if a leg is refused while filling the legs
  already filled are traded back on that bar (`multileg_unwound`). Paper/live: every leg pre-checked (risk, short-option rules, paper cash or live Dhan
  `/margincalculator/multi` + fund limit for the basket, fail closed), BUY legs sent first one at a time; a refused, errored or unfilled-within-the-wait
  leg is cancelled and the filled legs are closed at market (journal row + alert per step; an order that cannot be cancelled is alerted as still working).
- **Option fills** pay half of `option_spread_ticks` (the full bid-ask spread, whole ticks, default 2; half of an odd spread rounds up) instead of
  the % slippage; a sell never fills below one tick. Futures keep the % slippage.
- **Expiry:** index F&O held into expiry (`index_expiry_exit_days` = 0) is **cash-settled**, not traded: at its intrinsic value (futures: the index
  value) against NSE's official closing index value for the expiry date (`index_close` archive, M17), on the run's last bar of expiry day across all
  symbols, shorts before longs (a contract whose own bars stop early still settles then; one with no bars that day is counted as
  `expiry_day_bars_missing`). Every settled option pays Dhan's ₹20 + GST; long in-the-money options also pay exercise STT (0.15 % of intrinsic). NSE's
  final settlement price equals this official close on every NIFTY and BANKNIFTY expiry Dec 2021–Dec 2026 (`algod fno-expiry-check`).
  Without an official close it settles on Dhan's spot (`expiry_settled_on_spot`), then on the contract's last price; both are run warnings. Stock F&O is closed `expiry_exit_days` trading days before expiry and
  reported (`physical_settlement_avoided`) — physical settlement is not modelled. Warnings in the run manifest list unhedged shorts, unverified lot sizes and missing data.
- **Reference tables** are editable and every row has `verified`. **Lot sizes are keyed by contract expiry** (`effective_from` = first expiry on that lot:
  NSE revises per contract). NIFTY and BANKNIFTY lots from Apr 2021 and their expiry rules from Dec 2021 are verified (NSE circulars FAOP/47854, 56233,
  61415, 64625 and F&O bhavcopies; every settled expiry and its lot checked by `algod fo-reference-check`); earlier rows and other underlyings are
  unverified seeds. Rule weekday `-1` = no expiries of that kind from that date; while weeklies run, the monthly expiry replaces the weekly in its
  week; expiries shift back over holidays and special sessions (Muhurat), holidays before 2024 derived from the bhavcopy archive.

| ID | Method & path | Purpose | Request → Response | Errors | Sync/Async |
|---|---|---|---|---|---|
| FNO-01 | GET `/api/v1/fno/lot-sizes` | lot-size history `?symbol` | — → `{items:[{symbol, effective_from, lot_size, verified, source, note}]}` | — | Sync |
| FNO-02 | PUT `/api/v1/fno/lot-sizes` | create/replace an entry | `{symbol, effective_from, lot_size, verified?, note?}` → entry | `INVALID_PARAMS` | Sync |
| FNO-03 | DELETE `/api/v1/fno/lot-sizes` | delete `?symbol&effective_from` | — → `204` | `NOT_FOUND` | Sync |
| FNO-04 | GET `/api/v1/fno/expiry-rules` | expiry weekday rules `?underlying` (`*` = stock default) | — → `{items}` | — | Sync |
| FNO-05 | PUT `/api/v1/fno/expiry-rules` | create/replace a rule (weekday 0=Mon … 6=Sun, -1 = none from that date) | `{underlying, kind: weekly\|monthly, effective_from, weekday, verified?}` → rule | `INVALID_PARAMS` | Sync |
| FNO-06 | DELETE `/api/v1/fno/expiry-rules` | delete `?underlying&kind&effective_from` | — → `204` | `NOT_FOUND` | Sync |
| FNO-07 | GET `/api/v1/fno/expiries` | dates the rules generate `?underlying&kind&start&end` (≤ 800 days) — check them against NSE | — → `{items:[date]}` | `INVALID_PARAMS` | Sync |
| FNO-08 | GET `/api/v1/fno/checks` | Latest saved result of each F&O verification in `data/reports/` (`fo-reference-check-<date>.json`: expiry rules and lot sizes vs NSE; `fno-expiry-check-<UNDERLYING>-<date>.json`: NSE settlement vs official close and Dhan expiry-day bars): `status` pass / warn / fail / partial (ran without its full scope) / none / unreadable, problems with counts and samples; plus the latest `option-spreads-<date>.jsonl` summarised by strike distance with its date and age. The CLI commands now write these files themselves | — → `{checks[], option_spreads}` | — | Sync |
| EVT-01 | GET `/api/v1/data/events` | The event calendar `config/events.csv`: dates event-aware strategies skip. A legacy `date,label` file is read with a type inferred from the label | — → `{items:[{date,type,label,source}], types[], used_by[]}` | — | Sync |
| EVT-02 | PUT `/api/v1/data/events` | Replace the whole calendar: validated (IST date `YYYY-MM-DD`, type ∈ `budget`/`rbi_policy`/`fomc`/`election`/`other`, label ≤120, source an http(s) link, no duplicate date+type, ≤2000 rows), sorted, written atomically and audited as `events.update` (rows added/removed/changed, sha256). Also the only path the legacy `PUT /api/data/events` takes | `{items:[…]}` → same as EVT-01 | `INVALID_PARAMS` (400, names the row and field) | Sync |
| EVT-03 | POST `/api/v1/data/events/parse` | Validate pasted CSV (`date,label` or `date,type,label,source`) and return the rows; writes nothing | `{csv}` → `{items[]}` | `INVALID_PARAMS` (400) | Sync |
| FNO-08 | POST `/api/v1/fno/reference/sync-from-dhan` | cross-check lot sizes + expiry weekdays with the cached Dhan NSE_FNO master; writes **verified rows effective today only** (history stays unverified); returns `{as_of, lot_sizes:{confirmed,changed,added,unchanged,conflicts}, expiry_rules:{confirmed,changed,unchanged,insufficient}}` | — | `PRECONDITION_FAILED` (master not synced) | Sync |

## Strategy library and gate batches (`LIB-*`, M29)

The library joins every strategy plugin with its approved prereg (`docs/research/prereg/registry.json`), the research
ledger and promotion state. A **gate batch** runs the §6.2 gate (`algod strategy-test`) for chosen strategies as one
background job: one run per strategy and per F&O underlying of its gate-spec, one at a time, each on half the CPU cores.
A prereg/underlying whose ledger already holds a §6.2 gate row is **refused** (one gate run per prereg), and so is a
run whose data is not on disk (no option coverage report for the underlying, no signal bars, or under 90 % of the
equity universe with bars) — checked before the gate, so missing data never spends the prereg's gate row. The batch stores
the Settings it ran with (capital split and stops, F&O margins/spread/exit rules, leverage cap, slippage, cost model) and
their hash; each run stores its verdict, checks, metrics, prereg hash, plugin version, data hash and git commit. The
ledger and the report file remain the research record. One batch runs at a time; at a server restart an API batch that
was queued or running becomes `cancelled` and can be resumed.

| ID | Method & path | Purpose | Request → Response | Errors | Sync/Async |
|---|---|---|---|---|---|
| LIB-01 | GET `/api/v1/library` | the catalog | — → `{items:[{strategy_id, name, version, summary, params_schema, prereg, trials, gate:{status, latest}, promotion, stage, instrument, lines:[{key, label, gated, run:{run_id, batch_id, status, verdict, checks:{name:{value, passed, label?, threshold?, note?}}, selected, trials, finished_at, error, source: api\|cli\|import, imported}\|null, coverage:{kind: option_legs\|signal\|symbols\|unknown, pct?, have?, total?, report?, note}}]}], trials_total}` (`stage`: draft → registered → gate failed / gate passed → promotable; hold-out spent; plugin missing; one line per gate run key: the underlying, or '' for a single-underlying / equity spec; M30) | — | Sync |
| LIB-02 | GET `/api/v1/library/batches` | latest batches (`?limit`, ≤ 100) | — → `{items:[batch]}` | — | Sync |
| LIB-03 | POST `/api/v1/library/batches` | queue a gate batch; header `Idempotency-Key` | `{strategy_ids:[…]}` → `202 {batch_id, job_id, status, settings, settings_hash, runs:[{id, strategy_id, prereg, underlying, status, verdict, …}]}` | `INVALID_PARAMS` (no key, unknown plugin, no approved prereg, bad gate-spec), `CONFLICT` (key reused with another body; another batch is queued or running — one batch at a time, `details.batch_id`) | Async (job `gate_batch`) |
| LIB-04 | GET `/api/v1/library/batches/{id}` | a batch and its runs (summary) | — → batch; run `status`: queued · running · done · refused · failed · cancelled | `NOT_FOUND` | Sync |
| LIB-05 | POST `/api/v1/library/batches/{id}/cancel` | stop between grid points; finished runs stay | — → batch | `NOT_FOUND` | Sync |
| LIB-06 | POST `/api/v1/library/batches/{id}/resume` | re-queue a cancelled or interrupted batch; finished runs are skipped; header `Idempotency-Key` | — → `202` batch | `NOT_FOUND`, `INVALID_PARAMS` (no key), `CONFLICT` (another batch is queued or running) | Async |
| LIB-08 | GET `/api/v1/library/estimate` | before a batch: `?strategy_ids=a,b` | — → `{items:[{strategy_id, prereg, underlying, grid_points, engine_runs, full_window_runs, est_seconds, data_gap}]}` (`est_seconds` null until the strategy has a finished run to calibrate from; a run with a `data_gap` is refused when the batch runs, before the gate writes to the ledger) | `INVALID_PARAMS` | Sync |
| LIB-09 | POST `/api/v1/library/holdout` | the one §6.3 hold-out run (M31.2) | `{strategy_id, underlying?}` + Idempotency-Key → 202 `{…batch (requested_by: holdout), job_id, run_id}`; 409 `HOLDOUT_REFUSED` before a §6.2 pass of that underlying, after its run, without an underlying for a multi-underlying spec, or while data is missing/stale (bars must reach within 7 days of today); the run is a `gate_runs` row read with LIB-07 (checks `holdout_sharpe`, `holdout_drawdown`; metrics `window`, `return_pct`, `oos_equity`, `costs`, `trades_path`); LIB-01 lines carry `holdout` and `holdout_ready:{ok, why}` | Idempotency-Key | Async (job `holdout_run`) |
| LIB-10 | POST `/api/v1/library/paper` | paper deployment from a gated config (M31.3) | `{strategy_id, underlying?, params?}` + Idempotency-Key → 201 `Deployment` (state `created`, not started; `gate:{prereg, underlying}`, `config_hash` = the §6.2 pass row's, so `tested`): the gate's selected params, Settings sleeve capital, the spec's timeframe and instruments (F&O: signal index + underlyings from the local master; equity: today's universe members); 409 `HOLDOUT_REFUSED` before the line's hold-out run passed, after a fail, when `params` differ from the selected ones (a change is a new prereg), while an open paper deployment of the same config exists, or when an instrument is not synced (F3). LIB-01 lines carry `paper:{ok, why, deployment_id}` | Idempotency-Key | Sync |
| LIB-07 | GET `/api/v1/library/runs/{id}` | one gate run | — → `{…run, checks:{name:{value, passed, label, threshold, note}}, metrics:{selected, trials, missing_symbols, folds, grid, oos_equity:[[date, ₹]], warnings, costs:{trades, gross_pnl, costs, net_pnl}, trades_path, imported_from?}, report_markdown, trades:[…first 500]\|null, trades_total, prereg_markdown, ledger:[rows of the prereg], backtest_config:BT-01 body\|null, backtest_config_error}` (`report_markdown` null when the file is missing or outside the research reports folder; `trades` only from under `data/research/gates/`; runs imported from a report (`algod library import-reports`) have no OOS equity, trades or warnings) | `NOT_FOUND` | Sync |

## Strategy scaffold and reports (`STR-10`, `RPT-*`)

| ID | Method & path | Purpose | Request → Response | Errors | Sync/Async |
|---|---|---|---|---|---|
| STR-10 | POST `/api/v1/strategies/scaffold` | PREVIEW the files `algod new-strategy` would write (never writes to disk) | `{name, kind: blank\|mean-reversion\|momentum}` → `{name, kind, command, files:[{path, content}]}` | `INVALID_PARAMS` (bad id/kind), `CONFLICT` (id already registered) | Sync |
| RPT-01 | GET `/api/v1/reports` | per-deployment P&L, costs, win rate, slippage, kill-switch events and error count for a UTC-day window | query `period=daily\|weekly`, `date=YYYY-MM-DD` (default today IST) → `{period, window, deployments[], totals, kill_switch_events[], error_logs, sleeves[], account, bands[]}`. M23.2: `sleeves` = P&L per (sleeve, mode), live rows with the M21 breaker's `drawdown_pct`, `stop_pct`, `dd_used_pct`, `tripped` (read from `drawdown_breakers`, not re-evaluated); `account` likewise; `bands` = each tested deployment's last edge-decay judgement (status, sessions, cum_return, p5, p95, size_factor) | `INVALID_PARAMS` | Sync |
| RPT-02 | POST `/api/v1/reports/send` | queue the same report as an HTML+text email via the SMTP outbox (once per period/day while pending) | same query → `{queued, alert_id, subject}` | `INVALID_PARAMS` | Sync |

