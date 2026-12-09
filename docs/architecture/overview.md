# ARCHITECTURE

As built (2026-12-01). Back end `backend/src/algo_dashboard/` (FastAPI, Python 3.12, SQLite WAL + parquet) · front end
`frontend/` (React 18, TypeScript, Vite, TanStack Query, one small Zustand store).

## Layout

```
frontend/src/         views/ (one per F-key) · api/ (v1.ts hand-typed + schema.gen.ts generated, stream.ts RT-01)
                      hooks/ (useDeploymentStream, useUrlState) · components/terminal/ (chrome, TypedConfirm)
backend/src/algo_dashboard/
  api.py              app, error envelope, auth middleware, lifespan (recovery, workers, reconcile at boot)
  api_v1/             routers: system broker account instruments market_data strategies backtests deployments
                      risk alerts settings realtime         ← thin; logic lives in services/
  services/           backtest deployments(state machine) orders live promotion reconciliation alerts
                      alert_worker app_settings presets cost_settings coverage ingest …
                      data_sync (planner, queue worker, EOD scheduler, status) data_sync_config
                      live_capture (capture + daily supervisor) instance (server lock, sync leader lease)
  execution/          risk.py (the gate) runner.py (TradingLoop) paper.py dhan_live.py (DhanBroker) feed.py
                      paper_worker.py live_worker.py db_journal.py killswitch.py order_fsm.py
  backtest/           engine.py (no-lookahead) costs.py (Decimal) metrics.py repro.py (hashes, artifacts)
  data/               dhan_client.py rate_limiter.py dhan_budget.py (shared, cross-process) store.py (parquet)
                      layout.py (every data path) raw_store.py curate.py catalog.py calendar.py instruments.py
                      dhan_feed.py (live WebSocket client) live_bars.py (1-min builder) live_store.py (live.db)
                      renames.py
  strategies/         base.py registry.py  <plugin>/  ← the ONLY place strategy code may live
  db/                 connection.py (WAL, retry) migrations.py (append-only, v1–v32) money.py repository.py
  testing/fake_dhan.py   in-process Dhan v2 fake with fault injection (401/429/DH-904/slow ack/rate limits)
  testing/fake_dhan_feed.py  Dhan live-feed WebSocket fake (quotes, 805, token expiry, silence, connect limit)
backend/scripts/      e2e_server.py (isolated seeded stack) · check_no_strategy_names.py · check_openapi.py
```

## One strategy, three modes

`strategy.on_bar(ctx) → [OrderIntent]` is identical in backtest, paper and live. Only the broker differs:

```
bars/quotes ─► strategy ─► OrderIntent ─► RiskManager.approve ─► broker ─► fill ─► journal/DB ─► RT-01
                                           (reject → skip log)   Simulated | PaperBroker | DhanBroker
```

- **Backtest**: `BacktestEngine` over parquet bars; orders fill at the next bar open ± slippage with the Decimal cost
  model; results are artifacts + three hashes (config, code git, data) so a re-run is byte-identical.
- **Paper**: `PaperWorker` = `TradingLoop` + `PaperBroker` + `RiskManager` + `DbJournal`, quotes from Dhan (or the
  opt-in simulated feed).
- **Live**: `LiveWorker` = same loop with `DhanBroker` through the shared token-bucket limiter (90 % of Dhan's limits).

## Deployments

`DeploymentService` is the only writer of `deployments.state` (conditional `UPDATE … WHERE state IN (…)`, so concurrent
requests cannot both win; one active per (strategy, mode) via a partial unique index). Each deployment owns its
worker thread, broker, risk manager, journal directory and rows keyed by `deployment_id`; a failure only ends that
deployment. A monitor thread per deployment writes heartbeats, positions/P&L snapshots and logs, detects a dead
worker (`errored`), pauses on broker auth failure, and (live) reconciles every 15 s.

```
created ─► preflight ─► running ◄─► pausing ─► paused ─► stopping ─► stopped        failed ─► preflight (retry)
              │            └────► errored ───────────────► stopped                  stopped ─► preflight (restart)
```
Boot: any active deployment becomes `stopped` with `error="interrupted by restart"`; nothing auto-resumes.

## Live gate (see STATUS for the full list)

`start(confirm_token)` → `services.live.live_checks` (token, IP, Dhan kill switch, funds, limits, market, platform kill
switch, **fresh reconciliation**, promotion) → `consume_token` (atomic, single use, 60 s) → worker. Any failure raises
before a state change. `RiskManager` additionally enforces the minimum-size caps for live.

## Data platform (M32)

```
Dhan REST ──(sync lane, budget)──► raw/ (immutable, manifest) ──curate──► daily/ 5m/ 1m/ (official) ──► bar_series catalog
   ▲  planner → sync_tasks (durable queue) → SyncWorker                     ▲
   └─ EodScheduler: catch-up on start, "due and not done" after 16:15 IST    │ supersedes after EOD
Dhan feed (WebSocket) ─► DhanFeed ─► LiveBarBuilder ─► live.db (provisional 1-min) ─► SYN-07 / charts (merged, flagged)
```

One server per data directory (`server.lock`); the sync runs only in the holder of the `data_sync_leader` lease, so
`algod data-sync --once` and a server never work the queue together. Every Dhan request goes through the shared budget
(`dhan_budget.db`: per-lane allotments, a background rate, one cooldown for every caller). Raw files are never
rewritten; curated files are rebuilt from raw; an increment that would shrink a curated file is refused. Summary
real-time streams (sync progress, live status) are coalesced to one frame a second and kept out of the resume ring's
capacity.

## Concurrency & failure rules

| Concern | Rule |
|---|---|
| Single order writer | all order IO for a deployment happens under the loop's state lock; kill/flatten take the same lock, so a kill waits for an in-flight order and the next entry is rejected before any broker call |
| Kill switch | state = last row of `kill_switch_events` (survives restarts); blocks start/resume; release never resumes |
| Idempotency | `Idempotency-Key` on deployment start/pause/stop/confirm, order cancel, flatten, risk engage/release; replay returns the stored response, a different body → 409 |
| Broker `correlationId` | unique per order (Dhan de-duplicates on it; a reused strategy tag silently turned an exit into a no-op) |
| WS | state-based deltas after DB commit; a snapshot sets the client watermark, deltas apply only if `seq` > watermark |
| Secrets | credentials write-only; `.env` never read by tests/e2e; logs/errors pass `sanitize_text`; the live-feed URL carries the token, so its errors pass `dhan_feed.redact` |
| Data sync | one server per data dir (flock); the sync leader lease gates the queue; tasks are leased (120 s) and idempotent (raw → curate → catalog, a crash resumes); one curate lock (`data/state/curate.lock`) serialises curated writes between the worker and ingest jobs |

## Testing pyramid

pytest (unit, property, golden, API, fault-injection against the fake Dhan; local, `/tests` is untracked) ·
Vitest (RT-01 client rules) · Playwright (real Chromium on `backend/scripts/e2e_server.py`, fake Dhan only) ·
contract tests: committed `openapi.json` equals the app; every endpoint in the API reference exists; every plugin meets the
quality bar.
