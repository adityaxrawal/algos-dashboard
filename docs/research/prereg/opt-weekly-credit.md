# opt-weekly-credit: an iron condor / put credit spread opened 3 sessions before the weekly expiry earns the variance risk premium

Date: 2026-12-08 · Library id: L07 · Plugin: `opt-weekly-credit` 1.0.0 · Author: coding agent · **Approved by the owner 2026-12-08** (M28 review: R1–R8 as recommended)

## Hypothesis and economic reason
Implied volatility of index options exceeds the volatility that follows on average (variance risk premium), and much of it is earned overnight. Defined-risk short premium over the last days of a weekly contract collects it with a capped loss.

## Evidence before testing
The variance risk premium is among the best-documented option anomalies (Carr–Wu 2009; Bakshi–Kapadia 2003); for NIFTY weekly options it is widely traded. Strongest prior in the library (plan: built first).

## Rules (as built)
Per underlying: at 15:00 on the session that is `entry_dte` (3) trading sessions before the nearest weekly expiry (NSE calendar), sell the call and put whose |delta| is nearest `short_delta` and buy wings `wing_steps` strikes further out (`condor`); `put_spread` = the put side only. One leg group (wings fill first). No entry if an event in `config/events.csv` falls after today and on or before expiry. Exit everything (one group) when the cost to close ≤ 50 % of the credit, or the loss (cost − credit) ≥ 2 × credit, checked on each 1-minute contract bar close; else at 15:15 on the session before expiry. Held overnight (NRML). Size = floor(`risk_pct` % of equity ÷ max loss of one lot at expiry) lots (QS-RISK-05 math).

## Parameters
| Parameter | Searched | Fixed |
|---|---|---|
| `structure` | condor, put_spread | |
| `short_delta` | 0.15, 0.20, 0.25 | |
| `wing_steps` | 2, 3, 4 | |
| `entry_dte` | | 3 |
| `risk_pct` | | 3.6 (see sizing) |
| `skip_events` | | true |

Grid: 18 per underlying, 36 in all.

**Decision for the owner — sizing.** Same as L06: at 1 % (₹2,500) a 150-point condor with ~38 points of credit risks ≈ ₹8,400 per lot and never trades. Recommended `risk_pct` 3.6 = ₹9,000 (per-position max loss / QS-RISK-05 cap); wider wings (4 × 50 = 200 points) then size to 0 lots on most weeks and are skipped (recorded).

**Decision for the owner — event calendar.** `config/events.csv` has RBI, budget and election dates from 2011 but FOMC dates only from 2024, so the skip rule is weaker in 2021–2023. Options: **(a, recommended)** add the FOMC dates 2021-12 → 2023 (Fed calendar, ~16 rows) before the first run; (b) run as is and note it. **Decided (a); done 2026-12-08: 17 FOMC decision dates 2021-12-15 → 2023-12-13 added from the Fed's historical calendars.**

## Data
Index 5-min bars (timeline) (Dhan) 2021-12-03 →; option contracts: Dhan rolling-option 1-minute bars, nearest weekly expiry,
ATM ± 10 strikes, CE and PE (`data/fno/`, back-fill M25.3). Research window 2021-12-01 → 2025-11-30 (warm-up inside
it); hold-out **2025-12-01 →** locked. Walk-forward: 5 folds, train ratio 0.7, purge one session (75 bars). Costs:
`backtest/costs.py` F&O rates, 5 bps slippage plus the option spread model. Benchmark NIFTY. BANKNIFTY: not fetched
yet (its gate run waits for the back-fill); weekly BANKNIFTY expiries ended in Nov 2024, so from then on its "nearest
expiry" is the monthly one.

Coverage: probes `L07 structure=… short_delta=… wing_steps=…` (strategy `opt-weekly-credit`). Early NIFTY coverage (partial back-fill): all 18 points 8–72 % — every point would be **refused** today. The full back-fill decides; if it stays below 95 %, L07 is not testable on this data (owner decision at that point: e.g. widen the fetched strikes).

## Pass/fail
Requirements §6.2 for the F&O sleeve as coded in `research/strategy_gate.py` (11 checks), run **once per underlying**
(`algod strategy-test --prereg opt-weekly-credit --underlying NIFTY`, then `BANKNIFTY`; owner Q3): walk-forward OOS net Sharpe
≥ 0.8; Deflated Sharpe probability ≥ 0.95 (trials = every ledger row of this prereg, both underlyings, plus the
library-wide total shown, Q1); PBO ≤ 0.2; profitable at 2× costs; ±20 % parameter moves change Sharpe < 30 %;
positive in ≥ 2 of 3 sub-periods; max drawdown ≤ ⅔ of the 20 % F&O sleeve stop (≤ 13.3 % of ₹2.5 L); stress replay
without breaching the sleeve stop; ≥ 80 trades at the selected point; net positive from 2024-10-01 (SEBI's F&O
regime); data coverage ≥ 95 % for every grid point run (a point below is refused, not run, and is not a trial).
Then §6.3: one hold-out run per passing underlying, pass = Sharpe > 0 and drawdown within §6.2.

## Gate spec

```gate-spec
{
  "strategy": "opt-weekly-credit",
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
    "entry_dte": 3,
    "risk_pct": 3.6,
    "skip_events": true
  },
  "grid": {
    "structure": [
      "condor",
      "put_spread"
    ],
    "short_delta": [
      0.15,
      0.2,
      0.25
    ],
    "wing_steps": [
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
Any §6.2 fail on both underlyings; coverage refusing every point (not testable); a hold-out fail.

## Interpretations and open decisions for the review
- 'Loss = 2 × credit' is measured on contract bar closes; the exit fills at the next bar's open, so a fast move overshoots it (a golden-test week overshot to ~2.4 × credit).
- An event on the entry day itself does not block the entry (only events after today, up to expiry).
- BANKNIFTY after Nov 2024 has only monthly expiries: '3 sessions before the nearest expiry' then means monthly entries (~12 a year instead of ~50).

## Outcome: set aside, not testable on this data (owner, 2026-12-11)
Full coverage reports (`data/reports/fno-coverage-{NIFTY,BANKNIFTY}-2026-12-11.json`, back-fill 2021-12-01 → 2026-12-10)
put every grid point below the 95 % bar: NIFTY 3.9–66.4 % covered (best `put_spread short_delta=0.25 wing_steps=2`),
BANKNIFTY 0–39.2 %. Almost every miss is a leg leaving Dhan's ATM ± 10 window between entry and exit; Dhan serves no
wider history, so more fetching cannot raise it. The gate would refuse all 36 points, so **no run, no trials**. The owner
set L07 aside (not redesigned: a version near enough to ATM to be priceable is a different strategy). Revisit only with
a full historical option chain from another source.
