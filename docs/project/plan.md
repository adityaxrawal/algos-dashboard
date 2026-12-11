# PLAN — strategy library → batch gate → funnel → live

Status: **approved by the owner 2026-12-08** (§10 answered), written 2026-12-08 on `dev`. **Updated 2026-12-10:** every code milestone M24–M32 is built and merged to `dev`; what is left is owner-run
(§8 operations, M25 coverage/data check, M32.0 probe, M32.4 freeze, M32.28 soak), gate runs, and the python-doctor refactor
([findings](python-doctor-findings.md)). M25's downloads finished 2026-12-09; its coverage report is still to run.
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
`Decimal`/decimal strings. UTC stored, IST shown, time from `clock.py`. Migrations append-only (next free: **v29**; v28 = M31 active-deployment index; M32 plans v29–v31).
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
| 2026-12-09 | **M32 data platform** (owner answers): live capture of **NIFTY 500 + indices**; live 1-min bars are **provisional and replaced by Dhan's official bars after the close** (no raw tick archive); sync runs **on backend start + after the close while running** (not a background service); **foundation fixes first, inside M32**; keep **daily + 5-min + 1-min for NIFTY 500 and indices** current — any other timeframe is downloaded when a strategy needs it; **F&O cache extended after the close if Dhan serves the current week** (else after expiry); UI = **top-bar chip + F6 Data Health panel**; expired token → **wait and resume on renewal** | owner |
| 2026-12-09 | **Work order for everything left except the Dhan download runs** (M25.3/M25.8, running in the owner's terminal): M26.5 (code; the run is OPS-3) → M30 → M31 → M23 → M32 phases 1–4 (all against the fake Dhan; M32.0 probe, M32.4 legacy freeze and M32.28 soak are run by the owner). The 2027 NSE holidays (from M32.10) go in first, because the calendar ends 2026-12-31. One commit per task, each milestone merged into `dev` locally once `make verify-all` is green; nothing pushed | owner |
| 2026-12-09 | **2027 holidays only from NSE's circular** (not out yet on 2026-12-09; third-party lists disagree). Now: `NSECalendar.official_through` (2026-12-31) + data-health row "NSE holiday calendar", amber within 30 days, red after. **M26.5:** sampled F&O rates go to a **dated snapshot** `data/reference/margins/fno/<date>.json` per underlying, latest wins for backtests and gates, Settings values are the fallback, the run warning names the date; hedged structures (iron fly/condor/put spread) are **report only** (Dhan vs the engine's strike-gap figure); futures margin **by product** (MIS rate for INTRADAY, NRML for overnight) | owner |
| 2026-12-09 | **M30 library screen:** `algod strategy-test --prereg` also records a `gate_runs` row (a "cli" batch) so CLI and UI gates look the same; the earlier CLI verdicts (L08, L10) are **imported once from their report markdown** (checks, folds, grid); rows = **strategy row + one sub-row per underlying**; coverage column = lowest grid-point option-leg coverage from the latest `fno-coverage` report (option strategies) or "n/N symbols with bars" from the LIB-08 data check (equity/futures); M30.4 funnel buttons are built **with M31.2/M31.3** | owner |
| 2026-12-09 | **M31 funnel:** (1) the §6.3 hold-out run is **one per underlying** that passed §6.2 (ledger `final` row names it; the prereg is spent once every passed underlying has had its run); (2) it **warms up on bars before `holdout_start`** and counts trades, Sharpe and drawdown only from it; (3) after a §6.2 pass the hold-out **stays locked in F4/F12 until the final run** is taken (was: unlocked on pass) and is **readable after it** (pass or fail; each read logged as `ui-holdout-read`; replaces the 2026-12-05 'spent stays locked' rule; a §6.2 fail still closes it for good); (4) paper from a gated config only **after the hold-out passed** for that underlying, with the gate's selected params (edits refused), **Settings sleeve capital** and the spec's instruments (equity: today's universe members); (5) promotion review: paper slippage > 1.5× model **blocks**; a 'bad' drift flag blocks **unless the reviewer writes an explanation** (stored with the review); (6) warm-up length **per plugin** (`warmup_bars`, default 90 days) **from the local store**, Dhan only for the latest missing days | owner |
| 2026-12-09 | **M31.3 paper from a gated config:** (1) every deployment gets a **`timeframe`** (checked against the plugin's `timeframes`; default = the plugin's only timeframe, else 5m) — until now paper/live always ran 5-min bars, so daily plugins were fed intraday bars; (2) **one paper deployment per underlying** whose hold-out passed, stamped with that underlying's §6.2 pass config hash; (3) F1 may still deploy a preregistered strategy by hand, but those sessions **never count** toward promotion — the server no longer trusts a client-sent `config_hash`, only the gated path stamps a gate hash; (4) the F13 button **creates the deployment (state `created`) and opens F1**, where the owner checks the preflight and starts it. Found with it: `promotion.passed_config_hash` read the ledger's `run` column as `what changed`, so no real ledger row ever matched (every preregistered paper session counted as untested) | owner |
| 2026-12-09 | **M31.4 paper checks:** paper fills used to be priced as LTP + the cost model's slippage, so paper slippage always equalled the model; paper now fills at **Dhan's quote touch** (`/marketfeed/quote`, 5-level depth: BUY takes the asks, SELL the bids, walked for the size; no depth = cost model, marked unmeasured); the slippage check is the **average over ≥ 5 measured paper trades** ≤ 1.5× the modelled slippage; the drift report's baseline is an **automatic re-run of the gated config** over the paper window | owner |
| 2026-12-09 | **Migration v28** (M31.3 one paper deployment per underlying): the one-active-deployment index becomes one per **(strategy, mode, config hash)**, so a strategy's gated underlyings run in paper side by side; two copies of one config, or two hand-made ones without a hash, still cannot. M32's migrations shift to v29–v31 | owner |
| 2026-12-09 | **M23 monitoring:** (1) the edge-decay band = block bootstrap of the **§6.2 gate run's stitched out-of-sample daily returns** (selected params), horizon = the deployment's sessions; (2) after each IST session the deployment's **cumulative net return since start** is compared with the band's 5th–95th percentile at that many sessions, **not judged before 10 sessions**; (3) first session below the band → alert + **size factor 0.5**; a later session below it while halved → alert + **stop with square-off**; (4) pause, stop, resume and a new manual **SIZE FACTOR** control each need a **written reason**, stored in the deployment journal and the audit log | owner |
| 2026-12-09 | **M23.1 judging time:** deployments end their loop at 15:30 IST each day (`session_ended`, restarted by hand), so the edge-decay check judges each session at **15:20 IST** while it still runs — a halving or a stop with square-off then acts at once; the session's equity is its last P&L snapshot by then (for overnight strategies the last minutes count the next day, the return being cumulative) | owner |
| 2026-12-09 | **M32 build answers:** (1) the **M32.0 probe command is built first**, so the owner can run it on a trading day while Phase 1 is built; (2) **auto-sync and live capture are off by default** (`data_sync.enabled=false`, `live_capture=false`) until the owner switches them on after the M25 downloads finish — those run on the old per-process limiter, and both together could exceed Dhan's 5 req/s; (3) the 1-min bar builder buckets by `LTT` with the epoch convention in a setting defaulting to **IST-as-UTC** (as `ist_index_from_epoch` assumes), marked unverified until probe V2; (4) until the probe: **EOD-ready 16:15 IST, intraday-API gap fill off** (V3) | owner |
| 2026-12-09 | **M32 remaining-work answers:** (1) the code-health follow-up (mypy, `test_risk_gates.py`, React fixes, doctor report) is one `chore(health)` commit on the M32 branch; (2) **2027 holidays still wait for NSE's circular** — the rest of M32.10 is built now; (3) **v30 converts every REAL column in `orders`, `fills`, `positions`, `trades`, `drawdown_breakers`** (incl. `ltp`, `spot`, `drawdown_pct`, `limit_pct`) **and `drawdown_breaker_events.drawdown_pct`**; `corporate_actions.factor` and `jobs.progress_pct` stay REAL; (4) M32.16: setting **`fno_same_day` default false** (cache extended after expiry) until probe V5 says same-day works | owner |
| 2026-12-10 | **M32.18 ingest path:** the UI ingest job enqueues priority-0 sync tasks and **works its own tasks** with the sync worker (lease → fetch → raw → curate → catalog), whether auto-sync is on or off; it keeps progress, cancel and per-symbol counts, and waits while the sync holds that series | owner |
| 2026-12-10 | **Remaining-work answers:** (1) option spread becomes **per underlying** (NIFTY, BANKNIFTY) in Settings, resolved in services/gate runner, each set from the median of all its ATM±2 samples (morning samples 9–10 Dec: NIFTY ~7.5, BANKNIFTY ~55 ticks vs default 2); (2) python-doctor refactor: **all trading-critical files approved at once** (same tests + golden snapshots, report per file); (3) OPS-4: the owner installs the LaunchAgent from commands Claude checks; (4) M25.9: extend `make data-check` (continuous future, nifty50 PIT check, margin/event-calendar age; F&O coverage stays in `data-fno`) | owner |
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
| **M32** | Data platform: foundation → auto-sync → live capture → UI | M25 fetches finished (M25.3, M25.8: the budget change lowers their cap); OPS-4 superseded by M32.18 | L (4 phases) | 1 trading day (M32.0) + 5 trading days soak (M32.28) |
| **Fix plan** | Data commands fix plan, Phases 1–8 (the plan and its audit were removed once complete; see ADRs 0009–0013 and [data-commands.md](../operations/data-commands.md)): all phases (0–8) done 2026-12-10; P8-3 (`--workers`) and P8-4 (`nse-layout`) ship switched off until the owner runs the steps in ADR 0013 | M32 | per phase | owner gates per phase |
| **OPS** | Operations track (§8) | various | — | trading days |

```
M24 ─┬─► M25 (fetch runs overnight) ───────────────┐
     ├─► M26 ───────────────────────────────────────┤
     └─► M27 ─► M28 (preregs approved by you) ─► M29 ─► M30 ─► M31 ─► M23
OPS-2 (option spreads) and OPS-3 (F&O margin sample) need one trading day; do them before M29 runs.
M25 fetches ─► M32 (independent of M28–M31; can run beside M30)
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
| M25.9 | **Data check** | `make data-check`, `make data-fno` | add the new datasets to the report | — | report saved under `data/reports/`, summary in status **Code done 2026-12-10** (owner runs `make data-check` + `make data-fno`) |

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
| M26.5 | **F&O margin rates from Dhan** | `services/cost_settings.py` / Settings: `futures_margin_pct`, `short_option_margin_pct` per underlying, dated; CLI `algod margin-sample` | On a trading day call `/margincalculator` (and `/margincalculator/multi` for hedged structures) for: NIFTY & BANKNIFTY near-month future (NRML and MIS), naked ATM short CE/PE, iron fly (L06 wings), iron condor and put spread (L07 deltas/wings). Store rates with date and source; backtests read them; live keeps calling the API per entry (exists, M12) | Fake Dhan responses; rate derivation unit test (₹1,90,502.65 ÷ (25,995 × 65) = 11.27 %) | **code done 2026-12-09** (`test_fno_margin_sample.py` 13 tests, `test_fno_backtest.py::test_m26_5_…`): `algod margin-sample` → `data/reference/margins/fno/<date>.json`; futures + naked ATM short CE/PE (higher of the two) for NRML **and** MIS, hedged iron fly / condor / put spread report-only (Dhan vs strike-gap); engine, paper and live accounting use per-underlying rates **by product** (INTRADAY → MIS); precedence run value > latest sample > Settings, recorded in `fno.margin_rates`, run warning names the source; gate settings hash includes the sample; Settings → F&O shows it read-only; option chain now parses `greeks.delta`. **Open: the run itself = OPS-3** (owner, trading day; shows whether Dhan's MIS differs from NRML) |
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

**Done 2026-12-09** (M30.1–M30.5; M30.4's funnel actions shipped with M31.2/M31.3 as the F13 HOLD-OUT and PAPER columns in `LibraryView.tsx`). Stage order: promotable → gate passed → approved → gate failed → hold-out spent → draft → plugin missing.

Branch `feat/m30-library-ui`. New screen **F13 LIBRARY** in the BUILD group (`frontend/src/navConfig.ts`,
`workspaces.ts`), views in `frontend/src/views/library/`.

| Task | What | Where | Tests |
|---|---|---|---|
| M30.1 | **Table**: one row per strategy — name, sleeve, instrument, underlying(s), prereg state (draft / approved / gated / hold-out / paper n/20 / live), data coverage, **verdict (PASS / FAIL / not run)**, then OOS net Sharpe, Deflated Sharpe, PBO, max DD (vs sleeve limit), 2× cost, trades/bets, post-Oct-2024, stress, trials. Default sort = funnel stage, then name (**never by Sharpe**). Checkbox per approved row + "Run selected" | `LibraryView.tsx`, `libraryTable.ts` | Vitest: sort order, badge per state, disabled checkbox when prereg not approved or already gated |
| M30.2 | **Batch progress**: per strategy progress, ETA, cancel, live updates via the existing WebSocket (job events) with polling fallback | `BatchProgress.tsx` | Vitest + Playwright (fake data) |
| M30.3 | **Detail page**: verdict and the 11 checks with thresholds; walk-forward fold table; grid heatmap (Sharpe per point, plateau visible); OOS equity and drawdown; trade list of the selected parameters; costs gross vs net; warnings (coverage, survivorship, margin date); prereg text; ledger rows; "open in F4" (re-runs the selected params as a normal backtest, counted as a trial) | `LibraryDetail.tsx`, reuses `views/backtest/*` charts | Playwright: open a run, every section renders |
| M30.4 | **Funnel actions**: from a PASS row: "Run hold-out" (M31.2), "Create paper deployment" (M31.3) — each button only enabled in the right stage | `LibraryDetail.tsx` | negative Vitest: buttons hidden in wrong stage **Done 2026-12-09** with M31.2/M31.3: F13 HOLD-OUT and PAPER columns (`LibraryView.tsx`) |
| M30.5 | Accessibility + contrast (existing tests) and `npm run build` | — | `make verify-all` |

### M31 — Funnel: hold-out → paper → promotion → live minimum

Branch `feat/m31-funnel`.

| Task | What / why | Where | How | Tests | Done when |
|---|---|---|---|---|---|
| M31.1 | **Warm-up from the local store** (status item 10): paper/live warm up only 90 days, too short for EMA(200)/ATR(20) daily | `execution/runner.py` (`daily_warmup_days`), `data/store.py` | warm up from the parquet store, top up the last days from Dhan; warm-up length = plugin `warmup_bars` | runner test: 250-day warm-up served from store with 0 Dhan calls for stored days | L08 starts in paper with a full EMA(200) |
| M31.2 | **Hold-out run** (§6.3) from the UI/CLI, once per prereg | `services/gate_runner.py` (`final` mode), existing `research/holdout.py` | pass = Sharpe > 0 and DD within §6.2; writes the `final` ledger row; closes the hold-out for good | refusal on second attempt; refusal before §6.2 pass | **Done 2026-12-09** (see [status](status.md)) |
| M31.3 | **Paper deployment from a gated config** (PRC-4 link already exists) | `services/deployments.py` | creates a paper deployment with the **selected** params and the prereg id; edits to params are refused (a change = new prereg) | negative test: edited params refused | **Done 2026-12-09** (see [status](status.md)) |
| M31.4 | **Paper checks** (§6.4): per-trade slippage ≤ 1.5 × model, drift report | `services/drift.py`, `services/promotion.py` | promotion review shows slippage ratio and drift; review blocked when outside | tests on synthetic fills | **Done 2026-12-09** (see [status](status.md)) |
| M31.5 | **Live at minimum size** | existing live start flow (typed `<strategy> LIVE`, pre-flight) | requires OPS-1 (real broker verification) done | existing tests | first live strategy only after OPS-1 |

### M23 — Monitoring (kept from the quant track)

| Task | What | Where | Done when |
|---|---|---|---|
| M23.1 | **Edge-decay monitor** (QS-MON-02): rolling live/paper results vs the Monte Carlo 5th–95th band from the gate run; below the band → alert and **halve** size; twice → stop (§6.4) | new `services/edge_monitor.py`, deployment monitor loop | negative tests; alert in the needs-attention list **Done 2026-12-09:** `services/edge_monitor.py`; the gate saves its stitched OOS returns (one per session) as `data/research/edge/<§6.2 config hash>.csv`; judged once a session at **15:20 IST** (owner: before the loop's own 15:30 end, so a stop squares off) from the service monitor loop; F1 edge badge + needs-attention item; owner restoring ×1 resets the halving |
| M23.2 | **Sleeve and strategy sections in reports** (QS-MON-04) | `services/reports.py` | daily/weekly email shows per-sleeve P&L, DD vs stop, per-strategy band position **Done 2026-12-09:** `sleeves` (per sleeve and mode; live rows + account with drawdown vs the M21 stop, read from `drawdown_breakers`) and `bands` (M23.1 judgement, size factor) in RPT-01, the email (text + HTML) and the F-logs REPORT panel |
| M23.3 | **Intervention reasons** (QS-MON-05): every manual pause/stop/size change needs a reason, stored in the journal | `api_v1/deployments.py`, journal | UI asks for a reason; audit shows it  **Done 2026-12-09:** DEP-05/06 and a resume need `reason`; DEP-14 size factor (0, 1] scales new entries only (whole lots); F1 reason dialogs + SIZE control; journal + `audit_log` |

### M32 — Data platform: foundation → auto-sync → live capture → UI

Branch `feat/m32-data-platform` (one PR per phase into it is fine; the milestone merges to `dev` once). Added
2026-12-09 from the data-layer review; owner answers in §2. **Built and merged to `dev` 2026-12-10** (tested against the fake Dhan only); the owner runs M32.0, M32.4 and M32.28.

**Goal.** The store is always current without a manual fetch: on backend start the app fills every gap since the
last stored bar; during market hours it streams NIFTY 500 + indices and builds 1-min bars the UI shows live; after
the close it replaces those with Dhan's official bars. Backtests read official bars only (provisional bars opt-in),
pinned and hashed so a run is reproducible. Foundation fixes come first so automatic writes never overwrite history.

**Why foundation first (findings of the 2026-12-09 review).** Dhan daily/5-min bars have no raw copy and
`algod nse-prices` repairs overwrite them in place (`cli.py` ≈ line 607); Dhan re-adjusts history on every fetch;
`data_version_hash` hashes only count / first / last / Σclose / Σvolume (`backtest/repro.py:40`); money is REAL in
`orders`/`fills`/`positions`/`trades`/`drawdown_breakers` (CLAUDE.md rule 7); timestamps are TEXT in two formats
(`isoformat()` and `%SZ`, compared as strings); the Dhan rate limiter is **per process** with an **in-memory** daily
count (a CLI backfill + the dashboard together can exceed 5 req/s — the likely cause of the 2026-12-08 429 cooldown);
there is no single-instance guard; `candle_coverage` and `instruments` are empty while the files/CSV hold the data;
`data/calendar.py` has **no 2027 holidays** (runs out in 22 days); `data-model.md` stops at v19, the code is at v27.

**Design.**
```
                 ┌──────────────── backend process (owner of all sync + capture) ────────────────┐
 Dhan REST ◄──── │ DhanBudget (shared, cross-process: data/state/dhan_budget.db)                  │ ◄── CLI bulk
 (5 req/s,       │   lanes: interactive ≥ 1.5 req/s reserved · background ≤ 3 req/s · daily       │     fetches use
  100k/day)      │   allotments · shared 429 cooldown · orders category stays in-process          │     the same budget
                 │                                                                               │
                 │ SyncService (leader lease) ── planner ──► sync_tasks (durable queue, leases)   │
                 │     catch-up on start · EOD official sync · mid-session gap fill · rebase      │
                 │        │ fetch                                                                │
                 │        ▼                                                                      │
                 │  raw/dhan/…  (immutable, append-only, sha256)  ──build──►  curated bars        │
                 │                                              (data/<tf>/<SYM>.parquet, as today)│
 Dhan WS  ─────► │ LiveCapture (1 connection, Quote mode, ≤ 510 instr.) ─► 1-min bar builder ─►   │
 (5k instr/conn, │     data/state/live.db (provisional bars, separate SQLite file)                │
  5 conn/user)   │ RT-01 `market` + `system` channels (≤ 1 delta/s) ─► top-bar chip, F6 panel     │
                 └───────────────────────────────────────────────────────────────────────────────┘
 Precedence when reading a minute: official (EOD/catch-up) > intraday-API fetch of a completed minute > live WS bar.
 Trading (paper/live) keeps its own REST quote feed in this milestone — capture never sits on the order path.
```

**Request and storage budget** (Dhan data API: 5 req/s, 100,000/day; intraday ≤ 90 days per request).

| Work | Requests | Time at 3 req/s |
|---|---|---|
| Daily catch-up after ≤ 90 days away: daily ≤ 2,400 + 5-min ≈ 1,400 + 1-min ≈ 520 + F&O 2 × 42 | ≈ 4,400 | ≈ 25 min |
| Mid-session start, gap fill of today's 1-min for the live universe | ≤ 520 | ≈ 3 min |
| Rebase one symbol after a corporate action (1-min 21 + 5-min 21 + daily 1) | 43 | 15 s |
| One-time 1-min seed, NIFTY 500 + indices, 5 years (`algod bars-backfill`, **run by you**) | ≈ 10,900 | ≈ 1 h |

Daily allotments: sync 15,000 · interactive reserve 2,000 · bulk CLI ≤ 83,000 (M25's default 95,000 must drop).
Disk: 1-min history ≈ 2.2 GB (≈ 5 × the 5-min per-symbol size); raw growth ≈ 15–20 MB/trading day (≈ 4–5 GB/year,
immutable, backed up incrementally); `live.db` ≈ 200k rows/day, kept 10 trading days.

#### Phase 0 — Dhan facts (needs a trading day; you run the probe)

| Task | What / why | Where | How | Tests | Done when |
|---|---|---|---|---|---|
| M32.0 | **Probe command** for the facts the design rests on | new `algod dhan-probe` (`cli.py` → `data/dhan_probe.py`) | read-only calls, ≤ 300 requests, writes `data/reports/dhan-probe-<date>.json`: **V1** WS connect + subscribe 510 instruments in batches of 100, record 805/429 behaviour; **V2** Quote/Index packet layout and the `LTT` epoch convention (IST-as-UTC?) vs `ist_index_from_epoch`; **V3** does the intraday API return today's completed minutes during the session, and with what lag; **V4** when today's 1-min/5-min/daily bars stop changing (fetch at 15:35, 16:00, 16:30, 18:00 and next 08:30, diff); **V5** does the rolling-options endpoint serve the current unexpired week the same day; **V6** 1-min history depth; **V7** does the feed send every trade or snapshots | unit tests on the packet parser with recorded binary fixtures; fake Dhan | you run it on one trading day; results + chosen defaults (EOD time, gap-fill on/off, F&O same-day or after-expiry) written to `docs/reference/dhan-integration.md`; this plan's defaults updated; the report contains no token (masked) **Code done 2026-12-09:** `algod dhan-probe session|eod` (`data/dhan_probe.py`, `tests/test_dhan_probe.py`); the run is the owner's (commands in `dhan-integration.md` §M32.0) |

#### Phase 1 — Foundation (makes automatic writes safe)

| Task | What / why | Where | How | Tests | Done when |
|---|---|---|---|---|---|
| M32.1 | **One owner of data paths** | new `data/layout.py` (`DataLayout`) | every bar, raw, live, state and report path comes from it; existing curated paths **unchanged on disk** (`data/<tf>/<SYM>.parquet`, `data/fno/…`) so nothing moves under a running fetch; new zones `data/raw/`, `data/state/` | `test_data_layout.py`; a lint test forbids building `data/<zone>` paths outside `layout.py` for the zones in scope (allow-list of legacy sites that only shrinks) | BarStore, ingest, bars/fno backfill, nightly, sync use it **Done 2026-12-09:** `data/layout.py` (`DataLayout`: bars, fno, futures, instruments, universes, logs, reports, raw, state, live.db, server.lock, budget db); BarStore and 26 hand-built sites in 13 modules moved; `test_data_layout.py` lint (zones fno/raw/state/reports/futures/logs, allow-list empty) |
| M32.2 | **Shared Dhan budget** (fixes the per-process limiter) | new `data/dhan_budget.py`; `data/rate_limiter.py` delegates the `data`/`marketfeed`/`optionchain` categories to it; `orders` stays in-process | token bucket + per-IST-day counters in `data/state/dhan_budget.db` (`BEGIN IMMEDIATE`, ≈ 1 ms); lanes (interactive / background) and daily allotments (table above); a DH-904/429 anywhere writes `cooldown_until` that every process honours; counts survive restarts | multi-process test (3 processes hammering) never exceeds 4.5 req/s or the allotment; cooldown seen by a second process; restart keeps the day count; order path latency unchanged | CLI bulk fetches and the server share it; `bulk_fetch_lock` no longer needed for rate safety (kept only where a dataset needs one writer) **Done 2026-12-09:** `data/dhan_budget.py` (buckets, lanes, persisted day counts, shared cooldown); the API (interactive) and every `algod` command (bulk) configure it when the API base is `*.dhan.co`; 3-process test ≤ 5 requests in any 1-s window; bulk `--max-requests` default 95,000 → 83,000 |
| M32.3 | **Raw layer for Dhan bars** | `data/raw_store.py`; `DataLayout.raw(...)` | every Dhan bar response is written **before** anything else as `data/raw/dhan/bars_<tf>/fetch_date=<IST date>/part-<run_id>-<n>.parquet` (symbol, security_id, ts, OHLCV, OI, `fetched_at`, `request_id`); files are immutable; a manifest row per file (sha256, rows) | write-then-crash test: restart rebuilds curated from raw; a raw file is never rewritten | all Dhan bar writers go through it **Done 2026-12-09:** `data/raw_store.py`; `BarStore.save/append` write the raw file first for every `dhan` response (fetch-history, bars/ingest jobs, bars-backfill pass the security id); `nse-prices` repairs pass `raw=False`; files are exclusive-linked and read-only, `manifest.jsonl` per dataset, `verify()` re-hashes |
| M32.4 | **Legacy snapshot** of today's curated bars as raw generation 0 | `algod data-freeze-legacy` | copies `data/daily`, `data/5m` into `data/raw/legacy/…` with `source=legacy_snapshot` (≈ 1.4 GB, honest label: already-repaired mix); **you run it** | copy verified by sha256 manifest | report written; curated files untouched **Code done 2026-12-09:** `algod data-freeze-legacy` (`data/legacy_freeze.py`): byte copies, read-only, manifest with sha256 + `legacy_snapshot`, re-run is a no-op, a differing copy is reported; the run is the owner's: `make algod ARGS="data-freeze-legacy"` (≈ 1.4 GB, best with no fetch running) |
| M32.5 | **Curated build from raw, no in-place repair** | `data/curate.py`; `cli.py` `nse-prices` path | curated series = latest rebase fetch + later increments (later `fetched_at` wins per timestamp) + deterministic repairs (`nse_prices.repair_dhan`) → atomic write; `as_of=T` rebuild uses raw rows with `fetched_at ≤ T` | rebuild twice → identical bytes; repair output never touches raw; `as_of` rebuild reproduces an older file | `nse-prices` no longer calls `store.save` on Dhan series directly **Done 2026-12-09:** `data/curate.py` (`build`/`rebuild`, `as_of`); raw files carry `kind` (`save` = rebase, `append` = increment); the NSE repair reference is stored content-addressed under `raw/nse/repair_ref`; `nse-prices` rebuilds from raw + repair and skips a symbol with neither raw nor a legacy snapshot (owner: run `data-freeze-legacy` first) |
| M32.6 | **Series catalog** (replaces the stale `candle_coverage`; old table kept, no longer written) | migration **v29**: `bar_series(security_id, symbol, segment, tf, source, first_ts, last_official_ts, generation, content_hash, last_checked_at, state)`, `sync_tasks(...)`, `sync_runs(...)` | keyed by `security_id` + tf (renames keep history); `generation` bumps on every curated rewrite | fresh + upgrade-from-v28 + copy-of-real-DB tests | catalog filled from the files by `algod data-catalog --rebuild` **Done 2026-12-09:** migration v29 (`bar_series` + `bars`, file stat columns; `sync_tasks` with kind/state checks, unique (security id, tf, window end); `sync_runs`); `data/catalog.py` `refresh` (skips unchanged files, generation bump on a content change, rename keeps the row) and hash v2; `algod data-catalog [--rebuild]` |
| M32.7 | **Content hash v2 + pinned reads** | `backtest/repro.py`, `services/backtest.py::load_run_data` | hash = sha256 over `pd.util.hash_pandas_object` of every column incl. index, per symbol; run summary stores per-symbol hash + generation + `hash_version: 2`; loader re-reads a symbol whose generation changed during the load; `to` defaults to the last official session; `include_provisional` (default false; **gate runs force false**) | an O/H/L change changes the hash; a rebase during load is detected; old v1 runs still verify against v1 | summary shows `hash_version 2` **Done 2026-12-09:** `repro.data_hashes_v2` / `compute_data_version_hash_v2` / `verify_data_version` (v1 kept for old runs); summary `hash_version: 2` + `data_hashes` {hash, generation}; `services/backtest.load_run_data_pinned` re-reads a symbol whose catalog generation or file stat moved during the read (409 after 3 tries); `NSECalendar.last_official_session` (EOD-ready 16:15 IST, 45 min after a late close); `to` optional; `include_provisional` opt-in (absent when off, so config hashes are stable), dropped by `gate_runner.build_config`; research runs record v2 (`test_m32_7_pinned_reads.py`) |
| M32.8 | **Money as decimal strings** | migration **v30** (table rebuild with a Python pre-step, like `_repair_before_23`) for REAL money columns in `orders`, `fills`, `positions`, `trades`, `drawdown_breakers`; readers/writers (`execution/db_journal.py`, `services/orders.py`, `drawdown_breaker.py`, …) | REAL → `str(Decimal(repr(x)))`; code reads `Decimal` | upgrade test with seeded REAL rows (no value drift beyond the original float); API contract tests unchanged | no REAL money column left (schema test) **Done 2026-12-09:** migration v30 rebuilds `orders`, `fills`, `positions`, `trades`, `drawdown_breakers`, `drawdown_breaker_events` with TEXT money (frozen `_money_text` = `str(Decimal(repr(x)))`; foreign keys off for that migration only, `foreign_key_check` before COMMIT, indexes and references kept); `db/money.py` `to_db`/`from_db`; writers (`db_journal`, positions snapshot, drawdown breaker) store decimal strings; realized P&L summed as Decimal in Python, breaker arithmetic in Decimal (same API output types); drift/reports/fill slippage read the strings (`test_migration_v30.py`) |
| M32.9 | **One timestamp format** | `clock.py` `utc_iso()` = fixed-width `YYYY-MM-DDTHH:MM:SS.ffffffZ` (lexicographic = time order); migration **v31** normalises existing TEXT timestamps in an **explicit column list** (date-only columns such as `session_date`, `trade_date`, `snapshot_date` untouched); ~60 `datetime.now(` sites → `clock` | grep test: no `datetime.now(` / `%SZ` outside `clock.py`; range-query boundary test with mixed old rows | all writes use it **Done 2026-12-10:** `clock.utc_iso` / `utc_now` / `ist_now` / `parse_utc` / `normalise_ts` / `file_stamp` / `bar_ts_iso` (bar times: naive = IST); 51 modules swept (no `datetime.now(` / `%SZ` outside clock.py, enforced by a test); migration v31 normalises `V31_TIMESTAMP_COLUMNS` (39 tables; frozen `_ts_text`; zone-less values left; `deployment_pnl` same-instant duplicates collapse); journal fill/trade times stored in UTC; raw-store `fetched_at` compared after normalising (`test_m32_9_timestamps.py`) |
| M32.10 | **Small foundation fixes** | `db/migrations.py`, `data/calendar.py`, `ops/backup.py`, docs | migration runner splits with `sqlite3.complete_statement` (a `;` inside a seed note no longer breaks it); **NSE 2027 holidays from NSE's circular** + data-health warning when the calendar ends within 30 days; backup copies new immutable `raw/` files incrementally; `data-model.md` and `overview.md` brought to v30 | runner test with `;` in a string literal; calendar test; backup test | calendar part **done 2026-12-09** (`test_calendar_horizon.py`): `OFFICIAL_THROUGH`/`official_through` (also from the calendar JSON), data-health row `calendar` (amber ≤ 30 days, red after), top bar "CALENDAR ENDS SOON"; the 2027 list waits for NSE's circular (owner). **Rest done 2026-12-10** (`test_m32_10_foundation.py`): `migrations._split_sql` (`sqlite3.complete_statement`; every shipped migration splits as before); `ops.backup.backup_raw` mirrors `data/raw/**` into `<backup root>/raw-mirror/` (immutable files once, append-only `.jsonl` re-copied when grown, a changed file reported, never pruned); `data-model.md` and `overview.md` at v31 |

#### Phase 2 — Auto-sync (catch-up on start, official bars after close)

| Task | What / why | Where | How | Tests | Done when |
|---|---|---|---|---|---|
| M32.11 | **Single-instance guard + sync leader lease** | `api.py` lifespan; `db/repository.py` `run_locks` (lease exists) | backend takes `flock(data/state/server.lock)`; a second backend on the same data dir refuses to start with a clear message; the sync leader lease (30 s TTL, heartbeat) lets `algod data-sync --once` run only when no server holds it | two-server test; killed server → lease expires → CLI takes over | — **Done 2026-12-10:** `services/instance.py`: `ServerLock` (flock on `data/state/server.lock`, holder pid/host/start written in it; the OS frees it on a crash; `ALGO_SERVER_LOCK=0` only in the test suite), `SyncLeader` (30 s lease on `run_locks`) + `LeaderHeartbeat` (10 s); the lifespan takes the lock first and the lease **only while `data_sync.enabled`** (so with sync off, an explicit `algod data-sync --once` can run); `services/data_sync_config.py` holds the `data_sync` defaults (§2 answers); repository/outbox/catalog timestamps moved to `utc_iso` (missed by the M32.9 sweep) (`test_m32_11_instance.py`) |
| M32.12 | **Planner** | new `services/data_sync.py` | from `bar_series` + calendar: per series, gap = (last official bar, last official session]; **last official session** = today if now ≥ EOD-ready time (V4, default 16:15 IST) else previous trading day; every fetch re-reads the last stored session as an **overlap**; priority: deployed symbols → indices → live universe 1-min/5-min → daily → rest; series whose source is not Dhan (NSE-built delisted names) are skipped (refreshed by `nse-prices`); new full-history backfills capped per day (setting, default 50 series) so a first start never silently spends the day's budget | FakeClock table tests: start before open / mid-session / 15:45 / 20:00 / after a 3-day weekend / after 100 days away / on a holiday | planner output is a deterministic task list — **Done 2026-12-10:** `services/data_sync.py` `plan()` (pure), `targets()` (live universe members today + `INDEX_SEEDS` + active deployments' NSE_EQ/IDX_I ids; deployed wins), `enqueue()` (idempotent on (security id, tf, window end); an older queued window is cancelled and folded into the wider one; a leased series is left alone); backfill cap counted per IST day from `sync_tasks`; default live universe `nifty500-pit` (`test_m32_12_planner.py`) |
| M32.13 | **Durable task queue + worker** | `sync_tasks` (unique on `(series, window_end)`), worker thread in the server | leased tasks (owner, expiry); idempotent (re-running a done window is a no-op); raw first → curate → catalog in that order, so a crash at any point resumes; per-request retry, 5 failures in a row → circuit open 5 min (network), not task failure; token errors → state `waiting_token` | crash injected after each step; duplicate planner runs create no duplicate tasks | restart mid-sync resumes without refetching done windows — **Done 2026-12-10:** `data_sync.SyncWorker`: lease (120 s, expired leases retaken) → fetch in the `sync` budget lane unless the raw manifest already holds `request_id=sync-<task>` → raw (`rebase` for backfills) → curate → catalog → done; `DhanAuthError` → `waiting_token` (`release_waiting_token` for M32.17); retryable Dhan errors requeue, 5 in a row → circuit 5 min; `BudgetExhausted` requeues and pauses; other errors fail the task with the reason. **Guard:** curate refuses a build that would hold fewer bars or start later than the curated file (no legacy snapshot yet) — the task fails asking for `algod data-freeze-legacy`. Server runs `run_forever` while it holds the leader lease (sync on). Raw manifest entries now carry `request_id` (`test_m32_13_worker.py`) |
| M32.14 | **Overlap check: revision vs adjustment** | `data/curate.py` | compare the overlap session: constant OHLC ratio ≠ 1 across the overlap → **corporate action / re-adjustment** → queue a **rebase** (full refetch, new generation, event logged); differences only in the last session and not a constant ratio → **late revision** → replace; tolerance 1 tick / 0.01 % | fixtures: split, bonus, late volume revision, Dhan break (from `nse_prices` cases) | rebases visible in the sync log and F6 — **Done 2026-12-10 (backend):** `curate.classify_overlap` (match within 1 tick / 0.01 %; adjustment = one common OHLC ratio ≠ 1; otherwise revision); the worker compares an increment's raw rows with the curated bars they overlap — an adjustment turns the same task row into `rebase` (window from the history start, requeued, reason in `last_error`) and logs `data_sync.rebase` (warning) without curating the increment; a revision is curated as usual (later fetch wins). Raw `request_id` is now `sync-<task>-<kind>`; the no-shrink guard applies to increments only. F6 display of rebases is M32.27 (`test_m32_14_overlap.py`) |
| M32.15 | **EOD official sync + live replacement** | `services/data_sync.py` scheduler | "due and not done" semantics (persisted `last_eod_date`), so a Mac asleep at 16:15 runs it on wake; runs only after live capture has flushed its last bar; writes official bars, then marks that day's `live.db` bars `superseded` and stores live-vs-official agreement stats; a symbol whose official fetch fails keeps its provisional bars (flagged) and is retried by the next catch-up | FakeClock: sleep across 16:15; failure leaves provisional + retry | — **Done 2026-12-10 (official side):** `data_sync.EodScheduler.tick()` — due when `last_eod_date` (settings key `data_sync_state`) < last official session; waits on a `live_flushed(day)` hook; plans + enqueues with `retry_failed`, records a `sync_runs` row, stores `last_eod_date`; the worker thread runs a `start` catch-up the first time it leads, then checks EOD every loop. **Moved to M32.22** (live.db does not exist before it): marking the day's live bars `superseded`, agreement stats, and the real `live_flushed` (`test_m32_15_eod.py`) |
| M32.16 | **F&O day extension** (if V5 allows; else after expiry) | `data/fno_backfill.py` reused by the sync | NIFTY + BANKNIFTY ATM±10 × CE/PE for the session just closed, same cache layout and `_missing.json` | fake client; budget respected | — **Done 2026-12-10:** `data_sync.fno_extend()` reuses `fno_backfill.run_backfill` (same cache, `_missing.json`, bulk lock, request ledger) in the `sync` lane for NIFTY + BANKNIFTY ATM±10 × CE/PE, from the last cached session to `fno_end_session` (default: newest session whose near expiry is before today; `fno_same_day` → last official session); an underlying with no cache is skipped (first fill = `algod fno-backfill`, M25); runs as the EOD scheduler's `after_run` step, whose failure never undoes the run (`test_m32_16_fno_extend.py`) |
| M32.17 | **Token and settings reactions** | `services/broker.py::store_credentials` emits `credentials_changed`; settings key `data_sync` (enabled, eod_ready_time, background rate, allotments, live universe slug, timeframes, backfill cap) | expired/invalid token → `waiting_token` (red banner), resumes within 60 s of a new token, no retry storm; settings changes apply at the next scheduler tick | tests for both | no strategy ids anywhere in sync code (existing check script) — **Done 2026-12-10:** `broker.store_credentials` bumps `credentials_generation()` and emits `credentials_changed` (no secret in it); the worker parks after one auth failure (no further leases → one request, not one per task) and on a new generation releases `waiting_token` tasks (loop polls every 30 s; a restart releases them once); `LeaderHeartbeat(wanted=…)` takes/drops the lease as `data_sync.enabled` changes, and the server always runs both threads (off = no lease, no work); `apply_budget` sets the sync lane's allotment and background rate on the live budget each loop (`DhanBudget.background_rate`, capped at 3 req/s); `data_sync_config.validate` (booleans; EOD-ready 15:30–23:59; rate 0.1–3; allotment 0–98,000; timeframes ⊆ daily/5m/1m; backfill cap 0–2,000; LTT epoch ist_as_utc/utc; universe name). The red banner is M32.27 (`test_m32_17_reactions.py`; `scripts/check_no_strategy_names.py` OK) |
| M32.18 | **One code path for nightly and manual fetches** | `ops/nightly.py`, `services/ingest.py`, `algod data-sync --once` | nightly's Dhan steps become `data-sync --once` (no-op with a note when the server holds the lease); the existing UI ingest job enqueues high-priority sync tasks instead of writing bars itself | nightly test; ingest API contract unchanged | — **Done 2026-12-10:** `algod data-sync --once` (`data_sync.sync_once`: takes the leader lease or exits 0 with a note naming the holder; plans like a catch-up even with auto-sync off; works the queue to empty/stop; then the F&O step; exit 0 done or budget used, 1 failed tasks/network, 2 token; `--dry-run` prints the plan); nightly's four Dhan `fetch-history` steps and `make data-update`'s are now `data-sync --once` (the `dhan-ids` lookup is gone); the UI ingest job enqueues priority-0 `increment` tasks (`enqueue_manual`, instrument kept in migration v32 `sync_tasks.instrument`) and works exactly those through `SyncWorker` in the interactive lane (`work_task`: waits while another worker holds one, raises AppError with the reason, cancels its queued tasks when stopped) — the planner never folds a priority-0 task; curate + catalog run under `state/curate.lock`; `REFERENCE_INDICES` (INDIAVIX 21) catalogued as IDX_I and kept current like the tradable indices (a `NSE:<sym>` placeholder row moves to the real id, generation kept). Note: an ingest of a series that predates raw files needs the M32.4 legacy freeze first (the no-shrink guard says so) (`test_m32_13_worker.py`, `test_nightly.py`, M1 ingest lifecycle tests unchanged) |

#### Phase 3 — Live capture (market hours)

| Task | What / why | Where | How | Tests | Done when |
|---|---|---|---|---|---|
| M32.19 | **Fake Dhan WebSocket** | `testing/fake_dhan.py` | binary Quote/Index/Prev-close/Market-status/Disconnect packets, scripted drops, 805/807, ping/pong, 429 on > 10 connects/min | — | used by every Phase 3 test — **Done 2026-12-10:** new module `testing/fake_dhan_feed.py` (`fake_dhan.py` is the REST fake; kept apart for size): encodes with `dhan_probe`'s structs so the probe parser checks it; token auth (807), 429 at the handshake past 10 connects a rolling minute, subscribe/unsubscribe in ≤ 100 batches with prev-close + scripted snapshot, `push_quote`/`push_index`/`push_market_status`, `disconnect(805)`, `expire_token`, `drop()` (no close frame), `go_silent()`/`wake()`, its own ping timer (`pings_sent`) (`test_m32_19_fake_feed.py`) |
| M32.20 | **Feed client** | new `data/dhan_feed.py` (own thread + asyncio loop, never the API loop) | 1 connection; subscribe in batches of 100; Quote mode for stocks, Index packets for indices; answers pings; reconnect with jittered backoff from 6 s (≤ 10 attempts/min across the account); 805 → back off 5 min + alert; 807/808/809 → `waiting_token`; detects silent death (no packet + no ping for 30 s, or a wall-clock jump after sleep) | fake WS: drop, sleep jump, 805, token expiry mid-session | — **Done 2026-12-10:** `data/dhan_feed.DhanFeed` — the `websockets` **sync** client in its own `dhan-feed` thread (meets “never the API loop” without a second event loop); Quote mode (17) in batches of 100, `set_instruments` sends subscribe/unsubscribe (18) diffs; a `ClientConnection` subclass stamps each server ping (the library answers it); reconnect with ×0.8–1.2 jittered backoff from 6 s doubling to 120 s; `ConnectGate` ≤ 10 attempts a rolling minute (the fake's 429 never trips); 805 → 5-min cool-down event with `alert`; 807/808/809 or HTTP 401/403 → `waiting_token`, no connects until the credentials generation changes; silent death = no packet and no ping for 30 s, or wall-clock minus monotonic jump > 30 s (`test_m32_20_feed_client.py`) |
| M32.21 | **1-min bar builder** | new `data/live_bars.py` | bucket by exchange `LTT` (V2), not receive time; session window from `NSECalendar` (incl. special sessions) and Market-status packets; ignore pre-open/post-close trades, subscription snapshots with `LTT` before the session, zero-filled reference packets; volume = Δ cumulative day volume, baseline per (re)connect; first bar after a reconnect flagged `gap_before` (volume unreliable); no bar for a minute without trades (as official data); finalise minute *m* when exchange time ≥ *m* + 60 s + 3 s; later ticks for *m* counted, not applied | property tests on random tick streams; hand-checked minute fixtures; reconnect volume test | — **Done 2026-12-10:** `data/live_bars.LiveBarBuilder(day=…)` — one session day per builder (a pre-open snapshot carrying yesterday's 15:29:59 trade is ignored, not a bar for yesterday); `ltt_epoch` ist_as_utc/utc; a packet is a trade when LTT or cumulative volume moved (index: LTT or value); first packet per connection = baseline (its price counts, no volume) and flags its minute `gap_before` when already in session; a drop in cumulative volume = restart from 0; finalise minute m at exchange time ≥ m + 63 s (newest LTT or `advance(now)`), later ticks → `stats.late`; `session_flushed(day)` for M32.15's hook; `market_closed(day)` for unscheduled closures. Market-status packets are header-only in the probe layout, so the session comes from the calendar until probe V2's raw hex shows their payload. Property tests use seeded `random` (200 + 100 streams; no new dependency) (`test_m32_21_live_bars.py`) |
| M32.22 | **Provisional store** | `data/state/live.db` (own versioned schema, append-only migrations) | one transaction per minute (≤ 520 rows); columns incl. `source` (`ws`, `intraday_fetch`), flags, `superseded`; **+ from M32.15:** after the EOD official sync, mark the day's live bars `superseded`, store live-vs-official agreement stats, and give `EodScheduler` its real `live_flushed`; a symbol whose official fetch failed keeps its provisional bars (flagged); read API merges curated + live by the precedence rule; retention 10 trading days | write/read under concurrent load; precedence test | — **Done 2026-12-10:** `data/live_store.LiveStore` (own `live_schema` migrations; prices decimal TEXT 2 dp; `write_bars` one transaction; `read` picks intraday_fetch over ws per minute; `merged(official, …)` official > intraday_fetch > ws with `source`/`provisional`; `official_done` stores `live_agreement` then supersedes; `official_failed` flags; `prune` keeps 10 trading days); `SyncWorker(after_task=…)` + `data_sync.live_handover` wired in the server, so a `done` 1-min task hands its days over and a `failed` one flags them. **`live_flushed` is wired with the capture service (M32.23)**, which is the first place feed → builder → store run together (`test_m32_22_live_store.py`, incl. 520 series × 60 minutes written while 3 readers read) |
| M32.23 | **Start mid-session / after a drop** | `services/data_sync.py` | if V3 allows: fetch today's completed minutes for the live universe from the intraday API (`source=intraday_fetch`) to cover 09:15 → now and any reconnect gap; else the gap stays visible until EOD | FakeClock start at 11:00; drop 10:30–10:40 | — **Done 2026-12-10:** new `services/live_capture.LiveCapture` (no earlier row ran feed → builder → store together): instruments = the sync targets' NSE_EQ/IDX_I (`instruments_for`); each `connected` event resets the builder's baselines; finished minutes written one transaction per minute; a 2-s timer finalises quiet minutes; `live_flushed(day)` for the EOD scheduler. Gap fill only with `intraday_gap_fill` (off until V3), in a background thread and the `sync` lane: first connect after the open → open..now, reconnect → from the minute after the last written bar to now; completed minutes only, stored `intraday_fetch`; off → recorded as skipped, gap visible until EOD. Server start/stop of capture is M32.24's daily scheduler (`test_m32_23_live_capture.py`) |
| M32.24 | **Daily universe refresh** | scheduler 08:45 IST | live list = point-in-time NIFTY 500 members for today + indices, mapped by `security_id` from the refreshed instrument master; diff subscribe/unsubscribe; a new member gets a backfill task; renames update `bar_series.symbol` without losing history | rebalance-day fixture; rename fixture | — **Done 2026-12-10:** `live_capture.CaptureSupervisor` (server thread, 30-s idempotent `tick`, follows `data_sync.live_capture`): trading days only; at 08:45 IST refreshes the NSE_EQ master, applies renames, takes today's members + indices + deployed ids, sends the running feed a subscribe/unsubscribe diff, queues backfills for new series (daily cap applies), records `last_universe_refresh`; captures 08:45 → close + 5 min, then finalises, stops and prunes live.db; its `live_flushed` gates the EOD run. Renames (`data/renames.py`): detected by security id between the master before/after; curated files renamed in every timeframe (never over an existing file), logged in `data/reference/symbol_renames.jsonl` (`DataLayout.reference`), catalog row follows with its generation; `curate.build` also reads raw rows and the legacy snapshot of every earlier name. Feed errors pass through `dhan_feed.redact` (token query value + JWTs) (`test_m32_24_universe_refresh.py`) |

#### Phase 4 — API and UI

| Task | What / why | Where | How | Tests | Done when |
|---|---|---|---|---|---|
| M32.25 | **API** | new `api_v1/data_sync.py`; `docs/api/reference.md`; `openapi.json` | `GET /data/sync` (state, progress, budget used/left, cooldown, last EOD, live connected/instruments/last bar); `POST /data/sync/run`, `/pause`, `/resume` (Idempotency-Key); `GET /data/sync/tasks?state=failed`; `POST /data/sync/tasks/{id}/retry`; `GET /data/live/bars?symbol&from` (provisional + official merged, flagged) | `test_api_data_sync.py`; reference/OpenAPI contract tests | — **Done 2026-12-10:** SYN-01..07 in `api_v1/data_sync.py` over new `data_sync.status / set_paused / list_tasks / retry_task / run_now`. State precedence: paused > waiting_token > cooldown > budget_exhausted > syncing > off > error > current. Pause is `data_sync_state.paused`: the worker leases nothing, the EOD/start trigger returns `paused`, a manual run (`--once`) still runs, SYN-02 refuses (409). SYN-02: the leading server plans at once; no leader → a background `sync_once`; another holder → 409. SYN-07 merges curated 1m with live.db (`provisional`, `gap_before`, `official_failed` per bar). Live status comes from the server's `CaptureSupervisor` (`live_capture.active_status`). Reference §Data sync; `openapi.json` + `schema.gen.ts` regenerated (`test_api_data_sync.py`, pause tests in `test_m32_15_eod.py`) |
| M32.26 | **Real-time updates without flooding** | `api_v1/realtime.py` | sync progress on `system`, live summary on `market`, each throttled to ≤ 1 delta/s, so market deltas can never push order/position deltas out of the 2,000-frame resume ring | ring test: an hour of market traffic leaves order deltas resumable | — **Done 2026-12-10:** `StreamHub` summary streams `data_sync` (system), `live_feed` + `live_capture` (market): ≤ 1 delta/s per stream, latest wins, trailing timer for the last of a burst; the ring holds only each stream's newest frame (throttling alone would still put 3,600 frames/h into a 2,000 ring). Producers: the sync worker / pause / retry emit `data_sync.progress`; capture emits per flushed minute and feed events with the supervisor status. Snapshots: `system` + `data_sync`, new `market` `{live, feed}`. Reference RT-01 updated (`test_m32_26_realtime_throttle.py`) |
| M32.27 | **Top-bar chip + F6 panel** | `frontend/src/components/terminal/`, `views/` data health | chip `SYNC 1,204/3,812 · LIVE 509/510 · 10:42` (states: syncing, current, waiting token, budget exhausted, cooldown, error); F6 panel: per-dataset progress, last official bar, provisional days, rebases, failed tasks with Retry, Pause/Resume, live-vs-official agreement; chart views mark provisional bars | Vitest (states), Playwright on the fake stack, accessibility tests | `make verify-all` — **Done 2026-12-10:** top-bar `SyncChip` (`utils/dataSync.syncChip`: syncing / current / waiting token / budget exhausted / cooldown / error / paused / off, + `LIVE seen/subscribed · HH:MM` while capturing, tone = worse part) → F6; F6 `SyncPanel`: state + budget + last EOD/run, per-timeframe table (series, last official bar, done today, open, failed), rebases, failed tasks with RETRY, RUN NOW, PAUSE/RESUME, live status, provisional days, live-vs-official agreement. SYN-01 gained `timeframes`, `rebases`, `provisional_days`, `agreement`, `live.seen`; its state order now shows `error` even with auto-sync off and `syncing` only while someone works the queue. RT-01: the app stream also subscribes `market`; sync / market frames invalidate SYN-01 and are kept out of the System alert list. Charts: on 1m the candles panel merges SYN-07 live minutes the official store lacks and draws them hollow amber (`BarPoint.provisional`). Tests: Vitest `dataSync.test.ts` + `applyFrame.test.ts`; Playwright flow (seeded failed tasks: retry, pause/resume) + smoke and flows suites green; accessibility = jsx-a11y lint + role/label queries (no axe in the repo). **Follow-up 2026-12-10 (owner answers):** nothing could change `data_sync` → SYN-08/09 `GET/PUT /settings/data-sync` (partial, `data_sync_config.validate`) and F6 `SyncSettings` (AUTO-SYNC / LIVE CAPTURE switches save at once; rate, allotment, EOD-ready, universe, timeframes, backfill cap via SAVE; probe-dependent fields folded away); a refused token now shows the plan's **red banner** on every screen (`LiveBanner`, sync and/or live capture, OPEN BROKER) and a red chip. E2E covers SAVE + reload, not the switches (on would start the worker / dial the real feed URL) |

#### Phase 5 — Proof on real days

| Task | What | Done when |
|---|---|---|
| M32.28 | **Soak: 5 trading days** with the app running (you) | every day: catch-up done before 09:15, live capture ≥ 99 % of official minutes present for the live universe, close within 1 tick on ≥ 99 % of minutes, EOD replacement done, no 429 cooldown, no budget overrun; numbers recorded in status |
| M32.29 | **Docs** | runbook (start, token, sync states, what to do on each alert), `data-model.md`, `overview.md`, CHANGELOG — **Done 2026-12-10:** runbook §Data sync and live capture (what runs, switching on and its prerequisites, `--once`, token, a state table and an alert table, incident rows); `commands.md` rows (`data-sync --once`, `data-freeze-legacy`, `dhan-probe`); `overview.md` (modules, data-platform diagram, concurrency rows); `data-model.md` (`data_sync` / `data_sync_state` keys, renames file); `dashboard.md` F6 data sync; CHANGELOG M32 entry |

**Race conditions and edge cases — each one has a mechanism, a task and a test.**

| # | Scenario | Handling | Task |
|---|---|---|---|
| E1 | Sync, a CLI bulk fetch and backtest/gate worker processes (on-demand F&O cache fills) call Dhan together | every `data` call in every process goes through the shared budget; together ≤ 4.5 req/s and inside allotments | M32.2 |
| E2 | Dhan answers 429 in one process | shared `cooldown_until`; every process waits | M32.2 |
| E3 | Restart resets the daily request count | counts persisted per IST day | M32.2 |
| E4 | Two backends on one data dir | `server.lock`; the second refuses to start | M32.11 |
| E5 | Server down, nightly runs | leader lease free → `data-sync --once` runs; else no-op | M32.11, M32.18 |
| E6 | Crash between fetch and write | raw first, curated rebuilt from raw, catalog last; tasks leased and idempotent | M32.3, M32.13 |
| E7 | Backtest reads while the sync rewrites a symbol | atomic replace + generation check, re-read that symbol | M32.7 |
| E8 | Backtest wants today | `to` defaults to last official session; provisional only by opt-in, never in gate runs | M32.7 |
| E9 | Corporate action re-adjusts Dhan history | overlap ratio check → rebase, new generation, logged | M32.14 |
| E10 | Dhan revises the last session's bars | replace that session only | M32.14 |
| E11 | App started mid-session | intraday-API gap fill (if V3) + live capture from now | M32.23 |
| E12 | App started at 15:45 / 20:00 / after 100 days | planner's last-official-session rule; ≤ 90 days = 1 request per series | M32.12 |
| E13 | Mac asleep at the EOD time | "due and not done" runs on wake | M32.15 |
| E14 | Mac sleeps during the session | wall-clock jump detection → reconnect + gap fill | M32.20, M32.23 |
| E15 | Token expires at start or mid-session | `waiting_token`, banner, resume on renewal; gap filled after | M32.17, M32.20 |
| E16 | Network down | per-request retry, circuit open 5 min, tasks not failed | M32.13 |
| E17 | WS 805 / > 10 connects per minute | backoff from 6 s, 805 → 5 min + alert | M32.20 |
| E18 | Ticks before 09:15, after 15:30, subscription snapshots, zero packets | ignored by session window and `LTT` | M32.21 |
| E19 | Volume across a reconnect | baseline reset, first bar flagged `gap_before` | M32.21 |
| E20 | Late tick for a finished minute | counted, not applied (bar is provisional anyway) | M32.21 |
| E21 | Mac clock drift | bars bucketed and finalised on exchange time (`LTT`) | M32.21 |
| E22 | Illiquid minute with no trades | no bar, as in official data | M32.21 |
| E23 | Official EOD fetch fails for a symbol | provisional kept and flagged; retried next catch-up | M32.15 |
| E24 | EOD runs while capture still flushing | EOD waits for capture's final flush | M32.15 |
| E25 | Holiday, unscheduled closure, special/Muhurat session | calendar + Market-status packets; empty weekday confirmed against NIFTY → `no_session` | M32.12, M32.21 |
| E26 | Calendar has no holidays for next year | 2027 list added; health warning 30 days before the end | M32.10 |
| E27 | Index rebalance, new listing, rename | 08:45 refresh by `security_id`; backfill new member; rename keeps history | M32.24 |
| E28 | NSE-built (delisted) series | skipped by the Dhan sync; `nse-prices` refreshes them | M32.12 |
| E29 | First start with no 1-min history | per-day backfill cap; the 1-min seed is your `bars-backfill` command | M32.12 |
| E30 | Daily allotment exhausted | state `budget_exhausted`, resumes after IST midnight; bulk CLI cannot take the sync's share | M32.2 |
| E31 | Market deltas flood RT-01 | ≤ 1 delta/s per channel; order deltas stay resumable | M32.26 |
| E32 | Disk nearly full | free-space check (≥ 2 GB) before each run; atomic writes fail safe; alert | M32.13 |
| E33 | Bad bar from the API (high < low, negative volume) | `validate_ohlcv` → quarantined in the sync log, not written | M32.13 |
| E34 | User changes sync settings mid-run | applied at the next scheduler tick | M32.17 |
| E35 | Graceful shutdown during capture | lifespan flushes the open minute, releases leases | M32.11, M32.22 |
| E36 | A repair (`nse-prices`) runs while the sync appends | repairs only produce curated output from raw under the series lock; raw is never rewritten | M32.5 |
| E37 | Old rows in `%SZ` format compared with new fixed-width rows | v31 normalises the listed columns; boundary test with mixed rows | M32.9 |
| E38 | Probe or sync error text includes the token | all reports and logs pass `config.mask` / `sanitize_text`; test greps the output for the token | M32.0, M32.13 |

**Out of scope (later, recorded so it is not lost).** Moving paper/live trading onto the shared WS feed (after
OPS-1); merging the 36k small F&O files into one partitioned dataset + DuckDB; repositories for the ≈ 35 modules with
raw SQL; raw tick archive (decided against, §2).

### M33 — Data command console (every data command runnable from F6)

Status: **done 2026-12-11** (approved the same day: "execute M33 end to end, all 9 tasks"; `feat/m33-data-command-console` + `fix/m33-review` merged to `dev`, real NSE/Dhan run + backend restart re-attach verified 2026-12-12; see [status](status.md)). Owner answers (2026-12-11): a **COMMANDS tab inside F6**
(F6 split into tabs); risky / one-time commands **included behind a typed confirm** (audited); UI-started runs are
**detached and survive a server restart**; the UI audit after M33 is a **findings doc first** ([ui-audit-findings.md](ui-audit-findings.md)), fixes after approval.

**Why.** Of the 46 data commands only ~6 can be started from the UI (sync run/pause/resume/retry, instrument master,
ad-hoc ingest ≈ `fetch-history`, F&O reference sync, legacy backup). Everything else needs a terminal, and the UI
never shows the `data_runs` ledger (`GET /data/metrics` has no caller).

**Design.** One allow-listed **command catalog**; argument fields come from the `algod` argparse tree (as `cli/docgen.py`
does), so the UI form cannot drift from the CLI. A run is `algod <cmd> <argv>` started by the server as its **own process
group** (`start_new_session`, no shell, argv built only from validated fields), stdout/stderr to
`data/logs/ui/<cmd>-<utc>.log`, tracked as a `JobRunner` job of kind `command` whose pid, log path and argv live in the
existing `jobs` row (no migration). `cli.main` already writes the `data_runs` row. On server start, `command` jobs still
marked running are re-attached by pid (alive → keep tailing; gone → final state from `data_runs` exit code). Cancel =
SIGTERM to the group, SIGKILL after 20 s. Every data command already holds its own lock (bulk-fetch lock, nightly lock),
so the server pre-checks and refuses with the holder named instead of starting a run that exits 3.

**Not runnable from the UI (by nature):** `sudo pmset` (root), `db-shell` (interactive), `launchctl load/unload` of
`com.algod.api` (kills the server issuing it), `db-init` while the server runs (migrates the DB under itself; the server
already migrates at start). `make` targets are chains of `algod` commands: offered as **recipes** (`data-update` =
`nightly`; `data-nse`, `data-dhan`, `data-releases`, `data-check`, `data-fno`, `data-universe`, `data-everything` = steps run in
order by one job). Non-data commands (`signal-test`, `strategy-test`, `library`, `report`, …) are out of scope — they have
their own screens.

| Task | What | Where | Tests | Done when |
|---|---|---|---|---|
| M33.1 | **Command catalog**: per command group (Dhan / NSE & universes / F&O / Checks / Backup & jobs), source, typical duration, automated-by (nightly step / morning check / none), needs market hours, needs Dhan token, takes bulk lock, supports `--dry-run`, risk (`safe` / `confirm`); args introspected from argparse (type, choices, default, required, help, `nargs`); explicit `EXCLUDED` map with reasons | `services/command_catalog.py` | every `cli.job.DATA_COMMANDS` + check/backup command is in the catalog or `EXCLUDED`; schema matches the parser; risky set = `data-freeze-legacy`, `nse-layout migrate/finalize/compact`, `constituents-apply`, `universe-lock`, `generate-launchd` | pytest green |
| M33.2 | **Argv builder + validation**: fields → argv, unknown/extra fields refused, dates `YYYY-MM-DD`, ints in range, choices enforced, no value starting with `-` as a positional, no shell | `services/command_runner.py` | table tests incl. injection attempts (`; rm`, `--foo` as a symbol, newline) | pytest green |
| M33.3 | **Runner**: detached process group, log file, job record (pid/argv/log), live tail into job logs, progress from the command's summary lines where present, exit code → meaning (`exit_codes.py`), cancel (TERM → KILL), re-attach on start, pre-checks (lock holder, market hours, token) | `services/command_runner.py`, `jobs.py` (kind `command`), `api.py` lifespan | fake `algod` script (sleeps, prints, exits with a given code): run, tail, cancel, exit codes 0–4, server-restart re-attach, refused while locked | pytest green |
| M33.4 | **API** `CMD-01..07`: `GET /data/commands` (catalog + last run per command), `POST /data/commands/{name}/runs` (Idempotency-Key; `confirm` = typed name for risky), `GET /data/commands/runs` (history = jobs ⋈ `data_runs`, filter by command/state), `GET /data/commands/runs/{job_id}` (+ log tail, `?offset` paging), `POST …/{job_id}/cancel`, `GET /data/status` (`data_status.compose` JSON), recipes as `POST /data/recipes/{name}/runs`. Risky runs audited (`audit_log`) | `api_v1/data_commands.py`; `docs/api/reference.md`; `openapi.json`; `schema.gen.ts` | `test_api_data_commands.py`; reference/OpenAPI contract tests | pytest green, contract tests green |
| M33.5 | **F6 tabs**: HEALTH (health + sync + system strip) · COMMANDS · EXPLORE (coverage, candles, gaps, quality, ingest) · INTEGRITY (integrity, NIFTY 500 history); tab in the URL (`useUrlState`) so deep links and F-keys keep working | `views/DataPipelineView.tsx`, `views/data/*` | Vitest (tab state), existing Playwright F6 flows updated | build green |
| M33.6 | **COMMANDS tab**: left — grouped command list (badges: source, ~duration, automated, last run state + age); centre — form generated from the schema with help text, DRY RUN where supported, typed-confirm for risky; right — run console (live log tail, elapsed, exit code meaning, CANCEL); bottom — run history (`data_runs`: requests / written / failed / holes) + 7-day metrics (`GET /data/metrics`). Recipes listed above the commands | `views/data/commands/*` | Vitest: schema → form, argv preview, confirm gate; Playwright on the fake stack: run a check, see log + exit 0; cancel a long one | `make verify-all` |
| M33.7 | **Shortcuts from HEALTH**: red/amber dataset row → **FIX** (opens COMMANDS prefilled, e.g. `nse-fetch <ds> --since-last-ok`, `data-sync --once`, `margins-import`, `constituents-build`); nightly card → **RUN NOW** (`nightly`, refused while the 22:00 one runs) and per-step rerun | `views/data/HealthPanel.tsx` | Vitest (dataset → command mapping) | build green |
| M33.8 | **Small fixes found in the analysis**: default ingest dates use the UTC date (`toISOString`) instead of IST; repeated local `ist()` formatters → `utils/istTime` | `views/DataPipelineView.tsx`, `views/data/*` | Vitest (date at 00:30 IST) | build green |
| M33.9 | **Docs**: `data-commands.md` §"From the dashboard" (what runs, what is refused and why), `dashboard.md` F6 tabs, runbook (cancel / re-attach), CHANGELOG, status | docs | doc-link test | merged to `dev` |

**Edge cases.** Two UI runs of a bulk command → second refused (lock); UI run while nightly runs → refused for lock
commands, allowed for read-only checks; market-hours commands (`dhan-probe`, `option-spreads`, `margin-sample`) refused
outside the session unless the form's "outside hours" box is ticked; token expired → Dhan commands refused before
start; server restarts mid-run → re-attached; Mac reboot mid-run → job marked `interrupted` (the command resumes when
re-run); log file grows to GBs (`nse-fetch` 10 h) → tail reads only the last 64 KiB; secrets in output → the
command's own `config.mask` plus `sanitize_text` on the tail.

---

## 8. Operations track (needs a trading day, the real broker, or you)

| Id | Task | Why | How | When |
|---|---|---|---|---|
| **OPS-1** | **Real-broker verification** (status item 1) | No order, position, kill-switch or live-feed call has touched real Dhan | Dhan sandbox, or ₹-minimum size: place/modify/cancel, Super Order fill tracking, kill switch, reconcile; record in status | before M31.5 |
| **OPS-2** | **Measure option spreads** (`algod option-spreads`, open since M19) | Default 2 ticks is a guess; costs decide L01–L07 | Run 3 times on one trading day (10:00, 12:30, 14:45) for NIFTY and BANKNIFTY; set `option_spread_ticks` from the ATM±2 median; record far-OTM medians for L07 wings | before M29 runs**Partly done:** 10:00 window on 2026-12-09 and 12-10 (NIFTY ~7.5, BANKNIFTY ~55 ticks); 12:30 and 14:45 still to run; spread is now per underlying |
| **OPS-3** | **Sample F&O margins** (`algod margin-sample`, M26.5) | Backtest margin rates | `make algod ARGS="margin-sample"` in market hours (runbook) | before M29 runs**Done 2026-12-10** 11:38 IST (status item 12) |
| **OPS-4** | **Install the nightly job** (status item 10) | Data, margins, health stay fresh | `algod generate-launchd` → load `com.algod.nightly` | after M26**Done** (installed 2026-12-08; its 2026-12-09 Dhan steps failed on an expired token, see OPS-5) |
| **OPS-5** | **Dhan token renewal routine** | Token is renewed by hand; paper/live stop when it expires | Document the renewal steps in the runbook; health screen already shows expiry; decide if `renew_token` is automated (Q6) | before M31.3**Done 2026-12-10:** runbook § Dhan token renewal (renew 08:00–09:00 IST each trading day; by hand per Q6) |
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
| R11 | Dhan facts differ from the design (WS limits, `LTT` epoch, same-day intraday/options availability, when EOD bars settle) | Live capture or gap fill wrong | M32.0 probe on a trading day before Phase 3; defaults set from its report |
| R12 | Live 1-min bars disagree with official bars (snapshot feed, reconnects) | Misleading intraday view | Provisional only; replaced after the close; agreement measured daily (M32.15, M32.28) |
| R13 | Automatic sync spends the Dhan budget needed for trading or bulk fetches | Throttled trading data or stalled backfills | Shared cross-process budget with lanes and daily allotments (M32.2) |
| R14 | The raw layer becomes the only copy of data older than Dhan's 5-year window | Loss on disk failure | Incremental backup of immutable `raw/` files (M32.10) |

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
