# Data model

SQLite (WAL, `data/algo.db`) for state; parquet (`data/<timeframe>/<SYMBOL>.parquet`) for curated candles, built from
the immutable raw layer `data/raw/` (M32.3–M32.5); JSON/CSV artifacts under `data/backtests/`. Migrations are append-only
(`db/migrations.py`, currently **v1–v33**). **Money** in SQLite is decimal TEXT everywhere since v30 (`db/money.py`
`to_db`/`from_db`; only `corporate_actions.factor` and `jobs.progress_pct` are REAL, neither is money). **Timestamps** are
fixed-width UTC text `YYYY-MM-DDTHH:MM:SS.ffffffZ` since v31 (`clock.utc_iso`), so text order is time order; date
columns (`*_date`, `date_from/to`, `ex_date`, `effective_from`, `valid_from/to`, `window_start/end`) stay `YYYY-MM-DD`.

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
| 20 | `positions` + `ltp`, `ltp_ts`, `spot`, `leg_group_id` | marks and leg groups on positions (M20/M21) |
| 21 | `deployments` + `source_run_id`, `config_hash` | link a deployment to the backtest / gate config it came from |
| 22 | `drawdown_breakers`, `drawdown_breaker_events` | account / sleeve drawdown breakers, live only (M21) |
| 23 | `deployments` active index | `errored` counts as active (pre-step repairs duplicate errored rows) |
| 24–26 | `equity_leverage`, `surveillance` | Dhan margin sheet snapshots: intraday leverage (keyed by symbol + ISIN), ASM/GSM/ESM/SMS lists (M26) |
| 27 | `gate_batches`, `gate_runs` | batch §6.2 gate runner (M29) |
| 28 | `deployments` active index | one active deployment per (strategy, mode, **config hash**): a strategy's gated underlyings run side by side (M31.3) |
| 29 | `bar_series`, `sync_tasks`, `sync_runs` | series catalog keyed by (security id, timeframe) with generation + content hash v2 (replaces `candle_coverage`, kept unwritten); durable sync queue, one task per (series, window end); sync run log (M32.6) |
| 30 | `orders`, `fills`, `positions`, `trades`, `drawdown_breakers`, `drawdown_breaker_events` (rebuilt) | every REAL column becomes decimal TEXT `str(Decimal(repr(x)))`; foreign keys off for this migration only, checked before commit (M32.8) |
| 31 | — (data) | the timestamp columns listed in `V31_TIMESTAMP_COLUMNS` normalised to the fixed-width UTC form (M32.9) |
| 32 | `sync_tasks.instrument` | Dhan `instrument` of a manual (UI ingest) task, e.g. FUTIDX; NULL = derived from the segment (M32.18) |
| 33 | `sync_tasks` (rebuilt), `series_no_data` | `kind` also allows `repair` (a hole inside a stored series; ids and rows kept); one row per (security id, timeframe, day) Dhan answered a repair with no bar, never asked again (fix plan P4-1, D-15/D-16) |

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
`data_version_hash` covers exactly the bars the run read: since M32.7 `hash_version: 2` = sha256 over every column and
the index per symbol, with each symbol's catalog generation in `data_hashes` (v1 runs still verify against v1).

Raw layer (M32.3): `data/raw/dhan/bars_<tf>/fetch_date=<IST date>/part-<run>-<n>.parquet` (read-only, never rewritten;
`manifest.jsonl` per dataset with sha256); `data/raw/legacy/…` = the M32.4 snapshot of the curated bars as generation 0.
Curated files are rebuilt from raw (`data/curate.py`). Shared state under `data/state/` (`dhan_budget.db`, `live.db`,
`server.lock`). The nightly backup mirrors `raw/` incrementally beside its snapshots (M32.10).

`data/state/live.db` (M32.22, `data/live_store.py`, own migrations in `live_schema`): `live_bars` (security id, IST
`day`, UTC `minute`, OHLC as decimal TEXT at 2 places, `volume`, `ticks`, `gap_before`, `source` `ws` |
`intraday_fetch`, `superseded`, `official_failed`; key (security id, minute, source)) and `live_agreement` (per day
and series: live / official / common bars, closes within one tick, volumes). Reading a minute: official (curated) >
`intraday_fetch` > `ws`. A finished official 1-min task supersedes that series' live bars for its days; a failed one
flags them. Ten trading days are kept.

Data sync settings (M32, table `settings`): key `data_sync` (switches and limits, SYN-08/09, defaults in
`services/data_sync_config.py`) and key `data_sync_state` (`last_eod_date`, `last_universe_refresh`, `paused`). Symbol
renames: `data/reference/symbol_renames.jsonl` (security id, old, new, IST date; the curated build of a symbol also
reads raw rows and the legacy snapshot of every earlier name).

Research data (M17): NSE archives raw `data/nse/<dataset>/raw/<date>.csv` and parsed
`data/nse/<dataset>/parsed/<year>.parquet` (`trade_date`, dataset columns, `available_at` UTC); constituent snapshots
and change log under `data/nse/constituents/<slug>/`; signals `data/signals/<id>/v<n>.parquet`
(`date, symbol, value, available_at`). See the `quant-data` project skill.

## Retention

Orders/fills/transitions: keep (archive after 24 months, not yet automated). Stopped deployments: keep last 200
(not yet automated). `idempotency_keys` older than 24 h are ignored on read (no purge job yet).
