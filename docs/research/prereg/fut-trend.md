# fut-trend: time-series momentum on NIFTY (long above a long EMA, short below) pays after costs and rolls

Date: 2026-12-08 · Library id: L08 · Plugin: `fut-trend` 1.0.0 · Author: coding agent · **Approved by the owner 2026-12-08** (M28 review: R1–R8 as recommended)

## Hypothesis and economic reason
Index returns show time-series momentum: trends persist for weeks to months as information diffuses and flows chase performance. A long/short rule on the close versus a long moving average captures it; a trailing stop limits the damage in a reversal.

## Evidence before testing
Time-series momentum is documented across asset classes and decades (Moskowitz–Ooi–Pedersen 2012; Hurst–Ooi–Pedersen 2017), including equity index futures. Moderate prior; for a single index it is noisy and whipsaw-prone.

## Rules (as built)
On daily bars, decided on the close and filled at the next session's open. Side = +1 when the NIFTY index close is above EMA(`ema_n`) of its closes, −1 below (a close exactly on the EMA keeps the side). The first bar after warm-up takes the current side; afterwards a change of side reverses the position (one order of 2 lots when the contract stays the same). Trailing stop: `atr_mult` × ATR(20) of the index from the best close since entry (highest for a long, lowest for a short), checked on the close; after a stop the strategy is flat until the next cross. Instrument: 1 lot of the nearest monthly NIFTY future more than 3 sessions from expiry; a held contract 3 sessions (or fewer) from expiry is rolled at that close (close it, open the next month: two orders at the next open).

## Parameters
| Parameter | Searched | Fixed |
|---|---|---|
| `ema_n` | 50, 100, 200 | |
| `atr_mult` | 2, 3, 4 | |
| `atr_n`, `roll_days`, `lots` | | 20, 3, 1 |

Grid: 9.

## Data
NIFTY index daily bars (Dhan, 2006 →) for the signal; every NIFTY futures contract's daily bars from the stored NSE F&O bhavcopies (2011 →, M25.5; `fno.futures_source` bhavcopy — the near and next month both trade around a roll; NSE never published 2013-10-09 and 2021-03-30). Lot sizes per contract from the lot-size history (Settings; **must cover 2011 →** — a run warns on any unverified lot). Margin per Settings (`futures_margin_pct`). Research window 2011-03-01 → 2025-11-30; hold-out 2025-12-01 → locked. Walk-forward 5 folds, purge 21 sessions. Costs: futures rates in `backtest/costs.py`, 5 bps slippage. Benchmark NIFTY.

**Capital (R4).** One NIFTY lot needs ≈ ₹1.9 L margin, ~76 % of the ₹2.5 L sleeve: L08 cannot run beside another F&O position. One lot at a 3 × ATR(20) stop risks well above the ₹9,000 per-position cap (NIFTY ATR ≈ 250 points → ≈ ₹56,000 at lot 75): the per-position cap **cannot hold** for L08. Owner: accept a larger per-position loss for L08 (it is the only position in the sleeve), or drop L08 (plan Q4 said: test anyway, decide sizing if it passes).

## Pass/fail
Requirements §6.2 for the F&O sleeve as coded in `research/strategy_gate.py` (11 checks), run on NIFTY: walk-forward OOS net Sharpe
≥ 0.8; Deflated Sharpe probability ≥ 0.95 (trials = every ledger row of this prereg, plus the
library-wide total shown, Q1); PBO ≤ 0.2; profitable at 2× costs; ±20 % parameter moves change Sharpe < 30 %;
positive in ≥ 2 of 3 sub-periods; max drawdown ≤ ⅔ of the 20 % F&O sleeve stop (≤ 13.3 % of ₹2.5 L); stress replay
without breaching the sleeve stop; ≥ 80 trades at the selected point; net positive from 2024-10-01 (SEBI's F&O
regime).
Then §6.3: one hold-out run, pass = Sharpe > 0 and drawdown within §6.2.

## Gate spec

```gate-spec
{
  "strategy": "fut-trend",
  "version": "1.0.0",
  "sleeve": "fno",
  "fno": {
    "underlyings": [
      {
        "symbol": "NIFTY",
        "security_id": "13"
      }
    ],
    "options": false,
    "futures": true,
    "futures_source": "bhavcopy"
  },
  "signal_symbol": "NIFTY",
  "timeframe": "daily",
  "from": "2011-03-01",
  "to": "2025-11-30",
  "holdout_start": "2025-12-01",
  "folds": 5,
  "train_ratio": 0.7,
  "purge_bars": 21,
  "min_trades": 80,
  "benchmark": "NIFTY",
  "fixed_params": {
    "atr_n": 20,
    "roll_days": 3,
    "lots": 1
  },
  "grid": {
    "ema_n": [
      50,
      100,
      200
    ],
    "atr_mult": [
      2,
      3,
      4
    ]
  },
  "capital_source": "sleeve",
  "slippage_bps": 5
}
```

## What would make me drop this
Any §6.2 fail, the drawdown check above all (a single index trend rule across 2011–2025, including March 2020, against a 13.3 % limit is demanding); a hold-out fail.

## Interpretations and open decisions for the review
- 'Stop from entry, trailing' = trailing from the best close since entry (the stop never loosens).
- 'Re-entry only after a fresh cross' = after a stop, wait for the side to change; a cross from the stopped side to the other one enters that other side at once.
- Data coverage check: no probes for futures — it reads 'no probe' (passes).
