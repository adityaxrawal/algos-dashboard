---
name: quant-validation-gate
description: How to judge whether a signal or strategy in this repo passes, using the platform's own validation tools and the pre-registered thresholds. Use when reviewing backtest results, deciding pass/fail, preparing or doing a promotion review, comparing paper/live results with the backtest, or deciding to scale up, halve or stop a live strategy.
---

# Validation gate (algo-dashboard)

Thresholds live in `docs/project/quant-system-requirements.md` §6 and in each strategy's pre-registration
(`docs/research/prereg/<id>.md`, see the `quant-research-protocol` skill). This skill says **how** to check them with
this platform. For a generic adversarial audit also load the global `backtest-review` skill.

## Act as a sceptic

Your job here is to find the reason the result will not hold live. If you built the strategy in this session,
say so and recommend a fresh-session review before promotion (requirement QS-VAL-06).

## Checklist, in order (stop at the first hard fail)

| # | Check | Tool in this repo | Hard fail if |
|---|---|---|---|
| 1 | Pre-registration exists and predates the first run | git log of `docs/research/prereg/<id>.md` vs `docs/research/ledger.md` | missing or written after results |
| 2 | Plugin contract: determinism, no lookahead, valid intents, golden fixture | `backend/tests/test_plugin_contract.py` | any failure |
| 3 | Costs realistic | `backtest/costs.py`, `backtest/fillmodel.py`; F&O: tick spread and expiry settlement (QS-STR-07/08) | option backtest uses % slippage on cheap premiums, or settles at last bar instead of official close — results not trusted until M19 is done |
| 4 | Out-of-sample performance | walk-forward with purge/embargo (`research/walkforward.py`) | OOS net Sharpe below §6.2 |
| 5 | Multiple testing | Deflated Sharpe and PBO (`research/overfitting.py`) with the **ledger's** trial count | DSR probability < 0.95, PBO > 0.2 |
| 6 | Cost stress | re-run at 1.5× and 2× costs (cost settings) | unprofitable at 2× |
| 7 | Parameter stability | plateau score (M9) | ±20 % moves change Sharpe ≥ 30 % |
| 8 | Sub-periods and regimes | M10 regime breakdown; split at Oct 2024 for F&O | positive in < 2 of 3 periods; F&O negative after Oct 2024 |
| 9 | Drawdown headroom | analytics max DD vs sleeve stop | backtest DD > ⅔ of the sleeve stop |
| 10 | Enough bets | trade / position-period count | < 200 (equity) or < 80 (F&O) |
| 11 | Tails | Monte Carlo (`research/montecarlo.py`, block bootstrap) and stress replay (QS-RISK-06 when built) | 5th-percentile path breaches the sleeve stop |
| 12 | Hold-out | one run on the locked window | Sharpe ≤ 0 or DD beyond §6.2 |

Report every check with its number, not only the failures.

## Signals (before they reach a strategy)

Use the signal evaluation report (QS-SIG-02, built in M18): t-stat of mean rank IC ≥ 3, same sign in ≥ 60 % of
OOS folds, decay half-life ≥ holding period, positive net quantile spread, correlation < 0.7 with accepted signals.
Until M18 exists, say that signal-level validation is not available rather than improvising it.

## Paper → live (promotion review)

- Gate in code: ≥ 20 qualifying paper sessions + an approved review (`services/promotion.py`).
- In the review, read the drift report (M10): per-trade slippage ≤ 1.5× model; fill rate; any trade the backtest
  would not have taken, or vice versa — explain each.
- Record the decision with reviewer and notes; the owner approves, not the agent.

## Live: scale, halve, stop

- Start at the live minimum size (1 lot / ₹50k cap); hold for the period in requirements §5.
- Compare rolling live results with the Monte Carlo band from the backtest (QS-MON-02): below the 5th percentile →
  recommend halving; a second time → recommend stopping. Above the 95th percentile is also suspicious (check for a
  bug or a one-off) before scaling.
- Sleeve drawdown stop hit → stop, then review. Never raise a limit to keep a strategy running.

## Wording of the verdict

`PASS` / `FAIL (check n: reason)` / `NOT TESTABLE YET (missing: …)`. Then the three numbers the owner needs:
OOS net Sharpe, max drawdown vs stop, and result at 2× costs. No "promising" without a check number behind it.
