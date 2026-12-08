# PLAN — strategy library → batch gate → funnel → live

Status: **approved by the owner 2026-12-08** (§10 answered), written 2026-12-08 on `dev`. M25 in progress (see its table).
This file replaces `roadmap.md` (milestones M0–M21, kept in §12) and `docs/research/plan-fno-credit-spread.md` (old M22,
now strategy L07 in §6). What is built and verified stays in [status](status.md). Pass/fail rules stay in
[quant system requirements](quant-system-requirements.md) §6, **unchanged**.

---

## 0. How to read this plan

| Section | What it holds |
|---|---|
| §1 | Goal and the rules every task follows |
| §2 | Decisions already made (with dates), so nothing is assumed |
| §3 | Where we start: what exists, what this plan adds |
| §4 | Architecture of the new pieces and how they scale to strategy #11, #50 |
| §5 | Milestones in order, with a dependency chart |
| §6 | The 10 strategies (draft rulebooks: you approve them as preregs in M28) |
| §7 | Milestones in detail: every task with **what / why / where / how / tests / done when** |
| §8 | Operations track (things that need a trading day, the real broker, or you) |
| §9 | Risks and stop rules |
| §10 | Questions for you, to answer when you approve this plan |
| §11 | How this plan is kept up to date |
| §12 | History: milestones M0–M21 (from the old roadmap) |

**Task ids.** `M<milestone>.<n>` (e.g. `M25.3`); operations tasks `OPS-<n>`. A commit message names its task id.

**Effort.** S ≤ ½ session · M ≈ 1 session · L ≈ 2+ sessions. "Elapsed" = waits on the calendar (fetch, trading days).

**Done** means: the named tests pass, `make verify` is green (and `make verify-all` before merge), the evidence is
written into [status](status.md), and this plan's row is marked done with the date.

---

## 1. Goal and rules

**Goal.** Many candidate strategies, tested honestly side by side, so the few that survive go to paper and then to live
at minimum size. Not one bet at a time (old M22), and not a data-mined list of lucky curves (see §1.3).

**1.1 The retail / Dhan envelope (every strategy must fit).**
- Bars of **5 minutes or slower** for signals; at most a handful of orders per strategy per day.
- Orders through Dhan's normal order API, from the static IP, through `execution/risk.py`. No HFT, no market making,
  no arbitrage, no tick scalping, no co-location, no order rates near Dhan's limits.
- Instruments: NSE cash equity (CNC/MIS), NIFTY/BANKNIFTY futures and options (NRML/MIS).
- Live capital ₹5 lakh, split 60 % equity / 30 % F&O / 10 % cash (D1, 2026-12-03) → **F&O sleeve ₹1.5 lakh,
  equity sleeve ₹3 lakh** at live size. Paper capital ₹10 lakh, same split.
- Option selling is **defined-risk only** (every short leg has a long wing); overnight F&O only when defined-risk (D9).

**1.2 Rules from CLAUDE.md that bind every task.** Failing test first; `make verify` green before each commit;
`make verify-all` before merge. No strategy code or strategy ids outside `backend/src/algo_dashboard/strategies/`
(the library screen reads plugin metadata, never names a strategy). Every order through `execution/risk.py`. Money as
`Decimal`/decimal strings. UTC stored, IST shown, time from `clock.py`. Migrations append-only (next free: **v24**).
Secrets only via `config.mask`. One milestone at a time, one branch per milestone (`feat/mNN-<slug>` off `dev`).

**1.3 Why the library is gated, not ranked.** A strategy marketplace sample (200 mined NIFTY option-buying
strategies, 1 year of data, inspected 2026-12-08): median in-sample profit +₹42,942, median out-of-sample −₹9,215,
median OOS Sharpe −0.57, **0 of 200** with an OOS t-stat ≥ 2. Ranking many backtests and taking the top one selects
luck. So: every strategy has a written rulebook and a fixed grid **before** it is run (prereg), every run is counted
in the ledger, and the table shows the §6.2 verdict, not a "best CAGR" sort.

---

## 2. Decisions already made

| Date | Decision | Source |
|---|---|---|
| 2026-12-03 | Capital ₹5 L live / ₹10 L paper; split 60/30/10; drawdown stops: account 15 %, equity sleeve 15 %, F&O sleeve 20 %; §6 thresholds | requirements §9 D1–D9 |
| 2026-12-05 | Work strategy-first, not stand-alone signal batches | status item 9 |
| 2026-12-08 | Drawdown breakers on **live** deployments only | status |
| 2026-12-08 | Build a **strategy library + batch backtest screen**, not a "strategy finder" form; constraints come from Settings | this conversation |
| 2026-12-08 | Docs: this `plan.md` replaces `roadmap.md`; delete `frontend-improvement-plan.md` (all items done) and `plan-fno-credit-spread.md` (folded in); keep `status.md`, `quant-system-requirements.md` | owner |
| 2026-12-08 | First library = the **10 strategies in §6** | owner |
| 2026-12-08 | Underlyings: **NIFTY + BANKNIFTY** | owner |
| 2026-12-08 | The batch table shows the **full §6.2 verdict only** (no looser screen badge) | owner |
| 2026-12-08 | **One prereg per strategy** (rules + fixed grid), approved together before any run | owner |
| 2026-12-08 | Option data at **1-minute** bars | owner |
| 2026-12-08 | L08 (daily trend) trades **NIFTY futures** | owner — see risk R4 |
| 2026-12-08 | L07: **weekly, iron condor + put credit spread, exit the session before expiry** | owner (closes old M22 §9) |
| 2026-12-08 | §10 answers: Q1 trials **per prereg + library-wide total shown**; Q2 §6 drafts **accepted, each prereg reviewed in M28**; Q3 L01–L07 **also on BANKNIFTY, as separate gate runs**; Q4 L08 **tested anyway** (now fits the sleeve, next row); Q5 L06 **trades NIFTY weekly expiry day (0-DTE allowed)**; Q6 Dhan token **renewed by hand + health alert**; Q7 batches **may run beside deployments, pool capped at half the CPU cores** | owner |
| 2026-12-08 | **F&O sleeve raised to ₹2.5 L by adding capital**: live account ₹6 L = equity ₹3 L / F&O ₹2.5 L / cash ₹0.5 L (≈ 50/42/8); stops: account 15 % = ₹90,000, F&O sleeve 20 % = ₹50,000, F&O max loss per position 1.5 % = ₹9,000, daily loss 2 % = ₹12,000. Paper stays ₹10 L. Supersedes D1's 60/30/10 | owner; requirements §5 |
| 2026-12-08 | M25.7: the sourced event calendar lives in the **existing tracked `config/events.csv`** (date,type,label,source; edited in Settings), not a new gitignored `data/reference/events.csv` — one calendar, in git. `NSECalendar` gained the 2011–2020 holidays (derived from NSE's own bhavcopy gaps) so pre-2021 session counts are right | Claude, during M25 (recorded for review) |
| 2026-12-08 | Margin: Dhan's leverage sheet imported by **CLI + nightly**; equity intraday leverage **capped in Settings** (default 2×); F&O margin = **today's rates sampled from Dhan's margin API**, applied to all history; **ASM/GSM/ESM/SMS stocks excluded and refused** | owner |

---

## 3. Where we start (2026-12-08)

**Built and usable now** (evidence in [status](status.md)):
- Backtest engine with F&O (fixed-strike contracts rebuilt from Dhan's rolling options, settlement at NSE's official
  close, exercise STT, spread in ticks, `ctx.contracts` with delta, atomic leg groups, hedged margin approximation).
- Research: optimizer, walk-forward, Deflated Sharpe, PBO, plateau, Monte Carlo, stress replay, ledger, hold-out lock
  (`registry.json`, default hold-out start **2025-12-01**), `algod strategy-test` (§6.2 gate, 9 checks).
- Paper/live with risk gate, kill switch, promotion gate (20 sessions), drawdown breakers.
- Data: NIFTY 500 point-in-time universe 2011→; daily bars all members; 5-min bars for the current 500 + indices
  Dec 2021→; NSE archives; NIFTY options **cached only for expiry day + day before, ATM±2** (5,240 files, 133 MB);
  NSE F&O bhavcopy parsed **2021→ only**.

**Gaps this plan closes** (each maps to a task):

| Gap | Task |
|---|---|
| Option history for every session, ATM±10, NIFTY + BANKNIFTY | M25.2–M25.4 |
| NSE F&O bhavcopy 2011–2021 (daily futures for L08, stress replay of Mar 2020) | M25.5 |
| NIFTY 50 point-in-time universe (L10) | M25.6 |
| Event calendar 2011→ (Budget, RBI, election results) | M25.7 |
| Equity intraday leverage, F&O margin rates, surveillance lists | M26 |
| Shared strategy building blocks (index-signal → option-leg execution, session levels) | M27.2–M27.4 |
| `strategy-test` only runs equity universes; no F&O checks (≥ 80 trades, positive after Oct 2024) | M27.6–M27.7 |
| Prereg is prose only; the gate takes its grid from CLI flags | M27.5 |
| No batch runner, no library screen | M29, M30 |
| Paper/live warm-up is 90 days (too short for 200-day indicators) | M31.1 |
| No edge-decay monitor | M23 |

---

## 4. Architecture of the new pieces

```
  docs/research/prereg/<id>.md  ──(front-matter: machine-readable gate spec)──┐
  docs/research/prereg/registry.json  (strategy → prereg, hold-out start)     │
                                                                              ▼
  strategies/<plugin>/  ── registers ──►  strategies/registry.py   research/gate_spec.py  (parse + validate spec)
        │ uses                                     │                          │
        ▼                                          ▼                          ▼
  strategies/_shared/                     services/library.py  ◄──── services/gate_runner.py ── research/strategy_gate.py
   index_option.py  (signal→leg)          (catalog: plugin meta +      (one gate run: data check →   (the 9 + 2 checks)
   session_levels.py (OR, PDH/PDL, gap)    prereg + latest verdict      grid → walk-forward → DSR/PBO
   sizing helpers                          + funnel stage)              → stress → ledger rows → report)
                                                   │                          │
                                                   ▼                          ▼
                                          api_v1/library.py  ◄────── jobs.py (queue, cancel, resume)
                                                   │                  db v24: gate_runs, gate_batches
                                                   ▼
                                          frontend/src/views/library/  (F13 LIBRARY: table → detail → funnel)
```

**Scaling rules (how strategy #11 is added — no platform change):**
1. `algod new-strategy <id>` scaffolds `strategies/<id>/` (params model, hypothesis, golden test).
2. Write `docs/research/prereg/<id>.md` with the front-matter spec (§7 M27.5); owner approves; add to `registry.json`.
3. It appears in the library table automatically (plugin registry + registry.json); "Run" works because the gate
   reads everything from the spec. Nothing in `api/`, `services/`, `jobs/`, `cli/` or the UI names it.

**Maintainability rules.**
- One gate implementation (`research/strategy_gate.py`) used by CLI, API and batch; CLI and API are thin wrappers
  around `services/gate_runner.py`.
- Every gate result is reproducible: the stored row holds the prereg hash, plugin version, settings snapshot hash,
  data coverage hash and git commit.
- Large artefacts (grid results, OOS equity, fold table) are files under `data/research/gates/<run_id>/`; the DB holds
  the index row and the verdict.

---

## 5. Milestones in order

| # | Milestone | Depends on | Effort | Elapsed |
|---|---|---|---|---|
| **M24** | Housekeeping: this plan, docs cleanup | — | S | — |
| **M25** | Data back-fill for the library | M24 | M build + L fetch | ~2 nights (Dhan 100k requests/day) |
| **M26** | Margins, leverage, surveillance | M24 | M | 1 trading day for OPS-2 |
| **M27** | Library foundations (shared blocks, gate spec, F&O gate) | M24 | L | — |
| **M28** | Strategy library: 10 plugins + 10 preregs | M27 (+ M25 data for golden tests) | L (≈ ½–1 session per plugin) | owner approval |
| **M29** | Batch gate runner (backend, CLI, API) | M27, M28 | M | — |
| **M30** | Library screen (frontend) | M29 | M–L | — |
| **M31** | Funnel: hold-out run → paper → promotion → live minimum | M29–M30, OPS-1, OPS-5 | M build | 20+ trading days per strategy |
| **M23** | Monitoring: edge decay, sleeve reports, intervention reasons | M31 first paper deployment | M | — |
| **OPS** | Operations track (§8) | various | — | trading days |

```
M24 ─┬─► M25 (fetch runs overnight) ───────────────┐
     ├─► M26 ───────────────────────────────────────┤
     └─► M27 ─► M28 (preregs approved by you) ─► M29 ─► M30 ─► M31 ─► M23
OPS-2 (option spreads) and OPS-3 (F&O margin sample) need one trading day; do them before M29 runs.
```

M25, M26 and M27 can overlap (the fetch runs in the background while M26/M27 are built); everything else is serial.

---

## 6. The strategy library (draft rulebooks)

These are **proposals**. Each becomes a prereg in M28; you approve, change or drop each one before any test. Rules
are written so they can be coded without judgement calls.

**Common to all.**
- Research window: from the first date with data (below) to **2025-11-30**. Hold-out **2025-12-01 →** locked until
  §6.2 passes (registry default).
- Costs: the Settings cost model (verified equity rates; F&O NSE circular rates), option spread = measured ticks
  (OPS-2; default 2 until measured), slippage per Settings. §6.2 also re-runs at 2× costs.
- Fills: signal on a completed bar, fill at the **next bar's open** (existing fill model).
- Capital: the **live** sleeve capital (F&O ₹2.5 L, equity ₹3 L), so drawdown limits mean what they will mean live.
- Sizing: by risk — `lots = floor(risk_per_trade × sleeve capital / (stop distance × lot size))`, minimum 1 lot or
  the trade is skipped and counted; `risk_per_trade` fixed at 1 % (not in any grid).
- Intraday positions square off at **15:15 IST**; no new intraday entry after the strategy's last-entry time.
- Grids: ≤ 27 points (3 parameters × 3 values at most). Fixed parameters are not searched.
- §6.2 thresholds for the sleeve: **F&O** max DD ≤ 13.3 % (⅔ of 20 %), ≥ 80 trades, positive after Oct 2024;
  **equity** max DD ≤ 10 % (⅔ of 15 %), ≥ 200 position-periods.
- NIFTY and BANKNIFTY are run as **separate gate runs** under the same prereg (both count as trials). BANKNIFTY weekly
  options stopped after Nov 2024: from then on its option legs use the **current monthly** expiry.

**Index intraday, option buying (signal on the index 5-min bars, trade the option).** Execution, fixed for L01–L05:
buy **1 strike ITM** of the nearest weekly expiry (BANKNIFTY monthly after Nov 2024); CE on a long signal, PE on a short
signal; no new entries on expiry day (avoids next-week data at ±3 strikes); stop and target are set on the **index**
level and the option is exited when the index hits them; one position at a time per underlying.

| Id | Name | Hypothesis | Entry / exit rules | Grid (values) | Data from |
|---|---|---|---|---|---|
| **L01** | Opening-range breakout | Early range breaks carry institutional order flow for the rest of the day | OR = high/low of the first `or_min` minutes. Long when a 5-min bar closes above OR high (+ 0.05 % buffer), short below OR low; first breakout only; last entry 13:30. Stop = opposite side of OR. Target = `r_target` × risk. Else exit 15:15 | `or_min` {15, 30, 60} × `r_target` {1.5, 2, 3} = **9** | 2021-12 |
| **L02** | Previous-day high/low breakout | Prior-day extremes are watched levels; a close through them triggers continuation | Long on a 5-min close above PDH, short below PDL, 09:30–14:00, first signal only. Stop = `atr_mult` × ATR(14) of 5-min bars. Target = `r_target` × risk | `atr_mult` {1, 1.5, 2} × `r_target` {1.5, 2, 3} = **9** | 2021-12 |
| **L03** | Supertrend intraday trend | Intraday trends persist long enough to pay for the option spread | Supertrend(`st_period`, `st_mult`) on 5-min bars, intraday only (reset each session after the first `st_period` bars). Enter on flip, exit on the opposite flip or 15:15; last entry 14:30 | `st_period` {7, 10, 14} × `st_mult` {2, 3, 4} = **9** | 2021-12 |
| **L04** | Bollinger/RSI mean reversion | Stretched intraday moves partly revert | Long when close < lower BB(20, `bb_k`) and RSI(14) < `rsi_lo`; short mirror (RSI > 100 − `rsi_lo`). Exit at the middle band, or stop at 1 × ATR(14) beyond entry, or 15:15. 09:30–14:30 | `bb_k` {2, 2.5} × `rsi_lo` {25, 30, 35} = **6** | 2021-12 |
| **L05** | Gap at open | Large opening gaps either fade (overreaction) or follow (news) | Gap = today's open ÷ previous close − 1. If abs(gap) ≥ `gap_min`, at 09:20 enter **against** the gap (`mode`=fade) or **with** it (`mode`=follow). Fade target = previous close; follow target = 2 × risk. Stop = the first 5-min bar's opposite extreme. Exit by `exit_time` | `gap_min` {0.3 %, 0.5 %, 0.75 %} × `mode` {fade, follow} × `exit_time` {11:00, 15:15} = **12** | 2021-12 |

**Option selling, defined risk.**

| Id | Name | Hypothesis | Rules | Grid | Data from |
|---|---|---|---|---|---|
| **L06** | 09:20 hedged straddle | Intraday option premium decays faster than realised moves (popular retail; evidence weak intraday, R3) | At 09:20 sell ATM CE + ATM PE, buy wings `wing_steps` strikes OTM on each side (iron fly, one leg group). Per short leg: stop at +`sl_pct` of its entry premium (buy back that leg **and its wing**). Exit all at 15:15. Skip expiry day for BANKNIFTY monthly; NIFTY weekly expiry day (0-DTE) **allowed** (Q5, owner 2026-12-08) | `sl_pct` {25 %, 40 %, 50 %} × `wing_steps` {4, 6, 8} = **9** | 2021-12 |
| **L07** | Weekly credit spread / iron condor (old M22) | Implied vol exceeds the vol that follows (variance risk premium), earned mostly overnight | Enter `entry_dte` = 3 trading days before weekly expiry at 15:00. `structure`: iron condor (short CE + short PE at |delta| = `short_delta`, wings `wing_steps` further out) or put credit spread (put side only). Exit: 50 % of credit captured, or loss = 2 × credit, or 15:15 the session **before** expiry. Skip entry if an event (M25.7) falls before expiry. Max loss per structure sized by QS-RISK-05 | `structure` {condor, put_spread} × `short_delta` {0.15, 0.20, 0.25} × `wing_steps` {2, 3, 4} = **18** | 2021-12 |

**Swing (daily).**

| Id | Name | Hypothesis | Rules | Grid | Data from |
|---|---|---|---|---|---|
| **L08** | NIFTY futures trend | Time-series momentum on the index (long and short) | Signal on NIFTY index daily close vs EMA(`ema_n`): above → long 1 lot near-month future, below → short. Stop = `atr_mult` × ATR(20) from entry, trailing; re-entry only after a fresh cross. Roll 3 trading days before expiry at the close. Margin per Settings (M26) | `ema_n` {50, 100, 200} × `atr_mult` {2, 3, 4} = **9** | 2011-03 (NSE F&O bhavcopy) |

**Stocks intraday (MIS, equity sleeve).**

| Id | Name | Hypothesis | Rules | Grid | Data from |
|---|---|---|---|---|---|
| **L09** | ORB on stocks in play | Stocks with unusual opening volume trend for the day (Zarattini–Aziz style) | Universe: NIFTY 500 point-in-time members with 5-min bars, excluding surveillance lists (from M26.4 on) and the F&O ban list. At 09:15 + `or_min`, rank by relative volume of the opening range vs its 14-day average; take the top `top_n` with relative volume ≥ 1. Long if the first bar is up and price breaks OR high; short mirror (MIS). Stop = 10 % of ATR(14, daily) from entry; exit 15:15. Leverage = min(Dhan sheet, Settings cap) | `or_min` {5, 15, 30} × `top_n` {5, 10, 20} = **9** | 2021-12 |
| **L10** | VWAP reversion, NIFTY 50 | Large-cap intraday deviations from VWAP revert | Universe: NIFTY 50 point-in-time (M25.6). z = (close − session VWAP) ÷ rolling σ(20 bars) of that difference. Short when z ≥ `z_entry`, long when z ≤ −`z_entry`, 09:45–14:45. Exit at VWAP, stop at z = `z_entry` + `z_stop`, or 15:15. Max 5 open positions | `z_entry` {1.5, 2, 2.5} × `z_stop` {1, 1.5, 2} = **9** | 2021-12 |

**Total trials if every prereg runs once:** L01–L07 have 9+9+9+6+12+9+18 = 72 grid points, run on 2 underlyings =
144; L08, L09, L10 add 9 each → **171 grid points**. Walk-forward re-runs are not new trials. How trials are counted across the library is question Q1 (§10).

---

## 7. Milestones in detail

### M24 — Housekeeping (S)

| Task | What / why | Where | How | Done when |
|---|---|---|---|---|
| M24.1 | This plan | `docs/project/plan.md` | — | **done 2026-12-08** — owner approved; answers in §2 and §10 |
| M24.2 | Remove superseded docs | delete `docs/project/roadmap.md`, `docs/project/frontend-improvement-plan.md`, `docs/research/plan-fno-credit-spread.md` | history stays in git (`git log -- <path>`) | **done 2026-12-08** |
| M24.3 | Fix every link to them | `CLAUDE.md`, `AGENTS.md`, `docs/README.md`, `docs/project/status.md`, `docs/project/quant-system-requirements.md`, `docs/research/README.md`, `docs/research/prereg/README.md`, `docs/guides/trading-primer.md`, `docs/research/short-horizon-quant-strategies-india-dhan.md`, `frontend/eslint.config.js` (comment), `backend/src/algo_dashboard/execution/manager.py` (error text) | point at `plan.md` / `status.md`; CHANGELOG lines are history and stay | **done 2026-12-08** — the grep finds only CHANGELOG, this plan and historical notes |
| M24.4 | Status reflects the new track | `docs/project/status.md` | M22 row → "superseded by the library plan (L07)"; add M24–M31 rows | **done 2026-12-08** |

### M25 — Data back-fill for the library

Branch `feat/m25-library-data`. Fetches are resumable, idempotent, rate-limited by the shared limiter (data API
5 req/s, **100,000 requests/day**), logged under `data/logs/`, and leave a coverage report.

**Size estimate.** Sessions Dec 2021 → today ≈ 1,250. Per underlying: 21 strike offsets (ATM±10) × 2 types = 42
requests per session → ≈ 52,500 per underlying, ≈ 105,000 for both, minus ≈ 5,240 already cached. At ~4.5 req/s that
is ~6.5 hours of fetching, but the **daily cap forces two runs** (one per underlying, on separate days). Disk: ≈ 25 KB
per file today → ≈ 2.5–3 GB for both.

| Task | What / why | Where | How | Tests | Done when |
|---|---|---|---|---|---|
| M25.1 | **Expiry-flag schedule per underlying.** BANKNIFTY weeklies ended Nov 2024; the fetcher must know, per date, whether the near expiry is WEEK or MONTH | `data/fno_reference.py` (expiry rules table already exists) + new migration **v24** only if a rule row is missing | Add rows: BANKNIFTY weekly until the last weekly expiry (find it in the F&O bhavcopy, don't assume the date), monthly after. Function `near_expiry_flag(underlying, day) -> "WEEK"\|"MONTH"` | `test_fno_reference.py`: dates either side of the switch; NIFTY always WEEK | **done 2026-12-08** — rows already in migration v18 (no v24 needed); `FnoReference.near_expiry_flag`; settled BANKNIFTY expiries Dec 2021–Nov 2026 vs rules: 180/180 matched, last weekly 13 Nov 2024 |
| M25.2 | **Bulk option fetcher** (one command for every session, all offsets, both types) | new `data/fno_backfill.py`; CLI `algod fno-backfill` in `cli.py`; Makefile target `data-fno-backfill` | Loop sessions (NSE calendar) × offsets −10..+10 × CE/PE; reuse `FnoDataService._day_series` cache layout (`data/fno/<UL>_<FLAG><code>_<offset>_<type>_<date>_1m.parquet`) so backtests hit the cache; skip files that exist; stop cleanly before the daily cap (`--max-requests`, default 95,000) and print where to resume; `--underlying`, `--from`, `--to`, `--interval 1` | Fake client: resumes after interruption without re-fetching; respects `--max-requests`; never writes a file for an empty day (records it as missing) | **done 2026-12-08** — command runs on a 3-day range against the fake Dhan (`test_fno_backfill.py`, 9 tests); also keeps a per-IST-day request count in `data/logs/fno-backfill-budget.json` and a missing-series ledger `data/fno/_missing.json` |
| M25.3 | **Run the fetch: NIFTY** (night 1) | — | `make data-fno-backfill UL=NIFTY` with `caffeinate` (`$(AWAKE)`) | — | coverage report (M25.4) shows ≥ 99 % of session×offset×type present, gaps listed — **in progress**: Dec 2021 → 15 May 2024 fetched (25,565/25,578 series); 2026-12-08 09:15 IST Dhan began answering HTTP 429 (DH-904) to every request even at 1 req/s with no deployment running (not the dashboard — the `--rate` commit message says otherwise and is wrong); the run resumes after the cooldown |
| M25.4 | **Coverage report per grid point** | new `data/fno_coverage.py`; CLI `algod fno-coverage` | For each session: which offsets exist; for each strategy grid point that picks strikes (L06 wings, L07 delta+wings) the share of entries whose legs are inside the fetched window. Written to `data/reports/fno-coverage-<UL>-<date>.json` and readable by the gate (M27.7) | Toy cache: hand-counted coverage | report exists; L07/L06 points with < 95 % coverage listed for you (R2) |
| M25.5 | **NSE F&O bhavcopy 2011 → 2021** (daily index futures for L08; Mar 2020 stress replay) | existing `nse-fetch fo_bhavcopy_legacy`; Makefile `data-nse` gains the line | `algod nse-fetch fo_bhavcopy_legacy --from 2011-01-01 --to 2021-11-30`; then `nse-report fo_bhavcopy_legacy`. Build continuous near-month NIFTY future (roll 3 days before expiry) with `data/continuous.py` | `test_continuous.py`: roll dates on a toy chain | **done 2026-12-08** — every weekday 2011-01-01 → 2026-12-07 attempted (legacy 3,334 files ok, UDiFF 600 ok, 0 errors, 0 duplicates; OHLC flags only on illiquid foreign/sector index futures). Scope widened to **2011 → today** (the 2021-12 → 2024-07 legacy files and the UDiFF files were not yet fetched). `data/futures/NIFTY_near_continuous_1d.parquet`: 3,934 bars, 193 rolls, missing only 2013-10-09 and 2021-03-30 (NSE never published those F&O files, HTTP 404), longest gap 1 session. Two parser fixes: two-digit years / footer in the 2012-05-14 file; UDiFF `TtlTradgVol` = contracts |
| M25.6 | **NIFTY 50 point-in-time universe** (L10) | `data/constituents.py` (generic already) | `algod constituents-snapshot nifty50`; `constituents-extract nifty50 --names "Nifty 50" "CNX Nifty" "S&P CNX Nifty"`; review conflicts the same way as NIFTY 500 (corrections file); `constituents-build nifty50 --from 2011-03-01` | existing constituent tests + a NIFTY 50 fixture | **done 2026-12-08** — `nifty50-pit` built from 2011-03-01: 101 symbols, 96 changes, 0 conflicts after 18 tracked corrections (`docs/reference/nifty50-corrections.csv`); 50 members every session except **51 during 2016-04-01 → 2017-09-28** (Tata Motors DVR was a second line of the index) |
| M25.7 | **Event calendar 2011 →** (L07 skip rule; report flags) | `data/events.py` file `data/reference/events.csv` | Union Budget, interim budgets, RBI MPC decision days, general-election result days. Sources: RBI and PIB press-release archives; each row carries its source URL | `test_events.py`: loader rejects rows without a source | **done 2026-12-08** — `config/events.csv` 153 rows 2011 → 2027-02, every row with a source URL; Budget (incl. 3 interims) every year 2011–2026, RBI policy decisions incl. off-cycle moves, 3 election-result days, FOMC; `load_event_calendar` rejects rows without date/type/label/http source (`test_events.py`). Fixed one wrong row (RBI 2025-10-08 → 2025-10-01) |
| M25.8 | **Run the fetch: BANKNIFTY** (night 2) | — | as M25.3 | — | coverage ≥ 99 % |
| M25.9 | **Data check** | `make data-check`, `make data-fno` | add the new datasets to the report | — | report saved under `data/reports/`, summary in status |

### M26 — Margins, leverage, surveillance

Branch `feat/m26-margins`. Source: Dhan's public sheet (tabs: "Leverage for Intraday & Margin", "GSM Scrips (NSE)",
"GSM Scrips (BSE)", "ASM Scrips (NSE)", "ASM Scrips (BSE)", "ESM Scrips (NSE)", "Unsolicited SMS Scrips (BSE)").
Read 2026-12-08: 4,506 symbols; intraday leverage 5× (1,494), 2× (249), 1× (2,750); also MTF and T+5 columns. The
sheet has **no F&O margins**; those come from Dhan's margin calculator (screenshot 2026-12-08: NIFTY Dec future,
1 lot = 65, LTP 25,995 → ₹1,90,502.65 NRML ≈ **11.3 %** of notional).

| Task | What / why | Where | How | Tests | Done when |
|---|---|---|---|---|---|
| M26.1 | **Sheet import** | new `data/broker_margins.py`; CLI `algod margins-import`; sheet id in Settings (not hard-coded in code) | Download each tab as CSV (public export URL), find the header row by its column names (the sheet has note rows above it), parse leverage strings ("5 x", "4.55x", "-") to `Decimal`, store a dated snapshot `data/reference/margins/<date>/<tab>.csv` + parsed parquet; diff against the previous snapshot (added/removed/changed) and log it | Fixture CSVs copied from the real sheet (note rows, "-", "5 x" and "5x" spellings, BSE codes); a changed header fails loudly | **done 2026-12-08** — `algod margins-import` against the real sheet: 4,506 leverage rows (5× 1,494, 2× 249, 1× 2,750, none 13), 1,463 surveillance rows (NSE GSM 76, ESM 217, ASM 172; BSE GSM 625, ASM 317, SMS 56 — each equal to the tab's last serial number). Tabs found by name; sheet id + intraday leverage cap in Settings `margins`. The "ASM Scrips (BSE)" header labels ISIN and name the wrong way round: the ISIN column is chosen by its values (logged) |
| M26.2 | **Margin tables in the DB** | migration **v24/v25**: `equity_leverage(symbol, isin, intraday, mtf, t5, snapshot_date)`, `surveillance(symbol, exchange, list, stage, snapshot_date)` | append-only migration; fresh + upgrade-from-backup tests | `test_migration_v24.py` | **done 2026-12-08** — migrations **v24 + v25 + v26** (v24 keyed leverage by symbol, v25 by ISIN; the real sheet repeats both — RAJPUTANA/SEL/ZEAL are two companies each, SKP/SKP$ and FOCUS/FOCUS$ share an ISIN — so v26 keys `(snapshot_date, symbol, isin)`; v24/v25 had reached the local DB before the failure, hence append-only follow-ups). Applied to `data/algo.db`: 4,506 leverage + 1,460 surveillance rows (3 repeated list rows dropped). A test loads the real snapshot into a copy of the real DB |
| M26.3 | **Leverage in backtest and live sizing** | `types.py` `Instrument.margin_pct` (exists); `services/backtest.py::_instruments_for`; `execution/runner.py::_margin_rates`; Settings `equity_intraday_leverage_cap` (default **2**) | For product INTRADAY (MIS): `margin_pct = 1 / min(sheet leverage, cap)`; CNC stays 1.0. Snapshot used = latest on or before the run date (backtests use today's, per decision; flagged in run warnings) | Engine test: a 5× stock with cap 2 reserves 50 % of notional; missing symbol → 1× and a warning | **done 2026-12-08** — engine + `ctx.size(product=)` + paper/live loop (`LoopConfig.intraday_margin`, rebuilt after a restart) + every run path through `load_run_inputs`, which records `config["intraday_margin"]` (snapshot date, cap, rates) so a reproduction reuses them; run warning names the snapshot and the symbols at 1×; Settings > Defaults > EQUITY MARGINS edits the cap and sheet id. One symbol with two companies → the lower leverage. L09/L10 pick it up when they are built (M28) |
| M26.4 | **Surveillance exclusion + refusal** | `services/universes.py` (filter), `execution/risk.py` (new check), `data/instruments.py` (`asm_gsm_flag` exists from the Dhan master — use both) | Universe builder drops listed symbols on dates ≥ the snapshot date (no history exists before the first import); risk gate refuses a **new entry** in a listed symbol (exits always allowed) with reason `SURVEILLANCE_LIST` | Negative tests: entry refused, exit allowed, backtest universe excludes | **done 2026-12-08** — `RiskManager.surveillance_loader` refuses new entries (stock or a derivative on it) with `SURVEILLANCE_LIST: <sym> is on NSE ASM …`; exits always pass; the reason lands in the order journal (blotter). Deployments use the sheet's lists (latest snapshot ≤ today) ∪ Dhan master `ASM_GSM_FLAG` ≠ N (6 NSE stocks today; codes Y/R/P undocumented, all treated as listed). BSE-list rows reach NSE symbols through the ISIN. Backtests: `SurveillanceUniverse` drops a stock only from the date of the snapshot that lists it — no effect on runs ending before the first import |
| M26.5 | **F&O margin rates from Dhan** | `services/cost_settings.py` / Settings: `futures_margin_pct`, `short_option_margin_pct` per underlying, dated; CLI `algod margin-sample` | On a trading day call `/margincalculator` (and `/margincalculator/multi` for hedged structures) for: NIFTY & BANKNIFTY near-month future (NRML and MIS), naked ATM short CE/PE, iron fly (L06 wings), iron condor and put spread (L07 deltas/wings). Store rates with date and source; backtests read them; live keeps calling the API per entry (exists, M12) | Fake Dhan responses; rate derivation unit test (₹1,90,502.65 ÷ (25,995 × 65) = 11.27 %) | rates stored with date; run warning shows their date |
| M26.6 | **Nightly + health** | `ops/nightly.py`, `services/data_health.py`, F6 data-health panel | nightly runs `margins-import`; health shows the snapshot age and the last diff size | existing data-health tests extended | **done 2026-12-08** — nightly step `margins-import` (last step); data health row "Dhan margin sheet (leverage + ASM/GSM/ESM/SMS)", monitored: snapshot date vs the last trading day whose 22:00 nightly has started (amber 1 day behind, red 2+), scrip count, last diff size. Live today: 2026-12-08, green, 4,506 scrips |

### M27 — Library foundations

Branch `feat/m27-library-foundations`. No strategy logic here — only reusable parts.

| Task | What / why | Where | How | Tests | Done when |
|---|---|---|---|---|---|
| M27.1 | **Verify mixed inputs in one run**: index 5-min bars (signal) + 1-min option contracts (trade) in backtest **and** paper/live | `backtest/engine.py`, `services/backtest.py::load_run_inputs`, `execution/runner.py` | Today a request may carry `symbols` (store bars, one timeframe) and an `fno` block (interval 1). Write the test first: a toy strategy reads `ctx.history["NIFTY"]` (5-min) and trades `ctx.contracts.atm(...)` (1-min). If bars of two timeframes interleave wrongly (e.g. strategy sees a 5-min bar before it closes), fix: the engine steps on the finest clock and exposes each series only up to its last **completed** bar | `test_mixed_timeframe.py`: no look-ahead (5-min bar visible only after its close), fills at next 1-min open; paper runner same | **done 2026-12-08** — the test found real look-ahead: the engine showed a 5-min bar from its open stamp. Fix: with mixed intraday bar lengths the engine steps on the finest clock and delays a coarser series by (its length − finest), as a signal only (orders on it do not fill against a stale open); bar length = most common gap, so a gappy 1-min contract stays 1-min; single-timeframe runs unchanged. Paper/live: `LoopConfig.bar_intervals` (per-symbol minutes, from the deployment's `bar_intervals`), one bar builder per interval, `ctx.now` = last completed slot of the finest clock |
| M27.2 | **Index-signal → option-leg helper** | `strategies/_shared/index_option.py` | `pick_leg(ctx, underlying, side, moneyness=1, expiry="near")` → contract symbol (ITM by strike steps; skips expiry day when asked); `exit_on_index_level(...)`; handles BANKNIFTY monthly switch via `near_expiry_flag` | Unit tests on a toy ContractBook: ITM CE/PE choice, expiry-day skip, missing strike → no trade + reason | **built 2026-12-08** (`test_index_option.py`, 8 tests): `pick_leg(ctx, underlying, "up"\|"down", moneyness, expiry="near"\|"next", skip_expiry_day)` → `LegPick(symbol, reason, expiry, strike)`, skip reasons recorded via `ctx.record_skip`; `exit_on_index_level`; `near_expiry_kind(ref, …)`. "Used by L01–L05" is checked in M28 |
| M27.3 | **Session levels** | `strategies/_shared/session_levels.py` (uses `strategies/base.py` helpers `current_session`, `prev_session`) | opening range(n minutes), PDH/PDL, gap vs previous close, first-bar direction, relative opening volume (14-day) | Hand-computed fixture day | **built 2026-12-08** (`test_session_levels.py`): `opening_range` (None until the window's last bar has closed), `prev_day_levels` (the previous session only — `prev_session` returns all earlier bars), `gap_pct`, `first_bar_direction`, `relative_opening_volume` (first bar vs mean of ≤ 14 prior first bars) |
| M27.4 | **Indicators missing for the library** | `backtest/indicators.py` (generic; has ema, rsi, atr, bollinger, vwap_session) | add `supertrend(frame, period, mult)` and session-reset variant; `vwap_z(frame, window)` | Values match a hand-computed sheet (fixture CSV) | **built 2026-12-08** (`test_indicators_library.py`, sheet `tests/fixtures/indicators/supertrend_p2_m1.csv`): `supertrend(frame, period, mult)` → `supertrend`, `direction` (Wilder ATR, NaN for the first period − 1 bars); `supertrend_session` restarts each day; `vwap_z(frame, window)` = (close − session VWAP) / rolling population std of that deviation (NaN when flat) |
| M27.5 | **Machine-readable prereg spec** — the gate stops taking its grid from CLI flags | new `research/gate_spec.py`; prereg template in `docs/research/prereg/README.md` | Each prereg gets a fenced ```gate-spec JSON block: `strategy`, `version`, `sleeve` (equity\|fno), `universe` or `fno` block (underlyings, expiry kind, offsets, interval), `timeframe`, `from`, `to`, `holdout_start`, `fixed_params`, `grid`, `folds`, `train_ratio`, `purge_bars`, `min_bets` or `min_trades`, `bet_days`, `capital_source` ("sleeve"). Parsed and validated (pydantic); the prereg's hash = hash of the spec block + prose | Invalid spec rejected with the field name; hash stable | **done 2026-12-08** (`test_gate_spec.py`, 3 CLI tests in `test_strategy_gate.py`): `strategy-test --prereg X` runs from the spec alone and refuses flags the spec owns; F&O specs also need `signal_symbol` (the index driving signal + timeline). Ledger rows and the report carry `prereg_hash`. Prose-only M20 preregs still run from flags. An `fno` spec is refused until M27.6; capital still from `--capital` until M27.6 (sleeve split) |
| M27.6 | **Gate for F&O and single-underlying runs** | `services/strategy_test.py`, `cli.py::cmd_strategy_test` → move body into new `services/gate_runner.py` | Build the run config from the spec (equity universe **or** `fno` block + index symbol); timeline from the underlying's bars; capital from Settings sleeve split (D1) × live capital | Gate runs end to end on a toy F&O plugin with the fake cache | **done 2026-12-08** (`test_gate_runner.py`, `test_capital_settings.py`): `services/gate_runner.run_strategy_gate(GateJob)` is the one gate function; the CLI is a wrapper (prose-only preregs become a flags-built spec). F&O: index symbol (`signal_symbol`, IDX_I) + `fno` block, walk-forward timeline = the index's bars, stress gaps from the index. New Settings `capital` (live 6 L, equity 3 L, F&O 2.5 L, stops 15/15/20 %) + Settings → CAPITAL & SLEEVES panel; capital = sleeve amount, DD limit = ⅔ × sleeve stop, stress stop = sleeve stop (the old CLI defaults 3 L / 10 % / 15 % are unchanged for equity). F&O min sample still goes through `min_bets` until M27.7 |
| M27.7 | **F&O checks in §6.2** (requirements §6.2 lists them; the code lacks them) | `research/strategy_gate.py` | add `min_trades` check (≥ 80 for F&O) and `post_regime` check (net positive from 2024-10-01, SEBI's new F&O regime); sleeve-specific DD limit from Settings (⅔ × sleeve stop); add **data-coverage** pre-check from M25.4 (refuse to run a grid point below 95 % coverage; record it) | Negative tests per check | **done 2026-12-08** (`test_fno_gate_checks.py`, 10 tests): an F&O report has 11 checks — the 8 common + `min_trades` (replaces equity's position-periods), `post_regime` (net return from 2024-10-01; n/t if the window ends before), `data_coverage`. Pre-check: a grid point whose matching probe (by plugin id + parameter values) is < 95 % covered in the latest `fno-coverage-<UL>-*.json` is refused — not run, not a trial, listed in the report and the ledger summary; all refused → the gate stops; probes but no report → n/t. Probes gain an optional `strategy` field: **set it on the L06/L07 probes when their preregs name the plugin ids (M28)**. DD limit from Settings was done in M27.6 |
| M27.8 | **Library catalog service** | new `services/library.py` | Join: plugin registry (id, name, version, summary, segments, timeframes, params schema) + `registry.json` + prereg spec + ledger (trials) + latest gate row + promotion state → one row per strategy; **no strategy names in code** | Contract test: a new dummy plugin + prereg appears without code changes | **done 2026-12-08** (`test_library_catalog.py`): `services/library.library_catalog(db)` → per strategy: plugin metadata + params JSON schema, prereg (sleeve, spec version vs plugin version, grid size, window, hash, or the spec error), ledger trials, gate status + latest gate row, promotion gate, and a funnel `stage` (draft → registered → gate failed/passed → promotable; hold-out spent; plugin missing). Real repo today: equity-sleeve = gate failed (27 trials, prose-only prereg), reference-sma = draft. API/UI on top of it are M29 |

### M28 — Strategy library: 10 plugins + 10 preregs

**Status 2026-12-08: steps a–g done for all 10 — preregs approved by the owner (R1–R8 as recommended) and bound in `registry.json`; FOMC dates 2021-12 → 2023 added (R4). Gate runs next, as the data allows.** Plugin ids: `idx-orb`, `idx-pdhl`, `idx-supertrend`, `idx-bb-rsi`, `idx-gap`, `opt-straddle`, `opt-weekly-credit`, `fut-trend`, `stk-orb`, `stk-vwap-rev`. Additions made on the way: `fno.futures_source` `bhavcopy` (L08: every contract from the NSE F&O bhavcopies), gate-spec `per_underlying` + `strategy-test --underlying` (Q3), L05 `min_stop_atr` (off unless the prereg sets it), coverage probes name their plugin. Review decisions R1–R8 are listed in `docs/research/prereg/README.md`. Golden tests use synthetic hand-checkable fixtures (step d said real data; R8).

Branch `feat/m28-strategy-library`. Order: L07, L06 (option selling, highest prior evidence), L01–L05, L08, L09, L10.
**Gate:** all 10 preregs are written first and approved by you in one review; no plugin is run on research data
before its prereg is approved and committed (golden tests use short fixture windows only).

Per strategy (repeat 10×):

| Step | What | Where | Done when |
|---|---|---|---|
| a | Scaffold | `algod new-strategy <id>` → `backend/src/algo_dashboard/strategies/<id>/` | contract test picks it up |
| b | Params model with the §6 fixed params and grid ranges as bounds | `strategy.py` (pydantic) | schema renders in F4 |
| c | Rules from §6, using `_shared/index_option.py`, `session_levels.py`, `toolkit.py` (stops), leg groups for L06/L07 | `strategy.py` | — |
| d | Golden test: 2–5 hand-checked trades on a short real-data fixture (copied into `backend/tests/fixtures/`) | `backend/tests/test_plugin_<id>.py` | each trade's entry, exit, P&L, charges match by hand |
| e | Plugin contract test (determinism, no look-ahead, valid intents) | `test_plugin_contract.py` (automatic) | passes |
| f | Prereg with gate-spec block | `docs/research/prereg/<id>.md` | **you approve** |
| g | Register | `docs/research/prereg/registry.json` (same commit as approval) | hold-out lock active |

Strategy-specific notes:
- **L06/L07** use leg groups (atomic, BUY legs first) and QS-RISK-05 max-loss sizing; overnight hold for L07 only.
- **L08** needs daily futures with rolls (M25.5) and `allows_overnight=True`; at live size the margin (~₹1.9 L) fits
  the F&O sleeve (₹2.5 L, raised 2026-12-08) but uses most of it: L08 cannot run beside another F&O position.
- **L09/L10** need M26.3 (leverage) and M26.4 (exclusions); L10 needs `nifty50-pit` (M25.6).
- The intraday stock universe has a **survivorship gap**: Dhan serves 5-min bars only for current listings, so stocks
  delisted since 2021 are missing. Reported as a warning in every L09/L10 result (R5).

### M29 — Batch gate runner (backend, CLI, API)

Branch `feat/m29-batch-gate`.

| Task | What / why | Where | How | Tests | Done when |
|---|---|---|---|---|---|
| M29.1 | **Tables** | migration **v25/v26**: `gate_batches(id, created_at, requested_by, strategy_ids json, settings_hash, status)`, `gate_runs(id, batch_id, strategy_id, prereg, underlying, status, verdict, checks json, metrics json, prereg_hash, plugin_version, data_hash, git_commit, report_path, started_at, finished_at, error)` | append-only, fresh + upgrade tests | `test_migrations.py` | **done 2026-12-08** (`test_migration_v27.py`): built as migration **v27** (v24–v26 were taken by M26); fresh, upgrade from v26 and a copy of the real DB |
| M29.2 | **Batch job** | `jobs.py` (new job kind `gate_batch`), `services/gate_runner.py` | One job per batch; inside, strategies run **one at a time**, each gate using a process pool (`--workers`, default CPU − 1). Per strategy: data pre-check → gate → ledger rows → report file → `gate_runs` row. Cancellable between grid points; resumable (a finished strategy is skipped on resume). A strategy whose prereg already has a §6.2 row is **refused** (one gate run per prereg; re-runs need a new prereg version) | Fake data: batch of 2 toy plugins; cancel mid-run; resume; refusal on second run | **done 2026-12-08** (`test_gate_batch.py`): `services/gate_batch.py` + job kind `gate_batch`; one row per strategy × underlying; refuses a prereg/underlying with a §6.2 ledger row; a failing run does not stop the batch; cancel between grid points, resume skips finished runs |
| M29.3 | **Settings snapshot** | `services/app_settings.py` | the batch stores the exact Settings it used (capital split, DD stops, leverage cap, cost model, spread ticks, margin rates) and its hash | — | **done 2026-12-08** (`test_gate_batch.py`): `app_settings.gate_settings_snapshot` (capital, F&O, margins, slippage, cost model) + hash stored per batch and returned by LIB-04, so a detail page can show "run with these settings"; each run stores prereg hash, plugin version, data hash, git commit |
| M29.4 | **API** | new `api_v1/library.py`; OpenAPI regenerated (`npm run gen:api`) | `GET /library` (catalog rows, M27.8) · `POST /library/batches` (body: strategy ids; 202 + job id; Idempotency-Key) · `GET /library/batches/{id}` · `GET /library/runs/{id}` (verdict, checks, folds, grid, OOS equity, report markdown) · `POST /library/batches/{id}/cancel` | `test_api_library.py` + contract test that every path is in `docs/api/reference.md` | **done 2026-12-08** (`test_api_library.py`): LIB-01..08 incl. resume and estimate; run detail has folds, grid, OOS equity, report markdown (served only from the research reports folder) |
| M29.5 | **CLI** | `cli.py` | `algod library list`, `algod library run <id>... [--all-approved]`, `algod library show <run_id>` | CLI tests | **done 2026-12-08** (`test_cli_library.py`): `algod library list`, `run [ids / --all-approved / --resume N] [--estimate]`, `show`; Ctrl-C leaves the batch resumable |
| M29.6 | **Compute budget check** | `services/gate_runner.py` | before running: estimate runs = grid × (1 + folds) + stress, and data load per run; show estimated time from a calibration run; refuse if data is missing | unit test of the estimate | **done 2026-12-08** (`test_gate_estimate.py`): engine runs = grid × (1 + folds) + folds + 1 + 4 shocks, weighted to full-window runs from the real walk-forward windows; seconds from earlier runs of the strategy; missing data (option coverage report, signal bars, < 90 % of the universe) refuses the run before the gate touches the ledger |

### M30 — Library screen (frontend)

Branch `feat/m30-library-ui`. New screen **F13 LIBRARY** in the BUILD group (`frontend/src/navConfig.ts`,
`workspaces.ts`), views in `frontend/src/views/library/`.

| Task | What | Where | Tests |
|---|---|---|---|
| M30.1 | **Table**: one row per strategy — name, sleeve, instrument, underlying(s), prereg state (draft / approved / gated / hold-out / paper n/20 / live), data coverage, **verdict (PASS / FAIL / not run)**, then OOS net Sharpe, Deflated Sharpe, PBO, max DD (vs sleeve limit), 2× cost, trades/bets, post-Oct-2024, stress, trials. Default sort = funnel stage, then name (**never by Sharpe**). Checkbox per approved row + "Run selected" | `LibraryView.tsx`, `libraryTable.ts` | Vitest: sort order, badge per state, disabled checkbox when prereg not approved or already gated |
| M30.2 | **Batch progress**: per strategy progress, ETA, cancel, live updates via the existing WebSocket (job events) with polling fallback | `BatchProgress.tsx` | Vitest + Playwright (fake data) |
| M30.3 | **Detail page**: verdict and the 11 checks with thresholds; walk-forward fold table; grid heatmap (Sharpe per point, plateau visible); OOS equity and drawdown; trade list of the selected parameters; costs gross vs net; warnings (coverage, survivorship, margin date); prereg text; ledger rows; "open in F4" (re-runs the selected params as a normal backtest, counted as a trial) | `LibraryDetail.tsx`, reuses `views/backtest/*` charts | Playwright: open a run, every section renders |
| M30.4 | **Funnel actions**: from a PASS row: "Run hold-out" (M31.2), "Create paper deployment" (M31.3) — each button only enabled in the right stage | `LibraryDetail.tsx` | negative Vitest: buttons hidden in wrong stage |
| M30.5 | Accessibility + contrast (existing tests) and `npm run build` | — | `make verify-all` |

### M31 — Funnel: hold-out → paper → promotion → live minimum

Branch `feat/m31-funnel`.

| Task | What / why | Where | How | Tests | Done when |
|---|---|---|---|---|---|
| M31.1 | **Warm-up from the local store** (status item 10): paper/live warm up only 90 days, too short for EMA(200)/ATR(20) daily | `execution/runner.py` (`daily_warmup_days`), `data/store.py` | warm up from the parquet store, top up the last days from Dhan; warm-up length = plugin `warmup_bars` | runner test: 250-day warm-up served from store with 0 Dhan calls for stored days | L08 starts in paper with a full EMA(200) |
| M31.2 | **Hold-out run** (§6.3) from the UI/CLI, once per prereg | `services/gate_runner.py` (`final` mode), existing `research/holdout.py` | pass = Sharpe > 0 and DD within §6.2; writes the `final` ledger row; closes the hold-out for good | refusal on second attempt; refusal before §6.2 pass | — |
| M31.3 | **Paper deployment from a gated config** (PRC-4 link already exists) | `services/deployments.py` | creates a paper deployment with the **selected** params and the prereg id; edits to params are refused (a change = new prereg) | negative test: edited params refused | — |
| M31.4 | **Paper checks** (§6.4): per-trade slippage ≤ 1.5 × model, drift report | `services/drift.py`, `services/promotion.py` | promotion review shows slippage ratio and drift; review blocked when outside | tests on synthetic fills | — |
| M31.5 | **Live at minimum size** | existing live start flow (typed `<strategy> LIVE`, pre-flight) | requires OPS-1 (real broker verification) done | existing tests | first live strategy only after OPS-1 |

### M23 — Monitoring (kept from the quant track)

| Task | What | Where | Done when |
|---|---|---|---|
| M23.1 | **Edge-decay monitor** (QS-MON-02): rolling live/paper results vs the Monte Carlo 5th–95th band from the gate run; below the band → alert and **halve** size; twice → stop (§6.4) | new `services/edge_monitor.py`, deployment monitor loop | negative tests; alert in the needs-attention list |
| M23.2 | **Sleeve and strategy sections in reports** (QS-MON-04) | `services/reports.py` | daily/weekly email shows per-sleeve P&L, DD vs stop, per-strategy band position |
| M23.3 | **Intervention reasons** (QS-MON-05): every manual pause/stop/size change needs a reason, stored in the journal | `api_v1/deployments.py`, journal | UI asks for a reason; audit shows it |

---

## 8. Operations track (needs a trading day, the real broker, or you)

| Id | Task | Why | How | When |
|---|---|---|---|---|
| **OPS-1** | **Real-broker verification** (status item 1) | No order, position, kill-switch or live-feed call has touched real Dhan | Dhan sandbox, or ₹-minimum size: place/modify/cancel, Super Order fill tracking, kill switch, reconcile; record in status | before M31.5 |
| **OPS-2** | **Measure option spreads** (`algod option-spreads`, open since M19) | Default 2 ticks is a guess; costs decide L01–L07 | Run 3 times on one trading day (10:00, 12:30, 14:45) for NIFTY and BANKNIFTY; set `option_spread_ticks` from the ATM±2 median; record far-OTM medians for L07 wings | before M29 runs |
| **OPS-3** | **Sample F&O margins** (`algod margin-sample`, M26.5) | Backtest margin rates | trading day | before M29 runs |
| **OPS-4** | **Install the nightly job** (status item 10) | Data, margins, health stay fresh | `algod generate-launchd` → load `com.algod.nightly` | after M26 |
| **OPS-5** | **Dhan token renewal routine** | Token is renewed by hand; paper/live stop when it expires | Document the renewal steps in the runbook; health screen already shows expiry; decide if `renew_token` is automated (Q6) | before M31.3 |
| **OPS-6** | **Cost verification against a contract note** (status item 3) | F&O stamp duty secondary-sourced; delivery brokerage unverified | After the first real trade, compare F8 → Advanced with the contract note | after first live trade |
| OPS-7 | Backlog, not scheduled: NIFTY 500 conflicts (BALKRISIND, MUNJALSHOW); dividend adjustment check; auto-adopting a held contract that left the strike window after restart; 2021 Muhurat verification; FINNIFTY/MIDCPNIFTY reference data | Known small gaps (status 2, 6, 7) | Pick up when a strategy needs them | — |

---

## 9. Risks and stop rules

| # | Risk | Effect | Mitigation / stop rule |
|---|---|---|---|
| R1 | Costs (spread + STT + brokerage) exceed the edge for option buying (L01–L05) and narrow wings (L06/L07) | Most library rows FAIL | Expected; that is the point of the gate. If OPS-2 shows round-trip cost > median credit for an L07 grid point, record it as infeasible without running it |
| R2 | ATM±10 window (±500 NIFTY pts) can't price far wings | L07 low-delta/wide-wing points unpriceable | M25.4 coverage report; points below 95 % are dropped **before** approval and recorded in the prereg |
| R3 | Intraday short premium (L06) has weak evidence (premium earned overnight, Bhat et al. 2024) | Likely FAIL | Kept because it is the most common retail strategy; the gate decides |
| R4 | L08 at live size: one NIFTY lot needs ~₹1.9 L margin, ≈ 76 % of the ₹2.5 L F&O sleeve | Fits, but leaves room for little else in the sleeve; a margin hike could push it over | Sleeve raised to ₹2.5 L (owner 2026-12-08); risk gate's margin check (M12) refuses an entry that doesn't fit |
| R5 | Intraday stock data is survivor-only (Dhan lists current names) | L09/L10 results optimistic | Warning on every result; consider passing only with margin above thresholds |
| R6 | 4 years of option data (Dec 2021 → Nov 2025) for research, 1 year hold-out | Few regimes; Mar 2020 not in minute data | Stress replay uses NSE daily (M25.5); post-Oct-2024 check |
| R7 | Many strategies × grids inflate false positives | A lucky PASS | Deflated Sharpe with ledger trials; Q1 on library-wide counting; single hold-out run |
| R8 | Dhan daily request cap (100k) | Fetch takes 2 days | `--max-requests`, resumable (M25.2) |
| R9 | Compute: 18-point grid × 6 runs on 1-min options over 4 years | Long batch runs | Process pool, cached data, estimate first (M29.6), run overnight |
| R10 | Margin sheet layout changes | Import fails | Header detection by names; fail loudly; keep last good snapshot |

---

## 10. Questions for you (answer when approving)

**Answered 2026-12-08** (recorded in §2): Q1 a, Q2 a, Q3 a, Q4 a, **Q5 b (yes)**, Q6 a, Q7 a.

| # | Question | Options (my recommendation first) |
|---|---|---|
| **Q1** | How should trials be counted for the Deflated Sharpe? | (a) **per prereg, and the library table also shows the library-wide total** — recommended; (b) library-wide count for every strategy (much stricter: ~171 trials) |
| **Q2** | Should §6 drafts in this plan be accepted as the preregs' starting point, or do you want to change any rule/grid now? | (a) **accept as drafts, review each prereg in M28**; (b) change now (tell me which) |
| **Q3** | Run L01–L07 on BANKNIFTY at all, given weeklies stopped Nov 2024 (monthly-only after)? | (a) **yes, as separate gate runs** (as written); (b) NIFTY only for option strategies, BANKNIFTY later |
| **Q4** | L08 cannot fit the ₹1.5 L F&O sleeve at live size (sleeve since raised to ₹2.5 L). What then? | (a) **test it anyway; if it passes, decide sizing then** (e.g. raise F&O capital); (b) switch L08 to NIFTY ETF; (c) drop L08 |
| **Q5** | L06 on NIFTY weekly expiry day (0-DTE): allowed? | (a) **no — skip expiry day** (gamma risk); (b) yes |
| **Q6** | Dhan token: keep renewing by hand, or automate `renew_token` from the nightly job? | (a) **by hand + health alert** for now; (b) automate |
| **Q7** | Batch compute: may batches run while paper/live deployments are active on the same Mac? | (a) **yes, with the pool capped at half the CPU cores**; (b) only when nothing is deployed |

---

## 11. Keeping this plan current

- A task's row is marked `done YYYY-MM-DD` with its evidence (test name or command) when merged to `dev`.
- [status](status.md) gets the evidence summary; this plan stays the "what next" document.
- A change of scope = an edit here with a line in §2 (date, decision, who). Thresholds in requirements §6 change only by
  your decision, recorded in the research ledger.
- When a milestone is done, its §7 block shrinks to one line in §12.

---

## 12. History: milestones M0–M21 (from the old roadmap)

| # | Milestone | State / evidence |
|---|---|---|
| M0 | Platform reset | done — `pre-strip-snapshot` tag |
| M1 | Data layer | done — `test_m1_data_layer.py` |
| M2 | Broker & system | done — `test_m2_broker_system.py` |
| M3 | Account, instruments, watchlists | done — `test_m3_account_watchlists.py` |
| M4 | Backtest API | done; cost verification partial (status item 3) |
| M5 | Lab UI + paper trading | done — `test_deployments*.py`, Playwright |
| M6 | Live trading | built + tested on the fake Dhan — `test_live_m6.py`, `test_dhan_rate_limit.py` |
| M7 | Strategies one at a time | gate enforced in code; per-plugin checklist now lives in M28 / M31 |
| M8 | Sizing & execution realism | done — `test_sizing*.py`, `test_stop_toolkit.py`, `test_fill_model.py` |
| M9 | Research rigor | done — `test_research_*.py` |
| M10 | Analytics & drift | done — `test_analytics*.py`, `test_drift.py` |
| M11 | Data integrity | done — `test_corporate_actions*.py`, `test_universe*.py` |
| M12 | F&O backtesting | done for backtests — `test_fno_*.py`, `test_engine_fno.py`, `test_contract_book.py` |
| M13 | Portfolio layer + process isolation | done — `test_portfolio_limits.py`, `test_isolation.py` |
| M14 | Execution upgrades (target position, partial fills, Super Order) | done — `test_execution_upgrades.py`, `test_super_order.py` |
| M15 | Scaffold, notebooks, reports | done |
| M16 | Follow-ups incl. F&O in paper/live | done (fake Dhan only for live) |
| M17 | Data extension (NSE archives, point-in-time universe) | done — status item 7 |
| M18 | Signal research workflow | done — `test_signal_research.py` |
| M19 | F&O engine correctness | done — `test_m19_fno_engine.py`, `test_m19_live_legs.py`; option spread measurement → OPS-2 |
| M20 | Equity sleeve | signals accepted (momentum-12-1, low-vol-252, high-52w); strategy FAILED §6.2 — status item 9 |
| M21 | Portfolio risk (breakers, max-loss sizing, stress replay, ES) | done 2026-12-08 — `test_m21_*.py` |
| M22 | F&O sleeve (NIFTY credit spreads) | **superseded 2026-12-08** by this plan: now strategy L07 |

Owner decisions for M12–M15 (2026-12-02) and the platform-completeness rationale are in git history of
`docs/project/roadmap.md` (`git log -p -- docs/project/roadmap.md`).
