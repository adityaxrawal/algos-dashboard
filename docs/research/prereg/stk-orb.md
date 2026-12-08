# stk-orb: opening-range breakouts on the day's stocks in play (unusual opening volume) trend for the day

Date: 2026-12-08 · Library id: L09 · Plugin: `stk-orb` 1.0.0 · Author: coding agent · **Approved by the owner 2026-12-08** (M28 review: R1–R8 as recommended)

## Hypothesis and economic reason
A stock trading far more than usual at the open has news or institutional interest; its opening move tends to continue through the session as that interest keeps trading.

## Evidence before testing
Zarattini, Barbon & Aziz (2024, 'A profitable day trading strategy for the US equity market') report strong results for 5-minute ORB on US stocks in play. Not tested on NSE; Indian MIS costs (STT on the sell side, brokerage) are higher per rupee. Moderate prior.

## Rules (as built)
Universe: NIFTY 500 point-in-time members with 5-min bars; stocks on a surveillance list (from M26.4's first snapshot) and F&O-ban stocks are removed by the platform (universe builder, risk gate). Once the bar completing the opening range (09:15 + `or_min`) has closed, rank stocks by relative opening volume = today's opening-range volume ÷ mean opening-range volume of the previous 14 sessions (all 14 needed); candidates = top `top_n` with relative volume ≥ 1 and a non-flat opening-range candle (open of the first bar vs close of the last). Up candle → long only on a 5-min close above the OR high; down → short only below the OR low; last entry 13:30; one trade per stock per day; MIS. Stop = 10 % of ATR(14) of the daily bars before today, from the fill price, on bar closes; exit 15:15. Size = floor(`risk_pct` % of equity ÷ stop distance), capped so the margin (MIS leverage = min(Dhan sheet, Settings cap 2×), M26.3) is ≤ equity ÷ `top_n`.

## Parameters
| Parameter | Searched | Fixed |
|---|---|---|
| `or_min` | 5, 15, 30 | |
| `top_n` | 5, 10, 20 | |
| `risk_pct` | | 1 |

Grid: 9.

## Data
5-min bars (Dhan) of the NIFTY 500 point-in-time members, 2021-12 →; daily bars from them. **Survivorship (R5): Dhan serves intraday bars only for current listings — members delisted since 2021 are missing**, so results are optimistic; every report carries the warning. Research window 2021-12-01 → 2025-11-30; hold-out 2025-12-01 → locked. Walk-forward 5 folds, purge one session. Costs: MIS rates, 5 bps slippage. Benchmark NIFTY. Equity sleeve capital ₹3 L.

## Pass/fail
Requirements §6.2 for the equity sleeve as coded in `research/strategy_gate.py`: walk-forward OOS net Sharpe ≥ 0.8;
Deflated Sharpe probability ≥ 0.95 (trials = every ledger row of this prereg, plus the library-wide total shown, Q1);
PBO ≤ 0.2; profitable at 2× costs; ±20 % parameter moves change Sharpe < 30 %; positive in ≥ 2 of 3 sub-periods; max
drawdown ≤ ⅔ of the 15 % equity sleeve stop (≤ 10 % of ₹3 L); stress replay without breaching the sleeve stop; ≥ 200
position-periods (an intraday trade is one). Then §6.3: one hold-out run, pass = Sharpe > 0 and drawdown within §6.2.

## Gate spec

```gate-spec
{
  "strategy": "stk-orb",
  "version": "1.0.0",
  "sleeve": "equity",
  "universe": "nifty500-pit",
  "timeframe": "5m",
  "from": "2021-12-01",
  "to": "2025-11-30",
  "holdout_start": "2025-12-01",
  "folds": 5,
  "train_ratio": 0.7,
  "purge_bars": 75,
  "min_bets": 200,
  "bet_days": 21,
  "benchmark": "NIFTY",
  "fixed_params": {
    "risk_pct": 1.0
  },
  "grid": {
    "or_min": [
      5,
      15,
      30
    ],
    "top_n": [
      5,
      10,
      20
    ]
  },
  "capital_source": "sleeve",
  "slippage_bps": 5
}
```

## What would make me drop this
Any §6.2 fail; a pass that disappears when the result is discounted for survivorship (owner judgement: pass only with margin above the thresholds, R5); a hold-out fail.

## Interpretations and open decisions for the review
- 'First bar is up' = the opening-range candle (equals the first bar for `or_min` 5).
- A breakout is a 5-min close beyond the OR (the paper uses a stop order at the level; ours fills at the next open — more conservative).
- Last entry 13:30 (not in plan §6; same as L01). Owner: confirm.
- Stop distance from the fill price (the paper: from entry).
