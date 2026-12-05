# eq-mom-12-1: past 12-month winners (skipping the last month) beat past losers over the next month

Date: 2026-12-05 · Sleeve: equity · Author: coding agent · Approved by the owner 2026-12-05

## Hypothesis and economic reason
Investors under-react to gradual news and then herd, so trends in individual stock returns persist for months
(behavioural). Losers are the investors who sell winners too early (disposition effect) and buy laggards. The latest
month is skipped because it shows short-term reversal (liquidity provision), which is a different effect.

## Evidence before testing
- Jegadeesh & Titman (1993); Asness, Moskowitz & Pedersen (2013) — across markets.
- India: IIMA WML factor 10.6 %/yr since 1994, 14.3 %/yr 2010–25, gross, long-short
  ([quant-strategies-nse.md](../quant-strategies-nse.md) §4.1). NIFTY200 Momentum 30 beat NIFTY 200 2005–2026, but was
  flat to NIFTY 50 over the last 5 years (crowding: 24 passive funds).
- Known weakness: crashes in rebounds after bear markets (Daniel & Moskowitz 2016).

## Signal and decision gates
- Signal `momentum-12-1` **v1** (already registered: `strategies/_shared/signals/momentum.py`):
  `close[t−21] / close[t−252] − 1`, ranked across members on date *t*, scaled to −1..+1. Horizon 21 trading days.
- No gates at signal stage (gates belong to the strategy, [eq-sleeve](eq-sleeve.md)).

## Parameters
Lookback 252, skip 21: the standard definition, not searched. A different lookback is a new version and a new trial.

## Data
See [README](README.md): `nifty500-pit`, research 2011-03-01 → 2025-11-30, hold-out 2025-12-01 → locked.
First forecasts about 2012-03 (252-day warm-up from the panel start).

## Pass/fail
Requirements §6.1, unchanged (see README). No looser thresholds.

## What would make me drop this
§6.1 fail. Also: IC positive only before 2018 (the last two folds negative) — a sign the edge is crowded out —
even if the overall t-stat passes; recorded as a note for the strategy stage.
