# stk-vwap-rev: stk-vwap-rev — requirements §6.2

- Universe `nifty50-pit` (62 members over the window, 4 without bars), 2021-12-01..2025-11-30, capital ₹300000 (Settings equity sleeve), benchmark NIFTY, slippage 5.0 bps
- Hold-out from 2025-12-01: not read. Grid `{"z_entry": [1.5, 2, 2.5], "z_stop": [1, 1.5, 2]}`; fixed params `{"window": 20, "max_open": 5, "risk_pct": 1.0}`
- Run from the prereg's gate-spec (hash `179149460fe6`)
- Max drawdown limit 10 % (⅔ of the 15 % sleeve stop unless given)
- Walk-forward: rolling, 5 folds, train ratio 0.7, purge 75 bars
- Trials: 9 = 9 grid points + 0 earlier ledger trials of this prereg + 0 signal-stage trials
## Verdict (requirements §6.2): FAIL

Selected parameters (mode of the walk-forward choices): `{'z_entry': 2.5, 'z_stop': 2}`; trials counted: 9

| # | check | value | threshold | result | note |
|---|---|---|---|---|---|
| 1 | OOS net Sharpe (walk-forward, stitched) | -7.087 | ≥ 0.8 | **FAIL** | 5 folds |
| 2 | Deflated Sharpe probability (best grid point) | 0 | ≥ 0.95 | **FAIL** | 9 trials |
| 3 | PBO (CSCV over the grid) | 0 | ≤ 0.2 | pass | 16 blocks |
| 4 | Total return at 2× costs (selected) | -99.9 | > 0 % | **FAIL** |  |
| 5 | Parameter plateau: worst Sharpe change of a one-step neighbour | 0.07394 | < 30% | pass | selected Sharpe -7.687 |
| 6 | Positive sub-periods (3 equal parts) | 0 | ≥ 2 | **FAIL** | -99.7%, -49.1%, -12.4% |
| 7 | Max drawdown % of capital (full window / OOS) | 99.97 | ≤ 10 % | **FAIL** | full 99.9 %, OOS 100.0 % |
| 8 | Independent position-periods (selected) | 9453 | ≥ 200 | pass | 21-day periods |
| 9 | Stress replay (QS-RISK-06) | 99.88 | no scenario DD > 15 % | **FAIL** | 9 scenarios; A scenario breached the sleeve stop. |

## Walk-forward folds

| fold | train | test | chosen | IS Sharpe | OOS Sharpe |
|---|---|---|---|---|---|
| 1 | 2021-12-03 → 2024-09-16 | 2024-09-17 → 2024-12-13 | `{'z_entry': 2.5, 'z_stop': 2}` | -7.193 | -6.219 |
| 2 | 2022-02-23 → 2024-12-12 | 2024-12-13 → 2025-03-10 | `{'z_entry': 2.5, 'z_stop': 2}` | -7.11 | -6.226 |
| 3 | 2022-05-23 → 2025-03-07 | 2025-03-10 → 2025-06-09 | `{'z_entry': 2.5, 'z_stop': 2}` | -7.787 | -6.455 |
| 4 | 2022-08-16 → 2025-06-06 | 2025-06-09 → 2025-09-02 | `{'z_entry': 2.5, 'z_stop': 2}` | -7.833 | -9.471 |
| 5 | 2022-11-15 → 2025-09-01 | 2025-09-02 → 2025-11-28 | `{'z_entry': 2.5, 'z_stop': 2}` | -7.752 | -9.105 |

## Grid (full research window)

| params | Sharpe | return % | max DD % | trades |
|---|---|---|---|---|
| `{'z_entry': 1.5, 'z_stop': 1}` | -10.19 | -99.88 | -99.88 | 9286 |
| `{'z_entry': 1.5, 'z_stop': 1.5}` | -9.237 | -99.88 | -99.88 | 9034 |
| `{'z_entry': 1.5, 'z_stop': 2}` | -8.481 | -99.88 | -99.88 | 8734 |
| `{'z_entry': 2, 'z_stop': 1}` | -9.689 | -99.88 | -99.88 | 8927 |
| `{'z_entry': 2, 'z_stop': 1.5}` | -8.712 | -99.88 | -99.88 | 8671 |
| `{'z_entry': 2, 'z_stop': 2}` | -7.93 | -99.88 | -99.89 | 8671 |
| `{'z_entry': 2.5, 'z_stop': 1}` | -8.992 | -99.88 | -99.88 | 8730 |
| `{'z_entry': 2.5, 'z_stop': 1.5}` | -8.255 | -99.88 | -99.88 | 8547 |
| `{'z_entry': 2.5, 'z_stop': 2}` | -7.687 | -99.88 | -99.88 | 8349 |

## Stress replay (QS-RISK-06)

Sleeve stop 15.0 % (drawdown from the equity peak, scenario day + 10 bars). A scenario breached the sleeve stop.

| kind | scenario | day | day return % | max DD % | result |
|---|---|---|---|---|---|
| named | Lok Sabha result day 2024 | 2024-06-04 | 0.00 | 99.86 | **BREACH** |
| named | Union Budget 2024 | 2024-07-23 | 0.00 | 99.87 | **BREACH** |
| gap | gap open -6.1 % | 2025-04-07 | 0.00 | 99.88 | **BREACH** |
| gap | gap open +5.3 % | 2022-02-07 | 0.00 | 75.15 | **BREACH** |
| gap | gap open +3.1 % | 2024-06-03 | 0.00 | 99.86 | **BREACH** |
| shock | gap −10 % | 2022-03-04 | -1.05 | 84.29 | **BREACH** |
| shock | gap −5 % | 2022-03-04 | -1.05 | 84.29 | **BREACH** |
| shock | gap +5 % | 2022-03-04 | -1.05 | 84.87 | **BREACH** |
| shock | gap +10 % | 2022-03-04 | -1.05 | 85.54 | **BREACH** |

Named days outside the research window (not replayed): Global financial crisis sell-off (2008-10-24), 2009 election result (upper circuit) (2009-05-18), China devaluation sell-off (2015-08-24), Brexit referendum result (2016-06-24), Demonetisation open (2016-11-09), Union Budget 2020 (2020-02-01), Covid crash (2020-03-12), Covid crash (worst day) (2020-03-23), Union Budget 2021 (2021-02-01)
