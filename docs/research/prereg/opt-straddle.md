# opt-straddle: a 09:20 short ATM straddle with wings (iron fly) and per-leg stops earns intraday premium decay

Date: 2026-12-08 · Library id: L06 · Plugin: `opt-straddle` 1.0.0 · Author: coding agent · **Approved by the owner 2026-12-08** (M28 review: R1–R8 as recommended)

## Hypothesis and economic reason
Index options carry a variance risk premium; selling at-the-money premium after the opening minutes and buying it back by the close earns theta when the day's realised move is smaller than priced. Wings cap the loss; per-leg stops cut the side that is being run over.

## Evidence before testing
The variance risk premium in index options is well documented (overnight and multi-day). **Intraday** it is weak (plan R3); the '9:20 straddle' is a popular retail rule. Moderate prior on the premium, weak on the intraday form.

## Rules (as built)
Per underlying, at 09:20 (the order fills on the 09:20 bar): sell the ATM call and put of the nearest expiry and buy wings `wing_steps` strikes further out on each side, sent as **one leg group** (wings fill first; the group fills whole or not at all). Each short leg has a stop at +`sl_pct` of its own fill price, checked on each 1-minute contract bar close: that side (short + its wing) is bought/sold back as a group. All that is left is closed at 15:15. A missed 09:20 (no bars) is not chased after 09:30. Expiry day: BANKNIFTY monthly expiry day is skipped; NIFTY expiry days are traded (0-DTE, owner Q5). Size = floor(`risk_pct` % of equity ÷ max loss of one lot at expiry) lots, max loss = (wing width − net credit) × lot (`execution/payoff.py`, the QS-RISK-05 math).

## Parameters
| Parameter | Searched | Fixed |
|---|---|---|
| `sl_pct` | 0.25, 0.40, 0.50 | |
| `wing_steps` | 4, 6, 8 | |
| `risk_pct` | | 3.6 (see sizing) |
| `skip_monthly_expiry_day` | | NIFTY false, BANKNIFTY true |

Grid: 9 per underlying, 18 in all.

**Decision for the owner — sizing.** One NIFTY lot of a 300-point iron fly (wings 6) with ~170 points of credit risks (300 − 170) × 75 ≈ ₹9,750 at expiry; at 1 % (₹2,500) it **never** sizes to one lot. Options: **(a, recommended)** `risk_pct` 3.6 = ₹9,000, the owner's per-position F&O max loss, which is also the QS-RISK-05 cap the risk gate enforces — even then wings 8 and many wings-6 days size below one lot and are skipped (recorded); (b) a fixed one lot regardless, which breaks the ₹9,000 rule. The draft uses (a).

## Data
Index 5-min bars (timeline) (Dhan) 2021-12-03 →; option contracts: Dhan rolling-option 1-minute bars, nearest weekly expiry,
ATM ± 10 strikes, CE and PE (`data/fno/`, back-fill M25.3). Research window 2021-12-01 → 2025-11-30 (warm-up inside
it); hold-out **2025-12-01 →** locked. Walk-forward: 5 folds, train ratio 0.7, purge one session (75 bars). Costs:
`backtest/costs.py` F&O rates, 5 bps slippage plus the option spread model. Benchmark NIFTY. BANKNIFTY: not fetched
yet (its gate run waits for the back-fill); weekly BANKNIFTY expiries ended in Nov 2024, so from then on its "nearest
expiry" is the monthly one.

Coverage: probes `L06 wing_steps=4/6/8` (`strategies/_shared/coverage_probes.json`, strategy `opt-straddle`). Early NIFTY coverage (M25.4, partial back-fill): only wings 4 reach ≥ 95 %; wings 6 and 8 would be **refused** (not run, not trials) unless the full back-fill raises them.

## Pass/fail
Requirements §6.2 for the F&O sleeve as coded in `research/strategy_gate.py` (11 checks), run **once per underlying**
(`algod strategy-test --prereg opt-straddle --underlying NIFTY`, then `BANKNIFTY`; owner Q3): walk-forward OOS net Sharpe
≥ 0.8; Deflated Sharpe probability ≥ 0.95 (trials = every ledger row of this prereg, both underlyings, plus the
library-wide total shown, Q1); PBO ≤ 0.2; profitable at 2× costs; ±20 % parameter moves change Sharpe < 30 %;
positive in ≥ 2 of 3 sub-periods; max drawdown ≤ ⅔ of the 20 % F&O sleeve stop (≤ 13.3 % of ₹2.5 L); stress replay
without breaching the sleeve stop; ≥ 80 trades at the selected point; net positive from 2024-10-01 (SEBI's F&O
regime); data coverage ≥ 95 % for every grid point run (a point below is refused, not run, and is not a trial).
Then §6.3: one hold-out run per passing underlying, pass = Sharpe > 0 and drawdown within §6.2.

## Gate spec

```gate-spec
{
  "strategy": "opt-straddle",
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
    "risk_pct": 3.6
  },
  "grid": {
    "sl_pct": [
      0.25,
      0.4,
      0.5
    ],
    "wing_steps": [
      4,
      6,
      8
    ]
  },
  "capital_source": "sleeve",
  "slippage_bps": 5,
  "per_underlying": {
    "NIFTY": {
      "fixed_params": {
        "skip_monthly_expiry_day": false
      }
    },
    "BANKNIFTY": {
      "fixed_params": {
        "skip_monthly_expiry_day": true
      }
    }
  }
}
```

## What would make me drop this
Any §6.2 fail on both underlyings. Coverage refuses every grid point (then the data, not the rule, decides — recorded as not testable). A hold-out fail.

## Interpretations and open decisions for the review
- 'Stop at +sl_pct of its entry premium' = of the leg's own fill price, checked on contract bar closes; the buy-back fills at the next bar's open (a gap can overshoot).
- NIFTY's monthly expiry day is also traded (Q5 named the weekly expiry day; `skip_monthly_expiry_day` false trades every NIFTY expiry day). Owner: confirm, or set it true for NIFTY too.
- The coverage probe skips the monthly expiry day for both underlyings; for NIFTY that slightly understates what is traded.
