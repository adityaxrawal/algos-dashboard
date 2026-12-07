# ROADMAP

Evidence for "done" is a test name or a command, not a claim. See [status](status.md) for open items.

| # | Milestone | Acceptance (short) | State / evidence |
|---|---|---|---|
| M0 | Platform reset | strategies removed, platform generic | done — `pre-strip-snapshot` tag |
| M1 | Data layer | schema migrations fresh + upgrade; ingest/coverage/gaps/quality | done — `test_m1_data_layer.py` |
| M2 | Broker & system | BRK-01..04, SYS-*, RT-01 snapshot/delta/resume/heartbeat | done — `test_m2_broker_system.py` |
| M3 | Account, instruments, watchlists | cache-first account blocks, reconciliation banner, watchlist CRUD | done — `test_m3_account_watchlists.py` |
| M4 | Backtest API | 202 + hashes + byte-identical re-run; property + golden tests; costs | done; cost verification partial (below) |
| M5 | Lab UI + paper trading | schema forms, clone/compare/CSV; start/pause/resume/stop + heartbeat; fills show price/slippage/costs; kill switch logged; WS resume without loss/duplicates | done — `test_deployments*.py`, `test_deployments_realtime.py`, Playwright flows |
| M6 | Live trading | start refused unless each gate holds; kill switch mid-order halts the order path; restart reconciliation; zero client-side 429s at the limit + DH-904 backoff; first plugin passes the quality bar | built + tested on the fake Dhan — `test_live_m6.py`, `test_dhan_rate_limit.py`, `test_plugin_*.py` |
| M7 | Strategies, one at a time | per plugin: quality bar → golden → 20 paper sessions → promotion review → live at minimum size | gate enforced in code; elapsed sessions are external |

## Platform-completeness track (M8–M15) — decided 2026-12-01

Goal: the dashboard needs no new features once strategy work (M7) starts. Source of the gap list: audit of the engine
against quant-desk needs. **Decisions (owner):** stops/targets/trailing are **strategy-managed** (platform supplies a
toolkit, the engine fills stop orders gap-aware); real expired-options history via Dhan `/charts/rollingoption`;
corporate actions: verify whether Dhan history is adjusted, else ingest NSE corporate-action files; one branch per
milestone (`feat/mN-…` off `dev`), merged to `dev` after `make verify-all`, all branches re-synced to `dev` after.

| # | Milestone | Scope (acceptance = a named test or command) | State |
|---|---|---|---|
| M8 | Sizing & execution realism | `SizingConfig` (fixed qty / fixed ₹ / % equity / vol-target / risk-per-trade) selectable in UI and exposed to strategies as `ctx.sizing`; stop toolkit for strategies (trailing, breakeven, time stop, bracket helper); fill model (fill price, latency bars, volume-participation cap, vol-scaled slippage, spread); request/API/UI/OpenAPI | done — `test_sizing*.py`, `test_stop_toolkit.py`, `test_fill_model.py`, Vitest, Playwright F4/F1 |
| M9 | Research rigor | optimizer (grid/random, seeded, cancellable), walk-forward (rolling/anchored, purge/embargo), Deflated Sharpe, PBO, plateau score, hold-out, Monte Carlo (shuffle + bootstrap + block); UI (F12) | done — `test_research_*.py`, Vitest, Playwright F12 |
| M10 | Analytics & drift | rolling/benchmark-relative metrics, regime breakdown, MAE/MFE, gross-vs-net cost attribution, backtest-vs-paper-vs-live drift report (BT-12, DEP-13; F4 analytics panel, F1 DRIFT tab) | done — `test_analytics*.py`, `test_drift.py`, Vitest, Playwright |
| M11 | Data integrity | corporate actions as a **volume-basis** fix (Dhan prices are already adjusted — verified live; daily volume is raw), point-in-time universes, liquidity filters, scanner (MD-07..10, UNI-01..05; F6 panel; migration v11) | done — `test_corporate_actions*.py`, `test_universe*.py`, Vitest, Playwright F6 |
| M12 | F&O backtesting | futures/options/multi-leg in the backtest request; expiry + lot-size history; real expired-options ingest (`/charts/rollingoption`, modelled as fallback); leg resolver (ATM/offset/delta/absolute); editable margin approximation (backtest) + Dhan `/margincalculator` pre-check on live entries; `ctx.contracts` chain API; reference tables (lot sizes, expiry rules; migration v12); FNO-01..07; F8 FNO tab | **done for backtests** — `test_fno_*.py`, `test_engine_fno.py`, `test_contract_book.py`, `test_live_margin_check.py`. **Not built:** paper/live dynamic chain + symbol mapping, Greeks/payoff screens, option analytics | 
| M13 | Portfolio layer | portfolio-level risk across deployments (exposure, concentration, correlation, net beta), capital allocation between strategies, process-per-deployment isolation | **done** — `test_portfolio_limits.py`, `test_isolation.py` (13 tests incl. real child processes), Playwright in both modes; default stays `thread`, switch with `DEPLOYMENT_ISOLATION=process` |
| M14 | Execution upgrades | target-position helper (a failed position read is never treated as flat), strategy-driven cancel + partial fills that keep working, Dhan Super Order (optional per strategy; emulated in backtest/paper) | done — `test_execution_upgrades.py`, `test_bracket_*.py`, `test_super_order.py`; live Super Order verified against the fake Dhan only |
| M15 | Tier 3 | strategy scaffold generator, research notebook mode, daily/weekly report | done |
| M16 | Follow-ups (owner, 2026-12-02) | remove the alt-data store · isolation defaults to `process` · verify F&O reference data against the Dhan master (FNO-08) · **F&O in paper/live** (Dhan-master contracts, option-chain OI/IV, short-option margin, index expiry exit, per-deployment `allow_overnight`) | done (fake Dhan only for live) |

### Owner decisions for M12–M15 (2026-12-02)

| Topic | Decision |
|---|---|
| M12 scope | Index **and stock** F&O (futures + options) |
| Short options | Allowed in backtests, gated by margin checks; undefined-risk positions flagged in results |
| Margin | Backtests: **editable % of notional per product** (Settings). Live/paper: call **Dhan margin calculator per entry** |
| F&O history | **On-demand per backtest**, fetched from Dhan and cached (no big up-front ingest) |
| Lot sizes | Editable history table seeded by us, every entry marked verified/unverified |
| Expiry | Stock F&O positions auto-closed N days before expiry and counted/flagged (no physical-settlement modelling); index F&O cash-settles |
| M13 capital | Per-deployment budget + a global cap across active deployments |
| M13 portfolio caps | **One-symbol concentration cap** across all deployments (blank = off) |
| M13 isolation | **Process-per-deployment**, built now |
| M14 Super Order | Optional per strategy: Dhan Super Order live, emulated in backtest/paper; default stays separate protective stops |
| M14 partial fills | Remainder stays working until the strategy cancels |
| M15 scaffold | `algod new-strategy` CLI + F2 dialog; plain Python plugins remain the base path |
| M15 notebooks | `algo_dashboard.research.notebook` helper + example notebooks (Jupyter optional) |
| M15 alt data | Built then **removed on owner request (2026-12-02)**: the data-series store, `ctx.series`, SER-* endpoints and UI are gone; migration v14 stays (append-only) and v15 drops its table. Dhan has no market-wide FII/DII feed |
| M15 reports | HTML email via the SMTP outbox + in-app page |

## Quant system track (M17–M23) — decided 2026-12-03

Spec: [quant system requirements](quant-system-requirements.md) (QS-* ids, owner decisions D1–D9, pass/fail
thresholds §6). Order matters: research tooling before strategies; F&O engine fixes before any F&O result is trusted.
M21 can run alongside M20 research but must be done before any strategy goes live.

| # | Milestone | Scope (acceptance = a named test or command) | State |
|---|---|---|---|
| M17 | Data extension | QS-DATA-05..09: India VIX stored; NSE archives (bhavcopy + delivery %, index constituent changes, F&O ban list, participant OI, pre-2024 holidays) each fetched, stored raw, parsed, quality-checked, with point-in-time dates; official NIFTY close check; versioned signal store; quality report per dataset; tests per dataset | **done** — `test_nse_archives.py`, `test_constituents.py`, `test_index_close_check.py`, `test_signal_store.py`, `test_calendar_history.py`; migrations v16–v17. Real NSE back-fill 2021-01-01→2026-12-02 (bhavcopy) checked: derived holidays reproduce every official 2024–26 holiday and found 4 the calendar lacked. Full back-fill checked 2026-12-04 (one empty NSE file left); close check against real Dhan bars: 0 mismatches in 3,564 days. NIFTY 500 change log reviewed 2026-12-04: 1,751 changes from 2011-02-08 (`changes.csv` = draft + `corrections.csv` via `constituents-apply`), 2 conflicts open (BALKRISIND, MUNJALSHOW; no release on file); point-in-time universe 2011→ built with renames followed |
| M18 | Signal research workflow | QS-SIG-01..07: signal contract + lookahead test; evaluation report (IC, t-stat, decay, quantile spread, turnover, net-of-cost) reproduces hand-computed IC on a toy signal; overlap check; research ledger; accepted-signal register; enforced hold-out | **done** 2026-12-04 — `research/signals.py`, `signal_eval.py`, `ledger.py`, `register.py`, `holdout.py`, `panel.py`; reference signal `strategies/_shared/signals/momentum.py`; `algod signal-test` / `signal-accept`; `test_signal_research.py` (toy IC 0.8 / −1.0 / 0.6 reproduced). Workflow: `docs/research/README.md`; skill `signal-research` |
| M19 | F&O engine correctness | QS-STR-06..09, QS-DATA-04/07: expiry settlement at official close with exercise STT; spread in ticks; delta in `ctx`; atomic multi-leg; golden tests on a known expiry | **done** 2026-12-05 — backtest (`test_m19_fno_engine.py`, golden 27 Jun 2024), paper/live leg groups (`test_m19_live_legs.py`), real-data checks: settlement = NSE's on 442 expiries, Dhan expiry-day bars for 262 NIFTY expiries, reference data verified (status item 8). **Open:** measure the option spread on a trading day (`algod option-spreads`) |
| M20 | Equity sleeve → first strategy | QS-STR-01..04: 2–4 signals pass §6.1; one plugin passes §6.2–6.3 (intraday, multi-day and monthly horizons all candidates, D3); enters M7 paper | **signals done, strategy failed** 2026-12-05 — 5 preregistered signals: `momentum-12-1`, `low-vol-252`, `high-52w` pass §6.1 and are accepted; `reversal-5d` and `intraday-mom-20` fail on costs (code removed 2026-12-05; records kept). QS-STR-01..04 built (`strategies/_shared/portfolio.py`, plugin `equity-sleeve`), `algod strategy-test` (§6.2 gate). Prereg `eq-sleeve` **FAILS** §6.2: walk-forward OOS Sharpe 0.27, PBO 0.39, max DD 21.8 % (limit 10 %); closed, no hold-out run. **Open:** no equity plugin enters paper; a further attempt needs a new prereg (owner decision) |
| M21 | Portfolio risk | QS-RISK-03, 05..07: drawdown breaker (account 15 %, equity sleeve 15 %, F&O sleeve 20 %) with negative tests; F&O max-loss sizing; stress replay report; ES in analytics | **done** 2026-12-08 — drawdown breakers on **live** deployments only (owner decision), evaluated every 15 s by the deployment monitor; a trip alerts once and pauses running live deployments in scope; live start/resume refused while tripped; typed `RELEASE-<SCOPE>` + reason, audited (`test_m21_drawdown_breakers.py`, Playwright MIS-4 flow). QS-RISK-05: the risk gate sizes an F&O leg group by its max loss at expiry (`max_loss_per_structure_inr`, backtest and paper/live, undefined risk refused while set; `test_m21_structure_max_loss.py`). QS-RISK-06: `research/stress.py` — named days, the data's largest gap opens, ±5/±10 % gap shocks (options repriced off the shocked spot) — is check 9 of `algod strategy-test` (`--sleeve-stop`, default 1.5 × `--dd-limit`; `test_m21_stress_replay.py`). ES 95 % in backtest analytics and in drift. **Limit:** a named day is replayed only when the research data covers it; F&O data starts Dec 2021, so the Mar 2020 replay for M22 needs the NSE back-fill in its plan |
| M22 | F&O sleeve → first strategy | QS-STR-05, 10: one plugin passes §6.2–6.3 on the corrected engine; enters M7 paper | **plan drafted** 2026-12-05 — defined-risk NIFTY credit spreads, signal `vrp-nifty` tested inside the strategy ([plan](../research/plan-fno-credit-spread.md)); awaiting owner decisions (§9 of the plan) |
| M23 | Monitoring | QS-MON-02, 04, 05: edge-decay monitor with alerts and auto-halving; sleeve and signal sections in reports; intervention reasons in the journal | not started |

## Cross-cutting (all done unless noted)

CI (lint, import sweep, strategy-agnostic check, OpenAPI drift, Vitest, build, Playwright; audits advisory) ·
OpenAPI-generated TS types (`npm run gen:api`) · Idempotency-Key on every mutation of orders/deployments/risk ·
audit log for every live action. **Not done:** pytest in CI (tests untracked by decision), process-per-deployment.

## Per-plugin checklist (M7)

1. `backend/tests/test_plugin_contract.py` passes automatically for the new id (params schema, determinism, no lookahead,
   intents valid, committed golden fixture).
2. Written hypothesis (template in `01-getting-started.md`).
3. ≥ 20 paper sessions → F2 shows the count → review recorded (approve/reject, reviewer, notes).
4. Live at minimum size via the F1 typed flow; raise `max_position_value` only deliberately (audited).
