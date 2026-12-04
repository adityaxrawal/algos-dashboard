---
name: signal-research
description: This repo's signal research tooling (M18, QS-SIG-*) — the Signal contract, signal evaluation (rank IC, t-stat, decay, quantile spread, turnover, net of costs, overlap), the research ledger, the accepted-signal register and the locked hold-out. Use when writing or changing a signal, running `algod signal-test` / `signal-accept`, reading a signal report, or judging whether a signal passes requirements §6.1.
---

# Signal research (algo-dashboard)

Requirements: `docs/project/quant-system-requirements.md` §4 (QS-SIG-01..07) and §6.1 (acceptance). Workflow for
people: `docs/research/README.md`. Discipline (prereg, trials, hold-out): the `quant-research-protocol` skill. For
feature ideas load the global `feature-engineering` and `signal-classification` skills; this file adds this
project's code, rules and traps only.

## Where things are

| What | Code |
|---|---|
| Contract: `SignalSpec`, `Signal`, registry, `validate_forecast`, `lookahead_violations` | `research/signals.py` |
| Evaluation, §6.1 `verdict`, enforced `run_signal_test` | `research/signal_eval.py` |
| Ledger (`docs/research/ledger.md`), register (`docs/research/signals.md`), hold-out | `research/ledger.py`, `register.py`, `holdout.py` |
| Daily panel for a point-in-time universe | `research/panel.py` `load_daily_panel` |
| Concrete signals (D7: only here) | `strategies/_shared/signals/*.py`, each `@register` |
| CLI | `algod signal-test`, `algod signal-accept` (`cli.py`) |
| Tests (every registered signal is contract-tested automatically) | `tests/test_signal_research.py` |

## Rules

- **Generic code never names a signal.** `research/` and `cli.py` take any registered id; ids, formulas and
  rationales live only in `strategies/_shared/signals/`.
- **Only `run_signal_test` (or `algod signal-test`) produces evidence.** It hides the hold-out from research runs,
  allows one final run per prereg, checks overlap against every accepted signal and writes the ledger row and report.
  Calling `evaluate()` directly is exploration: never cite it as evidence.
- **A changed formula or default parameter is a new `version`.** An accepted signal's id and version must stay
  registered, or every later overlap check fails ("overlap unchecked").
- **Forecast scale:** `score` in [−1, 1] (e.g. `rank(pct) * 2 − 1`), `rank` in [0, 1]. NaN = no view.
- **Lookahead:** the value at *t* may use rows ≤ *t* only. Never `shift(-k)`, centred windows, or full-sample
  statistics (z-scores over the whole history). The contract test mutates future rows and compares.
- **Thresholds** are constants in `signal_eval.py` (`MIN_T_STAT`, `MIN_FOLDS_SAME_SIGN`, `MAX_OVERLAP`) copied from
  §6.1. Changing one is a ledger event and needs the owner.

## How the numbers are computed (know before reading a report)

- Rank IC at date *t*: Spearman across symbols between the forecast and the close-to-close return over the horizon.
  The t-stat uses every `horizon`-th date only (overlapping returns are not independent). A constant IC gives t = ∞.
- Folds: the non-overlapping IC sample split into 5 contiguous blocks; share with the overall sign.
- Decay: mean IC against the one-day return *k* days ahead, measured to at least horizon + 1; the half-life is
  censored ("≥ n") when IC never halves.
- Spread: top minus bottom quantile (5) on rebalance dates; turnover = share of names replaced per leg; net =
  gross − 2 × turnover × round trip, where the round trip is a ₹1 lakh CNC buy + sell from `CostModel` plus slippage
  (≈ 0.34 %). It is a signal statistic, not a tradable result: Indian cash equities cannot be held short overnight.

## Traps

- **Survivorship:** `nifty500-pit` has ~520 members without Dhan bars (delisted or renamed). `missing_history` in
  the output lists them; results are optimistic until their prices come from NSE bhavcopy.
- The register and ledger are markdown tables parsed by `research/_mdtable.py`: edit by appending rows with the same
  columns, never by reformatting the table.
- `signal-test` without `--to` ends today, so the config hash (and the trial count) changes from day to day; pass
  `--to` for a re-run that should count as the same trial.
