---
name: quant-research-protocol
description: Research discipline for this repo's quant system. Use before testing any trading hypothesis, signal or strategy idea; when writing a pre-registration; when running exploratory backtests or notebooks; or when recording results in the research ledger. Covers what must be written down before a test, how to count trials, hold-out rules and data hygiene for NSE/Dhan data.
---

# Quant research protocol (algo-dashboard)

The system's requirements are in `docs/project/quant-system-requirements.md` (§6 holds the pass/fail thresholds).
This skill is the working discipline that makes those thresholds mean something. For generic critique use the
global `strategy-critique` and `walk-forward-validation` skills; this file only adds this project's rules.

## The rule that matters most

**Decide what counts as success before looking at results.** Every test that is run counts, including the ones
that failed and the ones run "just to see". A backtest result without a pre-registration is exploration, and
exploration can never be promoted.

## Before any test: pre-registration

Create `docs/research/prereg/<id>.md` (create the folder if missing) and get the owner to read it **before** the first
backtest. Template:

```markdown
# <id>: <one-line hypothesis>
Date: <YYYY-MM-DD> · Sleeve: equity | fno · Author: <who>
## Hypothesis and economic reason
Who loses money to this edge, and why do they keep doing it? (behavioural / risk premium / structural)
## Evidence before testing
Papers or prior notes (link docs/research/...). India-specific evidence or "none".
## Signals and decision gates
Each signal: inputs, formula, horizon. Gates (max 3). Nothing else may be added later without a new entry.
## Parameters
Each parameter: default, the range that will be searched, and why that range.
## Data
Instruments/universe, date range, bar size. Research window, walk-forward setup, locked hold-out dates.
## Pass/fail
Copy the thresholds from requirements §6 that apply, or state stricter ones. No looser ones.
## What would make me drop this
```

## While testing: the research ledger

`algod signal-test` appends one row per run to `docs/research/ledger.md` itself
(`date | prereg | run | config | what changed | window | result | decision`; see the `signal-research` skill).
Strategy backtests and anything run by hand get a row with the same columns, appended by hand.

- The **number of trials** for Deflated Sharpe (`research/overfitting.py`) is the count of distinct configurations
  in the ledger for that prereg id (`ResearchLedger.trials`), not the count in the final optimiser run.
- Changing a signal formula, a gate, the universe or the date range is a new trial. Record it.
- Never delete a ledger row. A wrong row gets a correction row.

## Hold-out

- The last 12 months (or the dates in the prereg) are **locked**. No code, notebook or chart may read them until
  every §6.2 test has passed.
- One final run on the hold-out. A fail is final for that prereg. Starting again needs a new prereg with a new,
  later hold-out — recorded in the ledger.
- If hold-out data was seen by accident, say so in the ledger; the strategy then needs fresh out-of-sample time
  (paper trading) as its hold-out.

## Data hygiene specific to this repo

- **Point in time.** Use M11 point-in-time universes. Delisted names have no Dhan history: report how many
  members are missing and treat results as optimistic by that amount.
- **Prices are already adjusted** for splits/bonuses by Dhan; daily volume is raw (M11 handles it). Do not
  adjust prices again.
- **Dhan intraday** covers only the last 5 years and active instruments. Index futures intraday exists only for
  current contracts. Expired options: ATM±10 (weekly NIFTY), 1-min, from Dec 2021; some expiry days return no bars —
  check before trusting an expiry-day result.
- **Regime breaks** to split results by: SEBI F&O measures (Oct 2024 onwards: one weekly expiry, ₹15 L contract
  size), NIFTY expiry moving to Tuesday (Sep 2025), STT changes (Apr 2026), lot size 65.
- Timestamps are UTC in storage, IST in display; use `clock.py`, never `datetime.now()`. Money is Decimal.
- Signals use only data available at the decision time (close of the completed bar). If a signal uses the close,
  the order fills at the next bar at the earliest.

## Exploration vs confirmation

- Notebooks (`algo_dashboard.research.notebook`, `backend/notebooks/`) are for exploration on the research window only.
- Exploration may produce ideas; it never produces evidence. Anything worth keeping becomes a prereg, then a
  clean test.

## Repo rules that still apply

- Concrete signals and strategy logic only under `backend/src/algo_dashboard/strategies/`; generic research tools under
  `backend/src/algo_dashboard/research/` must not name a strategy (CLAUDE.md rule 3).
- Every order, even in research backtests, goes through `execution/risk.py`.
- Tests first for any new code; `make verify` before commit; commit only when the owner asks.

## Reporting results to the owner

Lead with the verdict against the prereg thresholds (pass / fail / inconclusive), then the trial count, the cost
sensitivity and the weakest sub-period. Say plainly when the answer is "no edge". Never present an in-sample
number without the out-of-sample one next to it.
