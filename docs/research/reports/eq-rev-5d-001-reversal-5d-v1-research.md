# eq-rev-5d run 1: reversal-5d v1 (research)

Rationale: Short-term moves partly reflect impatient liquidity demand; prices overshoot and revert as liquidity providers are paid (Jegadeesh 1990; Lehmann 1990; Nagel 2012). Liquid names only, so bid-ask bounce does not dominate. Expected to struggle after Indian delivery costs (Novy-Marx & Velikov 2016).

- Window: 2011-05-27 → 2025-11-28, horizon 5 trading days
- Returns measured close → close; costs: CNC round trip
- Rank IC: mean 0.0245, sd 0.1582, t-stat 4.16 over 719 non-overlapping periods
- Walk-forward folds with the overall IC sign: 1.00 (fold means 0.0318, 0.0402, 0.0023, 0.0225, 0.0259)
- IC decay (k = 0..19): 0.020, 0.014, 0.007, 0.004, 0.001, -0.003, -0.005, -0.005, -0.007, -0.006, -0.003, -0.004, -0.007, -0.006, -0.006, -0.008, -0.004, -0.001, -0.003, -0.004; half-life 2 days
- Quantile spread per period: gross 0.0011, turnover 0.796, round-trip cost 0.0034, net -0.0043
- Coverage: 0.354

## Overlap with accepted signals

- none accepted yet

## Verdict (requirements §6.1): FAIL

- IC half-life 2 days < holding period 5
- net quantile spread not positive after costs
