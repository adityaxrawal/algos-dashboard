# idx-orb: index opening-range breakouts, traded with a 1-strike-ITM weekly option, make money net of costs

Date: 2026-12-08 · Library id: L01 · Plugin: `idx-orb` 1.0.0 · Author: coding agent · **Approved by the owner 2026-12-08** (M28 review: R1–R8 as recommended)

## Hypothesis and economic reason
The first minutes of the session absorb overnight news and set a range; a close outside it signals that larger participants are pushing one way, and that push tends to last for the rest of the day.

## Evidence before testing
Opening-range breakout is one of the oldest intraday rules (Crabel 1990); Zarattini–Aziz (2023) report it on US stocks in play. On Indian index options the evidence is retail lore, not published tests — the prior is weak (plan §6, R3). Option buying pays the spread and theta, so the move must be large.

## Rules (as built)
OR = high/low of the first `or_min` minutes. Long when a 5-min bar closes above OR high + 0.05 %, short below OR low − 0.05 %; the **first** breakout of the day only, even if it is stopped; last entry 13:30 (bar close). Stop = the opposite side of the OR; target = entry close ± `r_target` × (entry close − stop). Else out at 15:15.

## Parameters
| Parameter | Searched | Fixed |
|---|---|---|
| `or_min` (minutes) | 15, 30, 60 | |
| `r_target` | 1.5, 2, 3 | |
| `moneyness`, `risk_pct` | | 1, 3.6 (see sizing) |

Grid: 9 points per underlying, 18 in all.

## Execution (shared by L01–L05: `strategies/_shared/index_signal_option.py`)
The signal is computed on the index's 5-min bars, on each newly closed bar; entry/exit windows are bar **close** times.
On a signal, buy **1 strike in the money** (`moneyness` 1) of the nearest weekly expiry — a call for a long signal, a
put for a short one; no new entry on expiry day; one position at a time per underlying. Stop and target are index
levels; the option is sold when the index closes through either, or at 15:15 (the order is sent one contract bar
early so it fills by 15:15). Contracts are 1-minute bars from the rolling-option cache (ATM ± 10); orders fill at the
next contract bar's open with the run's slippage and spread. Size = floor(`risk_pct` % of equity ÷ (min(premium,
|delta| × |entry − stop|) × lot)) lots; a size below 1 lot is skipped and recorded.

**Decision for the owner — risk per trade (`risk_pct`).** 1 % of the ₹2.5 L sleeve is ₹2,500. One NIFTY lot (75
since Dec 2024) at a 40-point index stop and delta 0.6 already risks ₹1,800; at a 60–100 point stop it risks
₹2,700–4,500 and the trade is skipped (on synthetic data L01 skipped 4 of 5 signals). Options: **(a, recommended)**
`risk_pct` 3.6 = ₹9,000, the owner's per-position F&O max loss (1.5 % of the ₹6 L account, plan 2026-12-08); (b) 1 %,
accepting that the ≥ 80-trade check may then fail for lack of trades. The draft spec uses (a).

## Data
Index 5-min bars (Dhan) 2021-12-03 →; option contracts: Dhan rolling-option 1-minute bars, nearest weekly expiry,
ATM ± 10 strikes, CE and PE (`data/fno/`, back-fill M25.3). Research window 2021-12-01 → 2025-11-30 (warm-up inside
it); hold-out **2025-12-01 →** locked. Walk-forward: 5 folds, train ratio 0.7, purge one session (75 bars). Costs:
`backtest/costs.py` F&O rates, 5 bps slippage plus the option spread model. Benchmark NIFTY. BANKNIFTY: not fetched
yet (its gate run waits for the back-fill); weekly BANKNIFTY expiries ended in Nov 2024, so from then on its "nearest
expiry" is the monthly one.

## Pass/fail
Requirements §6.2 for the F&O sleeve as coded in `research/strategy_gate.py` (11 checks), run **once per underlying**
(`algod strategy-test --prereg idx-orb --underlying NIFTY`, then `BANKNIFTY`; owner Q3): walk-forward OOS net Sharpe
≥ 0.8; Deflated Sharpe probability ≥ 0.95 (trials = every ledger row of this prereg, both underlyings, plus the
library-wide total shown, Q1); PBO ≤ 0.2; profitable at 2× costs; ±20 % parameter moves change Sharpe < 30 %;
positive in ≥ 2 of 3 sub-periods; max drawdown ≤ ⅔ of the 20 % F&O sleeve stop (≤ 13.3 % of ₹2.5 L); stress replay
without breaching the sleeve stop; ≥ 80 trades at the selected point; net positive from 2024-10-01 (SEBI's F&O
regime); data coverage ≥ 95 % for every grid point run (a point below is refused, not run, and is not a trial).
Then §6.3: one hold-out run per passing underlying, pass = Sharpe > 0 and drawdown within §6.2.

## Gate spec

```gate-spec
{
  "strategy": "idx-orb",
  "version": "1.0.0",
  "sleeve": "fno",
  "fno": {
    "underlyings": [
      {
        "symbol": "NIFTY",
        "security_id": "13"
      },
      {
        "symbol": "BANKNIFTY",
        "security_id": "25"
      }
    ],
    "options": true,
    "expiry_kind": "weekly",
    "offsets": 10,
    "interval": 1,
    "types": [
      "CE",
      "PE"
    ]
  },
  "timeframe": "5m",
  "from": "2021-12-01",
  "to": "2025-11-30",
  "holdout_start": "2025-12-01",
  "folds": 5,
  "train_ratio": 0.7,
  "purge_bars": 75,
  "min_trades": 80,
  "benchmark": "NIFTY",
  "fixed_params": {
    "moneyness": 1,
    "risk_pct": 3.6
  },
  "grid": {
    "or_min": [
      15,
      30,
      60
    ],
    "r_target": [
      1.5,
      2,
      3
    ]
  },
  "capital_source": "sleeve",
  "slippage_bps": 5
}
```

## What would make me drop this
Any §6.2 fail on both underlyings. Fewer than 80 trades even at 3.6 % risk (the rule then trades too rarely to judge). A hold-out fail.

## Interpretations and open decisions for the review
- A breakout is a **close** beyond the buffer (not an intrabar touch): fills at the next bar's open.
- After the first breakout the day is done, win or lose (no second breakout, no reversal).
- A leg that drifts outside ATM ± 10 has no price; the exit then waits for the next priced bar (coverage risk: L01–L05 have no coverage probes yet, so the data-coverage check reads 'no probe' — owner: add probes, or accept).
