# eq-intraday-mom: stocks whose recent returns came during the trading day keep earning more during the day

Date: 2026-12-05 · Sleeve: equity · Author: coding agent · Approved by the owner 2026-12-05

## Hypothesis and economic reason
Different clienteles trade at different times: institutions trade during the session, retail order flow and news
reactions are concentrated at the open. The intraday (open→close) and overnight (close→open) parts of a stock's
return each persist cross-sectionally for weeks (Lou, Polk & Skouras 2019, "A tug of war"). A stock with strong
recent intraday returns is under steady intraday buying pressure that continues. The losers are traders on the
other side of persistent institutional flow during the session.

## Evidence before testing
- Lou, Polk & Skouras (2019, J. Financial Economics): strong persistence of the intraday and overnight components
  in US stocks; Heston, Korajczyk & Sadka (2010): intraday return periodicity.
- India: none verified before testing.

## Signal and decision gates
- Signal `intraday-mom-20` v1 (new, `strategies/_shared/signals/intraday.py`): mean of `close[d] / open[d] − 1` over
  the last 20 sessions *d* ≤ *t* (at least 15 valid), only for the 200 members with the highest 60-day median traded
  value on *t*; ranked, scaled to −1..+1. Horizon 1 day.
- **Return basis: next open → next close** (the position is opened at the open of *t + 1* and closed by its close,
  MIS). This needs a generic option in the evaluator (forward return measured open→close) — a tooling change
  tested before this prereg's first run.
- **Costs: intraday (MIS) round trip** from `CostModel` (≈ 0.21 % with slippage), not delivery.

## Parameters
Window 20 (minimum 15), liquid set 200: fixed, not searched.

## Data
See [README](README.md); daily OHLC is enough for the signal. **Known limit for the strategy stage:** an intraday
strategy backtest needs intraday bars, and Dhan's 5-minute history covers only 2021-12 → and only names still
listed (survivorship). The signal test itself uses daily open/close for every point-in-time member from 2011.

## Pass/fail
Requirements §6.1, unchanged. Half-life ≥ 1 day is a weak hurdle at this horizon; the cost check is the real test.

## What would make me drop this
§6.1 fail.
