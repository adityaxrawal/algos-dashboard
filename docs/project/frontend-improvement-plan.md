# Frontend improvement plan

Status: **draft for owner review**, 2026-12-05, branch `feat/m22-fno-credit-spread`. Nothing in this plan has been
built. Each item gives what is wrong or missing, why (root cause, with file and line), what it costs, how to fix it
step by step, how to test it, and when it counts as done.

## 0. How to read this

**IDs.** `BUG-n` correctness bugs · `PRC-n` research-discipline gaps · `PAR-n` partly built · `MIS-n` missing (the
backend has it, the UI does not) · `ARC-n` architecture and code quality · `DOC-n` documentation drift.

**Priority.**

| P | Meaning |
|---|---|
| P0 | Can show a wrong number on a risk or money screen, or lets a research rule be broken from the UI. Fix first. |
| P1 | Needed before the next strategy goes to paper (M21/M22), or blocks a planned workflow. |
| P2 | Real gap or debt; schedule with the milestone that needs it. |
| P3 | Nice to have. |

**Effort.** S ≤ ½ session · M ≈ 1 session · L ≈ 2+ sessions (a session = one focused working block).

**Rules that apply to every item** (CLAUDE.md): failing test first; `make verify-all` green before merge; money as
decimal strings, never float; UTC in, IST shown; no strategy ids in platform UI code; every order through
`execution/risk.py`; credentials write-only; one milestone at a time.

## 1. How the audit was done

| Check | Result |
|---|---|
| Vitest | 21 files, 138 tests, all pass |
| TypeScript (`tsc -b`, `strict: true`) | clean |
| Playwright | 16 flows exist (`dashboard/e2e/`); not run in this audit |
| Production build | passes; **one 656 kB JS chunk** (Vite warns above 500 kB) |
| ESLint | **not installed**, yet the code carries `eslint-disable` comments |
| API coverage | 170 backend routes vs every path the frontend calls (`src/api/client.ts`, `src/api/v1.ts`) |
| CLI coverage | 29 `algod` commands vs the screens |
| Code read | stream client, portfolio/monitor logic, Monitor, Backtest lab, Research (F12), create-deployment, app shell, store; spot checks elsewhere |

**Limits of this audit.** The UI was not driven in a browser for this plan, and not every file was read line by
line (Settings tabs, Instruments, Account, Broker and Logs views only spot-checked). Each bug below is backed by
code evidence; the first step of each fix is a failing test that proves it, so a wrong finding shows up before any
code changes.

## 2. All items at a glance

| ID | Title | Kind | P | Effort | Goes with |
|---|---|---|---|---|---|
| BUG-1 | "Daily loss" gauge and P&L tiles show lifetime P&L, not today's | bug | P0 | M | ✅ F0 done |
| BUG-2 | Frontend and backend disagree on which deployment states are "active" | bug | P0 | S | ✅ F0 done |
| BUG-3 | Positions snapshot never clears a deployment that stopped while disconnected | bug | P0 | S | ✅ F0 done |
| BUG-4 | Reconnect snapshot caps the deployment list at 50 and overwrites the 100-row list | bug | P1 | S | ✅ F0 done |
| BUG-5 | "Orders today" counts at most 200 orders | bug | P1 | S | ✅ F0 done |
| BUG-6 | Needs-attention list misses `failed` and auth-paused deployments | bug | P0 | S | ✅ F0 done |
| BUG-7 | Backtest "clone" restores parameters after a 400 ms timer and can lose them | bug | P1 | S | ✅ F0 done |
| BUG-8 | Stream client never detects a sequence gap while connected; P&L delta can write "undefined" | bug | P2 | S | ✅ F6 done |
| BUG-9 | Market-hours panel ignores holidays and special sessions | bug | P2 | S | ✅ F2 done |
| PRC-1 | Backtest lab and Research can read the locked hold-out window | research rule | P0 | M | ✅ F1 done |
| PRC-2 | Runs started from the UI are not counted as trials in the research ledger | research rule | P0 | M | ✅ F1 done |
| PRC-3 | The research universe `nifty500-pit` can be deleted or overwritten from F6 | research rule | P1 | S | ✅ F1 done |
| PRC-4 | Deployments are configured by hand; nothing ties them to the tested configuration | research rule | P1 | M | ✅ F4 done |
| PAR-1 | Universe strategies can't be run from the UI (typed symbols; 8-result instrument picker) | partial | P2 | M | ✅ F5 done |
| PAR-2 | Backtest symbols are hard-coded to NSE equity | partial | P2 | S | ✅ F5 done |
| PAR-3 | Backtest trades table shows one page and the first 9 columns; history shows 20 runs | partial | P2 | S | ✅ F5 done |
| PAR-4 | Money sent and shown as float in reports, analytics and segment stats | partial | P1 | M | ✅ F4 done |
| PAR-5 | Exposure is "at cost": no live price, no mark-to-market, wrong for options | partial | P1 | M | ✅ F4 done |
| PAR-6 | F&O positions shown as loose legs: no grouping, payoff, Greeks or max loss | partial | P1 | L | ✅ F4 done |
| PAR-7 | Event calendar API exists (`/api/data/events`) but has no screen | partial | P1 | S | ✅ F3 done |
| PAR-8 | Bar-store inventory API (`/api/data/store`) unused; F6 shows only the database table | partial | P2 | S | ✅ F2 done |
| PAR-9 | Deployment P&L re-downloads the whole series every 20 s | partial | P2 | S | ✅ F4 done |
| MIS-1 | Data health: dataset freshness, data-check results, nightly job, token expiry | missing | P1 | L | ✅ F2 done |
| MIS-2 | Research view: preregs, ledger, register, reports, verdicts, hold-out state | missing | P1 | L | ✅ F3 done |
| MIS-3 | F&O verification results (expiry check, reference check, option spreads) | missing | P2 | M | ✅ F3 done |
| MIS-4 | Sleeve and account drawdown breaker; expected shortfall | missing | P1 | M | ✅ UI done 2026-12-08 (M21 backend partial: see roadmap) |
| MIS-5 | NSE archive datasets: coverage and quality per dataset | missing | P2 | M | ✅ F2 done |
| MIS-6 | NIFTY 500 membership history: changes, corrections, conflicts | missing | P3 | M | ✅ F6 done |
| ARC-1 | Two API generations, two WebSockets and 5 s polling feed two state stores | debt | P2 | L | ✅ F6 done (WS + 30s fallback) |
| ARC-2 | No frontend linter | debt | P1 | S | ✅ F0 done |
| ARC-3 | Single 656 kB bundle, no code splitting | debt | P3 | S | ✅ F6 done |
| ARC-4 | Reads and the telemetry socket are unauthenticated; token baked into the bundle and sent in a URL | debt | P2 | M | ✅ localhost-only documented (runbook) |
| ARC-5 | Accessibility not audited (38 `aria-` attributes in the whole UI) | debt | P2 | M | ✅ F6 done (modal dialogs + keyboard) |
| ARC-6 | Dead client methods | debt | P3 | S | ✅ F6 done |
| DOC-1 | Dashboard guide says F4 has no walk-forward or F&O; later sections say it does | doc | P2 | S | ✅ F0 done |

Counts: 9 bugs, 4 research-rule gaps, 9 partial, 6 missing, 6 debt, 1 doc = **35 items**.

---

> **Phase F0 — complete and verified twice (2026-12-05).** Pass 1 (after implementation) and pass 2 (from the committed tree, independent re-run), both green:
> `make verify-all` (ruff clean · 923 pytest · ESLint 0 errors / 41 baseline warnings · `tsc` + build), 157 Vitest, `scripts/check_openapi.py`,
> `scripts/check_no_strategy_names.py`, Playwright 23/23 (22 existing + the new BUG-7 flow). Each fix started from a failing test; the BUG-7 browser
> test was also run against the old code and fails there (received `5`, expected `9`). Not merged to `dev` yet.

## 3. Bugs

### BUG-1 — "Daily loss" gauge and P&L tiles show lifetime P&L, not today's (P0, M)

> **Status: ✅ done (F0).** Server computes today's P&L on the IST trading day (`pnl()` → `today_realized`, `trading_day`; the stream's P&L delta carries `today_realized`) and `GET /risk/daily` returns the **worst single deployment's** loss today. *Deviation from the plan:* the engine enforces `max_daily_loss` per deployment (each worker's `RiskManager`), not per account, so the gauge shows the worst single deployment, not an account sum (owner decision, option a). `dailyLoss` is gone from `aggregatePortfolio`; tiles show TODAY with since-start in the subtitle/tooltip. `day_start_equity` was not added (nothing used it).

**Context.** The Monitor's RISK HEADROOM panel and the top strip compare "DAILY LOSS" with the global limit
`max_daily_loss`, which blocks live starts and halts trading. The PAPER/LIVE P&L tiles sit next to it and read as
today's figures.

**Root cause.**
- `dashboard/src/utils/portfolio.ts:57,71` builds `dailyLoss` from each losing deployment's
  `realized + unrealized`.
- `realized` comes from `services/deployments.py:899-918` (`pnl()`): `SUM(net_pnl)` over **all** trades of the
  deployment, with no date filter. So the figure is lifetime.
- The engine's own check (`execution/risk.py:52-53,107,255-283`) uses `daily_pnl`, which **resets each day**.
- It also adds only losing deployments and ignores winners, while the engine works per deployment (and the global
  limit per account). The gauge matches neither.

**Impact.** On day 10 a deployment that lost ₹8,000 on day 1 and is flat today shows ₹8,000 "daily loss": 80 % of a
₹10,000 limit, amber. The reverse is worse: lifetime gains hide today's loss. The tile is wrong in the direction
that matters on a risk screen.

**Plan.**
1. Backend: add `today_realized`, `today_unrealized`, `day_start_equity` to `GET /deployments/{id}/pnl`, using the
   IST trading day (`clock.py`) and the same definition as `risk.py`. Add `GET /risk/daily` returning the account-level
   figure exactly as the global limit computes it (one source of truth). Money as decimal strings.
2. Frontend: the gauge's `used` = the server's account daily loss; it no longer computes it in the browser. Remove
   `dailyLoss` from `aggregatePortfolio`.
3. Tiles: show TODAY first, lifetime in the subtitle ("today −₹1,200 · since start +₹6,400").
4. Regenerate `schema.gen.ts` (`npm run gen:api`); the OpenAPI drift check in CI catches a missed step.

**Tests.** pytest: trades yesterday and today → `today_realized` counts only today in IST, around midnight UTC
(18:30 UTC = 00:00 IST). pytest: `/risk/daily` equals the value the engine compares. Vitest: gauge uses the server
value. Playwright: seeded deployment with an old loss shows 0 today.

**Done when.** The gauge equals what the engine would compare against the limit at the same moment, and both tiles
are labelled with their period.

### BUG-2 — Frontend and backend disagree on which deployment states are "active" (P0, S)

> **Status: ✅ done (F0).** One server definition, `STREAM_STATES` = `ACTIVE_STATES` + `errored` (`services/deployments.py`), used by the stream snapshots and served at `GET /system/status → deployments.stream_states`. *Deviation:* the backend `ACTIVE_STATES` itself is **unchanged** — it also drives restart recovery, shutdown, committed capital and the live-context check, where adding `errored` would change behaviour. The UI keeps a fallback copy (`ACTIVE_STATES` in `utils/portfolio.ts`, now incl. `preflight` and `errored`); a pytest contract test fails if the two diverge. The UI does not fetch the list at runtime (the contract test replaces it).

**Context.** "Active" decides whose P&L and positions are fetched, counted and shown.

**Root cause.** `dashboard/src/utils/portfolio.ts:6`: `running, paused, pausing, stopping, errored`.
`services/deployments.py:30`: `preflight, running, pausing, paused, stopping`. The UI includes `errored` and drops
`preflight`; the backend does the opposite. The stream's snapshots use the backend's list
(`services/deployments.py:594-601`), so an errored deployment's positions are never in a snapshot, and a deployment
in preflight is ignored by the UI.

**Impact.** An errored deployment, the one most likely to hold an orphaned position, has positions that are only as
fresh as the last 20 s poll and are skipped on every reconnect snapshot.

**Plan.**
1. Decide the definition once: "can hold positions or P&L that matter now" = `preflight, running, pausing, paused,
   stopping, errored`. Use it in both places.
2. Expose it: add `active_states` to `GET /system/status` (or a constants endpoint) so the UI reads it, not a copy.
3. Backend snapshot providers use the same tuple.

**Tests.** pytest: snapshot includes an errored deployment's positions. Vitest: `isActiveState` follows the server
list. Contract test: the UI's fallback list equals the backend constant (fails if someone edits one side).

**Done when.** One definition, read by both sides, with a test that fails on divergence.

### BUG-3 — Positions snapshot never clears a deployment that stopped while disconnected (P0, S)

> **Status: ✅ done (F0) — smaller than described.** The audit overstated this: the stream hook already invalidated every `["v1","dep"]` query on each (re)connect, so stale positions were re-read from REST. Added on top: the positions snapshot now also invalidates cached positions of deployments it does not list, and the reconnect handler is a tested function (`onStreamStatus`). Regression tests pin the behaviour.

**Context.** On (re)connect the server sends a positions snapshot and the client writes it into the query cache.

**Root cause.** `dashboard/src/hooks/useDeploymentStream.ts` (snapshot branch) only writes the deployments present in
`by_deployment`. The server only includes active deployments. A deployment that closed its positions and stopped
while the socket was down is absent from the snapshot, so its old positions stay in the cache.

**Impact.** Monitor and Fleet can show positions that no longer exist until the next 20 s poll. Combined with BUG-2
it can be longer, and an operator may act on a phantom position.

**Plan.**
1. In the snapshot branch: for every cached `["v1","dep",id,"positions"]` key **not** in the snapshot, invalidate it
   (re-fetch), don't delete it, so a deployment outside the active set still shows its true state from REST.
2. Same treatment for `pnl` snapshots.

**Tests.** Vitest on `applyFrame`: cache holds positions for A and B; snapshot contains only A → B's query is
invalidated. Playwright (fake stream): stop a deployment during a forced disconnect; after reconnect it shows no
positions.

**Done when.** After any reconnect the screen equals the server's state without waiting for a poll.

### BUG-4 — Reconnect snapshot caps the deployment list at 50 and overwrites the 100-row list (P1, S)

> **Status: ✅ done (F0).** Snapshot = every streamed-state deployment + the 100 most recent, with `complete`; `applyFrame` merges instead of replacing and refetches the list when `complete` is false. *Not done:* Fleet pagination UI (the API already has `next_cursor`; schedule with F5/PAR-3).

**Root cause.** REST loads `limit: 100` (`hooks/usePortfolio.ts:39`). The deployment snapshot is built with
`self.list(limit=50)` (`services/deployments.py:592`) and `applyFrame` **replaces** the cached list with it.

**Impact.** With more than 50 deployments, reconnecting drops rows from Fleet and Monitor (including counts and
P&L). Unlikely today, certain with time (stopped deployments accumulate).

**Plan.** (a) Snapshot sends active deployments plus the most recent N, with the same N as the UI, and a flag
`complete: false` when truncated. (b) `applyFrame` merges snapshot rows into the cached list instead of replacing
it, and invalidates the list when `complete` is false. (c) Fleet gets real pagination (`next_cursor` is already in
the API).

**Tests.** pytest: snapshot of 120 deployments includes every active one. Vitest: merge keeps rows not in the
snapshot.

### BUG-5 — "Orders today" counts at most 200 orders (P1, S)

> **Status: ✅ done (F0).** `GET /orders/count` (`{count, rejected}`, ORD-05) feeds the ORDERS TODAY gauge (count − rejected, matching the engine, which counts submitted orders) and the Monitor KPI. *Note:* the day filter is the UTC date prefix of `created_at`, the same as the blotter; it is only wrong for orders created between 18:30 UTC and midnight UTC, outside market hours.

**Root cause.** `hooks/usePortfolio.ts:74` fetches one page of 200 and ignores `has_more`. The ORDERS TODAY gauge and
KPI count that page.

**Impact.** Past 200 orders in a day, the gauge against `max_orders_per_day` under-reports exactly when it matters.

**Plan.** Add `GET /orders/count?from&to&state` (or include `total` in the page envelope) and use the count for the
gauge. The Monitor tables keep showing the latest page.

**Tests.** pytest for the count. Vitest: 250 orders → gauge shows 250.

### BUG-6 — Needs-attention list misses `failed` and auth-paused deployments (P0, S)

> **Status: ✅ done (F0), UI only.** `failed` (within 24 h; crit live / warn paper) and `paused`/`pausing` **with an error** (crit live / warn paper; auth/token errors open the Broker screen) are now listed. *Deviations:* no `pause_reason` column/migration (the `error` text is already served, so no schema change was needed); the *preflight too long* rule was not added (the API exposes no state-change timestamp). Both can be revisited if the text match proves brittle.

**Context.** NEEDS ATTENTION is the "is anything wrong?" list. The platform **pauses** a deployment when broker auth
fails (`services/deployments.py:477-482`, error "broker auth failed: renew the token (F9) and resume").

**Root cause.** `utils/monitor.ts:119` flags only `state === "errored"` and stale heartbeats on `running`. A
`failed` deployment (preflight or start failed) and a `paused` deployment with an `error` are not listed. Kill-switch
pauses aren't distinguished from manual pauses either.

**Impact.** The most common real-world live failure, an expired token, pauses the strategy and the cockpit shows
"All clear".

**Plan.**
1. Rules: `failed` → crit; `paused`/`pausing` with `error` → crit for live, warn for paper, text from `error`, link
   to F9 if it mentions auth; `preflight` longer than N minutes → warn.
2. Backend: include a machine-readable `pause_reason` (`manual | kill_switch | auth_failed | risk_halt`) on the
   deployment so the UI doesn't parse text.

**Tests.** Vitest table test over every state × mode × reason. pytest: auth failure sets `pause_reason`.

### BUG-7 — Backtest "clone" restores parameters after a 400 ms timer and can lose them (P1, S)

> **Status: ✅ done (F0).** Clone parameters wait in a ref and are applied when that strategy's schema arrives (`utils/cloneParams.ts`); a late `?preset=` no longer resets the form (a second race found while fixing). The Playwright test delays the schema 1.5 s and fails on the old code (received the default `5`, expected the cloned `9`). The *"loaded from run X"* banner was not added (the existing toast stays).

**Root cause.** `views/BacktestLabView.tsx:341`: `setTimeout(() => setParams(c.params), 400)`. Meanwhile the schema
effect (`:243-248`) resets `params` to the strategy defaults whenever the schema loads. If the schema takes longer
than 400 ms (first load, slow disk) the defaults land **after** the cloned values, and the run uses defaults.

**Impact.** "Clone, change one parameter, re-run" silently runs a different configuration. The run is recorded with
a different config hash, so the comparison the user thinks they're making is not the one made.

**Plan.** Replace the timer with explicit state: `pendingParams` set by clone; the schema effect applies
`pendingParams ?? defaults` and clears it. The same pattern fixes the `?preset=` deep link. Show a banner "loaded
from run X".

**Tests.** Vitest with a delayed schema mock (1 s): cloned params survive. Playwright: clone → submit → request body
carries the cloned params.

### BUG-8 — Stream client never detects a sequence gap; P&L delta can write "undefined" (P2, S)

**Root cause.** The RT-01 spec (`api_v1/realtime.py:8-10`) says clients detect `seq > last_seq + 1` and send
`resume`. `api/stream.ts` only resumes after a reconnect; in-session gaps go unnoticed. Separately, the P&L delta
handler (`useDeploymentStream.ts`) does `String(d.realized)`; a missing field becomes the string `"undefined"`, which
the decimal formatter then shows as NaN or a dash.

**Plan.** In `StreamState.accept` track `expected = lastSeq + 1` for deltas; on a gap, call a callback that sends
`{op:"resume", from_seq:lastSeq}`. Validate delta payloads (a small runtime guard) and drop malformed ones with a
console warning.

**Tests.** Vitest: deltas 1,2,4 → resume(2) sent once. Vitest: delta without `realized` leaves the cache unchanged.

### BUG-9 — Market-hours panel ignores holidays and special sessions (P2, S)

> **Status: ✅ done (F2).** `GET /market/session?date=` (MKT-02, `services/market_session.py`) answers from `NSECalendar`; the Monitor panel uses it (holiday → "Market closed — <name>", Muhurat → its own window, no pre-open) and falls back to the weekday rules with "Calendar unavailable" if the call fails. Tests: `tests/test_frontend_f2_session.py` (holiday, Muhurat Sunday, weekend, clock states, HTTP), Vitest on the panel states, e2e.

**Root cause.** `utils/session.ts` hard-codes weekday hours and says so. The backend has the NSE calendar (holidays
2021→, special sessions such as Muhurat, verified in M17).

**Impact.** On a holiday the cockpit shows "OPEN"; on a Muhurat Sunday it shows "CLOSED".

**Plan.** Add `GET /market/session?date=` (state, open/close times, reason, e.g. "Diwali — Muhurat 18:00-19:00")
from the existing calendar. The panel uses it and falls back to the current rules only if the call fails, marked
"calendar unavailable".

**Tests.** pytest on a known holiday and a Muhurat date. Vitest on the panel states.

---

## 4. Research-discipline gaps

These matter because the strategy-first process the owner chose relies on three guarantees: the hold-out year is
untouched, every trial is counted, and what is deployed is what was tested. The CLI enforces all three; the UI
enforces none.

### PRC-1 — Backtest lab and Research can read the locked hold-out window (P0, M)

> **Status: ✅ done (F1).** `ResearchGuard` (`services/research_guard.py`) is called by `POST /backtests`, the clone endpoint and `POST /research` before anything queues. *Owner decisions:* the binding is `docs/research/prereg/registry.json` (strategy → prereg + hold-out start; `equity-sleeve` → `eq-sleeve` registered); the gate state is read from the ledger (`§6.2 gate` row with decision `pass`; `fail` or a `final` row closes it for good); after a recorded pass the UI may read the hold-out and every read is logged (`run=ui-holdout-read`). The UI caps the TO picker, shows the server's reason and disables RUN. *Deviations:* the "result flag" for unregistered strategies is a run **warning** plus `holdout_read` in the 202 body (no manifest schema change); the unrelated in-run `holdout_pct` is untouched; the guard covers the API/UI only (the CLI keeps its own `--holdout-start` rules).

**Context.** Research rule: data from 2025-12-01 on is locked until a strategy passes §6.2, then read once
(`research/holdout.py`, enforced in `run_signal_test` and `strategy-test`).

**Root cause.** The backtest and research APIs (`services/backtest*.py`, `services/research.py`) have no hold-out
check. `services/research.py:113-126,269` has an unrelated `holdout_pct` (last X % of the run's own range). F4/F12
accept any date range.

**Impact.** One F4 run of the credit-spread plugin to "today" shows the hold-out year and spends the only clean test
the plan has, with no trace.

**Plan.**
1. Backend: a single `holdout_guard(strategy_id, to_date)` used by `POST /backtests` and `POST /research`. If
   `to_date` ≥ the lock date and that strategy's prereg has not passed §6.2, reject with `HOLDOUT_LOCKED` (409),
   naming the lock date. Strategies without a prereg (e.g. `reference-sma`) are not blocked; their results get a
   `holdout_read: true` flag.
2. The lock date and the prereg status come from the files the CLI already uses (`docs/research/prereg/*`, ledger).
3. Frontend: date pickers show the lock as a shaded range and a note "locked until §6.2 passes"; a 409 shows the
   reason, not a generic error.
4. Audit: any run that reads the window is written to the ledger as `run=ui-holdout-read`.

**Tests.** pytest: blocked for a prereg'd strategy, allowed after a recorded pass, allowed for unregistered ones
with the flag. Playwright: picking a date in the lock shows the reason.

**Done when.** No path in the UI or API can read the hold-out of a pre-registered strategy before its pass, and any
read is logged.

### PRC-2 — Runs started from the UI are not counted as trials (P0, M)

> **Status: ✅ done (F1) for pre-registered strategies.** Every accepted F4/F12 run appends one ledger row per distinct configuration (`run=ui`, same `config_hash`; a grid of 9 → 9 rows, a repeat → 0), and the form shows "N new trials will be counted" before submit (`POST /research/trial-preview`). Rows are written at submit time (a run that later fails still counts: conservative). *Not built — needs a decision:* the plan's separate **exploration log** for strategies without a prereg (the owner's answer covered pre-registered strategies only); today those runs are not recorded anywhere.

**Context.** The Deflated Sharpe in `strategy-test` uses "grid size + earlier trials of the prereg (the ledger's
count)" (`research/strategy_gate.py` docstring). Trials only reach the ledger through the CLI.

**Root cause.** `services/research.py` and the backtest service never call `research/ledger.py`.

**Impact.** Twenty quick optimisations in F12 before the official run are twenty uncounted trials; the Deflated
Sharpe then overstates significance. That is the overfitting the process exists to stop.

**Plan.**
1. Every F4 backtest and F12 optimise/walk-forward run of a strategy that has a prereg appends ledger rows (one per
   distinct config hash; the same hashing as the CLI, so repeats don't inflate the count), marked `run=ui`.
2. The F4/F12 form shows "this run will be counted as N trials for prereg X" before submit.
3. Strategies without a prereg: runs are logged to a separate "exploration" table, not the ledger, and a later
   prereg must declare whether exploration happened (honest disclosure in the prereg template).

**Tests.** pytest: F12 grid of 9 → 9 ledger rows; same grid again → 0 new rows. Vitest: counter text.

### PRC-3 — `nifty500-pit` can be deleted or overwritten from F6 (P1, S)

> **Status: ✅ done (F1).** Generated universes get a `<name>.meta.json` sidecar (`generated_by`, `content_hash`, `built_at`); the API refuses PUT/DELETE with `UNIVERSE_READ_ONLY` (409); F6 shows LOCKED, the version (first 8 hex of the hash) and disables DEL/SAVE-over. *Deviations:* the version is a **content hash of the CSV** (not an inputs hash); new `algod universe-lock <name>` marks an existing universe — it was run once locally for `nifty500-pit` (built before locking existed; `data/` is git-ignored, so repeat it on any other machine).

**Root cause.** F6 lists every CSV in `data/universes/` and offers replace (`PUT /universes/{name}`) and delete
(`DELETE /universes/{name}`). `nifty500-pit` is a generated artefact
(`algod constituents-build`), and every M20 result depends on it.

**Plan.** Mark generated universes read-only: a sidecar `<name>.meta.json` written by `constituents-build`
(`generated_by`, inputs hash, date). The API refuses PUT/DELETE on them (`UNIVERSE_READ_ONLY`), and the UI shows a
lock and "rebuild with `algod constituents-build`". Also show the inputs hash so a run can be tied to a universe
version.

**Tests.** pytest: PUT/DELETE refused; user-pasted universes still editable.

### PRC-4 — Deployments are configured by hand; nothing ties them to the tested configuration (P1, M)

**Context.** The promotion gate checks 20 paper sessions and an approved review per **strategy**
(`/strategies/{id}/promotion`). The strategy test passes a specific **configuration** (parameters, costs, sizing,
universe).

**Root cause.** F1 create (`views/fleet/CreateDeployment.tsx`) takes parameters, instruments and capital typed in by
hand. Deployment rows carry no reference to a backtest run, prereg or verdict.

**Impact.** Paper can run a configuration that was never tested (one mistyped delta), and the paper sessions still
count toward promotion.

**Plan.**
1. "Deploy this configuration" on a passed strategy-test report (MIS-2) and on any backtest: pre-fills F1 and stores
   `source_run_id` and `config_hash` on the deployment.
2. Promotion gate: for a strategy with a prereg, only sessions of deployments whose config hash equals the passed
   one count; others are shown as "untested configuration".
3. Fleet shows a "TESTED ✓ / UNTESTED" badge per deployment.

**Tests.** pytest: sessions with a different hash don't count. Playwright: deploy-from-report flow.

---

## 5. Partly built

### PAR-1 — Universe strategies can't be run from the UI (P2, M)

**Root cause.** F4 takes a typed symbol list (`views/BacktestLabView.tsx` symbols field); the universe field only
**filters** that list (`views/universe.ts`). F1 adds instruments one at a time from an 8-result search
(`CreateDeployment.tsx:56-57`). A plugin like `equity-sleeve` needs the ~500 point-in-time members.

**Plan.** Add "Symbols: all members of universe X" (mode switch). The server expands members over the date range
(the CLI already does: `load_point_in_time(...).members_over`). For deployments, resolve today's members and show the
count, with a refresh rule (e.g. at each rebalance). Respect the plugin's `min_symbols`.

**Tests.** pytest expansion over a date range; Playwright run of a multi-symbol plugin from a universe.

### PAR-2 — Backtest symbols hard-coded to NSE equity (P2, S)

**Root cause.** `BacktestLabView.tsx:279` sends `segment: "NSE_EQ", instrument: "EQUITY"` for every symbol, so
indices (NIFTY, `IDX_I`) and ETFs can't be backtested directly except through the F&O block.

**Plan.** Use the instrument picker (as F1 does) or resolve segment from the instrument master server-side; show
the resolved segment next to each symbol.

### PAR-3 — Backtest trades and history are truncated (P2, S)

**Root cause.** Trades table shows the first page and `Object.keys(trades[0]).slice(0, 9)`, i.e. whatever 9 keys
come first. Run history: `limit: 20` (`:253`), no paging.

**Plan.** Fixed, meaningful columns (entry/exit IST, symbol, side, qty, entry/exit price, gross, costs, net, MAE/MFE,
exit reason), column picker for the rest, server paging, CSV export (exists). History: paging and filters by
strategy/date/status.

### PAR-4 — Money as float in reports, analytics and segment stats (P1, M)

**Root cause.** `api/v1.ts:114-116,271-280,306-309` type `net_pnl`, `gross_pnl`, `costs`, `charges_by_type` as
`number`; the backend sends floats there; the UI uses `.toFixed(2)`. Rule 7 of CLAUDE.md: money is Decimal / decimal
strings.

**Impact.** Rounding drift in totals, and different numbers in different panels for the same run (cost waterfall vs
report).

**Plan.** Backend: return decimal strings in these payloads (a schema change; old clients get the same field
names). Frontend: use `utils/decimal.ts` (already used by the Monitor) everywhere money is shown. Add a contract test
that walks the OpenAPI schema and fails if a money-named field (`*_pnl`, `*cost*`, `charges*`, `capital`, `equity`)
is a number.

### PAR-5 — Exposure is "at cost" (P1, M)

**Root cause.** Position payloads carry no live price (`utils/portfolio.ts` comment), so exposure = |qty| × avg
price, and there's no per-position unrealized P&L. For a short option, "exposure" = premium × qty, which says
nothing about the risk.

**Plan.** Backend: add `ltp`, `ltp_ts`, `unrealized`, and for options `notional = |qty| × underlying spot` and
`delta_notional`, from the trading loop's latest quotes (it already polls them). Frontend: show MTM, LTP age
(stale > 60 s amber), and for F&O replace "exposure" with max loss and delta (PAR-6).

### PAR-6 — F&O positions shown as loose legs (P1, L)

**Context.** Status item 6: "Not built: Greeks/payoff screens". The credit-spread strategy (M22) holds 2–4 legs per
position.

**Root cause.** Positions are per symbol; leg groups exist in the engine (M19 atomic leg groups) but are not exposed
to the UI.

**Plan.**
1. Backend: expose `leg_group_id` on orders and positions, and a `GET /deployments/{id}/structures` that returns each
   group: legs, net credit/debit, max profit, **max loss** (wing width × lot − credit), breakevens, DTE, net Greeks
   (delta, gamma, theta, vega from the existing `options_model.py`), and current value vs entry.
2. Frontend: STRUCTURES panel on the deployment detail and Monitor. One row per spread with expandable legs. Payoff at
   expiry chart (lightweight-charts line), current spot marker, stop and target lines. Max loss used vs the
   ₹7,500 per-position cap (gauge).
3. Kill/flatten acts on the whole group (it already does atomically in the engine; the button must say so).

**Tests.** pytest on a known iron condor: max loss, breakevens, Greeks vs hand calculation. Vitest on the panel
maths. Playwright with the fake Dhan.

### PAR-7 — Event calendar API without a screen (P1, S)

> **Status: ✅ done (F3).** *Owner decision (2026-12-05):* UI edits write `config/events.csv` directly, with an audit entry (`events.update`: added / removed / changed, sha256). Settings has an EVENT CALENDAR table (date, type from a fixed list, description, source link), add / edit / delete, CSV import (merged into the table, written only on SAVE) and a "used by" note that says plainly nothing reads it yet. The legacy raw `PUT /api/data/events` now goes through the same validation and audit. *Deviations:* the file gains `type` and `source` columns (a legacy `date,label` file is still read, types inferred from the label, and `data/events.load_events` is unchanged); `config/events.csv` is git-ignored, so the audit log is the history.

**Root cause.** `GET/PUT /api/data/events` exists (`api.py`), no frontend call. QS-STR-10 says the event calendar
"exists; confirm content". The M22 plan uses it as gate 2 (skip Budget/RBI/election-result days).

**Plan.** Settings → Calendar gets an EVENTS table (date, type, description, source link), add/edit/delete,
import CSV, and a "used by" note. Validation: date in IST, type from a fixed list. Every edit audited.

### PAR-8 — Bar-store inventory unused (P2, S)

> **Status: ✅ done (F2).** The freshness grid reads the parquet bar store itself (one column per file, cached by mtime: ~1 s cold for 3,400 files, then instant) instead of calling `/api/data/store`, which reads every file's index on each request and returns one row per symbol. Per Dhan store the grid shows symbols, rows, first/newest date and how many symbols are behind. The legacy endpoint is still unused by the UI.

**Root cause.** `GET /api/data/store` (parquet inventory: symbol, timeframe, rows, first/last bar) has no UI; F6
coverage reads the database table only.

**Plan.** Feed MIS-1's freshness grid from it (see there).

### PAR-9 — Deployment P&L re-downloads the whole series every 20 s (P2, S)

**Root cause.** `usePortfolio` polls `v1.deploymentPnl(id)` every 20 s; `pnl()` returns all rows. The API supports
`since`, the client doesn't use it.

**Plan.** First load gets the series; polls pass `since=<last ts>` and append. Monitor only needs the totals, so it
should call a totals-only variant.

---

## 6. Missing (backend or data exists, no screen)

Principle for all of these: **read-only screens over data that already exists.** One-shot research steps
(`signal-test`, `strategy-test`, hold-out) stay in the CLI on purpose. A run button invites re-running until
something passes.

### MIS-1 — Data health (P1, L)

> **Status: ✅ done (F2).** *Owner decisions (2026-12-05):* (1) the nightly job is extended to Dhan — new `algod nightly` (`ops/nightly.py`, LaunchAgent `com.algod.nightly` at 22:00 IST Mon–Fri under `caffeinate`) runs the `make data-update` sequence, keeps going past a failed step and writes `data/logs/nightly-status.json` + `nightly-<date>.log`; it replaces `com.algod.nse-nightly`; (2) a red dataset or failed nightly run queues one email per day through the outbox (new alert event `data_health`, sent after each nightly run and by `algod eod-report`; `algod data-health --alert` by hand). *Deviations:* no "HEALTH tab" (the dashboard rule is no tabs) — it is the top section of F6; "errors in the last check" come from the ingest log (`nse_ingests`, last 30 days) rather than a JSON written next to the text report, which is shown as an OPEN REPORT viewer; the Dhan stores' headline date is the date half the symbols reached; `fo_bhavcopy`, press releases and the F&O minute cache are shown but are not in the nightly job, so they never turn the top bar amber. The top-bar DATA badge is amber for red (as planned), not red. *Not done:* the LaunchAgent is not installed on this Mac (`algod generate-launchd` + `launchctl load`); the Dhan token is still renewed by hand — the screen shows its expiry. *Real finding on first run:* the local Dhan daily store is 1 trading day behind (803 of 1,193 symbols lack 2026-12-04).

**Context.** Data updates will run unattended (nightly pipeline, NSE + Dhan). Paper/live warm-up will read the local
store (status item 10). A silent failure then corrupts backtests and warm-ups.

**What exists.** `make data-check` writes `data/reports/data-check-*.txt`; `algod data-report`, `nse-report`,
`index-close-check`; `/api/data/store`; `/broker/status` (token); job logs in `data/logs/`.

**Plan.**
1. Backend (read-only): `GET /data/health` returning, per dataset (Dhan daily, Dhan 5-min, each NSE archive,
   press releases, F&O caches): last date stored, expected last trading day (calendar), lag in trading days, rows,
   errors in the last check, link to the report. Plus `nightly`: last run start/end, exit status, log tail, next
   scheduled run; `token`: expiry and hours left. The data-check job writes a JSON next to the text report so the
   API reads structure, not text.
2. Frontend: F6 → HEALTH tab (top of F6). Grid with green/amber/red per dataset (red = lag ≥ 2 trading days or check
   errors), nightly job card, token card, "open report" links. Top-bar dot turns amber when anything is red.
3. Alerts: a red dataset or failed nightly run queues an email through the existing outbox.

**Tests.** pytest with a fixture store (one stale dataset → red; holiday doesn't count as lag). Vitest grid. Playwright
renders with seeded reports.

**Done when.** The owner can tell from one screen whether yesterday's data is in, without opening a terminal.

### MIS-2 — Research view (P1, L)

> **Status: ✅ done (F3), read-only (owner decision 2026-12-05; no approve button).** `GET /research/preregs | /preregs/{id}/document | /ledger | /reports/{name}` (RES-07..10) parse the existing files (prereg markdown, `ledger.md`, `signals.md`, reports, `registry.json`); a golden test runs over the real M20 records (momentum-12-1 / low-vol / high-52w accepted, rev-5d and intraday-mom failed, eq-sleeve closed on §6.2 with its three failed checks and 27 ledger trials). The PIPELINE section is the top of F12 (above EXPLORE; the dashboard rule is no tabs). *Deviations:* markdown is rendered by a small in-repo renderer that escapes everything first (no new dependency, no separate sanitiser); the plan's `/research/register` and `/research/holdout` are folded into RES-07; the "paper" stage is not shown (nothing links a deployment to a prereg yet); signal horizons come from the register, so a failed signal shows none.

**Context.** The owner approves preregs and results. Today that's markdown files and chat questions.

**What exists.** `docs/research/prereg/*.md`, `docs/research/ledger.md`, `docs/research/signals.md` (register),
`docs/research/reports/*.md`, `research/holdout.py`, strategy-test reports.

**Plan.**
1. Backend (read-only): `GET /research/preregs` (id, title, horizon, status, approval date, linked reports),
   `GET /research/ledger?prereg=` (rows, trial count per prereg), `GET /research/register` (accepted signals with
   IC, t, version), `GET /research/reports/{id}` (markdown → rendered HTML server-side, sanitised), `GET
   /research/holdout` (lock date, which preregs have used their one run). Parse the existing files; don't create a
   second source of truth. If parsing turns out fragile, the CLI also writes a JSON sidecar.
2. Frontend: F12 gets a second tab, PIPELINE (F12 keeps optimise/walk-forward as EXPLORE). Per prereg a card:
   status (draft → approved → signal pass/fail → strategy pass/fail → hold-out → paper), verdict table with each
   §6.2 check and its value vs the bar, trial count, links to reports. Register table. Hold-out banner.
3. Owner actions stay outside the UI for now (approvals are commits). Later option: an "approve" button that writes
   the approval line and commits, audited. Not in this item.

**Tests.** pytest parsers against the real files in the repo (golden test over the M20 records). Vitest cards.

### MIS-3 — F&O verification results (P2, M)

> **Status: ✅ done (F3).** Settings → F&O has a VERIFICATION CHECKS panel: the latest `fo-reference-check` and `fno-expiry-check` results (pass / notes / fail / partial / not run, what differs and example dates) and the latest measured option bid-ask spread by strike distance with its date. *Change to the CLI:* `fo-reference-check` and `fno-expiry-check` now save their JSON to `data/reports/` themselves (before, only a shell redirect in `make data-fno` did, and only for the first). *Real finding on first run:* the saved reference check **fails** for BANKNIFTY — 130 settled expiries NSE lists that our rules do not generate (weekly expiries before the 2024 change) and 10 our rules generate that NSE never settled; the Makefile says that set must be empty. Not fixed here; it is a rules/data question for the owner.

**What exists.** `algod fno-expiry-check`, `fo-reference-check`, `option-spreads` write JSON to `data/reports/`.

**Plan.** F8 → F&O gets a CHECKS panel: latest result of each (date, pass/fail, mismatches listed), and the
measured option spread median per strike distance with the date measured (feeds the M22 cost setting). Read-only;
`option-spreads` stays a CLI run during market hours.

### MIS-4 — Sleeve and account drawdown breaker; expected shortfall (P1, M; built with M21)

> **Status (2026-12-08): done.** F5 gauges, top-bar indicator, Monitor crit attention item, "blocked by sleeve breaker"
> on live deployment cards, typed release with a reason, ES 95 % in F4 analytics and F1 drift, Playwright trip/release
> flow. Breakers cover **live** deployments only (owner decision 2026-12-08). The breaker itself pauses running live
> deployments in scope (it was only blocking starts, and only when the screen was open, until the 2026-12-08 audit).

**Context.** Requirements QS-RISK-03/07: drawdown breaker per sleeve (equity 15 %, F&O 20 %) and account (15 %),
pauses new entries, alerts, needs a typed release. ES (95 %) in analytics.

**Plan (UI part of M21).**
- F5 RISK: three gauges (account, equity sleeve, F&O sleeve): drawdown from peak vs stop, peak date, ₹ to stop.
- Breaker tripped → Monitor attention item (crit), top-bar indicator, deployment rows show "blocked by sleeve
  breaker".
- Release: typed `RELEASE-<SLEEVE>` with a reason, same pattern as the kill switch; audited.
- F4 analytics: ES 95 % next to max drawdown; F1 drift compares paper/live ES with the backtest.
- Tests: Playwright trip/release with the fake engine; negative test that release without typed text fails.

### MIS-5 — NSE archive datasets (P2, M)

> **Status: ✅ done (F2, basic as planned).** `GET /data/health/{dataset}` (DHL-02) and the COVERAGE drill-down for bhavcopy, delivery, participant OI, F&O ban, index close and F&O bhavcopy: 60-day coverage calendar (stored / closed / not published / error / trading day never fetched), status counts, errors, duplicate keys and per-row quality flags from the same `quality_report` as `nse-report`. No charts of the data, as planned.

**Plan.** Under F6 → HEALTH, a per-dataset drill-down (bhavcopy, delivery, participant OI, F&O ban, index close, F&O
bhavcopy): coverage calendar, quality flags from `nse-report`, last fetch. No charts of the data itself until a
strategy uses it (then its own report shows it).

### MIS-6 — NIFTY 500 membership history (P3, M)

**Plan.** Read-only page: members on a chosen date, change log with source release, the corrections file with
reasons, open conflicts (BALKRISIND, MUNJALSHOW). Useful for audit, not for daily work.

---

## 7. Architecture and code quality

### ARC-1 — Two API generations, two sockets, polling, two state stores (P2, L)

**Root cause.** History: the UI started on the legacy `/api/*` routes and `/ws/telemetry`, then moved to `/api/v1`
and RT-01 (`/api/v1/ws/stream`). Both still run. `App.tsx` opens `/ws/telemetry` **and** the RT-01 stream, and polls
`refreshCore` + `syncEventsSince` every 5 s; state lives in zustand (`store/terminalStore.ts`) and TanStack Query.
36 `refetchInterval`s exist besides.

**Impact.** Three paths can show different values for the same thing; more load; harder to reason about bugs like
BUG-3/4.

**Plan.** (1) Inventory each legacy call (`api/client.ts`: health, kill layer 2/3, reconcile, events, audit,
preflight, jobs, dhan status, logs) and its v1 equivalent; add missing v1 routes. (2) Move telemetry onto an RT-01
channel (`logs`). (3) Delete `/ws/telemetry` usage and the 5 s loop; zustand keeps only UI state (workspace,
density, modals). (4) Keep legacy routes server-side for one release, marked deprecated, then remove (ADR).

### ARC-2 — No frontend linter (P1, S)

> **Status: ✅ done (F0).** ESLint 9 (`eslint.config.js`: typescript-eslint, react-hooks, jsx-a11y), `pnpm run lint`, `make ui-lint`, part of `make verify-all`. *Deviations:* the repo uses **pnpm** (not npm); the existing accessibility violations (33 `jsx-a11y` findings: clickable divs, modal backdrops, `autoFocus`) are **warnings**, not errors, and tracked under ARC-5 — `--max-warnings 41` is the baseline so the count cannot grow. The real errors (unused imports) were fixed; the 8 `exhaustive-deps` warnings remain. *Not done:* the GitHub CI frontend job still uses npm/`package-lock.json`, which does not exist (see section 11).

**Root cause.** No ESLint in `package.json`, but code has `eslint-disable-next-line react-hooks/exhaustive-deps`
(`hooks/usePortfolio.ts:32`, `hooks/useUrlState.ts:21`). Hook-dependency bugs like BUG-7 are what that rule catches.

**Plan.** Add ESLint with `react-hooks`, `@typescript-eslint` (recommended), `jsx-a11y`; fix or justify each
finding; add to `make verify-all` and CI.

### ARC-3 — Single 656 kB bundle (P3, S)

**Plan.** `React.lazy` per workspace (F4, F12, F6, F8 are heavy), charts in their own chunk. Target: first load
< 300 kB. Low priority on a local app.

### ARC-4 — Authentication gaps (P2, M)

**Root cause.** `api.py:253`: the token is required only for POST/PUT/DELETE; GETs (account, positions, orders) and
`/ws/telemetry` (`api.py:1047`) are open. The UI token is `VITE_ALGO_API_TOKEN`, which Vite inlines into the JS
bundle, and the stream sends it as `?token=` in the URL (`api/stream.ts`), where it can reach logs. The comparison is
a plain `!=`.

**Impact.** Acceptable while the server binds `127.0.0.1` (Makefile). Not acceptable for any LAN/VPS use.

**Plan.** Document the localhost-only assumption now (runbook). Before any non-local use: cookie session or
token on all methods, WS auth by first message instead of query string, `hmac.compare_digest`, refuse to start on a
non-loopback host without a token.

### ARC-5 — Accessibility not audited (P2, M)

**Plan.** Run axe (via Playwright) on every workspace; fix contrast, labels, focus order; keyboard-only pass over
the kill switch and live start dialogs (the most important to get right). Add the axe check to Playwright.

### ARC-6 — Dead client methods (P3, S)

`v1.fills`, `v1.health`, `v1.job`, `v1.deployment` are never called. Remove with ARC-1 or start using them.

---

## 8. Documentation

### DOC-1 — Dashboard guide contradicts itself on F4 (P2, S)

> **Status: ✅ done (F0).** The F4 paragraph in `docs/guides/dashboard.md` now says the F&O block and fill model are on F4 and walk-forward/optimiser live in F12; the guide also documents today's P&L, the gauge definition, the exact orders count and the new attention rules.

`docs/guides/dashboard.md:114` says F4 doesn't offer walk-forward, fill model/latency or F&O; the F&O, fill model and
F12 sections say they exist. Rewrite the F4 paragraph; update the guide in the same commit as every item above.

---

## 9. Execution order

Each phase is one branch and one merge into `dev`, with `make verify-all` green. Phases attach to the milestone that
needs them (CLAUDE.md rule 1).

| Phase | Items | Why now | Effort |
|---|---|---|---|
| **F0 — wrong numbers and tooling** | BUG-1, BUG-2, BUG-3, BUG-6, BUG-5, BUG-4, BUG-7, ARC-2, DOC-1 | Risk screens must be right before any paper trading | ~2 sessions — **✅ done** (branch `feat/frontend-improvements`) |
| **F1 — research guarantees** | PRC-1, PRC-2, PRC-3 | Must be in place before the M22 prereg is approved, or the hold-out and trial count can be spoiled from the UI | ~1.5 sessions — **✅ done** (branch `feat/frontend-f1-research-guarantees`) |
| **F2 — data health** | MIS-1, PAR-8, MIS-5 (basic), BUG-9 | Ships with the nightly NSE + Dhan pipeline | ~2 sessions — **✅ done** (branch `feat/frontend-f2-data-health`) |
| **F3 — research view** | MIS-2, MIS-3, PAR-7 | Owner reviews the M22 prereg and results here; event gate needs the calendar | ~2 sessions — **✅ done** (branch `feat/frontend-f3-research-view`) |
| **F4 — F&O oversight and sleeve risk** | PAR-6, PAR-5, MIS-4, PRC-4, PAR-4, PAR-9 | Before the credit-spread strategy starts paper (M21 + M22) | ~3 sessions — **✅ done** (F4 + M21/MIS-4) |
| **F5 — equity universes** | PAR-1, PAR-2, PAR-3 | When the next equity strategy is attempted | ~1.5 sessions — **✅ done** (branch `feat/frontend-f5-equity-universes`) |
| **F6 — architecture** | ARC-1, ARC-3, ARC-4, ARC-5, ARC-6, BUG-8, MIS-6 | When the above is stable | ~3 sessions — **✅ done** (branch `feat/frontend-f6-architecture`) |

Total ≈ 15 sessions. F0 and F1 are the only phases I'd start before the M22 decisions; the rest follow the
strategy's milestones.

## 10. Decisions for the owner

1. **Order:** start F0 + F1 now (recommended), or keep the frontend for after M22?
2. **PRC-1 hold-out guard:** block hold-out reads for pre-registered strategies (recommended), or only warn and log?
3. **PRC-2 counting:** count UI runs of a pre-registered strategy in the ledger (recommended), or forbid UI runs of
   pre-registered strategies entirely?
4. **ARC-4:** confirm the dashboard stays localhost-only (then auth hardening is P3), or plan for remote access.

## 11. Found while executing F0 — ✅ all done

1. **✅ done (F0) — The e2e suite was red before F0.** Since M20 added `equity-sleeve`, it sorts before `reference-sma` and the forms select it by default, so four flows (F4, F12, F1, F5) failed on `dev`. F0 fixed the tests (select the strategy explicitly) — product code unchanged.
2. **✅ done (F0) — P5 phone test was racy** (scrolled the index strip before its quotes loaded); fixed by waiting for the items.
3. **✅ done (`82148e0`) — CI frontend job:** `.github/workflows/ci.yml` now uses `pnpm` (`dashboard/pnpm-lock.yaml`), runs `pnpm run lint`, `pnpm run build`, `pnpm test`, and Playwright E2E.
4. **✅ done (`046c2e2`) — "Active" has a third meaning:** `uq_deployments_active` (migration `0011`) now includes `errored`, blocking a new deployment of the same strategy+mode while an errored one may still hold a position (`tests/test_section11_and_exploration.py`).
5. **✅ done (`046c2e2`) — All three global gauges are per-deployment in the engine:** `daily_risk()` now returns `worst_positions` and `worst_orders_today` per deployment, and the OPEN POSITIONS and ORDERS TODAY gauges use those per-deployment figures (`tests/test_section11_and_exploration.py`).
6. **✅ done (`046c2e2`) — `execution/risk.py` money & clock:** uses `Decimal` (`daily_pnl_dec`) and `clock.py` (`tests/test_section11_and_exploration.py`).
7. **✅ done (`82148e0` + `alert_worker.py` IST bounds) — Orders day filter uses IST:** `services/orders.py` (`_ist_bounds`) and `services/alert_worker.py` (`compose_daily_summary`) convert the IST calendar day to UTC `[lo, hi)` bounds (`tests/test_section11_and_exploration.py`).
