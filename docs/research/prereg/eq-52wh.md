# eq-52wh: stocks trading close to their 52-week high outperform those far below it over the next month

Date: 2026-12-05 · Sleeve: equity · Author: coding agent · Approved by the owner 2026-12-05

## Hypothesis and economic reason
Traders anchor on the 52-week high: good news that pushes a stock near it is under-reacted to, because investors
are reluctant to bid beyond the anchor; the price then drifts up as the news is absorbed (George & Hwang 2004).
The losers are investors who sell into the anchor. It is a momentum relative that uses the price **level**
rather than the return, so it may overlap with `momentum-12-1`; the §6.1 overlap check decides.

## Evidence before testing
- George & Hwang (2004, J. Finance): 52-week-high closeness dominates past-return momentum in US stocks.
- India: none verified before testing.

## Signal and decision gates
- Signal `high-52w` v1 (new, `strategies/_shared/signals/high_52w.py`): `close[t] / max(high[t−251..t])`, at least
  200 valid bars in the window (else no view), ranked across members, scaled to −1..+1. Horizon 21 trading days.
- No gates at signal stage.

## Parameters
Window 252 (minimum 200): the published definition; not searched.

## Data
See [README](README.md).

## Pass/fail
Requirements §6.1, unchanged. If it passes but its correlation with an already-accepted `momentum-12-1` is ≥ 0.7,
it fails (merge or reject, QS-SIG-03).

## What would make me drop this
§6.1 fail, including the overlap rule.
