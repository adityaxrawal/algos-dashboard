# algo-dashboard

An NSE (India) algo trading platform: take a strategy and (1) backtest it,
(2) paper trade it, (3) deploy it live — with every trading parameter
selectable from the UI. Broker: **Dhan** (Trading API + Data API).

> **Status (2026-12-01):** backtest, paper and live paths are built and tested; live has only ever run against the
> in-process fake Dhan. One reference plugin ships (`reference-sma`, not a trading recommendation). Read
> [docs/project/status.md](docs/project/status.md) before trading real money — it lists what is verified and what is not.

## Quick start

Needs Python 3.10+ (CI uses 3.12), Node 20 and pnpm 9. Every command runs from the repository root.

**Try it without a Dhan account.** `make demo` runs the real app against an in-process fake Dhan, with seeded demo
data in a throwaway folder. It never reads `.env` and never contacts a broker.

```bash
make setup    # .venv with the backend, plus the frontend packages (first time only)
make demo     # http://localhost:5174, Ctrl-C stops it
```

**With your Dhan account:**

```bash
make setup
cp .env.example .env             # fill in DHAN_CLIENT_ID / DHAN_ACCESS_TOKEN
source .venv/bin/activate

algod db-init
# pull daily history into the local parquet store
algod fetch-history --symbols NIFTY --security-id 13 --segment IDX_I --instrument FUTIDX --from 2022-01-01
# start collecting minute bars TODAY (Dhan only serves the last 5 trading days)
algod collect-bars --symbols NIFTY --security-id 13 --segment IDX_I --instrument FUTIDX --interval 5
algod data-report                # data coverage and quality
algod preflight                  # token, static IP, kill-switch readiness

make app                         # API http://localhost:8000/docs + UI http://localhost:5173, Ctrl-C stops both
```

`make help` lists the rest (database, checks, market-data downloads).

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
make verify        # ruff + pytest
make verify-all    # + frontend lint and build
make ui-test       # Vitest
make e2e           # Playwright (isolated seeded stack, fake Dhan only)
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
