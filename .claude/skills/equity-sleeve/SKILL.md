---
name: equity-sleeve
description: This repo's NSE equity cash sleeve (M20, QS-STR-01..04) — the equity-sleeve plugin, portfolio-construction helpers (blend, rank buffer, capped inverse-vol weights, minimum position, no-trade band), the accepted equity signals, and `algod strategy-test` (requirements §6.2). Use when changing or testing the equity strategy, its signals or its portfolio rules, reading a strategy-test report, or deciding whether the equity sleeve may move to paper or the hold-out.
---

# Equity sleeve (algo-dashboard)

Requirements: `docs/project/quant-system-requirements.md` §4.3 (QS-STR-01..04), §5 (₹3 L sleeve, 15 % stop), §6.2–6.3.
Pre-registrations: `docs/research/prereg/` (README + `eq-*.md`, `eq-sleeve.md`). Discipline: `quant-research-protocol`;
judging: `quant-validation-gate`; signals: `signal-research`. Generic theory: global `position-sizing`,
`portfolio-analytics`, `mean-reversion` skills. This file holds only this project's code, rules and traps.

## Where things are

| What | Code |
|---|---|
| Plugin (`equity-sleeve`) | `strategies/equity_sleeve/strategy.py` |
| Blend, rank buffer, capped weights, minimum position, band, rebalance day | `strategies/_shared/portfolio.py` |
| NSE industry per symbol (current members only) | `strategies/_shared/industries.py` (generated from the 2026-12-04 constituent file) |
| Accepted signals | `strategies/_shared/signals/{momentum,low_vol,high_52w}.py`; register `docs/research/signals.md` |
| Rejected signals | code removed 2026-12-05 (last in `351639a`); preregs `eq-rev-5d`, `eq-intraday-mom`, reports and ledger rows kept |
| §6.2 gate (generic) | `research/strategy_gate.py`; engine runner + pool `services/strategy_test.py`; CLI `algod strategy-test` |
| Tests | `backend/tests/test_sleeve_portfolio.py`, `test_plugin_equity_sleeve.py`, `test_equity_signals.py`, `test_strategy_gate.py` |

## How the plugin decides (monthly by default)

Last trading day of the period, after the close → regime gate (benchmark close > SMA, else sell all) → liquidity gate
(60-day median traded value ≥ ₹5 cr) → each signal's score for members with today's bar → equal-weight blend (a name
needs every signal) → rank buffer (keep holdings within `buffer × N`) → weights ∝ 1/vol (60 d), 15 % per name,
30 % per industry, drop names below ₹25 k → leave holdings within 25 % of target → MARKET CNC orders, sells first,
fill at the next open.

## Rules

- **The prereg fixes everything.** Signals, gates, grid (N 8/10/12, buffer 1/1.5/2, SMA 150/200/250) and thresholds
  are in `eq-sleeve.md`. A new signal, gate or parameter range is a new prereg, not an edit.
- **Strategy ids and signal ids stay in `strategies/`.** `research/strategy_gate.py`, `services/strategy_test.py`
  and the CLI take any strategy (CI: `backend/scripts/check_no_strategy_names.py`).
- **Evidence only from `algod strategy-test`.** It needs `docs/research/prereg/<id>.md`, refuses `--to` on or after
  `--holdout-start`, records every grid point in the ledger and writes the report. Pass `--prior-trials` for trials
  outside this prereg's ledger rows (the signal stage: 5 for eq-sleeve).
- **Hold-out (§6.3) is not run by this command.** It needs a §6.2 PASS, and §6.2 cannot pass before the stress replay
  (QS-RISK-06, M21) exists: until then the best verdict is `NOT TESTABLE YET`.
- Every order goes through the engine's risk checks; the plugin never sizes from a broker read when
  `ctx.positions_reliable` is False (it uses `target_position_intent`).

## Traps

- **Calendar before 2021 has no holidays.** A month-end that was an NSE holiday is invisible; the plugin rebalances on
  the first bar of the next month and counts it as `rebalance_late` in the run diagnostics. Expect a few per year
  before 2021.
- **Industry cap for past members:** NSE publishes industries for current members only; a past member is its own
  industry, so the 30 % cap is weaker in early years.
- **The regime gate needs the benchmark.** Backtests and research runs pass it only when `benchmark` is set (CLI
  default `NIFTY`); without it the plugin records `regime_unknown` and never trades.
- **Benchmark is the NIFTY 50 price index**, not NIFTY 500 TRI (not stored): D8's comparison is understated by
  dividends.
- **Speed:** one full 2011–2025 run over ~1,140 symbols takes ~2.5 min (engine bound); the 27-point grid plus a
  5-fold walk-forward is ~170 runs — use `--workers` (≈ cores − 2).
- The API keeps its 200-symbol / 10-year caps; only the CLI lifts them (`validate_request(enforce_limits=False)`).
