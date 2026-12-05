# eq-sleeve: equity-sleeve — requirements §6.2

- Universe `nifty500-pit` (1139 members over the window, 1 without bars), 2011-03-01..2025-11-30, capital ₹300000, benchmark NIFTY, slippage 5.0 bps
- Hold-out from 2025-12-01: not read. Grid `{"n_names": [8, 10, 12], "buffer": [1.0, 1.5, 2.0], "regime_sma": [150, 200, 250]}`; fixed params `{}`
- Walk-forward: rolling, 5 folds, train ratio 0.7, purge 21 bars
- Trials: 32 = 27 grid points + 0 earlier ledger trials of this prereg + 5 signal-stage trials
## Verdict (requirements §6.2): FAIL

Selected parameters (mode of the walk-forward choices): `{'n_names': 12, 'buffer': 2.0, 'regime_sma': 250}`; trials counted: 32

| # | check | value | threshold | result | note |
|---|---|---|---|---|---|
| 1 | OOS net Sharpe (walk-forward, stitched) | 0.2667 | ≥ 0.8 | **FAIL** | 5 folds |
| 2 | Deflated Sharpe probability (best grid point) | 0.9586 | ≥ 0.95 | pass | 32 trials |
| 3 | PBO (CSCV over the grid) | 0.3936 | ≤ 0.2 | **FAIL** | 16 blocks |
| 4 | Total return at 2× costs (selected) | 553.5 | > 0 % | pass |  |
| 5 | Parameter plateau: worst Sharpe change of a one-step neighbour | 0.05713 | < 30% | pass | selected Sharpe 0.667 |
| 6 | Positive sub-periods (3 equal parts) | 3 | ≥ 2 | pass | +137.2%, +68.4%, +85.4% |
| 7 | Max drawdown % of capital (full window / OOS) | 21.82 | ≤ 10 % | **FAIL** | full 19.6 %, OOS 21.8 % |
| 8 | Independent position-periods (selected) | 2257 | ≥ 200 | pass | 21-day periods |
| 9 | Stress replay (QS-RISK-06) | — | no sleeve-stop breach | not testable yet | not built until M21 |

## Walk-forward folds

| fold | train | test | chosen | IS Sharpe | OOS Sharpe |
|---|---|---|---|---|---|
| 1 | 2011-03-01 → 2021-06-01 | 2021-06-30 → 2022-05-19 | `{'n_names': 12, 'buffer': 1.5, 'regime_sma': 250}` | 0.7374 | 0.0678 |
| 2 | 2011-12-20 → 2022-04-19 | 2022-05-19 → 2023-04-05 | `{'n_names': 12, 'buffer': 2.0, 'regime_sma': 250}` | 0.727 | -1.24 |
| 3 | 2012-10-31 → 2023-03-02 | 2023-04-05 → 2024-02-21 | `{'n_names': 12, 'buffer': 2.0, 'regime_sma': 250}` | 0.5822 | 2.689 |
| 4 | 2013-09-17 → 2024-01-20 | 2024-02-21 → 2025-01-09 | `{'n_names': 12, 'buffer': 2.0, 'regime_sma': 250}` | 0.5614 | 0.06613 |
| 5 | 2014-08-05 → 2024-12-10 | 2025-01-09 → 2025-11-27 | `{'n_names': 12, 'buffer': 2.0, 'regime_sma': 250}` | 0.4154 | -0.3138 |

## Grid (full research window)

| params | Sharpe | return % | max DD % | trades |
|---|---|---|---|---|
| `{'n_names': 8, 'buffer': 1.0, 'regime_sma': 150}` | 0.314 | 294.5 | -26.41 | 551 |
| `{'n_names': 8, 'buffer': 1.0, 'regime_sma': 200}` | 0.3669 | 336.2 | -28.09 | 567 |
| `{'n_names': 8, 'buffer': 1.0, 'regime_sma': 250}` | 0.4451 | 407.2 | -25.02 | 583 |
| `{'n_names': 8, 'buffer': 1.5, 'regime_sma': 150}` | 0.4022 | 358.5 | -24.21 | 474 |
| `{'n_names': 8, 'buffer': 1.5, 'regime_sma': 200}` | 0.4378 | 391.7 | -22.98 | 483 |
| `{'n_names': 8, 'buffer': 1.5, 'regime_sma': 250}` | 0.5364 | 494.1 | -21.77 | 489 |
| `{'n_names': 8, 'buffer': 2.0, 'regime_sma': 150}` | 0.4514 | 400.3 | -24.33 | 433 |
| `{'n_names': 8, 'buffer': 2.0, 'regime_sma': 200}` | 0.5046 | 455.3 | -24.74 | 440 |
| `{'n_names': 8, 'buffer': 2.0, 'regime_sma': 250}` | 0.612 | 582.3 | -23.06 | 431 |
| `{'n_names': 10, 'buffer': 1.0, 'regime_sma': 150}` | 0.376 | 337.5 | -23.7 | 708 |
| `{'n_names': 10, 'buffer': 1.0, 'regime_sma': 200}` | 0.4566 | 407.3 | -23.01 | 730 |
| `{'n_names': 10, 'buffer': 1.0, 'regime_sma': 250}` | 0.4725 | 432.3 | -21.66 | 753 |
| `{'n_names': 10, 'buffer': 1.5, 'regime_sma': 150}` | 0.5278 | 462.6 | -24.21 | 608 |
| `{'n_names': 10, 'buffer': 1.5, 'regime_sma': 200}` | 0.6143 | 563 | -23.26 | 635 |
| `{'n_names': 10, 'buffer': 1.5, 'regime_sma': 250}` | 0.6392 | 610.6 | -22.84 | 626 |
| `{'n_names': 10, 'buffer': 2.0, 'regime_sma': 150}` | 0.4611 | 402.9 | -24.36 | 520 |
| `{'n_names': 10, 'buffer': 2.0, 'regime_sma': 200}` | 0.6002 | 547.1 | -22.45 | 536 |
| `{'n_names': 10, 'buffer': 2.0, 'regime_sma': 250}` | 0.629 | 595.1 | -21.7 | 537 |
| `{'n_names': 12, 'buffer': 1.0, 'regime_sma': 150}` | 0.4607 | 399.3 | -24.24 | 806 |
| `{'n_names': 12, 'buffer': 1.0, 'regime_sma': 200}` | 0.5185 | 457.4 | -23.83 | 836 |
| `{'n_names': 12, 'buffer': 1.0, 'regime_sma': 250}` | 0.5601 | 516.7 | -21.4 | 847 |
| `{'n_names': 12, 'buffer': 1.5, 'regime_sma': 150}` | 0.5175 | 448.6 | -24.48 | 709 |
| `{'n_names': 12, 'buffer': 1.5, 'regime_sma': 200}` | 0.6016 | 542 | -23.28 | 721 |
| `{'n_names': 12, 'buffer': 1.5, 'regime_sma': 250}` | 0.6548 | 626.2 | -18.98 | 716 |
| `{'n_names': 12, 'buffer': 2.0, 'regime_sma': 150}` | 0.5924 | 521.4 | -25.07 | 598 |
| `{'n_names': 12, 'buffer': 2.0, 'regime_sma': 200}` | 0.6349 | 579.3 | -23.53 | 617 |
| `{'n_names': 12, 'buffer': 2.0, 'regime_sma': 250}` | 0.6671 | 640.7 | -19.63 | 609 |
