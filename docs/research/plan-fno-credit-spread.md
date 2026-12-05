# Plan: defined-risk NIFTY credit spreads (strategy D, F&O sleeve)

Status: **draft for owner review**, 2026-12-05. Nothing here has been run. Once the owner answers §9, this plan
becomes a pre-registration (`docs/research/prereg/fno-credit-spread.md`), committed before any test.

Milestones: this is **M22** (F&O sleeve → first strategy), and it needs **M21** (drawdown breaker, stress replay)
because the §6.2 verdict cannot be PASS without the stress replay.

## 1. The idea in one paragraph

Option buyers pay more for NIFTY options than the moves that follow are worth on average (the variance risk
premium). In India the premium is earned **overnight**; intraday short-option returns are negative or insignificant
(Bhat, Pandey & Rao 2024; Garg & Vipul 2015 — see `quant-strategies-nse.md` §4.3). So the strategy sells
out-of-the-money NIFTY options, **holds them overnight**, and caps the loss on every trade by buying a further-out
option (a credit spread). It earns a small amount on most trades and loses a capped amount on a few. The risk is
negative skew: a fast market move. Defined risk and position sizing are what keep that inside the sleeve limits.

## 2. Constraints it must meet (already approved, requirements §5–§6)

| Item | Value |
|---|---|
| F&O sleeve capital | ₹1,50,000 |
| Max loss per position | 1.5 % of account = **₹7,500** (wing width − credit) × lot size |
| Concurrent positions | 1, at most 2 |
| Backtest max drawdown | ≤ ⅔ × 20 % sleeve stop = **13.3 % (₹20,000)** |
| Walk-forward OOS net Sharpe | ≥ 0.8, skew disclosed |
| Trades | ≥ 80 in the research window |
| Regime | positive after Oct 2024 (SEBI's new F&O rules) and in ≥ 2 of 3 sub-periods |
| Also | Deflated Sharpe ≥ 0.95 (true trial count), PBO ≤ 0.2, profitable at 2× costs, ±20 % parameter plateau, stress replay without breaching the sleeve stop |
| Hold-out | 2025-12-01 → end of data, locked; one run after §6.2 passes |

What the ₹7,500 cap means: with today's lot size, the wing (gap between the sold and bought strikes) can be only
about 100–150 points after the credit. That is narrow, so costs per leg matter a lot (§6).

## 3. Strategy rules (to be fixed in the prereg)

| Rule | Proposed default | Searched in the grid? |
|---|---|---|
| Underlying | NIFTY only | no |
| Expiry | nearest **weekly** expiry (gives ≥ 80 trades in ~4 years; monthly would give ~50) | no (owner choice, §9) |
| Structure | **iron condor** (put spread + call spread, same expiry); put-spread-only as a second, separately counted variant | variant |
| Short strike | by delta: 0.10 / 0.15 / 0.20 | yes |
| Wing | as wide as the ₹7,500 cap allows, rounded to the strike step | derived |
| Entry | fixed day and time, e.g. entry DTE 3/4/5 at 15:00 (after the open's noise, before the overnight hold) | yes |
| Profit exit | buy back at 50 % of the credit | no |
| Stop | spread worth 2× the credit, checked on 5-minute bars | yes (1.5× / 2× / 2.5×) |
| Time exit | close at 15:00 the session **before** expiry day (avoids expiry-day gamma and the extra 2 % ELM) | no (owner choice, §9) |
| Gates (max 3, each counted) | (1) skip if India VIX is above its own 1-year 90th percentile; (2) skip event days (Union Budget, RBI policy, election results) in the holding window | fixed |
| Sizing | 1 lot; never more than the ₹7,500 cap | no |

Grid: 3 deltas × 3 entry DTEs × 3 stops = **27 points** per structure (same size as eq-sleeve). Two structures → 54
trials, all counted in the Deflated Sharpe.

## 4. The signal for this strategy

The strategy's edge depends on one quantity: **is implied volatility above the volatility that follows?** The
signal tested first, on its own:

- **`vrp-nifty`**: India VIX (30-day implied) minus NIFTY's realised volatility over the last 20 sessions.
- Claim to test: the higher the signal, the better the next week's short-premium return.
- Test: rank correlation of the signal with next week's return of a plain, fixed short ATM straddle (computed from the
  option data), same t ≥ 3, fold-sign and decay rules as §6.1.

The signal tooling only handles cross-sectional signals (ranking many stocks). One underlying needs a **time-series
mode** (correlation over time, overlapping returns corrected). This is a small, generic addition to
`research/signal_eval.py`; it never names this strategy.

If `vrp-nifty` passes, it becomes a third gate ("trade only when the signal is above its median"). If it fails, the
strategy is still tested **without** it: the premium may exist even if its size can't be timed. That decision is
fixed now so the test result can't influence it.

## 5. Data

| Source | Covers | Use | State |
|---|---|---|---|
| Dhan expired options (`/charts/rollingoption`), 1- or 5-minute, ATM ±10 strikes, with IV and OI | ~Dec 2021 → now | **Main backtest**: entries, stops, exits on intraday bars | Only expiry day + day before cached (ATM ±2). **Need:** every session of every weekly expiry, ATM ±10, CE and PE; long fetch (hours), resumable |
| NSE F&O bhavcopy (daily, every strike, settle price, OI) | have Dec 2021 →; NSE archive goes back to 2000s | Long-history check of the daily rules (2011 →), and the **stress replay** | **Need:** back-fill 2011 → 2021 |
| India VIX, NIFTY daily/5-min | have | signal, gates, realised vol | done |
| Event calendar (`data/events.py`) | partial | gate (2) | **Need:** confirm Budget / RBI / election dates 2011 → |

Two limits to know about:
- **ATM ±10 only (Dhan):** with 50-point strikes, the visible range is ±500 points. A 0.10-delta short strike plus
  its wing must sit inside that, or the backtest can't price it. The plan checks this coverage before the run and
  drops grid points that fall outside, recording which ones.
- **Dhan's 5 years miss the March 2020 crash.** That's why the stress replay uses NSE daily data back to 2011
  (2015–16, 2020) and does not rely on the minute data.

## 6. Costs (the main risk to the result)

Per round trip, a 4-leg condor pays brokerage on 8 orders (₹160 + GST), STT 0.15 % of premium sold, exchange charges,
and the bid-ask spread on every leg. On a narrow 100–150-point wing that collects a small credit, these can take a
large share of the edge. Before the test:

1. **Measure the option spread** on a live trading day (`algod option-spreads`, open item since M19). The default of 2
   ticks is unmeasured, and cheap far-OTM options are where it matters most.
2. F&O stamp duty is still secondary-sourced (status item 3); the 2× cost test covers that uncertainty.

## 7. Work packages, in order

| # | Work | Where | Done when |
|---|---|---|---|
| 0 | Measure option spreads on a trading day; set the default | `algod option-spreads` | median ATM ±2 spread recorded in settings + status |
| 1 | Back-fill Dhan weekly options (all sessions, ATM ±10) Dec 2021 →; NSE F&O bhavcopy 2011 → 2021 | `data/` fetchers, Makefile target | data-check report clean; coverage of each grid point reported |
| 2 | Time-series signal evaluation mode, with tests on a toy series | `research/signal_eval.py` | hand-computed result reproduced |
| 3 | `vrp-nifty` signal + prereg; run once; owner accepts or not | `strategies/_shared/signals/`, `docs/research/prereg/` | ledger row + report |
| 4 | **M21**: drawdown breaker (account / sleeve), F&O max-loss sizing, stress replay report, ES in analytics | `execution/`, `research/` | negative tests; stress replay usable by the gate |
| 5 | Plugin `fno-credit-spread` (structure, delta strikes via `ctx.contracts.by_delta`, atomic leg groups, exits) | `strategies/` | unit + engine tests; one hand-checked trade on real data |
| 6 | Wire `algod strategy-test` for an F&O plugin (it reads an equity universe today) | `cli.py` | gate runs on the plugin |
| 7 | Prereg `fno-credit-spread` → owner approval → one §6.2 run | `docs/research/prereg/` | ledger rows, report, verdict |
| 8 | If PASS: one hold-out run (§6.3); if PASS, M7 paper (20 sessions) | — | — |

Rough effort: 0–3 about a session plus the data fetch running overnight; 4 one session; 5–7 one to two sessions.

## 8. What would make us stop early

- The coverage check shows most grid points fall outside Dhan's ATM ±10: switch the main test to daily NSE data
  (the owner decides; recorded).
- Measured spreads make the round-trip cost larger than the median credit at the chosen deltas: record it as
  infeasible at this size, without running the backtest.
- §6.2 fails: the prereg ends, as with eq-sleeve. A new attempt needs a new prereg.

## 9. Decisions for the owner

1. **Expiry:** weekly (recommended, enough trades) or monthly.
2. **Structure:** iron condor plus put-spread variant (recommended), or condor only (fewer trials).
3. **Expiry day:** exit the session before (recommended), or hold to expiry.
4. **Data:** approve the overnight back-fills in work package 1.
5. **Order:** M21 alongside work packages 1–3 (recommended), or M21 first.
