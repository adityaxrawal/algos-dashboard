# Data model

SQLite (WAL, `data/algo.db`) for state; parquet (`data/<timeframe>/<SYMBOL>.parquet`) for candles; JSON/CSV artifacts
under `data/backtests/`. Migrations are append-only (`db/migrations.py`, currently v1–v10); money in SQLite is stored as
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

## Key relations & rules

- `orders.run_id`, `fills.run_id`, `positions.run_id`, `trades.run_id` = `deployments.deployment_id` for paper/live.
  `orders.order_uid = "<deployment_id>:<broker order id | rN>"`; `order_transitions` has one row per state change.
- `fills.costs_json` holds the per-charge breakdown plus a private `_ref_price` (price when the order was sent); the API
  derives slippage from it and never exposes the key.
- `deployments`: partial unique index `(strategy_id, mode)` over states `preflight|running|pausing|paused|stopping`.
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

## Retention

Orders/fills/transitions: keep (archive after 24 months, not yet automated). Stopped deployments: keep last 200
(not yet automated). `idempotency_keys` older than 24 h are ignored on read (no purge job yet).
