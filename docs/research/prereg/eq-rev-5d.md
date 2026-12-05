# eq-rev-5d: liquid stocks that fell most over the last week outperform those that rose most over the next week

Date: 2026-12-05 · Sleeve: equity · Author: coding agent · Approved by the owner 2026-12-05

## Hypothesis and economic reason
Short-term price moves partly reflect liquidity demand (forced or impatient sellers); the price overshoots and
reverts as liquidity providers are paid (Jegadeesh 1990; Lehmann 1990; Nagel 2012). The losers are impatient
traders. Restricting to liquid names avoids bid-ask bounce dominating the measured reversal.

## Evidence before testing
- Global: robust gross, mostly gone after realistic costs for high-turnover implementations
  (Novy-Marx & Velikov 2016).
- India: no peer-reviewed evidence verified. Prior note: "cost-killed in delivery" at ~0.3 % per round trip
  ([quant-strategies-nse.md](../quant-strategies-nse.md) §4.5). The expectation is a **fail on net spread**; the test
  is run because D3 asks for every horizon to be tested, and a recorded "no edge" is a valid result.

## Signal and decision gates
- Signal `reversal-5d` v1 (new, `strategies/_shared/signals/reversal.py`): `−(close[t] / close[t−5] − 1)`, only for
  the 200 members with the highest 60-day median traded value (`close × volume`) on date *t*; others no view.
  Ranked across those names, scaled to −1..+1. Horizon 5 trading days.
- The liquidity restriction is part of the signal's definition (fixed now), not a searched gate.

## Parameters
Lookback 5, liquid set 200, traded-value window 60: fixed, not searched.

## Data
See [README](README.md). Costs: delivery (CNC) round trip from `CostModel` (≈ 0.34 % with slippage), the same as the
monthly signals — a 5-day holding in India is delivery, not intraday.

## Pass/fail
Requirements §6.1, unchanged.

## What would make me drop this
§6.1 fail. A gross pass with a net fail is a fail; it is not a reason to re-test with a lower cost assumption.
