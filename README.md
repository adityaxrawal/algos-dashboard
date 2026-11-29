# algo-dashboard

Research, backtest, and execution toolkit for **intraday and short-term swing
strategies on the Indian market (NSE)**, integrated with the **Dhan** trading +
data API. Built for a retail trader with ₹1–5 lakh capital.

> No strategy is "perfect". This project's job is to find the *least wrong*
> strategy with honest backtests, then trade exactly one of them at minimum size.

## Docs

| Document | What it answers |
|---|---|
| [docs/01-getting-started.md](docs/01-getting-started.md) | How retail algo trading works in India; the idea → data → backtest → paper → deploy pipeline; failure modes |
| [docs/02-strategies.md](docs/02-strategies.md) | Five falsifiable strategy hypotheses (S1–S5) with mechanical rules |
| [docs/03-dhan-integration.md](docs/03-dhan-integration.md) | Dhan API endpoints, payloads, and how this codebase wraps them |
| [docs/05-orb-workspace.md](docs/05-orb-workspace.md) | The rebuilt S1 ORB: workspace, config, and how to run it |
| [docs/06-orb-checkpoint-and-plan.md](docs/06-orb-checkpoint-and-plan.md) | ORB checkpoint (results as of 2026-11-30) + detailed improvement plan & experiment log |

## The five strategies

| ID | Strategy | Vehicle | Horizon | Backtestable today? |
|---|---|---|---|---|
| S1 | Opening Range Breakout (ORB — trailing exits, rebuilt) | NIFTY/BANKNIFTY opt/fut | Intraday | needs minute bars |
| S2 | VWAP Mean-Reversion Fade | NIFTY/BANKNIFTY opt/fut | Intraday | needs minute bars |
| S3 | Cross-Sectional Momentum Basket | NSE cash equities | 3–5 days | **yes (daily data)** |
| S4 | Gap Continuation / Fade | BANKNIFTY fut/opt | Intraday–2d | needs minute bars |
| S5 | Volatility Squeeze Breakout | Stock F&O / cash | 2–5 days | **yes (daily data)** |

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"          # add .[live] for orders, .[dashboard] for the UI
cp .env.example .env             # fill in DHAN_CLIENT_ID / DHAN_ACCESS_TOKEN

# 0. no credentials yet? prove the whole pipeline on synthetic data
algod demo

# 1. pull daily history into the local parquet store
algod fetch-history --symbols NIFTY --security-id 13 --segment IDX_I --instrument FUTIDX --from 2022-01-01

# 2. backtest / compare strategies (selection protocol) / walk-forward check
algod backtest  --strategy s3-momentum --symbols TCS INFY RELIANCE HDFCBANK ITC
algod compare   --symbols TCS INFY RELIANCE HDFCBANK ITC
algod walkforward --strategy s3-momentum --symbols TCS INFY --train 2022-01-01:2023-12-31 --test 2024-01-01:2025-06-30

# 3. start collecting minute bars TODAY (Dhan only serves the last 5 trading days;
#    run this daily to build your own intraday history)
algod collect-bars --symbols NIFTY --security-id 13 --segment IDX_I --instrument FUTIDX --interval 5

# 4. paper trade from a scenario config (live data, simulated fills)
algod run --config config/s3-momentum.json            # mode: paper
algod run --config config/s3-momentum.json --mode live # when ready (needs .[live] + creds)
```

Scenario configs in `config/*.json` pin the symbols, security IDs, lot sizes,
margin, and strategy parameters for each of S1–S5. The run loop polls Dhan
quotes, builds bars, runs the strategy through the `RiskManager`, journals every
order/fill/trade to `data/journal/`, and squares off at the configured time.

## Layout

```
config/           scenario JSON per strategy (symbols, lots, params) + events.csv
src/algo_dashboard/
├── data/         Dhan REST client, parquet BarStore, instrument master, events calendar
├── backtest/     CostModel (Dhan charge schedule), metrics, BacktestEngine, compare/walk-forward
├── strategies/   S1..S5 implementations
├── execution/    TradingLoop, PaperBroker, DhanBroker, RiskManager, journal, alerts
├── scenario.py   JSON scenario loader
├── api.py        FastAPI bridge for the dashboard
└── cli.py        algod command line
tests/            offline unit tests on synthetic data
dashboard/        TS dashboard (backtests + live/paper journal)
```

## Dashboard

```bash
# terminal 1: serve backtest results
pip install -e ".[dashboard]"
uvicorn algo_dashboard.api:app --host 127.0.0.1 --port 8000 --reload --reload-dir src

# terminal 2: the UI
cd dashboard && npm install && npm run dev   # http://localhost:5173
```

The dashboard lists every backtest run saved under `data/backtests/` and shows
the equity curve, trade blotter, win rate, and net PnL.

## Testing

```bash
pytest
```

Tests run fully offline on synthetic OHLCV data — no Dhan credentials required.

## Safety

- Paper trading first. Minimum live size. The `RiskManager` enforces daily loss
  caps, position limits, entry windows, and a kill switch.
- Statutory charges in `backtest/costs.py` are defaults from Dhan's published
  schedule — verify against a real contract note before trusting backtest PnL.
- Access tokens live in `.env` (gitignored). Never commit them.

## License

Private use. Trading involves risk of loss; this software is provided as-is.
