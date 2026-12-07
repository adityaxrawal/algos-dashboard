# Quant system requirements (multi-signal, two sleeves)

Written 2026-12-03. **Status: approved by the owner 2026-12-03** (decisions in §9). Nothing here is built yet;
milestones M17–M23 and their successors are in the [plan](plan.md).

This document adds a research-and-decision layer to the existing platform (M0–M16). It does **not** redesign
what exists. Every requirement says whether the platform already has it, has part of it, or needs it built.

Evidence behind the choices: [`../research/quant-strategies-nse.md`](../research/quant-strategies-nse.md)
(monthly/quarterly equity evidence, capital reality),
[`../research/short-horizon-quant-strategies-india-dhan.md`](../research/short-horizon-quant-strategies-india-dhan.md)
(short-horizon evidence, Dhan data verified live 2026-12-03),
[`../research/backtesting-index-fno.md`](../research/backtesting-index-fno.md) (how to backtest index F&O honestly).

---

## 1. Goal and what "success" means

**Goal.** Find, validate and run a small number of strategies that have a real, cost-surviving edge on NSE, using
many weak signals rather than one clever rule, with risk capped so that a wrong strategy costs little.

**Success is a process outcome first, a money outcome second:**

1. Every strategy that reaches live money passed the same pre-registered tests (§6) — no exceptions, no re-tests
   after seeing results without recording it.
2. Live results stay inside the range the backtest and paper phase predicted (§6.4). If they do not, the system
   detects it and reduces or stops the strategy.
3. A finding of "no edge" is an acceptable result and is recorded, not hidden.

**Not goals:** speed edges (HFT, market making, latency arbitrage), stock F&O, machine learning before simple
signals have been shown to work, fundamentals that need a paid vendor.

## 2. Scope

| | In scope | Out of scope |
|---|---|---|
| Instruments | NSE equity cash (CNC delivery; MIS intraday only if a signal needs it) · NIFTY index futures and options (BANKNIFTY monthly as a secondary candidate) | Stock futures/options (lot values too large for ₹5 L), currency, commodity, BSE-only names |
| Capital | ₹6 L live (₹5 L until 2026-12-08, when the F&O sleeve was raised); ₹10 L paper (owner-stated 2026-12-02) | Leverage beyond exchange margin |
| Data | Dhan Data API (₹499/month plan) · free NSE/BSE public archives (§9 D4) | Paid fundamentals, alternative data |
| Horizon | Equity: intraday, multi-day to a few weeks, and monthly — all three researched as candidates (§9 D3). Index F&O: intraday to one expiry cycle, overnight allowed for defined-risk positions | Long-term investing (> 3 months) |

## 3. Architecture (target)

```
            ┌───────────────── Research (offline) ─────────────────┐
 Data  ──►  │ Features ─► Signal tests (IC, decay, turnover, overlap)│ ──► accepted-signal register
 layer      └────────────────────────────────────────────────────────┘
   │
   ▼  (live and paper: same code path as backtest)
 Signals ──► Sleeve strategy ──────────────────────────► Sizing ─► risk.py ─► Execution ─► Monitoring
 (forecasts   1. combine forecasts (weights fixed ahead)          (existing)   (existing)   drift, decay,
  scaled to   2. decision gates: cost hurdle, regime,                                       sleeve DD stop
  ±1)            liquidity, risk budget  →  trade / no trade
              3. target positions
```

**Two sleeves, two pipelines:**

| | Equity cash sleeve | Index F&O sleeve |
|---|---|---|
| Signal type | Cross-sectional (rank stocks against each other) | Time-series on one index (trend, volatility, calendar) |
| Breadth | 100–500 stocks → many independent bets | 1–2 underlyings → few bets a month |
| Decision | Which 10–20 stocks, what weight | Trade or not, which structure (future / defined-risk spread / condor), size |
| Main danger | Cost and turnover | Tail loss (gaps, expiry day, VIX spikes) |
| Platform shape | One plugin with `min_symbols` > 1 over a point-in-time universe (M11) | One plugin on NIFTY with `ctx.contracts` (M12/M16) |

**Rule kept from CLAUDE.md:** concrete signals and sleeve logic live under `backend/src/algo_dashboard/strategies/`.
Generic research tooling (signal evaluation that accepts *any* series) lives under `backend/src/algo_dashboard/research/`
and never names a strategy. See decision D7.

## 4. Requirements by layer

State: ✅ exists · 🟡 partial · ❌ missing. "Gap" items marked *(re-verify)* came from the 2026-12-03 code review in
this conversation and must be confirmed against the code when the milestone starts.

### 4.1 Data (role: quant data engineer)

| ID | Requirement | State | Notes |
|---|---|---|---|
| QS-DATA-01 | Daily and 1-min OHLCV for equities and NIFTY from Dhan, cached | ✅ | M1; Dhan intraday = last 5 years, active instruments only |
| QS-DATA-02 | Point-in-time universe (no survivorship) | ✅ | M17: NIFTY 500 membership is point-in-time from 2011 (`changes.csv` reviewed 2026-12-04, 2 conflicts open: BALKRISIND, MUNJALSHOW). Prices: the 689 past members Dhan lacks are built from NSE bhavcopy, adjusted for detected splits/bonuses/demergers (`algod nse-prices`); every member has daily bars. Limits: 1:4/1:5 bonuses and rights issues are not detectable from NSE prices, so those past members' series keep a ≤ 25 % step on such ex-dates; see status.md item 7(f) |
| QS-DATA-03 | Corporate actions / adjusted prices | ✅ | Dhan prices adjusted; volume fixed in M11; dividend adjustment untested |
| QS-DATA-04 | Expired NIFTY options 1-min with IV/OI/spot (ATM±10, weekly, Dec 2021→) | ✅ | M12 `/charts/rollingoption`. M19: checked on real data — 262 NIFTY expiries (expiry day + day before, ATM±2, 1-min) cached; no missing series, every expiry-day series is the expiring contract; post-15:29 bars dropped (owner decision). Expiry rules and lot sizes verified against NSE (`fo-reference-check`) |
| QS-DATA-05 | India VIX daily history | ✅ | M17: `fetch-history` IDX_I id 21 into the bar store (round-trip test); fetch command in the runbook |
| QS-DATA-06 | NSE public archives: daily bhavcopy with **delivery %**, index constituent changes, F&O ban list, participant-wise OI, holiday calendar before 2024 | ✅ | M17: `data/nse_archives.py`, `data/constituents.py`; raw kept with SHA-256, `available_at` per row; holidays derived from the bhavcopy archive |
| QS-DATA-07 | Official NIFTY closing index value for expiry settlement | ✅ | M17: NSE official close stored (`index_close`); `index-close-check` against real Dhan bars 2012-06→2026-12: NIFTY and BANKNIFTY 0 mismatches at 0.5 % (3,564 days). NSE has no index-close file for 12 trading days 2013–2016 (Dhan has them) |
| QS-DATA-08 | Signal store: computed signal values per (date, symbol, signal id, version), point-in-time | ✅ | M17: `data/signal_store.py`, registry v17 | Needed so signals are computed once, versioned and re-used by research and strategies |
| QS-DATA-09 | Data-quality report per dataset (gaps, stale bars, duplicates, outliers) | ✅ | M1 for bars; M17 `nse-report` per NSE dataset (status counts, days not attempted, duplicates, sanity violations) |

### 4.2 Signal research (role: quant researcher)

| ID | Requirement | State | Notes |
|---|---|---|---|
| QS-SIG-01 | Signal contract: a signal maps point-in-time data → a forecast per symbol per date, scaled to roughly ±1 (or a rank), with a declared horizon | ✅ | Lookahead-tested the same way plugins are — done (M18): `research/signals.py`; every registered signal contract-tested |
| QS-SIG-02 | Signal evaluation report: rank IC by period, IC t-stat, IC decay over horizons 1–20 days, quantile return spread, turnover, coverage, sector/size exposure | ✅ | Alphalens-style; generic code in `research/` — done (M18): `research/signal_eval.py` `evaluate` |
| QS-SIG-03 | Overlap: correlation of a new signal with all accepted signals | ✅ | > 0.7 → merge or reject — done (M18): `overlap`; checked by `run_signal_test` |
| QS-SIG-04 | Cost-aware evaluation: quantile spread net of the cost model for the implied turnover | ✅ | Uses `backtest/costs.py` — done (M18): `round_trip_cost` from `CostModel` |
| QS-SIG-05 | Research ledger: every hypothesis and every test run recorded (date, data window, parameters tried, result), including failures | ✅ | Feeds the multiple-testing correction (number of trials for Deflated Sharpe) — done (M18): `research/ledger.py` → `docs/research/ledger.md` |
| QS-SIG-06 | Accepted-signal register with version, rationale, evidence link, acceptance date | ✅ | A markdown table is enough to start — done (M18): `research/register.py` → `docs/research/signals.md` |
| QS-SIG-07 | Locked hold-out window that research code cannot read until the final test | ✅ | M9 has hold-out; make it enforced for signal research too — done (M18): `research/holdout.py`; enforced in `run_signal_test` |

### 4.3 Sleeve strategies (roles: portfolio construction quant, options quant)

| ID | Requirement | State | Notes |
|---|---|---|---|
| QS-STR-01 | Forecast combination: fixed weights decided before testing (equal, or shrunk IC-weighted), capped forecast | ❌ | Shared helper under `strategies/` |
| QS-STR-02 | Decision gates (max 3 per sleeve, pre-registered): cost hurdle (expected edge > k × round-trip cost), regime filter, liquidity | ❌ | Each gate counts as a tested parameter |
| QS-STR-03 | Equity portfolio construction: top-N by combined forecast, equal risk (inverse volatility), per-name cap, sector cap, turnover limit, minimum position ₹25k (DP charge) | 🟡 | M8 sizing and M13 concentration cap exist; ranking-to-weights helper missing |
| QS-STR-04 | Rebalance scheduling (e.g. weekly) with no-trade band to cut turnover | ❌ | |
| QS-STR-05 | F&O structure selection from signals (no trade / future / defined-risk spread / condor), strikes by delta or offset | 🟡 | M12 leg resolver (ATM/offset/delta); M19: `delta` on `ctx.contracts` quotes + `by_delta`. Structure selection itself is M22 |
| QS-STR-06 | Atomic multi-leg entry: hedge leg first, all-or-none handling, unwind on partial fill | ✅ | M19: backtest all-or-none queue, BUY legs first, one-bar fill, unwind; paper/live pre-check every leg (live: Dhan multi-order margin), BUY first, cancel-and-unwind with alerts (fake Dhan + paper tested) |
| QS-STR-07 | Index expiry settled at intrinsic value against the official close, with exercise STT (0.15 % of intrinsic) | ✅ | M19: intrinsic against NSE's official close (fallbacks counted), exercise STT on long ITM; golden test on the 27 Jun 2024 expiry |
| QS-STR-08 | Option spread charged in ticks (bid-ask), not a % of premium | 🟡 | M19: `option_spread_ticks` (default 2, half paid per fill), UI + Settings. Default not yet measured: `algod option-spreads` on a trading day |
| QS-STR-09 | Margin for hedged spreads reflects the hedge benefit | ✅ | M19 backtest: covered units tie up the strike gap (hedge entered first); selling the hedge re-margins the short. Live: Dhan margin calculator |
| QS-STR-10 | Event calendar blocks (budget, RBI policy, elections, results season) usable as a gate | 🟡 | `data/events.py` exists; confirm content |

### 4.4 Risk (role: quant risk analyst)

| ID | Requirement | State | Notes |
|---|---|---|---|
| QS-RISK-01 | Every order through `execution/risk.py` | ✅ | Non-negotiable |
| QS-RISK-02 | Per-deployment budget, global cap, concentration cap, correlation, net beta | ✅ | M13 |
| QS-RISK-03 | **Drawdown circuit breaker**: per sleeve and for the whole account, from equity peak; pauses new entries, alerts, needs typed release | ✅ | M21: `services/drawdown_breaker.py`, live deployments only (owner decision 2026-12-08) |
| QS-RISK-04 | Daily loss limit and max open positions | ✅ | Global limits (`max_daily_loss`, `max_open_positions`) |
| QS-RISK-05 | F&O per-trade max loss (defined by wing width × lot) checked before entry | ✅ | M21: `RiskManager.approve_group` + `execution/payoff.py`; risk field `max_loss_per_structure_inr`, backtest and paper/live |
| QS-RISK-06 | Stress test report per strategy: replay of named days (Mar 2020 crash, Jun 2024 election day, budget days, largest gap opens) and a ±5 % / ±10 % gap shock | ✅ | M21: `research/stress.py`, §6.2 check 9 in `algod strategy-test`; a named day needs data that covers it | |
| QS-RISK-07 | Expected shortfall (95 %) per sleeve from backtest and from paper/live | ✅ | M21: backtest analytics and drift (paper/live) |
| QS-RISK-08 | Kill switch L1–L3 | ✅ | M6 |

### 4.5 Execution (role: execution quant, light)

| ID | Requirement | State | Notes |
|---|---|---|---|
| QS-EXE-01 | Cost model verified for equity; F&O charges reconciled against a real contract note | 🟡 | status.md open item 3 |
| QS-EXE-02 | Limit-order entry with timeout and fallback | 🟡 | M14 partial fills/cancel exist; policy per sleeve to define |
| QS-EXE-03 | Slippage measured per fill in paper/live and compared with the model | ✅ | M10 drift report |
| QS-EXE-04 | Order rate far below SEBI's 10 orders/s retail-algo threshold; `algoId` set as Dhan requires | 🟡 | Rate limiter exists; confirm `algoId` and static IP with Dhan before live |

### 4.6 Validation and promotion (role: model validator)

| ID | Requirement | State | Notes |
|---|---|---|---|
| QS-VAL-01 | Walk-forward with purge/embargo, Deflated Sharpe, PBO, plateau score, Monte Carlo | ✅ | M9 |
| QS-VAL-02 | Pre-registration file per strategy: hypothesis, rationale, signals, gates, parameters and ranges, pass/fail thresholds (§6), hold-out dates — committed **before** the first backtest | ❌ | Template in the `quant-research-protocol` skill |
| QS-VAL-03 | Cost stress: results at 1×, 1.5× and 2× costs | 🟡 | Costs editable; make it a standard report |
| QS-VAL-04 | Sub-period and regime breakdown, including post-Oct-2024 F&O regime | ✅ | M10 regime breakdown |
| QS-VAL-05 | Promotion gate: ≥ 20 paper sessions + approved review | ✅ | M7 |
| QS-VAL-06 | Independent review: a fresh session (no build context) reviews each strategy with the `backtest-review` / `strategy-critique` skills before promotion | ❌ | Process, not code |

### 4.7 Monitoring and live oversight (roles: quant trader, research ops)

| ID | Requirement | State | Notes |
|---|---|---|---|
| QS-MON-01 | Backtest-vs-paper-vs-live drift | ✅ | M10 |
| QS-MON-02 | Edge-decay monitor: rolling live Sharpe / hit rate vs the Monte Carlo band from the backtest; below the 5th percentile → alert and halve size | ❌ | |
| QS-MON-03 | Reproducibility: code + data + config hash per run | ✅ | M4 |
| QS-MON-04 | Daily/weekly report includes sleeve P&L, drawdown, exposure, signal health | 🟡 | M15 reports; add sleeve and signal sections |
| QS-MON-05 | Trading journal of manual interventions (pauses, overrides) with reason | 🟡 | Audit log exists; add reason prompt |

## 5. Capital and risk budget (approved 2026-12-03, §9 D1/D2; F&O sleeve raised to ₹2.5 L 2026-12-08)

| Item | Value | Why |
|---|---|---|
| Equity cash sleeve | ₹3,00,000 (50 %) | 12–15 names at ₹20–25k each fits the ₹50k live per-order cap and the ₹25k minimum (DP charge) |
| Index F&O sleeve | ₹2,50,000 (≈ 42 %) | Margin for 1–2 defined-risk NIFTY positions plus buffer, or one NIFTY futures lot (~₹1.9 L, plan L08). Was ₹1,50,000 until 2026-12-08 |
| Cash buffer | ₹50,000 (≈ 8 %) | Margin spikes, MTM |
| Account drawdown stop | 15 % from peak (₹90,000) | Inside the owner-stated 10–20 % band |
| Equity sleeve drawdown stop | 15 % of sleeve (₹45,000) | |
| F&O sleeve drawdown stop | 20 % of sleeve (₹50,000) | |
| F&O max loss per position | 1.5 % of account (₹9,000) | One bad expiry cannot break the sleeve |
| Daily loss limit | 2 % of account (₹12,000) | |
| Live scale-up | Minimum size for ≥ 3 months live; then step up only if live results are inside the backtest band (QS-MON-02) | |

## 6. Pre-registered pass/fail criteria (approved 2026-12-03, §9 D6)

A strategy or signal is judged only against these. Changing a threshold after seeing results is recorded in the
research ledger and restarts the hold-out clock.

### 6.1 Signal acceptance

- Written economic rationale before testing.
- Mean rank IC > 0 at the declared horizon with **t-stat ≥ 3** in the research window (Harvey–Liu-style hurdle for many trials).
- Same sign IC in the walk-forward out-of-sample folds, in ≥ 60 % of folds.
- IC decay half-life ≥ the intended holding period.
- Net quantile spread positive after costs at the implied turnover.
- Correlation with every accepted signal < 0.7.

### 6.2 Strategy backtest acceptance

- Walk-forward out-of-sample, net of costs: Sharpe ≥ 0.8 (equity sleeve), ≥ 0.8 with skew disclosed (F&O sleeve).
- Deflated Sharpe probability ≥ 0.95 using the true number of trials from the ledger.
- PBO ≤ 0.2 when any parameter was searched.
- Still profitable at 2× costs.
- Parameter plateau: ±20 % parameter moves change Sharpe by < 30 %.
- Positive in ≥ 2 of 3 sub-periods; F&O sleeve positive after Oct 2024 (new SEBI regime).
- Backtest max drawdown ≤ ⅔ of the sleeve drawdown stop (headroom for live being worse).
- Enough independent bets: ≥ 200 position-periods (equity), ≥ 80 trades (F&O).
- Passes the stress replay (QS-RISK-06) without breaching the sleeve stop.

### 6.3 Final hold-out

- The last 12 months of data are locked until §6.2 passes. One run. Pass = Sharpe > 0 and drawdown within §6.2.
  A fail ends the strategy (or restarts research with a new hold-out — recorded).

### 6.4 Paper and live

- Paper: ≥ 20 qualifying sessions (existing gate); per-trade slippage ≤ 1.5× model; no unexplained drift.
- Live: minimum size; rolling results inside the Monte Carlo 5th–95th percentile band; below → halve, twice → stop.

## 7. Roles and skills

You are portfolio manager and trader (final decisions, risk limits, live oversight). The coding agent covers the
other roles. Each role is backed by a project skill in `.claude/skills/` holding **this project's** rules, file
locations and pitfalls, and pointing to generic global skills rather than repeating them.

| Project skill | Role(s) | Use when working on | Builds on global skills | Written |
|---|---|---|---|---|
| `quant-research-protocol` | Researcher, validator | Any hypothesis, signal or strategy research; pre-registration; the ledger | `strategy-critique`, `walk-forward-validation` | **now** |
| `quant-validation-gate` | Model validator | Judging a backtest, deciding pass/fail, promotion review | `backtest-review`, `walk-forward-validation`, `slippage-modeling` | **now** |
| `quant-data` | Data engineer | QS-DATA-*: Dhan history, NSE archives, signal store | `data-scrub`, `ohlcv-processing` | at M17 start |
| `signal-research` | Researcher | QS-SIG-*: signal contract, IC tooling, register | `feature-engineering`, `signal-classification` | at M18 start |
| `fno-sleeve` | Options quant | QS-STR-05..09, F&O engine fixes and the F&O strategy | `options-pricing`, `volatility-modeling` | at M19 start |
| `equity-sleeve` | Portfolio construction quant | QS-STR-01..04, the equity strategy | `position-sizing`, `portfolio-analytics`, `mean-reversion` | at M20 start |
| `portfolio-risk` | Risk analyst | QS-RISK-*: drawdown breaker, stress tests, ES | `risk-management`, `risk-report` | at M21 start |
| `live-oversight` | Trader | QS-MON-*: decay monitor, journal, scale-up decisions | `trade-journal`, `market-microstructure-traditional` | before first live strategy |

Skills that depend on code are written when their milestone starts and updated when it ends, so they never describe
code that does not exist.

## 8. Milestones (added to the roadmap 2026-12-03)

Order matters: research tooling before strategies; engine fixes before any F&O result is trusted.

| # | Milestone | Covers | Acceptance (sketch) |
|---|---|---|---|
| M17 | Data extension | QS-DATA-05..09 | Each NSE dataset ingested with point-in-time dates and a quality report; signal store with versioning; tests per dataset |
| M18 | Signal research workflow | QS-SIG-01..07 | Signal contract + lookahead test; evaluation report on a known toy signal reproduces hand-computed IC; ledger and register in place |
| M19 | F&O engine correctness | QS-STR-06..09, QS-DATA-04/07 | Settlement at official close with exercise STT; tick spread; delta in `ctx`; atomic multi-leg; golden tests on a known expiry |
| M20 | Equity sleeve research → first strategy | QS-STR-01..04 | 2–4 signals pass §6.1; one plugin passes §6.2–6.3; enters M7 paper |
| M21 | Portfolio risk | QS-RISK-03, 05..07 | Drawdown breaker with negative tests; stress replay report; ES in analytics |
| M22 | F&O sleeve research → first strategy | QS-STR-05, 10 | One plugin passes §6.2–6.3 on the corrected engine; enters M7 paper |
| M23 | Monitoring | QS-MON-02, 04, 05 | Decay monitor with alerts; sleeve sections in reports |

M21 can run in parallel with M20 research but must be done before any strategy goes live.

## 9. Decisions

| # | Decision | Proposed default | Owner answer (2026-12-03) |
|---|---|---|---|
| D1 | Capital split equity / F&O / cash | 60 / 30 / 10 | Accepted; **changed 2026-12-08**: ₹3 L / ₹2.5 L / ₹0.5 L on ₹6 L (≈ 50 / 42 / 8) |
| D2 | Account and sleeve drawdown stops | 15 % account; 15 % equity sleeve; 20 % F&O sleeve | Accepted |
| D3 | Equity holding period | Multi-day to weeks primary; intraday only as a tested candidate | **Changed:** research all three — intraday, days to weeks, monthly — each pre-registered and judged by §6; no horizon is favoured in advance |
| D4 | Add free NSE/BSE public archives | Yes (bhavcopy + delivery, constituents, ban list, participant OI, holidays) | Accepted (all five) |
| D5 | Time before scaling live | ≥ 3 months at minimum size after the 20 paper sessions | Accepted |
| D6 | Pass/fail thresholds | As in §6 | Accepted |
| D7 | Where shared signal code lives | Generic evaluation in `research/`; concrete signals and sleeve helpers in `strategies/_shared/` | Accepted |
| D8 | Benchmark | Equity sleeve vs NIFTY 500 TRI and an equal-weight universe; F&O sleeve absolute return with drawdown | Accepted |
| D9 | Overnight F&O positions | Allowed for defined-risk only (evidence: premium is earned overnight) | Accepted |

## 10. Open questions

1. Does the Dhan NIFTY daily close match NSE's official closing value on expiry days? (QS-DATA-07)
2. ~~Why are expiry-day option bars missing for 2026-11-24?~~ **Answered (M17):** 2026-11-24 was an NSE holiday (the archive logs it `no_session`), so that expiry moved to the previous trading day. Checked in M19: 262 NIFTY expiries since Dec 2021 have no missing series on real sessions (`fno-expiry-check --dhan`). (QS-DATA-04)
3. Bias from missing delisted names: answered — 689 of 1,190 members since 2011 had no Dhan history; now built from NSE (QS-DATA-02)
4. Dhan `algoId` and static-IP requirements for this account under the SEBI retail-algo framework. (QS-EXE-04)
5. Tax treatment: delivery gains (capital gains) vs F&O (business income) — affects which sleeve is worth more after tax.
