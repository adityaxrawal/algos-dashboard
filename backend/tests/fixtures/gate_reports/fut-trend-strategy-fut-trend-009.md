# fut-trend: fut-trend — requirements §6.2

- F&O sleeve: NIFTY weekly options, ATM±3, 5-min contracts; signal and timeline from NIFTY daily, 2011-03-01..2025-11-30, capital ₹250000 (Settings fno sleeve), benchmark NIFTY, slippage 5.0 bps
- Hold-out from 2025-12-01: not read. Grid `{"ema_n": [50, 100, 200], "atr_mult": [2, 3, 4]}`; fixed params `{"atr_n": 20, "roll_days": 3, "lots": 1}`
- Run from the prereg's gate-spec (hash `f2cb667e4c2c`)
- Max drawdown limit 13.3333 % (⅔ of the 20 % sleeve stop unless given)
- Walk-forward: rolling, 5 folds, train ratio 0.7, purge 21 bars
- Trials: 9 = 9 grid points + 0 earlier ledger trials of this prereg + 0 signal-stage trials
## Verdict (requirements §6.2): FAIL

Selected parameters (mode of the walk-forward choices): `{'ema_n': 50, 'atr_mult': 2}`; trials counted: 9

| # | check | value | threshold | result | note |
|---|---|---|---|---|---|
| 1 | OOS net Sharpe (walk-forward, stitched) | 0.4699 | ≥ 0.8 | **FAIL** | 5 folds |
| 2 | Deflated Sharpe probability (best grid point) | 0.8109 | ≥ 0.95 | **FAIL** | 9 trials |
| 3 | PBO (CSCV over the grid) | 0.7487 | ≤ 0.2 | **FAIL** | 16 blocks |
| 4 | Total return at 2× costs (selected) | -77.92 | > 0 % | **FAIL** |  |
| 5 | Parameter plateau: worst Sharpe change of a one-step neighbour | 0.6555 | < 30% | **FAIL** | selected Sharpe 0.146 |
| 6 | Positive sub-periods (3 equal parts) | 3 | ≥ 2 | pass | +2.7%, +161.2%, +1.8% |
| 7 | Max drawdown % of capital (full window / OOS) | 55.28 | ≤ 13.3333 % | **FAIL** | full 48.1 %, OOS 55.3 % |
| 8 | Stress replay (QS-RISK-06) | 30.93 | no scenario DD > 20 % | **FAIL** | 16 scenarios; A scenario breached the sleeve stop. |
| 9 | Trades (selected, full window) | 361 | ≥ 80 | pass |  |
| 10 | Net return after the F&O regime change (2024-10-01) | -3.192 | > 0 % | **FAIL** | 2024-10-01 → 2025-11-28 |
| 11 | Data coverage of the grid's option legs (pre-check) | — | ≥ 95 % per grid point | pass | no coverage probe for fut-trend: legs are priced only while inside the fetched window; a missing strike is a skipped trade (see the run's skip reasons) |

## Walk-forward folds

| fold | train | test | chosen | IS Sharpe | OOS Sharpe |
|---|---|---|---|---|---|
| 1 | 2011-03-01 → 2021-06-01 | 2021-06-30 → 2022-05-19 | `{'ema_n': 200, 'atr_mult': 3}` | 0.2903 | 1.076 |
| 2 | 2011-12-20 → 2022-04-19 | 2022-05-19 → 2023-04-05 | `{'ema_n': 200, 'atr_mult': 3}` | 0.2836 | 0.276 |
| 3 | 2012-10-31 → 2023-03-02 | 2023-04-05 → 2024-02-21 | `{'ema_n': 50, 'atr_mult': 2}` | 0.237 | 1.675 |
| 4 | 2013-09-17 → 2024-01-20 | 2024-02-21 → 2025-01-09 | `{'ema_n': 50, 'atr_mult': 3}` | 0.3054 | -0.7593 |
| 5 | 2014-08-05 → 2024-12-10 | 2025-01-09 → 2025-11-27 | `{'ema_n': 50, 'atr_mult': 2}` | 0.2786 | 0.9151 |

## Grid (full research window)

| params | Sharpe | return % | max DD % | trades |
|---|---|---|---|---|
| `{'ema_n': 50, 'atr_mult': 2}` | 0.1455 | 173.1 | -48.07 | 361 |
| `{'ema_n': 50, 'atr_mult': 3}` | 0.1289 | 124.1 | -60.04 | 394 |
| `{'ema_n': 50, 'atr_mult': 4}` | 0.1208 | 41.55 | -74.19 | 405 |
| `{'ema_n': 100, 'atr_mult': 2}` | 0.05012 | 108.3 | -44.59 | 248 |
| `{'ema_n': 100, 'atr_mult': 3}` | 0.07568 | 115.6 | -48.69 | 278 |
| `{'ema_n': 100, 'atr_mult': 4}` | 0.02642 | 49.99 | -58.37 | 308 |
| `{'ema_n': 200, 'atr_mult': 2}` | 0.09757 | 108.7 | -64.26 | 154 |
| `{'ema_n': 200, 'atr_mult': 3}` | 0.2433 | 46.89 | -95.52 | 171 |
| `{'ema_n': 200, 'atr_mult': 4}` | 0.12 | 60.08 | -72.71 | 205 |

## Stress replay (QS-RISK-06)

Sleeve stop 20.0 % (drawdown from the equity peak, scenario day + 10 bars). A scenario breached the sleeve stop.

| kind | scenario | day | day return % | max DD % | result |
|---|---|---|---|---|---|
| named | China devaluation sell-off | 2015-08-24 | 5.65 | 22.88 | **BREACH** |
| named | Brexit referendum result | 2016-06-24 | 0.00 | 13.08 | ok |
| named | Demonetisation open | 2016-11-09 | 3.74 | 29.17 | **BREACH** |
| named | Union Budget 2020 | 2020-02-01 | 0.00 | 30.93 | **BREACH** |
| named | Covid crash | 2020-03-12 | 23.59 | 12.24 | ok |
| named | Covid crash (worst day) | 2020-03-23 | 20.53 | 16.20 | ok |
| named | Union Budget 2021 | 2021-02-01 | -6.49 | 11.02 | ok |
| named | Lok Sabha result day 2024 | 2024-06-04 | 0.00 | 14.52 | ok |
| named | Union Budget 2024 | 2024-07-23 | -0.14 | 11.58 | ok |
| gap | gap open -9.1 % | 2020-03-23 | 20.53 | 16.20 | ok |
| gap | gap open -5.6 % | 2016-11-09 | 3.74 | 29.17 | **BREACH** |
| gap | gap open -5.0 % | 2020-03-13 | -7.41 | 16.20 | ok |
| shock | gap −10 % | 2011-05-17 | 0.67 | 3.72 | ok |
| shock | gap −5 % | 2011-05-17 | 0.71 | 3.92 | ok |
| shock | gap +5 % | 2011-05-17 | 0.79 | 3.21 | ok |
| shock | gap +10 % | 2011-05-17 | 0.83 | 3.19 | ok |

Named days outside the research window (not replayed): Global financial crisis sell-off (2008-10-24), 2009 election result (upper circuit) (2009-05-18)
