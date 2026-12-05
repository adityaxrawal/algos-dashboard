# eq-intraday-mom run 2: intraday-mom-20 v1 (research)

Rationale: The intraday (open to close) part of a stock's return persists across stocks for weeks, because the clienteles trading during the session (institutions) keep pushing the same way (Lou, Polk & Skouras 2019; Heston, Korajczyk & Sadka 2010). Traded open to close the next session, intraday. India evidence: none verified before testing.

- Window: 2011-05-27 → 2025-11-28, horizon 1 trading days
- Returns measured next open → close; costs: INTRADAY round trip
- Rank IC: mean 0.0157, sd 0.1462, t-stat 6.42 over 3596 non-overlapping periods
- Walk-forward folds with the overall IC sign: 1.00 (fold means 0.0310, 0.0035, 0.0145, 0.0122, 0.0171)
- IC decay (k = 0..19): 0.016, 0.020, 0.022, 0.022, 0.021, 0.022, 0.022, 0.023, 0.022, 0.021, 0.020, 0.020, 0.020, 0.018, 0.019, 0.020, 0.018, 0.017, 0.017, 0.017; half-life ≥ 20 days
- Quantile spread per period: gross 0.0008, turnover 0.174, round-trip cost 0.0018, net -0.0028
- Coverage: 0.354

## Overlap with accepted signals

- none accepted yet

## Verdict (requirements §6.1): FAIL

- net quantile spread not positive after costs
