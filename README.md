# algo-dashboard

An NSE (India) algo trading platform: take a strategy and (1) backtest it,
(2) paper trade it, (3) deploy it live — with every trading parameter
selectable from the UI. Broker: **Dhan** (Trading API + Data API).

> **Status (2026-12-01):** backtest, paper and live paths are built and tested; live has only ever run against the
> in-process fake Dhan. One reference plugin ships (`reference-sma`, not a trading recommendation). Read
> [docs/project/status.md](docs/project/status.md) before trading real money — it lists what is verified and what is not.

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
pip install -e "./backend[dashboard]"
uvicorn algo_dashboard.api:app --host 127.0.0.1 --port 8000

# terminal 2: UI (proxies /api and /ws to :8000)
cd frontend && npm install && npm run dev    # http://localhost:5173
```

## Repository layout

```
backend/              Python: the algo_dashboard package, the `algod` CLI, tests, CI scripts, notebooks
frontend/             React 18 + TypeScript + Vite + TanStack Query (Vitest, Playwright)
docs/                 status, architecture, API reference, guides, runbook, decisions
config/  data/        runtime config and state (data/ is gitignored: SQLite database, bars, logs)
Makefile              one entry point, run from the root: make setup / app / verify / verify-all
```

## Architecture

```
backend/src/algo_dashboard/
├── api.py, api_v1/   FastAPI app + versioned REST/WebSocket surface (OpenAPI at /docs)
├── services/         use-cases: backtests, deployments (state machine), live gates, reconciliation, alerts, presets…
├── execution/        TradingLoop, PaperBroker, DhanBroker, RiskManager (the order gate), kill switch, workers
├── backtest/         no-lookahead engine, Decimal cost model, metrics, reproducibility hashes
├── data/             Dhan client + rate limiter, parquet store, instrument master, NSE calendar
├── strategies/       registry + plugins (the only place strategy code lives)
├── db/               SQLite (WAL) + append-only migrations (v1–v10)
├── ops/ cli.py       preflight, backup, scheduler, launchd; `algod` CLI
└── testing/          in-process fake Dhan with fault injection
frontend/             React 18 + TypeScript + Vite + TanStack Query (Vitest, Playwright)
```

Key properties:

- **No lookahead** in the backtester; results are reproducible (config, code and data hashes).
- **Decimal cost model** for Indian charges — equity rates verified, F&O rates flagged unverified (see status).
- **UTC storage, IST display**; NSE calendar with special sessions.
- **Every order passes the `RiskManager`**; three-layer kill switch; typed, audited live start.
- **Isolated worker per deployment**; restart never auto-resumes anything.

## Docs

Start at [docs/README.md](docs/README.md). Highlights: [project status](docs/project/status.md) (what is verified and
what is not) · [architecture](docs/architecture/overview.md) · [API reference](docs/api/reference.md) ·
[dashboard guide](docs/guides/dashboard.md) · [strategy plugins](docs/guides/strategy-plugins.md) ·
[runbook](docs/operations/runbook.md) · [decisions](docs/architecture/decisions/README.md). Also:
[CONTRIBUTING](docs/CONTRIBUTING.md), [SECURITY](docs/SECURITY.md), [CHANGELOG](docs/CHANGELOG.md).

## Testing

```bash
make verify                                   # ruff + pytest
make verify-all                               # + frontend lint and build
cd frontend && npm test && npm run test:e2e   # Vitest + Playwright (isolated stack, fake Dhan only)
```

Tests run fully offline against synthetic data and an in-process fake Dhan — no credentials. See
[docs/development/testing.md](docs/development/testing.md).

## Safety

- Paper first. Live needs `LIVE_TRADING_ENABLED=true`, an all-green pre-flight, a typed confirmation and a one-time
  token, an approved promotion review (20 paper sessions), and starts at minimum size — see
  [ADR 0003](docs/architecture/decisions/0003-live-start-gate.md) and the [runbook](docs/operations/runbook.md).
- Secrets live in `.env` (gitignored); the API never returns them. See [SECURITY.md](docs/SECURITY.md).
- Dhan order APIs require a **static IP whitelist**; `algod preflight` and the live pre-flight check it.

## License

[MIT](LICENSE). Trading involves risk of loss: the software is provided as-is, without warranty, and nothing in it
is investment advice.
