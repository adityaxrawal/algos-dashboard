# idx-gap: large opening gaps on the index either fade or follow, predictably enough to trade with an option

Date: 2026-12-08 · Library id: L05 · Plugin: `idx-gap` 1.0.0 · Author: coding agent · **Approved by the owner 2026-12-08** (M28 review: R1–R8 as recommended)

## Hypothesis and economic reason
An overnight gap is either an overreaction that fades back toward yesterday's close, or news that keeps going; testing both, with a fixed grid, shows which (if either) pays.

## Evidence before testing
Gap-fade is a common retail rule; the literature on index opening gaps is mixed. Weak prior; testing both modes doubles the trials, which the Deflated Sharpe charges for.

## Rules (as built)
Gap = today's open ÷ previous close − 1. If |gap| ≥ `gap_min` %, at the close of the 09:15 bar (entry at 09:20) enter **against** the gap (`fade`) or **with** it (`follow`). Fade target = previous close; follow target = 2 × risk. Stop = the first 5-min bar's opposite extreme (fade a gap up: its high). Exit by `exit_time`.

## Parameters
| Parameter | Searched | Fixed |
|---|---|---|
| `gap_min` (%) | 0.3, 0.5, 0.75 | |
| `mode` | fade, follow | |
| `exit_time` | 11:00, 15:15 | |
| `min_stop_atr` | | 0.5 (see below) |
| `moneyness`, `risk_pct` | | 1, 3.6 |

Grid: 12 per underlying, 24 in all.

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

**Decision for the owner — a tight first bar.** When the 09:15 bar is a few points high, the stop is a few points away and risk-based sizing buys a huge position (a 2-point bar sized beyond the cash in a test; on synthetic data a close far through such a stop lost 4.6 % of equity). Options: **(a, recommended)** `min_stop_atr` 0.5 — the stop is at least 0.5 × ATR(14) of 5-min bars from the entry; (b) 0 — the rule exactly as in plan §6. The draft spec uses (a).

## Data
Index 5-min bars (Dhan) 2021-12-03 →; option contracts: Dhan rolling-option 1-minute bars, nearest weekly expiry,
ATM ± 10 strikes, CE and PE (`data/fno/`, back-fill M25.3). Research window 2021-12-01 → 2025-11-30 (warm-up inside
it); hold-out **2025-12-01 →** locked. Walk-forward: 5 folds, train ratio 0.7, purge one session (75 bars). Costs:
`backtest/costs.py` F&O rates, 5 bps slippage plus the option spread model. Benchmark NIFTY. BANKNIFTY: not fetched
yet (its gate run waits for the back-fill); weekly BANKNIFTY expiries ended in Nov 2024, so from then on its "nearest
expiry" is the monthly one.

## Pass/fail
Requirements §6.2 for the F&O sleeve as coded in `research/strategy_gate.py` (11 checks), run **once per underlying**
(`algod strategy-test --prereg idx-gap --underlying NIFTY`, then `BANKNIFTY`; owner Q3): walk-forward OOS net Sharpe
≥ 0.8; Deflated Sharpe probability ≥ 0.95 (trials = every ledger row of this prereg, both underlyings, plus the
library-wide total shown, Q1); PBO ≤ 0.2; profitable at 2× costs; ±20 % parameter moves change Sharpe < 30 %;
positive in ≥ 2 of 3 sub-periods; max drawdown ≤ ⅔ of the 20 % F&O sleeve stop (≤ 13.3 % of ₹2.5 L); stress replay
without breaching the sleeve stop; ≥ 80 trades at the selected point; net positive from 2024-10-01 (SEBI's F&O
regime); data coverage ≥ 95 % for every grid point run (a point below is refused, not run, and is not a trial).
Then §6.3: one hold-out run per passing underlying, pass = Sharpe > 0 and drawdown within §6.2.

## Gate spec

```gate-spec
{
  "strategy": "idx-gap",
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
    "risk_pct": 3.6,
    "min_stop_atr": 0.5
  },
  "grid": {
    "gap_min": [
      0.3,
      0.5,
      0.75
    ],
    "mode": [
      "fade",
      "follow"
    ],
    "exit_time": [
      "11:00",
      "15:15"
    ]
  },
  "capital_source": "sleeve",
  "slippage_bps": 5
}
```

## What would make me drop this
Any §6.2 fail on both underlyings; a hold-out fail. If only one mode passes, that is the finding — the other mode is not re-tested under a new name.

## Interpretations and open decisions for the review
- Entry is decided on the 09:15 bar only (at 09:20); no later gap entries.
- Follow target = 2 × the risk (fixed, not searched).
