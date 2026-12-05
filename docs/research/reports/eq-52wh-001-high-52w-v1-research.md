# eq-52wh run 1: high-52w v1 (research)

Rationale: Traders anchor on the 52-week high and under-react to news that pushes a stock towards it; the price then drifts up as the news is absorbed (George & Hwang 2004). India evidence: none verified before testing.

- Window: 2011-12-21 → 2025-11-28, horizon 21 trading days
- Returns measured close → close; costs: CNC round trip
- Rank IC: mean 0.0557, sd 0.1983, t-stat 3.60 over 164 non-overlapping periods
- Walk-forward folds with the overall IC sign: 1.00 (fold means 0.0691, 0.0459, 0.1290, 0.0126, 0.0209)
- IC decay (k = 0..21): 0.024, 0.027, 0.030, 0.031, 0.032, 0.032, 0.033, 0.034, 0.035, 0.035, 0.035, 0.035, 0.035, 0.035, 0.036, 0.036, 0.036, 0.036, 0.036, 0.036, 0.036, 0.036; half-life ≥ 22 days
- Quantile spread per period: gross 0.0099, turnover 0.314, round-trip cost 0.0034, net 0.0078
- Coverage: 0.936

## Overlap with accepted signals

- none accepted yet

## Verdict (requirements §6.1): PASS

