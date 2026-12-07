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

