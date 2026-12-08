# stk-vwap-rev: intraday deviations of NIFTY 50 stocks from their session VWAP revert

Date: 2026-12-08 · Library id: L10 · Plugin: `stk-vwap-rev` 1.0.0 · Author: coding agent · **Approved by the owner 2026-12-08** (M28 review: R1–R8 as recommended)

## Hypothesis and economic reason
Large caps are liquid and heavily arbitraged; a sharp intraday move away from the volume-weighted average price is often impatient flow that market makers absorb and that partly reverts within the session.

## Evidence before testing
Short-horizon reversal in large caps is documented (liquidity-provision returns, e.g. Nagel 2012). VWAP-z bands are a practitioner rule. Moderate prior; costs are the main risk.

## Rules (as built)
Universe NIFTY 50 point-in-time (M25.6); surveillance and ban lists by the platform. z = (close − session VWAP) ÷ population std of that difference over the last 20 bars (`backtest/indicators.vwap_z`, kept incrementally — a parity test checks they match). On a bar closing 09:45–14:45: short when z ≥ `z_entry`, long when z ≤ −`z_entry`, strongest |z| first, at most 5 open, one trade per stock per day, MIS, fill at the next open. Exit at VWAP (long: close ≥ VWAP), stop when z goes `z_stop` further the same way, or 15:15. Size = floor(`risk_pct` % of equity ÷ (z_stop × std at entry)), margin ≤ equity ÷ 5 at the MIS rate.

## Parameters
| Parameter | Searched | Fixed |
|---|---|---|
| `z_entry` | 1.5, 2, 2.5 | |
| `z_stop` | 1, 1.5, 2 | |
| `window`, `max_open`, `risk_pct` | | 20, 5, 1 |

Grid: 9.

## Data
5-min bars (Dhan) of the NIFTY 50 point-in-time members, 2021-12 →. Survivorship (R5) as L09 (smaller: few NIFTY 50 members delist). Research window 2021-12-01 → 2025-11-30; hold-out 2025-12-01 → locked. Walk-forward 5 folds, purge one session. Costs: MIS rates, 5 bps slippage. Benchmark NIFTY. Equity sleeve capital ₹3 L.

## Pass/fail
Requirements §6.2 for the equity sleeve as coded in `research/strategy_gate.py`: walk-forward OOS net Sharpe ≥ 0.8;
Deflated Sharpe probability ≥ 0.95 (trials = every ledger row of this prereg, plus the library-wide total shown, Q1);
PBO ≤ 0.2; profitable at 2× costs; ±20 % parameter moves change Sharpe < 30 %; positive in ≥ 2 of 3 sub-periods; max
drawdown ≤ ⅔ of the 15 % equity sleeve stop (≤ 10 % of ₹3 L); stress replay without breaching the sleeve stop; ≥ 200
position-periods (an intraday trade is one). Then §6.3: one hold-out run, pass = Sharpe > 0 and drawdown within §6.2.

## Gate spec

```gate-spec
{
  "strategy": "stk-vwap-rev",
  "version": "1.0.0",
  "sleeve": "equity",
  "universe": "nifty50-pit",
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
    "window": 20,
    "max_open": 5,
    "risk_pct": 1.0
  },
  "grid": {
    "z_entry": [
      1.5,
      2,
      2.5
    ],
    "z_stop": [
      1,
      1.5,
      2
    ]
  },
  "capital_source": "sleeve",
  "slippage_bps": 5
}
```

## What would make me drop this
Any §6.2 fail (2× costs is the likely one: reversion trades are small); a hold-out fail.

## Interpretations and open decisions for the review
- The rolling std runs across sessions (the first bars of a day use yesterday's deviations, each against its own session's VWAP).
- `risk_pct` 1 % (plan §6 does not set it; same as L09). Owner: confirm.
- One trade per stock per day (plan silent; avoids churning one name).
