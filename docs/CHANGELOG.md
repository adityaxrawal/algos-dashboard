# Changelog

## Unreleased

### M33: data command console

- **Added:** F6 is split into tabs (HEALTH · COMMANDS · EXPLORE · INTEGRITY), the tab kept in the URL (`?f6=`).
- **Added:** F6 → COMMANDS: every data command and `make data-*` recipe runnable from the dashboard, with a form
  generated from the `algod` parser, the exact command line, DRY RUN, a typed confirmation (audited) for risky commands,
  a live run console with CANCEL, run history with `data_runs` counters, and 7-day metrics (the first caller of
  `GET /data/metrics`).
- **Added:** CMD-01..07 (`/api/v1/data/commands…`, `/data/status`, `/data/recipes/{name}/runs`). Runs are detached
  process groups (`data/logs/ui/`), tracked as jobs of kind `command`, re-attached after a server restart; a run that
  ends without reporting is `interrupted`. Pre-checks: same command running, nightly running, bulk-lock holder, market
  hours, Dhan token.
- **Added:** HEALTH shortcuts: FIX on a red or amber dataset (COMMANDS prefilled), nightly RUN NOW and per-step RERUN.
- **Changed:** boot recovery no longer fails `command` jobs (they are re-attached).
- **Fixed:** F6's default ingest window used the UTC date (a day behind before 05:30 IST); the F6 panels share one IST
  formatter.
- **Fixed (M33 review):** re-attach after a reboot could take a reused pid (any process leading its own group) for
  the run, keep it "running" and SIGTERM it on CANCEL; it now checks the process is this run's driver.
- **Fixed (M33 review):** dashboard runs keep the Mac awake (`caffeinate -is -w`), as the `make data-*` recipes do.
- **Fixed (M33 review):** a step that cannot start fails with exit 127 and the later steps still run (the run used to
  crash and show `interrupted`).
- **Fixed (M33 review):** a running dashboard bulk run counts as the bulk-lock holder, so a second bulk command started
  a moment later is refused instead of exiting 3.
- **Fixed (M33 review):** the recipe panel shows each step's real command line; dashboard run files in
  `data/logs/ui/` are deleted after 90 days by the daily maintenance; the unused `ALGOD_STARTED_BY` variable is gone.

### Data commands fix plan

- **Removed:** `algod collect-bars`, `backend/scripts/collect_bars.py`, `fetch-history --oi` and
  `fo-reference-check --fetch`. The parser rejects them; use `algod data-sync` and `algod nse-fetch`.
- **Changed:** a bad command line (unknown command or flag) now exits 1, not 2, so exit 2 means only "renew the
  token".
- **Added:** `algod data-audit [--fix] [--json]`: holes inside stored bars, NSE archive datasets and the option cache;
  `--fix` queues `repair` tasks for the data sync (migration 33: `repair` task kind, `series_no_data`). The nightly ends
  with a read-only audit and records its totals.
- **Added:** `algod data-status [--section ...] [--json]`: freshness and quality of every dataset in one report (P4-3);
  `make data-check` uses it. `data-health`, `data-report`, `nse-report` and `fno-coverage` remain.
- **Changed:** `cli.py` is now the `cli/` package (`dhan`, `nse`, `constituents`, `checks`, `ops`, `research`); help text unchanged
  (golden snapshot). `nse-prices` and `constituents-apply` logic moved to `data/nse_prices.run` and
  `data/constituents.apply_corrections`.
- **Added:** `algod data-sync --workers N` (parallel Dhan fetch within the shared budget) and `algod nse-layout` (parsed NSE files as one
  file per trading day: migrate, finalize, compact). Both are off until the owner runs the steps in ADR 0013.
- **Added:** `algod backup --data` (incremental, checksummed snapshots of `data/`; nightly step; data-health row), the wake line printed by
  `generate-launchd`, and incremental `nse-prices` (`--full` on Fridays). ADRs 0011-0013 record the host, single-host coordination, and the
  deferred parallel-fetch / partitioned-storage designs.
- **Added:** `algod data-verify` (re-hash raw files) and `algod data-reconcile` (Dhan vs NSE closes; nightly step and a data-health row).
- **Added:** NSE data contracts checked at ingest, with a quarantine folder (`ALGOD_NSE_CONTRACTS=off` to disable).
- **Added:** `data_runs` ledger (migration 34) written by `main` for every data command, and `algod data-runs`.

### M32: data platform (background sync and live capture)

- **Added:** raw layer (`data/raw/`, immutable, sha256 manifest), curated rebuilds from raw, the `bar_series` catalog
  with generations and content hash v2 (`hash_version: 2` in run artifacts), the M32.4 legacy snapshot.
- **Added:** shared Dhan budget across processes (`dhan_budget.db`: lanes, background rate, one cooldown).
- **Added:** background data sync — planner, durable `sync_tasks` queue and worker, overlap check (revision vs
  adjustment → rebase), EOD "due and not done" scheduler, F&O cache extension, token reactions, `algod data-sync --once`
  (used by the nightly job and `make data-update`). Off by default.
- **Added:** live capture — Dhan WebSocket client, 1-minute bar builder, `live.db` provisional store with official
  hand-over and agreement stats, optional intraday gap fill, daily 08:45 universe refresh with symbol renames. Off by
  default.
- **Added:** one backend per data directory (`server.lock`) and the sync leader lease.
- **Added:** SYN-01..09 (`/api/v1/data/sync…`, `/data/live/bars`, `/settings/data-sync`); RT-01 carries throttled sync
  progress (`system`) and live status (`market`).
- **Added (UI):** top-bar `SYNC` chip, red token banner, F6 DATA SYNC panel (progress, failed tasks with retry,
  pause/resume, settings, live status, provisional days, agreement); provisional bars drawn hollow on 1-minute charts.
- **Owner steps before switching on:** finish the M25 downloads, run `algod data-freeze-legacy` once, run the M32.0
  probe on a trading day; then the 5-day soak (M32.28). See the runbook.

### Plan: strategy library track (M24)

- **Added:** `docs/project/plan.md` — the strategy library plan (10 strategies L01–L10, data back-fill, margins/leverage/
  surveillance, batch §6.2 gate, library screen, funnel, monitoring, operations), replacing the roadmap.
- **Removed:** `docs/project/roadmap.md` (history kept in plan §12), `docs/project/frontend-improvement-plan.md` (every
  item done), `docs/research/plan-fno-credit-spread.md` (old M22, now strategy L07). Links updated.

### Repository layout: backend/ and frontend/

- **Changed:** the React app moved from `dashboard/` to `frontend/`; the Python project (`pyproject.toml`, `src/`,
  `tests/`, `scripts/`, `notebooks/`) moved into `backend/`. `data/`, `config/`, `.env`, `.venv`, `docs/` and the
  `Makefile` stay at the root, and every `make` target still runs from the root. Existing checkouts: re-run
  `.venv/bin/pip install -e "./backend[dashboard,dev,live]"` (or `make setup`) and restart a running `make app`.
- **Added:** MIT `LICENSE`; `make demo` (the app against the fake Dhan, no account needed); a quick start in the
  README built on `make setup` / `make demo` / `make app`. `CLAUDE.md` and `AGENTS.md` are now tracked.
- **Changed:** ruff is pinned to 0.17.x with its project config in `backend/pyproject.toml`.
- **Added:** `algo_dashboard.paths` (`REPO_ROOT`, `BACKEND_ROOT`, `FRONTEND_ROOT`), found by marker files instead of
  counting parent folders.

### M20 close-out and M22 plan

- **Removed** the two failed signals' code (`reversal-5d`, `intraday-mom-20`) and their tests, on owner request. Their
  preregistrations, reports and ledger rows stay; they still count as trials.
- **Strategy-first research:** each strategy tests the signal it needs as one step inside its plan.
- **M22 plan drafted:** defined-risk NIFTY credit spreads (`docs/research/plan-fno-credit-spread.md`).
- **Documented gaps:** nightly job covers NSE only; live/paper daily warm-up (90 days) is too short for 12-month signals.

### M18 signal research workflow and M17 follow-ups

- **Signal research (QS-SIG-01..07):** signal contract with automatic lookahead tests, evaluation report (rank IC +
  t-stat, decay, quantile spread, turnover, net of the Dhan cost model, coverage, exposures), overlap check, research
  ledger, accepted-signal register, enforced hold-out; `algod signal-test`, `algod signal-accept`. See
  `docs/research/README.md`.
- **NIFTY 500 history from 2011:** press-release extractor reads the 2011–2017 layouts and same-day releases, skips
  the voided March 2020 review; `algod constituents-apply` builds `changes.csv` from the draft and reviewed
  corrections; `constituents-build` follows NSE symbol renames.
- **Tests no longer call the real Dhan API:** credentials loaded from a temp `.env` are scrubbed after every test.

### UI redesign P0–P5 (frontend + one additive endpoint)

- **Monitor cockpit** is now the landing page: P&L (paper / live), exposure, positions, working orders, fills, a
  needs-attention list, risk headroom, NSE session clock. Row click opens the deployment on Fleet.
- **Persistent chrome**: trading strip (P&L, exposure, worst risk gauge, kill, broker, IST clock), index strip
  (NIFTY / BANKNIFTY / INDIA VIX), red live and kill-switch banners on every screen, status bar (RT age, API latency).
- **Navigation**: four modes (Monitor / Build / Data / System) with numbered screens; every F-key still works. Side rail
  and mobile bottom bar removed.
- **Strategy pipeline** panel: backtest → research → paper (n/20) → review → live, from existing API facts only.
- **API**: `MKT-01 GET /api/v1/market/indices` (Dhan `marketfeed/ohlc` on `IDX_I`, 5 s cache, decimal strings).
- **Quality**: Decimal-exact money sums in the UI (no float), WCAG AA contrast test on the real tokens, compact density,
  keyboard-activatable rows, shared Loading/Empty/Error states, 161 inline styles → utility classes.
- The plan doc was removed once fully implemented (see git history). Fincept Terminal (AGPL-3.0) was used for layout ideas only; no
  code or assets were copied.

### M6 + remaining spec items (built; live path verified on the fake Dhan only)

- **Live trading**: `LiveWorker` (isolated thread + `DhanBroker` through the shared limiter); start requires
  `LIVE_TRADING_ENABLED`, an all-green pre-flight (token, static IP, Dhan kill switch, funds, global limits, market
  open, platform kill switch, fresh clean reconciliation, promotion gate) and a one-time 60 s `confirm_token`
  (typed `<strategy> LIVE`, audited). Live minimum size: 1 lot / ₹50,000 notional until raised via
  `max_position_value`.
- **Reconciliation** at boot, every 15 s while live, stale after 5 min; mismatch blocks start; acknowledgements are
  audited and invalidated by any new diff; unknown working broker orders cannot be acknowledged.
- **Promotion gate**: 20 qualifying paper sessions + approved review per strategy (`STR-08/09`, `paper_sessions`).
- **Kill switch layers 2/3** (typed `KILL`); release with live exposure needs typed `RELEASE` + clean reconciliation.
  Broker auth failure now **pauses** the deployment (spec race table) instead of halting with the kill switch.
- **Fixes found by new tests**: Dhan `correlationId` reused the strategy tag, so an exit was de-duplicated against its
  entry (now unique per order); the limiter ran at exactly Dhan's limit and still drew 429s under jitter (now 90 %);
  UI treated `204` as an error; stacked pages could not scroll; same-second promotion reviews ordered randomly.
- **Costs**: equity exchange charge 0.0030699 % and DP ₹12.50 verified against dhan.co/pricing (2026-12-01); F&O exchange
  charges and 2026 F&O STT still unverified (see `backtest/costs.py`).
- **Endpoints completed**: presets `STR-04..07`, settings `SET-01/02`, alerts `SET-06..08` + `ALR-01` (event toggles,
  daily summary, background outbox delivery), orders `ORD-01..04`; slippage on fills; `stop(square_off)`, session
  settings and limit-breach events honoured.
- **Plugin**: `reference-sma` (contract exemplar) + auto-discovery; `tests/test_plugin_contract.py` enforces the quality
  bar for every registered plugin.
- **UI**: live start flow, typed confirmations, orders drawer, settings tabs, presets/promotion, reconciliation panel,
  alert history; single RT-01 socket; legacy deployment/settings code removed.
- **Tooling/CI**: Vitest, Playwright (isolated seeded stack, fake Dhan only), OpenAPI-generated TS types, CI checks
  (strategy-agnostic, OpenAPI drift, audits advisory). pytest still runs locally only (`/tests` untracked).
- **Docs restructured** to a standard layout: `docs/{project,architecture(+decisions/ADRs),api,guides,operations,development,reference}`,
  new runbook, testing guide, 8 ADRs, `CONTRIBUTING.md` and `SECURITY.md`; superseded specs, per-milestone reports
  and `checkpoint.md` removed (backup: `backups/docs-archive-20261201.tar.gz`, untracked).

Suite: 267 backend tests, 3 Vitest, 8 Playwright flows.

## Unreleased — M5 (previous)

### M5 — backtest lab UI + paper trading (built; browser testing open)

- **Backtests are risk-gated**: every order goes through `RiskManager` (neutral
  limits by default; request `risk` field; rejects counted as `rejected_risk`).
  New: IS/OOS breakdown by exit date (`oos_split_date`), global
  `MAX_CONCURRENT_BACKTESTS` limit (default 2).
- **Migrations 7–8**: `deployments`, `kill_switch_events`, `risk_limits`,
  `idempotency_keys`, `deployment_pnl`, `deployment_logs`.
- **Paper deployments (DEP-01..11)**: DB-backed state machine, heartbeat,
  one isolated worker per deployment (own loop/broker/risk/journal), boot
  recovery to `stopped` ("interrupted by restart"), `failed → preflight` retry,
  `Idempotency-Key` on start/pause/stop. Orders/fills/trades/positions/P&L/logs
  persisted to SQLite.
- **Risk (RSK-01..05)**: global limits (applied at deployment start, tighter cap
  wins), global kill switch (pauses all, blocks start/resume, survives restart,
  audited), events feed.
- **RT-01** channels `deployment`/`positions`/`pnl`/`orders` with snapshots;
  reconnect/resume test (no lost or duplicated position updates).
- **UI**: Backtest Lab (F4), Paper deployments (F1), Blotter & Risk (F5),
  strategy library (F2, empty until M6); legacy deployment code removed.
- **Fixes**: concurrent-startup migration race and WAL `database is locked`;
  metrics endpoint crash on zero-trade runs; Vite proxy now forwards WebSocket
  upgrades for `/api`.
- **Open:** no browser testing; not run against a live Dhan feed; cost rates
  still UNVERIFIED. Suite: 215 passing.

## Unreleased — M4 (previous)

### M4 — backtest API (built; cost-rate verification open)

- **BT-01..10** under `/api/v1`: queue (202 + `run_id` + `job_id` + queue
  position), history (keyset cursor), detail with stored input config and
  `config_hash`/`code_git_hash`/`data_version_hash`, trades/equity/metrics
  (year/month/day-of-week breakdowns), CSV export, clone with overrides,
  compare (≤6), delete. The `run_id` from BT-01 is the persisted id.
- **Strategy registry** (`strategies/registry.py`): `register/get/require/ids`;
  ships empty. **STR-01..03**: list, detail, JSON-Schema from the plugin's
  Pydantic `params_model`.
- **SET-03..05**: per-segment cost-model overrides (stored in `settings`),
  merged defaults → stored → request overrides → slippage.
- **Tests**: golden backtest vs hand-computed fixture
  (`tests/fixtures/golden_backtest_expected.json`), engine property tests
  (no lookahead under future-bar mutation, history is exact prefix, fills
  inside bar range, costs ≥ 0, equity identity, determinism), API lifecycle
  incl. byte-identical re-run. Suite: 186 passing.
- **Open:** `backtest/costs.py` rates are marked `UNVERIFIED (2026-11-30)` — no
  network access to Dhan/exchange sources in the build environment.

## Unreleased — M3 (previous)

### M3 — account, instruments & watchlists (built)

- **Migrations v5 + v6** (append-only): `watchlists`/`watchlist_items`
  (case-insensitive unique names) and the `settings` KV table (hosts the
  account cache). Fresh applies `[1..6]`, upgrade-from-v1 applies `[2..6]`.
- **ACC-01..06**: funds/holdings/positions/orders/trades served from a
  broker-pulled cache with per-block `synced_at` + `?refresh`; `POST
  /account/sync` = 202 job; **positions reconciliation** (local deployment
  rows vs broker) with `match|mismatch|no_local` + diffs; all gated by
  `PRECONDITION_FAILED` without credentials.
- **INS-04..08**: watchlist CRUD — 409 on case-insensitive duplicate names,
  ordered membership with dedupe, LEFT JOIN detail (unsynced ids flagged
  `in_master:false`), 204 delete.
- **UI**: new F3 INSTRUMENTS (master sync, search with segment/type filters,
  watchlists create/rename/delete/add/remove) and F11 ACCOUNT (funds KPI
  strip, 4 tabs with per-block age + refresh + CSV export, red
  reconciliation banner on positions).

## Unreleased — M2 (previous)

- **BRK-01..04** under `/api/v1`: status (masked id, token validity/expiry,
  data plan, API health, 60 s cache), **write-only** credentials (atomic
  `.env` write + immediate apply, never echoed/logged), token revalidate
  (Dhan has no renew API — verified in official docs), static-IP status that
  prefers Dhan's own `detectedIP`/`ipMatchStatus`/`ordersAllowed`
  (live-verified; `IpGetItem` model extended with the 3 fields real Dhan
  returns).
- **RT-01** `WS /api/v1/ws/stream`: shared seq counter, ring buffer (2 000),
  snapshots on connect, `resume` op (snapshot fallback when uncovered),
  15 s heartbeats, token auth (4401) and unknown-channel close (4400);
  telemetry bus gained a listener hook.
- **TokenExpiryWatcher**: T-60 min / T-15 min system alerts through RT-01,
  deduped per threshold+expiry, fake-clock testable (SimulatedClock).
- **UI**: new F9 BROKER page (status, write-only credential form, renew,
  IP whitelist, pre-flight) and F10 SYSTEM page (health strip, RT-01 alert
  feed + connection chip, jobs, workers, log tail); shared `JobsPanel`
  extracted and reused by F6.

## Unreleased — M1 (previous)

- **Migration v3 + v4** (append-only): `instruments` + `candle_coverage`
  tables, `jobs.dedupe_key`/`ingest_fingerprint` columns with a partial
  unique index (duplicate active ingest → 409 CONFLICT), `instruments.kind`.
  Verified fresh (`[1..4]`) and upgrading from v1/v2 state.
- **Job runner**: DB persistence for every transition, cooperative cancel
  (`jobs.check_cancelled()`), boot recovery of stale `queued/running` rows,
  UTC timestamps.
- **Services** (`services/`): instrument master → SQLite sync; DuckDB-backed
  coverage (table + live parquet scan), calendar-aware gap detection,
  row-level quality findings, candle reads; Dhan candle ingest job with
  progress windows, cancel/resume/retry (idempotent appends).
- **Versioned API** (`api_v1/`, 16 paths): `SYS-01..07`, `INS-01..03`,
  `MD-01..06` with the `API_SPEC.md` error envelope, cursor pagination,
  202+job semantics. Legacy `/api/*` keeps its own envelope.
- **UI**: F6 workspace rebuilt as the Market Data Manager (coverage
  heatmap, ingest form + job controls, gaps, quality, candle viewer) using
  `@tanstack/react-query`; typed hand-written `/api/v1` client.
- **CI**: GitHub Actions — ruff + module import sweep + `algod --help` +
  `npm ci`/`npm run build` on push/PR to `dev`.
- **Deps (approved)**: `duckdb>=1.1` (Python), `@tanstack/react-query` (npm).

## Unreleased — strategy strip (platform reset)

Complete removal of strategy-specific code, configs, data and docs so the
platform can be rebuilt correctly before strategies return as plugins.
Audit: `docs/_work/01-audit.md` · removal report:
`docs/_work/02-removal-report.md` · decisions Q1–Q8 recorded in the audit.

### Removed

- **Frontend** (12 files changed, −2 338 lines): the F3 ORB workspace, all
  `/api/orb/*`, `/api/strategies/*`, `/api/backtests*`, `/api/comparison`,
  `/api/validation` client functions, Orb/promotion/bar DTOs, and the
  S1–S5 spec matrix / demo-bars UI. Backtest Lab reduced to an empty shell.
- **Backend API**: 22 of 54 routes (now 32 under the legacy `/api/` bridge).
- **Backend core** (32 files, −6 803 lines): `orb/` package, S2–S5 strategy
  modules and specs, `scenario.py`, `demo.py`, `backtest/compare.py`,
  `backtest/validate.py`, `ops/promotion.py`; strategy handlers stripped from
  `jobs.py`; `execution/manager.py` de-entangled (start returns
  `503 NO_STRATEGIES` until the plugin milestone).
- **CLI**: 7 of 16 commands (`backtest, compare, walkforward, validate, run,
  demo, promotion-check`).
- **Config**: `config/s{1..5}-*.json` (no strategy env keys existed).
- **Database**: migration **v2 `strip_strategy_artifacts`** — purged 31
  `backtest_runs` rows, dropped the `configs` table. Verified fresh + upgrade
  from the pre-strip backup. No table histories rewritten.
- **Data on disk**: `data/backtests/` (39 MB) + `data/experiments/`
  (4 MB). Market data and instrument master untouched.
- **Tests**: 16 files deleted, 11 targeted tests removed, strategy-name
  strings neutralised (suite: 315 → 154 passing, all green).
- **Docs**: `02-strategies`, `04-validation`, `05-orb-workspace`,
  `06-orb-checkpoint-and-plan`.

### Kept (generic platform)

Backtest engine, cost model, metrics, indicators, execution stack
(runner/paper/dhan/risk/kill-switch/order FSM/journal), data layer, DB + locks,
ops (preflight/backup/scheduler), settings, blotter/risk/data/logs/settings
pages, all broker/DB/app config.

### Added

- Specs: `docs/guides/dashboard.md`, `docs/api/reference.md`, `docs/architecture/data-model.md`,
  `docs/guides/strategy-plugins.md` (all **Planned**).
- `docs/architecture/overview.md`, `docs/development/conventions.md`, `docs/project/roadmap.md`
  (M0–M7 with acceptance criteria).
- README rewritten to match the repo; `backups/` gitignored.
