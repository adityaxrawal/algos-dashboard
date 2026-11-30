# algo-dashboard

An NSE (India) algo trading platform: take a strategy and (1) backtest it,
(2) paper trade it, (3) deploy it live — with every trading parameter
selectable from the UI. Broker: **Dhan** (Trading API + Data API).

> **Current status: platform reset in progress.** All previous strategies
> and everything strategy-specific were removed so the
> platform itself can be built right first. Strategies come back one at a time
> as plugins, after the milestones in [docs/ROADMAP.md](docs/ROADMAP.md).
> Anything not yet built is marked **Planned** in the docs.

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"          # add .[live] for Dhan orders, .[dashboard] for the API server
cp .env.example .env             # fill in DHAN_CLIENT_ID / DHAN_ACCESS_TOKEN

# pull daily history into the local parquet store
algod fetch-history --symbols NIFTY --security-id 13 --segment IDX_I --instrument FUTIDX --from 2022-01-01

# start collecting minute bars TODAY (Dhan only serves the last 5 trading days)
algod collect-bars --symbols NIFTY --security-id 13 --segment IDX_I --instrument FUTIDX --interval 5

# data coverage / quality report, DB init, ops tooling
algod data-report
algod db-init
algod preflight                 # token, static IP, kill-switch readiness
```

Run the API server and dashboard:

```bash
# terminal 1: API (OpenAPI at http://127.0.0.1:8000/docs)
pip install -e ".[dashboard]"
uvicorn algo_dashboard.api:app --host 127.0.0.1 --port 8000

# terminal 2: UI (proxies /api and /ws to :8000)
cd dashboard && npm install && npm run dev   # http://localhost:5173
```

## Architecture

```
config/            events calendar + deployments dir (no per-strategy configs yet)
src/algo_dashboard/
├── api.py         FastAPI bridge (32 routes) for the dashboard
├── cli.py         algod CLI (9 commands)
├── jobs.py        background job runner (data fetch, instrument refresh)
├── backtest/      BacktestEngine (no-lookahead), CostModel, metrics, repro hashes
├── execution/     TradingLoop, PaperBroker, DhanBroker, RiskManager, kill switch,
│                  order FSM, deployment manager, journal, alerts
├── data/          Dhan REST client + rate limiter, parquet BarStore, instrument
│                  master, NSE calendar, universe, continuous futures, WS feed
├── db/            SQLite (WAL) schema + versioned migrations (currently v2)
├── ops/           preflight, backup/restore, scheduler, launchd
├── strategies/    generic strategy seam only (base) — plugins return in Phase 4
└── testing/       fake Dhan server for offline tests
tests/             offline unit/integration tests (no credentials needed)
dashboard/         React 18 + TS + Vite + Zustand + lightweight-charts UI
docs/              specs and guides (see below)
```

Key properties the platform guarantees today:

- **No lookahead** in the backtester: strategies see bars up to bar t's close;
  orders fill against bar t+1 (gap-aware, circuit-lock aware).
- **Full cost model** in Decimal arithmetic (brokerage, STT, exchange charges,
  SEBI, GST, stamp duty, DP charges) — re-verify rates against Dhan/exchange
  docs before trusting PnL (Phase 3 task).
- **UTC storage, IST display**; official NSE calendar with special sessions.
- **Three-layer kill switch** (engine → direct API → Dhan account-level).
- **Single-writer worker locks** (DB lease) per (strategy, mode).

## Docs

| Document | What it answers |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | How the code is layered today (and the target layout) |
| [docs/DASHBOARD_SPEC.md](docs/DASHBOARD_SPEC.md) | Every dashboard page: purpose, states, actions, API ids (Planned) |
| [docs/API_SPEC.md](docs/API_SPEC.md) | REST + WebSocket contract for the platform (Planned) |
| [docs/DATA_MODEL.md](docs/DATA_MODEL.md) | Tables, keys, indexes, retention (Planned) |
| [docs/STRATEGY_PLUGIN_CONTRACT.md](docs/STRATEGY_PLUGIN_CONTRACT.md) | What a strategy plugin must implement (Planned) |
| [docs/CONVENTIONS.md](docs/CONVENTIONS.md) | Coding, naming, error-handling and testing rules |
| [docs/ROADMAP.md](docs/ROADMAP.md) | Ordered milestones: data → backtest → paper → live → strategies |
| [docs/01-getting-started.md](docs/01-getting-started.md) | How retail algo trading works in India; pipeline & failure modes |
| [docs/03-dhan-integration.md](docs/03-dhan-integration.md) | Dhan API endpoints, payloads, and how this codebase wraps them |

Work-in-progress reports from the strategy strip live in `docs/_work/`.

## Testing

```bash
make verify        # ruff + pytest
make verify-all    # + dashboard build (tsc -b && vite build)
```

Tests run fully offline (synthetic OHLCV + a fake Dhan server) — no
credentials required.

## Safety

- Paper trading first; live trading requires `LIVE_TRADING_ENABLED=true`,
  explicit confirmation, and passes a pre-flight (token, static IP, funds).
- The `RiskManager` enforces daily/weekly loss caps, position limits, entry
  windows, and a kill switch that must be flipped manually.
- Secrets live in `.env` (gitignored); the API never returns them.
- Dhan order APIs require a **static IP whitelist** — running from a home PC
  needs a VPN/static IP setup (see `algod preflight`).

## License

Private use. Trading involves risk of loss; this software is provided as-is.
