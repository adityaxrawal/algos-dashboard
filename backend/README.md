# backend

The Python side of algo-dashboard: the `algo_dashboard` package (FastAPI app, backtest/paper/live engine,
risk checks, data jobs, the SQLite schema and its append-only migrations) and the `algod` CLI.

| Folder | What is in it |
|---|---|
| `src/algo_dashboard/` | the package; strategy plugins live only under `strategies/` |
| `tests/` | pytest suite and fixtures |
| `scripts/` | CI checks and the seeded e2e server |
| `notebooks/` | example notebooks that use the package |

Run everything from the repository root, not from here: `make setup`, `make api`, `make verify`.
Runtime state (`data/`, `config/`, `.env`) lives at the repository root. See the root [README](../README.md).
