# eq-mom-12-1 run 1: momentum-12-1 v1 (research)

Rationale: Stocks with the highest returns over the past year, excluding the latest month, keep outperforming for months (Jegadeesh & Titman 1993): investors under-react to news and trends persist. Reported for Indian equities too (NSE publishes NIFTY200 Momentum 30). The latest month is skipped because it tends to reverse.

- Window: 2012-03-05 → 2025-11-28, horizon 21 trading days
- Returns measured close → close; costs: CNC round trip
- Rank IC: mean 0.0595, sd 0.1743, t-stat 4.35 over 162 non-overlapping periods
- Walk-forward folds with the overall IC sign: 1.00 (fold means 0.0841, 0.0660, 0.0884, 0.0229, 0.0354)
- IC decay (k = 0..21): 0.022, 0.022, 0.022, 0.022, 0.022, 0.022, 0.022, 0.022, 0.022, 0.022, 0.021, 0.021, 0.021, 0.021, 0.021, 0.022, 0.022, 0.022, 0.022, 0.022, 0.022, 0.022; half-life ≥ 22 days
- Quantile spread per period: gross 0.0137, turnover 0.226, round-trip cost 0.0034, net 0.0122
- Coverage: 0.915

## Overlap with accepted signals

- none accepted yet

## Verdict (requirements §6.1): PASS

