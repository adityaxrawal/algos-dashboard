# eq-lowvol run 1: low-vol-252 v1 (research)

Rationale: Leverage-constrained investors buy high-volatility 'lottery' stocks for market exposure and bid them up, leaving low-volatility stocks cheap (Frazzini & Pedersen 2014; Ang et al. 2006). Reported for India by Agarwalla, Jacob, Varma & Vasudevan (2014) and Joshipura & Joshipura (2016).

- Window: 2011-12-22 → 2025-11-28, horizon 21 trading days
- Returns measured close → close; costs: CNC round trip
- Rank IC: mean 0.0551, sd 0.2139, t-stat 3.30 over 164 non-overlapping periods
- Walk-forward folds with the overall IC sign: 1.00 (fold means 0.0675, 0.0465, 0.1265, 0.0145, 0.0195)
- IC decay (k = 0..21): 0.042, 0.042, 0.041, 0.041, 0.041, 0.041, 0.041, 0.041, 0.041, 0.040, 0.040, 0.040, 0.041, 0.041, 0.041, 0.041, 0.041, 0.041, 0.041, 0.041, 0.041, 0.041; half-life ≥ 22 days
- Quantile spread per period: gross 0.0046, turnover 0.087, round-trip cost 0.0034, net 0.0040
- Coverage: 0.936

## Overlap with accepted signals

- none accepted yet

## Verdict (requirements §6.1): PASS

