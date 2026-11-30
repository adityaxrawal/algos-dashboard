# Changelog

## Unreleased — strategy strip (platform reset)

Complete removal of strategy-specific code, configs, data and docs so the
platform can be rebuilt correctly before strategies return as plugins.
Audit: `docs/_work/01-audit.md` · removal report:
`docs/_work/02-removal-report.md` · decisions Q1–Q8 recorded in the audit.

### Removed

- **Frontend** (12 files changed, −2 338 lines): the F3 ORB workspace, all
  `/api/orb/*`, `/api/strategies/*`, `/api/backtests*`, `/api/comparison`,
  `/api/validation` client functions, Orb/promotion/bar DTOs, and the
  S1–S5 spec matrix / demo-bars UI. Backtest Lab reduced to an empty shell.
- **Backend API**: 22 of 54 routes (now 32 under the legacy `/api/` bridge).
- **Backend core** (32 files, −6 803 lines): `orb/` package, S2–S5 strategy
  modules and specs, `scenario.py`, `demo.py`, `backtest/compare.py`,
  `backtest/validate.py`, `ops/promotion.py`; strategy handlers stripped from
  `jobs.py`; `execution/manager.py` de-entangled (start returns
  `503 NO_STRATEGIES` until the plugin milestone).
- **CLI**: 7 of 16 commands (`backtest, compare, walkforward, validate, run,
  demo, promotion-check`).
- **Config**: `config/s{1..5}-*.json` (no strategy env keys existed).
- **Database**: migration **v2 `strip_strategy_artifacts`** — purged 31
  `backtest_runs` rows, dropped the `configs` table. Verified fresh + upgrade
  from the pre-strip backup. No table histories rewritten.
- **Data on disk**: `data/backtests/` (39 MB) + `data/experiments/`
  (4 MB). Market data and instrument master untouched.
- **Tests**: 16 files deleted, 11 targeted tests removed, strategy-name
  strings neutralised (suite: 315 → 154 passing, all green).
- **Docs**: `02-strategies`, `04-validation`, `05-orb-workspace`,
  `06-orb-checkpoint-and-plan`.

### Kept (generic platform)

Backtest engine, cost model, metrics, indicators, execution stack
(runner/paper/dhan/risk/kill-switch/order FSM/journal), data layer, DB + locks,
ops (preflight/backup/scheduler), settings, blotter/risk/data/logs/settings
pages, all broker/DB/app config.

### Added

- Specs: `docs/DASHBOARD_SPEC.md`, `docs/API_SPEC.md`, `docs/DATA_MODEL.md`,
  `docs/STRATEGY_PLUGIN_CONTRACT.md` (all **Planned**).
- `docs/ARCHITECTURE.md`, `docs/CONVENTIONS.md`, `docs/ROADMAP.md`
  (M0–M7 with acceptance criteria).
- README rewritten to match the repo; `backups/` gitignored.
