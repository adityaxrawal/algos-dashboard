# eq-lowvol: low-volatility stocks earn more per unit of risk, and not less in raw return, than high-volatility stocks

Date: 2026-12-05 · Sleeve: equity · Author: coding agent · Approved by the owner 2026-12-05

## Hypothesis and economic reason
Leverage-constrained investors (most retail and many funds) buy high-volatility "lottery" stocks to get more
market exposure, bidding them up; low-volatility stocks are left cheap (Frazzini & Pedersen 2014; lottery
preference). The losers are buyers of high-volatility names who pay for skew.

## Evidence before testing
- Ang, Hodrick, Xing & Zhang (2006); Blitz & van Vliet (2007); Frazzini & Pedersen (2014).
- India: Agarwalla, Jacob, Varma & Vasudevan (2014) — BAB significant; Joshipura & Joshipura (2016) — low-vol
  portfolios higher risk-adjusted returns 2001–2015. NIFTY Low Volatility 50 TR 11.5 % vs NIFTY 50 10.3 % over
  5 years to Nov 2026 ([quant-strategies-nse.md](../quant-strategies-nse.md) §4.4).
- Caution: §6.1 judges **raw** rank IC, not risk-adjusted return. Low-vol may pass on risk-adjusted terms and still
  fail here in a strong bull market. That outcome is a fail at signal stage, recorded as such.

## Signal and decision gates
- Signal `low-vol-252` v1 (new, `strategies/_shared/signals/low_vol.py`): standard deviation of daily log returns
  over the last 252 trading days (at least 200 valid returns, else no view), **negated**, ranked across members,
  scaled to −1..+1. Horizon 21 trading days.
- No gates at signal stage.

## Parameters
Window 252 (minimum 200 returns): the most common definition; not searched.

## Data
See [README](README.md). First forecasts about 2012-01.

## Pass/fail
Requirements §6.1, unchanged.

## What would make me drop this
§6.1 fail. Strong negative correlation with momentum is **not** a reason to drop it (it is a diversifier); the
§6.1 overlap rule only rejects correlation ≥ 0.7.
