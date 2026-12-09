# Data model

SQLite (WAL, `data/algo.db`) for state; parquet (`data/<timeframe>/<SYMBOL>.parquet`) for candles; JSON/CSV artifacts
under `data/backtests/`. Migrations are append-only (`db/migrations.py`, currently v1–v17); money in SQLite is stored as
decimal TEXT where it crosses the API (capital, P&L snapshots, limits) and REAL only in legacy order/fill tables.

## Tables by migration

| v | Tables | Purpose |
|---|---|---|
| 1 | `configs`, `backtest_runs`, `runs`¹, `run_locks`, `commands`, `orders`, `order_transitions`, `fills`, `positions`, `trades`, `events`, `alerts_outbox`, `audit_log`, `jobs` | core schema (¹ legacy, unused) |
| 2 | — | strip strategy artifacts |
| 3–4 | `instruments`, `candle_coverage` (+ `kind`) | instrument master, coverage cache |
| 5 | `watchlists`, `watchlist_items` | watchlists |
| 6 | `settings` | JSON key/value (`cost_model`, `defaults`, `alerts`, `live_reconciliation`) |
| 7 | `deployments`, `kill_switch_events`, `risk_limits`, `idempotency_keys` | deployment state machine, kill switch, global limits, replay store |
| 8 | `deployment_pnl`, `deployment_logs` | P&L series, per-deployment logs |
| 9 | `strategy_presets` | named parameter sets |
| 10 | `live_confirmations`, `paper_sessions`, `promotion_reviews` | one-time live tokens (hashed), qualifying-session tracking, promotion reviews |
| 11 | `corporate_actions` | volume-basis adjustment factors (M11) |
| 12 | `lot_sizes`, `expiry_rules` | F&O reference history (M12) |
| 13 | `risk_limits` + `max_total_capital`, `max_symbol_concentration_pct` | portfolio limits (M13) |
| 14–15 | `data_series` (created, then dropped) | removed alt-data store; kept in history (append-only) |
| 16 | `nse_ingests` | one row per (NSE dataset, trade date): `status` ok / no_session / not_published / error, rows, raw-file SHA-256 (M17) |
| 17 | `signal_versions` | signal registry: (signal id, version) → code hash, parameters, row count, date range (M17) |
| 18 | `lot_sizes`, `expiry_rules` (data) | verified NIFTY/BANKNIFTY lot history keyed by **first contract expiry** and expiry rules (NSE circulars + F&O bhavcopies); never overwrites a verified row (M19) |
| 19 | `lot_sizes` (data) | corrects 18's BANKNIFTY Jan 2025 step (the Jan monthly settled Thu 30 Jan at lot 15) (M19) |
| 20–27 | see `db/migrations.py` (names and comments) | M21–M29: drawdown breakers, errored in the active index (23), margin sheets (24–26), gate batches/runs (27) |
| 28 | `deployments` active index | one active deployment per (strategy, mode, **config hash**): a strategy's gated underlyings run side by side (M31.3) |

## Key relations & rules

- `orders.run_id`, `fills.run_id`, `positions.run_id`, `trades.run_id` = `deployments.deployment_id` for paper/live.
  `orders.order_uid = "<deployment_id>:<broker order id | rN>"`; `order_transitions` has one row per state change.
- `fills.costs_json` holds the per-charge breakdown plus a private `_ref_price` (price when the order was sent); the API
  derives slippage from it and never exposes the key.
- `deployments`: partial unique index `(strategy_id, mode, COALESCE(config_hash, ''))` over states `preflight|running|pausing|paused|stopping|errored` (v23 added `errored`, v28 the config hash: gated configs of one strategy may run together, hand-made deployments without a hash stay one active).
- `kill_switch_events(layer 1|2|3, action engage|release)`: engaged ⇔ the last event is an `engage`.
- `live_confirmations`: only `sha256(token)` is stored; `used_at` set by a conditional UPDATE (single use, 60 s).
- `paper_sessions(strategy_id, session_date, deployment_id, first_seen, last_seen, errored)`: a session qualifies when
  `last_seen − first_seen ≥ 120 min` and not errored; distinct dates counted.
- `idempotency_keys(key, route)`: 24 h replay window; only successful responses are stored.
- `audit_log` receives every state transition, kill event, limit change, confirmation, flatten/cancel, promotion
  review, settings change.

## Parquet / artifacts

Candles: `open, high, low, close, volume` (+ `oi` when requested), UTC index. Backtest run `<run_id>`:
`<id>-summary.json` (config, hashes, metrics, skip log), `-trades.csv`, `-equity.csv`, orders/fills diagnostics.
`data_version_hash` covers exactly the bars the run read.

Research data (M17): NSE archives raw `data/nse/<dataset>/raw/<date>.csv` and parsed
`data/nse/<dataset>/parsed/<year>.parquet` (`trade_date`, dataset columns, `available_at` UTC); constituent snapshots
and change log under `data/nse/constituents/<slug>/`; signals `data/signals/<id>/v<n>.parquet`
(`date, symbol, value, available_at`). See the `quant-data` project skill.

## Retention

Orders/fills/transitions: keep (archive after 24 months, not yet automated). Stopped deployments: keep last 200
(not yet automated). `idempotency_keys` older than 24 h are ignored on read (no purge job yet).
