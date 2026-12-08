# Pre-registrations

One file per hypothesis, written and committed **before** its first test (requirements §6, QS-VAL-02; template
in the `quant-research-protocol` skill). A prereg is never edited after its first ledger row: a change is a new
prereg or a ledger row saying what changed and why.

## M20 equity sleeve (approved by the owner 2026-12-05)

Common to every M20 prereg unless the file says otherwise:

| Item | Value |
|---|---|
| Universe | `nifty500-pit` (point-in-time NIFTY 500, 2011-03-01 →; past members' prices built from NSE bhavcopy) |
| Data | Daily bars (Dhan, repaired against NSE), adjusted for splits/bonuses, not dividends |
| Research window | 2011-03-01 → 2025-11-30 (first forecasts later, after each signal's warm-up) |
| Hold-out (locked) | **2025-12-01 →** end of data. Not read by any research run (`--holdout-start 2025-12-01`) |
| Signal run | `algod signal-test <id> --prereg <prereg> --universe nifty500-pit --from 2011-03-01 --to 2025-11-30 --holdout-start 2025-12-01` |
| Signal pass/fail | Requirements §6.1 as coded in `research/signal_eval.py`: mean rank IC > 0, t ≥ 3 (non-overlapping periods), same sign in ≥ 60 % of 5 folds, IC half-life ≥ horizon, net quantile spread > 0, correlation < 0.7 with every accepted signal |
| Parameter search at signal stage | **None.** Each signal is tested once at its stated defaults. Any re-run with a change is a new trial (ledger) |

| Prereg | Horizon (D3) | Signal | Status |
|---|---|---|---|
| [eq-mom-12-1](eq-mom-12-1.md) | monthly | 12-month return skipping the last month | approved 2026-12-05 · **pass**, accepted |
| [eq-lowvol](eq-lowvol.md) | monthly | low 1-year volatility | approved 2026-12-05 · **pass**, accepted |
| [eq-52wh](eq-52wh.md) | monthly | closeness to the 52-week high | approved 2026-12-05 · **pass**, accepted |
| [eq-rev-5d](eq-rev-5d.md) | multi-day | 5-day reversal in liquid names | approved 2026-12-05 · fail (net spread, half-life) · code removed 2026-12-05 (last in `351639a`) |
| [eq-intraday-mom](eq-intraday-mom.md) | intraday | persistence of the intraday (open→close) return | approved 2026-12-05 · fail (net spread after a full MIS round trip) · code removed 2026-12-05 (last in `351639a`) |
| [eq-sleeve](eq-sleeve.md) | per accepted signals | the sleeve strategy built on accepted signals | approved 2026-12-05 · **FAIL** §6.2 (OOS Sharpe 0.27, PBO 0.39, max DD 21.8 %) — closed |

## M28 strategy library (approved by the owner 2026-12-08, R1–R8 as recommended)

Plan §6 L01–L10. All ten carry a `gate-spec` and are bound in `registry.json` (approval commit); gates run once the data is in.
Each plugin has a hand-checked golden run on a short synthetic fixture and passes the plugin contract test;
`backend/tests/test_library_preregs.py` checks that every grid point of every spec constructs its plugin.

| Prereg | Id | Sleeve | Grid points | Status |
|---|---|---|---|---|
| [idx-orb](idx-orb.md) | L01 | F&O, NIFTY + BANKNIFTY (one gate run each) | 9 × 2 | approved 2026-12-08 |
| [idx-pdhl](idx-pdhl.md) | L02 | F&O, NIFTY + BANKNIFTY | 9 × 2 | approved 2026-12-08 |
| [idx-supertrend](idx-supertrend.md) | L03 | F&O, NIFTY + BANKNIFTY | 9 × 2 | approved 2026-12-08 |
| [idx-bb-rsi](idx-bb-rsi.md) | L04 | F&O, NIFTY + BANKNIFTY | 6 × 2 | approved 2026-12-08 |
| [idx-gap](idx-gap.md) | L05 | F&O, NIFTY + BANKNIFTY | 12 × 2 | approved 2026-12-08 |
| [opt-straddle](opt-straddle.md) | L06 | F&O, NIFTY + BANKNIFTY | 9 × 2 | approved 2026-12-08 |
| [opt-weekly-credit](opt-weekly-credit.md) | L07 | F&O, NIFTY + BANKNIFTY | 18 × 2 | approved 2026-12-08 |
| [fut-trend](fut-trend.md) | L08 | F&O, NIFTY futures (bhavcopy, 2011 →) | 9 | approved 2026-12-08 |
| [stk-orb](stk-orb.md) | L09 | equity, `nifty500-pit`, MIS | 9 | approved 2026-12-08 |
| [stk-vwap-rev](stk-vwap-rev.md) | L10 | equity, `nifty50-pit`, MIS | 9 | approved 2026-12-08 |

Total 171 grid points (plan §6). A spec over two underlyings runs once per underlying:
`algod strategy-test --prereg <id> --underlying NIFTY` (then `BANKNIFTY`); `per_underlying` may override
`fixed_params` and `min_trades` (L06 uses it for `skip_monthly_expiry_day`).

**Decisions taken at the review** (2026-12-08: every recommendation accepted; each prereg's last section has the detail):

| # | Decision | Recommended (in the drafts) | Alternative |
|---|---|---|---|
| R1 | F&O risk per trade, L01–L07 | `risk_pct` 3.6 = ₹9,000, the per-position F&O max loss (1.5 % of ₹6 L) and QS-RISK-05 cap | 1 % (₹2,500): L06/L07 then never size to one lot; L01–L05 skip most signals |
| R2 | L05 tiny first bar | `min_stop_atr` 0.5 (stop ≥ 0.5 × ATR(14) of 5-min bars) | 0 = plan §6 as written (a 2-point bar sizes beyond the cash) |
| R3 | L06 NIFTY monthly expiry day | traded (every NIFTY expiry day, 0-DTE) | skipped like BANKNIFTY's |
| R4 | L07 event calendar | add FOMC dates 2021-12 → 2023 before the run — **done** (17 decision dates, Fed historical calendars) | run as is, noted |
| R5 | L08 risk | accept that one futures lot at a 2–4 × ATR stop risks far more than ₹9,000 (it is alone in the sleeve) | drop L08 |
| R6 | Rule readings | L03 no reversal on the exit flip; L09 last entry 13:30; L10 1 % risk, one trade per stock per day | as the owner says |
| R7 | Coverage probes for L01–L05 | none (a 1-ITM leg rarely leaves ATM ± 10 within a day; the check reads "no probe") | add probes first |
| R8 | Golden fixtures | synthetic, hand-checkable data (plan step d said a short real-data fixture) | add a real-data smoke fixture after approval |



## Binding a strategy to its prereg (`registry.json`)

When a **strategy** prereg is approved, add it to `registry.json` in this folder, in the same commit as the prereg:

```json
{"default_holdout_start": "2025-12-01",
 "strategies": {"<strategy_id>": {"prereg": "<prereg id>", "holdout_start": "2025-12-01"}}}
```

The dashboard/API read it: a run of that strategy that reaches `holdout_start` is refused (`HOLDOUT_LOCKED`) until the ledger holds a
`§6.2 gate` row with decision `pass` (written by `algod strategy-test`), and every dashboard run is appended to the ledger as a trial
(`run=ui`). A failed gate or a `final` row closes the hold-out for good. Signal preregs are not bound (they are not strategies).
`equity-sleeve` → `eq-sleeve` is registered; each library strategy (plan §6, L01–L10) is added when its prereg is approved (M28).


## The `gate-spec` block (M27.5): what the §6.2 gate runs

Every **strategy** prereg written from M27 on carries exactly one fenced block tagged `gate-spec` holding a JSON object.
`algod strategy-test --prereg <id>` then needs no other run flags, and refuses any flag the spec owns (strategy, universe,
dates, grid, fixed params, benchmark, slippage, folds, train ratio, purge, min bets, bet days): a change is a new prereg
or a ledger row, not a different command line. Parsed and validated by `research/gate_spec.py`; an invalid spec is
refused with the field's name. The prereg's hash (spec JSON, canonicalised, plus the prose) is stored in every ledger row
of the run (`prereg_hash`) and in the report. Old prose-only preregs (M20) still run from flags.

| Field | Meaning |
|---|---|
| `strategy`, `version` | plugin id and the plugin version the prereg was written for |
| `sleeve` | `equity` or `fno` |
| `universe` | equity only: point-in-time universe name |
| `fno`, `signal_symbol` | F&O only: the backtest `fno` block (underlyings, expiry kind, offsets, interval, …) and the index whose bars drive the signal and the timeline |
| `timeframe` | `daily` or the intraday interval, e.g. `5m` |
| `from`, `to`, `holdout_start` | research window; `to` must be before the locked hold-out |
| `fixed_params`, `grid` | parameters not searched; parameter → list of values searched (no key in both) |
| `folds`, `train_ratio`, `purge_bars` | walk-forward |
| `min_bets` (equity) / `min_trades` (F&O) | minimum sample for the gate |
| `bet_days` | trading days per position-period (default 21) |
| `capital_source` | `sleeve`: capital = the sleeve's share of live capital in Settings |
| `benchmark`, `slippage_bps` | optional; default none / 5 |

````markdown
```gate-spec
{
  "strategy": "<plugin id>", "version": "1.0.0", "sleeve": "fno",
  "fno": {"underlyings": [{"symbol": "NIFTY", "security_id": "13"}], "expiry_kind": "weekly", "offsets": 10, "interval": 5},
  "signal_symbol": "NIFTY", "timeframe": "5m",
  "from": "2021-12-01", "to": "2025-11-30", "holdout_start": "2025-12-01",
  "fixed_params": {}, "grid": {"or_minutes": [15, 30]},
  "folds": 5, "train_ratio": 0.7, "purge_bars": 75, "min_trades": 80, "capital_source": "sleeve"
}
```
````
