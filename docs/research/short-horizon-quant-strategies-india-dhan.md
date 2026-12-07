# Short-horizon quant strategies in Indian markets: what professionals run, and what a retail Dhan account can copy

Research note, written 2026-12-03. Write-up only, no code changed. Researched independently of the two earlier
notes in this folder (only their headings were looked at, to match the format). Read them side by side and treat
any disagreement as something to check.

**Scope.** Three questions:

1. Which short-horizon (intraday to a few days) quant strategies do professional traders actually run on NSE?
2. Which of them can an individual replicate through the **Dhan Trading + Data APIs**?
3. How far can **this dashboard**, as built on 2026-12-03, run them today?

**How to read it.** **Evidence says** is cited (§9). **My assessment** is judgement. Cost figures are **my
calculations** with the repo's own `backtest/costs.py` (charges only; slippage is extra). Where a source is a
preprint, an abstract or a secondary write-up rather than the primary document, it says so.

**Assumed owner constraints** (taken from the header of the companion notes, not re-confirmed; see §8):
live capital about ₹5 lakh; instruments include equity cash, index/stock futures, option buying and hedged
option selling; maximum drawdown 10–20 %.

---

## 1. Summary

### The short answer

- **Most of the money professionals make on NSE comes from speed, market making and scale.** SEBI's FY26 study:
  proprietary traders made about ₹44,000 crore gross and FPIs about ₹14,000 crore, and "99% of profits for FPIs
  and Proprietary traders were made by 'Algo entities'" (SEBI PR 50/2026, 20 Aug 2026). Individuals lost about
  ₹91,685 crore net, and 87.7 % of them lost money.
- **None of that core business can be copied through a retail broker API.** Dhan allows 10 orders a second, quotes
  at 1 request a second, and orders only from a whitelisted static IP. Those limits rule out market making,
  latency arbitrage and order-book signals.
- **What remains possible is a set of bar-based strategies that professionals also run, usually at larger size:**
  intraday index trend, defined-risk index option selling (the variance risk premium), opening-range breakouts
  on "stocks in play", index-rebalance events and futures pairs. India-specific evidence for each one is thin,
  so each must earn its place in this platform's own walk-forward and promotion gate.

### Ranked shortlist: replicable on Dhan, fit for this platform

| Rank | Strategy | Edge source | India evidence | Dhan replicable? | Platform today | Main risk |
|---|---|---|---|---|---|---|
| 1 | **Intraday index trend** on NIFTY futures (noise-band / first-half-hour momentum) | Late-day order flow, hedging and trend-following | **Weak.** US/developed-market papers only; no peer-reviewed NIFTY study found | ✅ Easy: 1-min bars, 1 lot, a few orders a day | ✅ Runs now (INTRADAY futures, Super Order brackets, time stop) | 1 lot ≈ ₹17 L notional against ₹5 L capital; edge may be gone after costs |
| 2 | **Defined-risk index option selling** (iron condor / wide strangle with wings, positional) | Variance risk premium; returns concentrated **overnight** | **Moderate.** VRP measured on NIFTY (preprint); day-night asymmetry (peer-reviewed); SEBI: option sellers were the only group with positive median ROCE in FY26 | ✅ With about ₹1.5–3 L margin per hedged set | ⚠️ Mostly: chain, OI/IV, margin check and expiry exits exist; **delta is not exposed to strategies**; legs go one by one | Tail loss; regulatory changes; higher STT since Apr 2026 |
| 3 | **Opening-range breakout on "stocks in play"** (intraday cash) | News- or volume-driven trend in individual stocks | **None for India.** US paper, Sharpe 2.81 before replication | ✅ Easy: one scan, a few orders | ⚠️ Runs per symbol. A daily "in play" universe needs a pre-open volume scan the platform does not do yet | Costs on small tickets; crowded |
| 4 | **NIFTY index-rebalance event** (buy inclusions on announcement, exit before or at effective date) | Forced passive flows | **Moderate but old:** event studies 2000–2016, +1.8 % over 10 days, reverses within 60 days | ✅ A few trades a year | ❌ Needs an event calendar input (the alt-data store was removed) | Small sample; the effect may be arbitraged away |
| 5 | **Pairs / stat arb via stock futures** | Mean reversion of co-moving stocks | **Mixed:** daily NSE stock-futures study profitable to 2017; 5-min retail replications lose after costs | ⚠️ Capital-heavy: two stock-futures lots ≈ ₹10 L+ notional | ⚠️ Multi-symbol works; no atomic two-leg entry | Leg risk; pairs break apart |

### Considered and not replicable (or not worth it) on retail Dhan

| Strategy | Why not |
|---|---|
| Index-option **market making**; latency/index arbitrage | Needs colocation, microsecond speed and exchange-level order rates. Dhan caps orders at 10 a second |
| **Expiry-day index flow trading** | The style at the centre of SEBI's 2025 Jane Street interim order; needs huge capital; regulatory risk |
| **Dispersion / volatility arbitrage** at scale | Many legs, cross-margin offsets and cheap financing that retail does not get |
| **Order-book (depth) signals** | Dhan streams 20/200-level depth, but this platform polls snapshots and has no tick/depth history to backtest on |
| **Cash-and-carry arbitrage** | Replicable, but arbitrage funds already return about 6.4–7.4 % a year; not worth the build |

### My lean (for discussion, not a decision)

Build **rank 1** first. It is the smallest plugin, uses features the platform already has, and is a clean test of
whether the backtest, paper and live paths agree. In parallel, close the two gaps that block **rank 2** (delta in
`ctx`, multi-leg entry). Treat ranks 3–5 as research backlog.

---

## 2. Dashboard state (what the platform can run on 2026-12-03)

Read from `docs/project/status.md`, `docs/project/roadmap.md` (since replaced by `plan.md`), `docs/guides/strategy-plugins.md` and the code.

| Area | State | Consequence for strategy choice |
|---|---|---|
| Milestones | M0–M16 built. M7 (real strategies) is next; only `reference-sma` exists | Every candidate here is a new plugin under `strategies/` |
| Live path | Tested against the **fake Dhan only**. Only read-only history calls have touched real Dhan | First real orders need sandbox or minimum size (status §Open 1) |
| Strategy API | `on_bar` on **completed bars**; `ctx.history`, `daily_history`, `positions`, `contracts`; sizing via `ctx.size` | Anything sub-minute is out. 1-min and up is in |
| Live data | `execution/feed.py` **polls REST quotes** (`fetch`); option chains polled on an interval (default 20 s) | Fine for 1–5-min bars. Dhan's WebSocket feed and 20/200-level depth are unused |
| History | Dhan intraday 1/5/15/25/60-min bars, last 5 years; daily since inception; expired options (rolling, ATM ±10 strikes, with IV/OI) | Enough to backtest ranks 1–5. No tick or order-book history |
| Execution | Every order passes `execution/risk.py`; Super Order brackets (emulated in backtest/paper); `target_position_intent`; partial fills | Good for single-leg intraday entries with exchange-side stops |
| F&O | Backtest + paper + live (M16): Dhan-master contracts, `ctx.contracts` (spot, chain, atm, nearest_expiry), OI/IV optional, short-option margin, index expiry exit | Option selling is mostly supported. `bs_greeks` exists in `backtest/options_model.py`, but **strategies see no delta**; no Greeks/payoff screens |
| Multi-leg | Legs are separate intents. I found no use of Dhan's multi-order/basket endpoint in `execution/` | Spread and pair entries carry leg risk |
| Research | Optimiser, walk-forward, Deflated Sharpe, PBO, Monte Carlo, drift report | The right tools to reject weak edges before paper |
| Gates | 20 qualifying paper sessions + review before live; live minimum 1 lot or ₹50,000 | Minimum about 4–6 weeks per strategy before live |
| Costs | Equity rates verified; **F&O exchange charges unverified**; Budget 2026 STT (futures 0.05 %, options 0.15 %) modelled | Option-heavy results carry a cost-model caveat until a contract note reconciles |

---

## 3. What professional quants run on NSE

### Evidence says

- **Who earns.** Proprietary traders (which, per SEBI, include global firms trading in a proprietary capacity in
  India) recorded the highest gross trading profit, about ₹44,000 crore in FY26. FPIs made about ₹14,000 crore. 99 %
  of FPI and prop profits went to "Algo entities", defined as entities with at least one algorithmic trade
  in the year (SEBI PR 50/2026).
- **Where the activity is.** About 59 % of index-options turnover is in contracts expiring the same day (0DTE), 75 %
  within one day and 97 % within one week (SEBI PR 50/2026). Algos made up about 69 % of equity-derivatives turnover
  in Q1 FY26 and over 50 % of cash turnover in FY25 (NSE Market Pulse figures as reported by Business Standard and
  secondary summaries; not read in the original NSE PDF).
- **Retail outcomes.** 87.7 % of individuals lost money in FY26; average loss about ₹1.17 lakh; 92 % of losses came
  from options. About 97 % of individuals mostly *bought* options; the roughly 2 % who mostly *sold* options were the
  only group with a positive median return on capital employed. Higher trading intensity went with higher loss
  rates (SEBI PR 50/2026).
- **Who the firms are.** Global firms (Jane Street, Optiver, Citadel Securities, Tower and others) plus domestic
  ones (Graviton, Quadeye, iRage, AlphaGrep, NK Securities and others) run the index-options market-making and
  arbitrage business (Bloomberg, Jul 2024; press profiles). None publishes its strategies, so the list below is
  inferred from regulatory records and market structure, not disclosed.
- **One documented example.** SEBI's interim order of 3 Jul 2025 against Jane Street describes a two-part pattern on
  expiry days. In the morning the entities bought Bank Nifty stocks and futures while holding large short option
  positions; after noon they sold to push the index down into the close. SEBI ordered a ₹4,844 crore impound. The
  order is interim and disputed. It shows what expiry-day index flow trading at scale looks like, and that SEBI
  watches it.

### What professional strategies look like (my assessment, grounded in the above)

| Family | Horizon | What it needs | Run by |
|---|---|---|---|
| Index-options market making (quote both sides, hedge delta in futures) | Seconds to minutes | Colocation, low latency, exchange order rates, large capital | Global and domestic HFT props |
| Cross-venue / cash-futures-options arbitrage | Milliseconds to seconds | Same | Same |
| Expiry-day volatility and flow trading | Intraday on expiry | Very large capital in cash, futures and options | Largest props (and the subject of SEBI scrutiny) |
| Variance risk premium (systematic option selling, delta-hedged or defined-risk) | Overnight to a week | Option chain, Greeks, margin | Props, HNI desks, PMS/AIF funds |
| Intraday trend / momentum on index futures | Minutes to hours | Bars, fast execution | Prop desks, CTAs |
| Statistical arbitrage / pairs in stock futures | Hours to days | Universe, futures to short | Prop desks, quant AIFs |
| Event-driven (index rebalances, results, F&O ban list) | Days | Event calendars, borrow or futures | Event desks, AIFs |
| Cash-futures arbitrage (cash & carry) | Days to a month | Low-cost funding | Arbitrage mutual funds |

---

## 4. The rules and costs every candidate must clear

### 4.1 Retail algo regulation

**Evidence says**

- SEBI circular of 4 Feb 2025 (SEBI/HO/MIRSD/MIRSD-PoD/P/CIR/2025/0000013): brokers must allow API access "only
  through a unique vendor client specific API key and static IP whitelisted by the broker", with OAuth and two-factor
  authentication. Algos written by retail investors themselves need exchange registration "only if they cross the
  specified order per second threshold". All API algo orders are tagged with an exchange-issued identifier.
- SEBI circular of 30 Sep 2025 (…/CIR/2025/132) set a glide path. The framework "will be applicable for all stock
  brokers" from **1 Apr 2026**.
- NSE set the threshold at **10 orders per second** per exchange segment. Below it, orders still carry a generic
  algo ID (NSE operational modalities of 22 Jul 2025 and FAQ; I read only secondary summaries plus the FAQ listing).
- Dhan's own docs: order APIs are capped at **10 requests/second, 7,000/day**; order placement, modification and
  cancellation require static IP whitelisting; order payloads carry an `algoId` field.

**My assessment.** All five ranked strategies send a handful of orders a day, far below 10 per second, so they stay
in the unregistered "generic algo ID" lane. The platform's pre-flight already checks the static IP. Nothing in this
note needs exchange registration.

### 4.2 Structure of the F&O market since 2024

**Evidence says**

- SEBI circular of 1 Oct 2024: minimum index-derivative contract value raised to ₹15 lakh; **one weekly expiry per
  exchange** on one benchmark index; upfront premium collection; expiry-day margin changes; intraday monitoring of
  position limits.
- NIFTY weekly and monthly expiry moved to **Tuesday** from 1 Sep 2025 (NSE circular, June 2025, as reported).
  The repo's lot size is 65 (`data/instruments.py`, citing NSE/FAOP/70616).
- SEBI, May 2025: open interest measured **delta-based** (futures-equivalent); pre-open session for current-month
  futures from Dec 2025.
- Budget 2026: STT on futures sales 0.02 % → **0.05 %**, on option premium sales 0.10 % → **0.15 %**, effective
  1 Apr 2026 (press and broker sources; Finance Act text not read). The repo models these rates.

### 4.3 Round-trip charges on this platform (my calculations, `backtest/costs.py`, charges only)

| Trade | Notional | Charges | bps of notional |
|---|---|---|---|
| Equity intraday, ₹1,000 × 200 | ₹2,00,000 | ₹118 | 5.9 |
| Equity intraday, ₹1,000 × 50 | ₹50,000 | ₹53 | 10.6 |
| Equity delivery (CNC), ₹1,000 × 100 | ₹1,00,000 | ₹237 | 23.7 |
| NIFTY future, 1 lot (26,000 × 65) | ₹16,90,000 | ₹1,003 | 5.9 |
| Stock future, ₹1,000 × 500 | ₹5,00,000 | ₹330 | 6.6 |
| NIFTY option, ₹150 premium × 65, buy then sell | ₹9,750 premium | ₹70 | **72 bps of premium** |

Add slippage: the platform default is 5 bps per side. So an intraday strategy needs a gross edge of roughly
**15–20 bps per round trip** just to break even. For options the hurdle is measured against premium, which
punishes cheap far-OTM strikes the hardest.

---

## 5. Candidates in detail

### 5.1 Intraday index trend on NIFTY futures (rank 1)

**Idea.** When the index leaves its usual intraday range early in the session, ride the move with a trailing stop
and close before the end of the day. A simpler variant goes long or short in the last half-hour in the direction
of the first half-hour.

**Evidence says**

- Gao, Han, Li & Zhou (2018, *Journal of Financial Economics*): on SPY 1993–2013, the first half-hour return
  predicts the last half-hour return, more strongly on high-volatility days.
- Li et al. (international sample): predictability in 12 of 16 developed markets. India was not in the sample.
- Zarattini, Aziz & Barbon (2024, SFI WP 24-97, SSRN 4824172): a "noise area" band from the prior 14 days'
  intraday moves, entries when price leaves it, trailing stops. On SPY 2007–early 2024 it returned 19.6 % a year
  net, Sharpe 1.33 (authors' abstract).
- An independent replication (blog, not peer-reviewed) found the first-half-hour effect **did not hold** on SPY/DIA
  out of sample after costs.
- **No peer-reviewed NIFTY study** turned up. The only India item was an unattributed document on Scribd.

**My assessment.** This is the cleanest test bed for the platform, not a proven edge. Breakeven is about
6 bps of charges plus slippage per round trip, and one lot is about ₹17 lakh notional, roughly 3.4× ₹5 lakh
capital. That is real leverage: a 1 % adverse NIFTY move costs about ₹17,000, or 3.4 % of capital. Use the Super
Order stop and the platform's daily loss limit.

**Dhan / platform fit.** ✅ 1-min NIFTY futures bars (5 years), INTRADAY product, Super Order bracket with
trailing stop, `time_stop_due` for the square-off. Continuous futures for backtests exist (`data/continuous.py`).

### 5.2 Defined-risk index option selling (rank 2)

**Idea.** Sell NIFTY weekly or next-week options as an iron condor or a strangle with bought wings, holding
**overnight**, with fixed delta or premium bands and stop rules. The premium collected is compensation for crash
risk.

**Evidence says**

- Angarkhe (2026, SSRN preprint): India VIX exceeded the next 30 days' realised volatility by **3.26 vol points**
  on average over 2008–2026, on 82 % of days. For weekly options, ATM implied volatility exceeded realised-to-expiry
  by 2.22 points. **42 % of realised variance comes overnight.** The premium is "paid for tail risk".
- Bhat (2024, *Journal of Futures Markets*): short NIFTY option strategies earn positive **overnight** returns and
  negative **intraday** returns, robust across categories, weaker on jump days.
- SEBI PR 50/2026: mostly-option-seller individuals were the only strategy group with positive median return on
  capital employed in FY26.
- Other VRP studies on NIFTY (daily-data journal article; Vaasa working paper) agree the premium is positive;
  estimates range from about 2 to 3.3 vol points.

**My assessment.** This has the strongest India-specific evidence of any candidate here, and the costs that
matter most are the ones a backtest underrates: gaps, tail days and regulatory shocks. Bhat's finding argues for
**positional, not intraday** selling. Intraday short straddles collect the wrong half of the day. Wings are not
optional at ₹5 lakh: they cap the loss and cut SPAN margin.

**Dhan / platform fit.** ⚠️ Expired-option history with IV/OI (5 years) exists; the live chain has Greeks; the
margin calculator is checked before each entry; `allow_shorts` and index expiry exit exist. **Gaps:**
(1) strategies get `oi`/`iv` but **no delta**, so delta-band strike selection and adjustments need a delta in
`ctx` (the math is already in `backtest/options_model.bs_greeks`); (2) four legs go as separate orders, so a
partial entry can leave a naked short. Either enter the long wings first (risk-reducing order), or use Dhan's
multi-order endpoint.

### 5.3 Opening-range breakout on "stocks in play" (rank 3)

**Idea.** Each morning, find the stocks trading at unusual relative volume (news, results, gaps). Trade a break
of their first 5-minute range with a stop at the other side, and exit by the close.

**Evidence says**

- Zarattini, Barbon & Aziz (2024, SSRN 4729284): on 7,000+ US stocks 2016–2023, the top 20 stocks in play gave a
  Sharpe of 2.81 net; the 5-minute opening range was best. A QuantConnect replication got a Sharpe of about 2.24
  after a parameter change.
- No India study found.

**My assessment.** The mechanism (news-driven flow persisting into the day) is plausible on NSE. Two costs
matter: charges of 6–11 bps on ₹50k–₹2 L tickets, and Indian circuit limits and the pre-open auction
(9:00–9:15), which change how the opening range forms. Worth a backtest; not worth building first.

**Dhan / platform fit.** ⚠️ Trading is easy (INTRADAY cash, Super Order). The missing piece is a **daily
"in play" universe**: a 9:15–9:20 relative-volume scan over F&O stocks. Dhan's quote API returns 1,000
instruments per request at 1 request/second, which is enough. The platform's scanner and point-in-time universes
(M11) are daily, not opening-minute.

### 5.4 NIFTY index-rebalance event (rank 4)

**Evidence says**

- Chhatwani (2020, NIFTY 50 2000–2016): inclusions earn about +1.8 % cumulative abnormal return over 10 days, and
  this reverses within 60 days; exclusions fall in the first 10 days; volume rises about 73 % after inclusion.
- Another study: +2.79 % / −2 % around announcement; a 2010 study found permanent effects (price pressure).
- NSE Indices publishes semi-annual changes by press release (e.g. 23 Aug 2024, 22 Aug 2025).

**My assessment.** Real forced flows, but only a few events a year, old samples and growing anticipation by
event desks. Good as a small sleeve, not a core strategy.

**Dhan / platform fit.** ❌ The strategy itself is trivial (daily bars, CNC or futures). The platform has no way to
feed it the announcement calendar, because the alt-data store was removed in M16. A small "event list" parameter on
the plugin (dates and symbols typed in the UI) would do.

### 5.5 Pairs / stat arb via stock futures (rank 5)

**Evidence says**

- A Springer study of NSE **stock futures** 2011–2017 (daily, distance and cointegration methods) found pairs
  profitable after costs, up to 34 % a year annualised.
- A cointegration study of NSE sectors found results "quite sensitive" to parameters and costs.
- Retail 5-minute replications on GitHub (not peer-reviewed) made money gross and lost money net, because the
  average reversion was smaller than one round trip's costs.

**My assessment.** Daily-horizon pairs in futures is the realistic version. Intraday pairs on cash is a cost trap.
Capital is the problem: one pair is two stock-futures lots, often ₹10 L+ gross notional, about 2× ₹5 L capital on
one idea.

**Dhan / platform fit.** ⚠️ Multi-symbol `ctx.history` works and stock futures trade in all three modes. There
is no atomic two-leg entry, and the platform's one-symbol concentration cap applies per leg.

---

## 6. Replicability checklist: Dhan capabilities against strategy needs

| Need | Dhan offers (docs export, 2026-11-25) | Used by this platform? |
|---|---|---|
| 1-min to 60-min history, 5 years | ✅ Data API plan (₹499/month) | ✅ |
| Expired option history with IV/OI | ✅ rolling ATM ±10 strikes, 5 years | ✅ |
| Live ticks / quotes | ✅ WebSocket (ticker/quote/full), REST quote 1 req/s × 1,000 instruments | REST polling only |
| Market depth | ✅ 5 levels in REST quote; 20-level WebSocket; 200-level (Pro, ₹999/month) | ❌ |
| Option chain with Greeks | ✅ 1 request / 3 s per underlying | ✅ OI/IV only reach strategies |
| Super Order (target, stop, trailing) | ✅ | ✅ (live path fake-Dhan tested only) |
| Multi / basket orders | ✅ | ❌ |
| Margin calculator (single, multi) | ✅ | ✅ single |
| Kill switch, P&L-based exit | ✅ | ✅ kill switch |
| Order rate | 10/s, 7,000/day; static IP required | ✅ rate limiter and pre-flight |

**Bottom line.** Dhan's API is enough for every bar-based strategy in §5. The binding limits are the platform's
polling design and missing strategy-facing pieces, not Dhan. Sub-second and order-book strategies are out of reach
for both, on purpose.

---

## 7. Validation plan (applies to any rank)

1. **Hypothesis first.** Use the scaffold's HYPOTHESIS / EXPECTED FAILURE MODES block, citing the §9 source.
2. **Backtest on Dhan history with the repo cost model** and at least 2× the default slippage. Report gross and
   net (M10 attribution).
3. **Walk-forward** (anchored and rolling, purge/embargo) and a final untouched hold-out. Reject if Deflated
   Sharpe < 0.95 or PBO > 0.5. These are my thresholds; agree them before looking at results.
4. **Regime split**: before and after Oct 2024 (contract size and expiry changes), before and after Apr 2026 (STT).
   An edge that exists only before Oct 2024 should be treated as dead.
5. **Paper for 20 qualifying sessions**, then compare backtest vs paper drift (DEP-13). Only then live at
   minimum size.

---

## 8. Open questions for the owner (answers would change the ranking)

1. **Capital.** Is about ₹5 lakh live still right? Below about ₹3 lakh, ranks 2 and 5 drop out; above ₹15 lakh,
   rank 1 stops being 3× leveraged.
2. **Data plan.** Is the Dhan Data API subscription (₹499/month) active for live use? Live feed and history need
   it. Pro (₹999) only matters if we ever use 200-level depth.
3. **Overnight option risk.** Is holding short, hedged option positions overnight acceptable? Section 5.2 shows the
   premium is mostly earned overnight. If not, rank 2 drops.
4. **Platform work.** Should we add (a) delta to the strategy `ctx` for options, (b) Dhan multi-order entry for
   spreads and pairs, (c) a typed event-list parameter for rebalances? Each is a small platform milestone, and
   building them before the strategy is a different order from M7's "one plugin at a time".
5. **Disagreements with the earlier notes.** This note was written without reading the earlier ones. Should I now
   reconcile all three into one ranked list?

---

## 10. Follow-up (2026-12-03): Dhan backtest data verified, wider candidate search

The owner asked for stronger short-horizon candidates in equity cash, stock F&O and index F&O. ORB is skipped (the
owner tested it and it did not work). The rule: **a candidate counts only if Dhan's APIs supply its backtest data.**

### 10.1 What Dhan history actually returns (live, read-only calls, 2026-12-03)

Probed with the repo's `DhanClient` (history endpoints only, no orders) after refreshing the instrument master.

| Data | Call | Result |
|---|---|---|
| NIFTYBEES (ETF) daily | `/charts/historical` | ✅ 5,771 rows, **2003-09-05 → 2026-12-01** |
| NIFTYBEES 1-min | `/charts/intraday` | ✅ **466,587 bars, 2021-12-03 → 2026-12-02** (full 5 years) |
| Stock (RELIANCE) daily / 1-min | both | ✅ daily from 2002; 1-min for Dec 2021 present |
| NIFTY index daily / 1-min | `IDX_I` id 13 | ✅ daily from 2007; 1-min present 5 years back |
| India VIX daily | `IDX_I` id 21 | ✅ from 2010-01-04 |
| NIFTY futures **daily**, continuous near month, with OI | contract security id + `expiryCode` | ✅ 2021-01-01 → 2026-12-01 (earlier not requested) |
| NIFTY futures **intraday**, history | `/charts/intraday` | ❌ **current contracts only** (the near contract returned bars from 2026-10-28 only). Intraday futures backtests must use the NIFTY index or NIFTYBEES 1-min as a proxy |
| NIFTY weekly options, expired, 1-min, OHLC + IV + OI + spot | `/charts/rollingoption` | ✅ Dec 2021, Jun 2024 (election day), Sep 2025, Nov 2026; **ATM±10 strikes** (±500 points) near-week; next-week ATM±3; monthly ATM±10 worked |
| BANKNIFTY monthly options, expired | same | ✅ |
| **Stock options** (RELIANCE OPTSTK), expired | same | ❌ 0 candles on two dates tried. **Not usable until resolved** |
| Gap | NIFTY weekly near expiry on **2026-11-24** (an expiry Tuesday) | ⚠️ 0 candles; other expiry days returned data. Run the data-quality report before trusting expiry-day bars |

**Consequences.** ETF and condor strategies can be backtested on Dhan data:
- **ETF strategies:** 5 years of 1-min bars and 23 years of daily bars.
- **Condors:** 5 years of 1-min option bars, with wings limited to within ±10 strikes. A condor backtest needs about
  1,250 days × 4 legs ≈ 5,000 calls. That's roughly 20 minutes at 5 requests/second, well under the 100,000/day cap.
  It is cached per day by `data/fno_data.py`.

### 10.2 Additional candidates

| Candidate | Segment | Evidence | Dhan data | Verdict |
|---|---|---|---|---|
| **Overnight index premium**: long NIFTY futures close→open, or short a defined-risk condor 15:15→09:20 | Index F&O | Bhat (2024, JFM): short NIFTY options earn overnight, lose intraday. Angarkhe (2026): 42 % of realised variance is overnight. Informal Nifty studies: most index gains come overnight | ✅ daily futures OHLC (futures leg); 1-min expired options (option leg) | **Rank A.** Cheapest to test (daily data for the futures version); sharpest version of the VRP idea |
| **VRP-filtered positional condor**: enter only when ATM IV exceeds recent realised volatility by a threshold; India VIX regime filter | Index F&O | VRP of 2.2–3.3 vol points on NIFTY (§5.2); a filter avoids selling cheap volatility | ✅ options IV + VIX daily | **Rank A**, same as §5.2 plus a timing filter |
| **Turn-of-month on NIFTY**: long futures from the last trading day to the 3rd trading day | Index F&O | Satish & Bheemanagouda (2023), Nifty/Sensex 2007–2023: turn-of-month effect significant, linked to institutional month-end trading. Plausible Indian driver: monthly SIP inflows | ✅ daily futures / index | **Rank B.** About 12 trades a year, low cost, simple; one study only |
| **Large-cap pullback mean reversion**: buy Nifty 100 stocks after a 2–5-day drop while above their 200-day average; hold 1–5 days; long only, CNC | Equity cash | Mixed: unreviewed NSE large-cap backtests show gross Sharpe 1.37 falling to about 0 at 10 bps costs; delivery round trip is 24 bps here | ✅ daily stocks + point-in-time universes (M11) | **Rank C.** Plausible, but costs are the main hurdle |
| NIFTYBEES intraday trend (§5.1, ETF version) | Equity cash | Weak India evidence | ✅ 5 years of 1-min | Keep as a test, as the owner asked |
| Futures OI-buildup signals | Stock F&O | Garg & Ramesh (2010): OI changes essentially uncorrelated with futures price changes | ✅ futures OI | **Drop.** Evidence is null |
| Stock-option VRP / single-stock condors | Stock F&O | Plausible | ❌ expired stock options returned no data | **Blocked** on data |
| Cross-sectional reversal long-short via stock futures | Stock F&O | Mixed (§5.5, GitHub backtests) | ✅ | **Drop for now.** Capital-heavy |
| F&O ban-list entries; FII participant-wise OI; index rebalances | Stock / index F&O | Ban studies measure volatility, not returns; no study of participant OI predicting returns found; rebalance evidence is old | ❌ not from Dhan (NSE files) | **Out** under the Dhan-data rule |

**Stock F&O, honestly:** no candidate there combines decent evidence, Dhan data and a fit for ₹5 L. The realistic
short-horizon set is **index F&O plus large-cap cash**.

---

## 9. Sources

Primary documents read in full are marked **[read]**. Others were read as abstracts, search summaries or press
coverage, as noted.

**Regulators and exchanges**

- SEBI, *Safer participation of retail investors in Algorithmic trading*, circular SEBI/HO/MIRSD/MIRSD-PoD/P/CIR/2025/0000013, 4 Feb 2025. https://www.sebi.gov.in/legal/circulars/feb-2025/safer-participation-of-retail-investors-in-algorithmic-trading_91614.html (PDF: https://www.sebi.gov.in/sebi_data/attachdocs/feb-2025/1738665456458.pdf) **[read]**
- SEBI, *Extension of timeline …*, circular …/CIR/2025/132, 30 Sep 2025. https://www.sebi.gov.in/legal/circulars/sep-2025/extension-of-timeline-for-implementation-of-sebi-circular-dated-february-04-2025-on-safer-participation-of-retail-investors-in-algorithmic-trading-_96979.html **[read]**
- SEBI, PR No. 50/2026, *SEBI Studies Indicate Key Trends in Retail Participation, Trading Behaviour and Profitability in the Equity Derivatives*, 20 Aug 2026. https://www.sebi.gov.in/sebi_data/attachdocs/aug-2026/1787236407005.pdf **[read]**; the full studies: https://www.sebi.gov.in/sebi_data/attachdocs/aug-2026/1787233601328.pdf (not read)
- NSE, *FAQ — Retail Algo*, 3 Nov 2025. https://nsearchives.nseindia.com/web/sites/default/files/inline-files/FAQ_Retail_Algo_03112025_NSE.pdf (listing only); 10 OPS threshold as summarised by Zerodha: https://zerodha.com/z-connect/general/a-comprehensive-overview-of-nses-circular-on-the-new-retail-algo-trading-framework
- SEBI, index-derivatives measures, circular SEBI/HO/MRD/TPD-1/P/CIR/2024/132, 1 Oct 2024 — via Zerodha https://zerodha.com/z-connect/?p=391917 and Business Standard https://www.business-standard.com/amp/markets/news/sebi-announces-six-key-changes-to-curb-speculation-in-derivatives-trading-124100101316_1.html
- SEBI delta-based OI / pre-open in futures, May 2025 — via Business Standard https://www.business-standard.com/amp/markets/news/sebi-fo-revamp-new-oi-metric-position-limits-july-december-rollout-125052901798_1.html
- NIFTY expiry to Tuesday from 1 Sep 2025 — via Moneylife https://www.moneylife.in/article/nse-equity-fo-contracts-to-expire-on-tuesdays-bse-on-thursdays-from-1st-september/77434.html
- SEBI interim order against Jane Street, 3 Jul 2025 — via Oxford Business Law Blog https://blogs.law.ox.ac.uk/oblb/blog-post/2025/07/jane-street-and-expiry-day-trap-unpacking-sebis-crackdown-algorithmic and Business Standard https://www.business-standard.com/amp/markets/news/sebi-bars-jane-street-orders-rs-4844-cr-disgorgement-market-manipulation-125070400081_1.html (order itself not read)
- Budget 2026 STT — via Business Standard https://www.business-standard.com/markets/news/markets-fm-hikes-stt-on-fo-trades-surprise-move-126020100888_1.html (Finance Act not read)
- NSE Indices press releases (rebalances): https://www.niftyindices.com/Press_Release/ind_prs23082024.pdf, https://www.niftyindices.com/Press_Release/ind_prs22082025.pdf (listing only)
- Algo share of NSE turnover — Business Standard https://www.business-standard.com/markets/news/in-a-first-machines-overtake-humans-in-nse-s-cash-market-trades-125041500893_1.html; NSE Market Pulse archive https://nsearchives.nseindia.com/web/sites/default/files/inline-files/Market%20Pulse_Sep%202025.pdf (not read)

**Broker (Dhan)**

- DhanHQ API docs, full export in this repo: `docs/reference/dhan-api-docs.md` (generated 2026-11-25) — rate limits (§Rate Limits), plan matrix, historical data (5 years, 90 days per call), expired options, 20/200-level depth, WebSocket limits, `algoId`, static IP. **[read, relevant sections]**
- Dhan release notes (order limit changed to 10/s "in accordance with regulations"): https://dhanhq.co/docs/v2/releases/ (via search summary)

**Academic and practitioner**

- Gao, Han, Li & Zhou (2018), *Market intraday momentum*, JFE. https://www.sciencedirect.com/science/article/abs/pii/S0304405X18301351 (abstract)
- Li et al., *Intraday Time Series Momentum: International Evidence*. http://wp.lancs.ac.uk/fofi2020/files/2020/04/FoFI-2020-092-Zeming-Li.pdf (summary)
- Zarattini, Aziz & Barbon (2024), *Beat the Market: An Effective Intraday Momentum Strategy for S&P500 ETF (SPY)*, SFI WP 24-97. https://www.sfi.ch/de/publications/n-24-97-beat-the-market-an-effective-intraday-momentum-strategy-for-s-p500-etf-spy (abstract)
- Replication of intraday momentum (blog). https://deadsignalslab.substack.com/p/replication-intraday-momentum-eight (summary)
- Zarattini, Barbon & Aziz (2024), *A Profitable Day Trading Strategy for the U.S. Equity Market* (stocks in play). https://ideas.repec.org/p/chf/rpseri/rp2498.html (abstract); QuantConnect replication https://www.quantconnect.com/research/18444/opening-range-breakout-for-stocks-in-play/
- Angarkhe (2026), *The Variance Risk Premium in NIFTY Index Options: Smaller than It Looks, Priced in the Wings, and Paid for Tail Risk*, SSRN preprint. https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7733420 (abstract)
- Bhat (2024), *The asymmetry in day and night option returns: Evidence from an emerging market*, Journal of Futures Markets. https://onlinelibrary.wiley.com/doi/10.1002/fut.22512 (abstract)
- VRP from NIFTY options (journal article). https://economic-sciences.com/index.php/journal/article/view/356 (abstract)
- Chhatwani (2020), *Price and Volume Effects of NIFTY 50 Index Reorganization*. http://publishingindia.com/downloads/6125.pdf (summary)
- *Risk-adjusted Returns from Statistical Arbitrage Opportunities in Indian Stock Futures Market*, Asia-Pacific Financial Markets. https://link.springer.com/article/10.1007/s10690-020-09317-1 (abstract)
- Intraday NSE pairs replication (GitHub, not peer-reviewed). https://github.com/avadhi3103/Intraday-Pairs-Trading
- Arbitrage-fund category returns (aggregator). https://arthgyaan.com/funds/categories/arbitrage-hybrid-funds
- Bloomberg, *Quant Funds Face Profit Risk as India Moves to Curb Options Boom*, 31 Jul 2024. https://www.bloomberg.com/news/articles/2024-07-31/quant-funds-face-profit-risk-as-india-moves-to-curb-options-boom

**Added for §10**

- Satish & Bheemanagouda (2023), *Indian Stock Market Regularity: The Turn of the Month Effect*, Review of Finance and Banking 15(2). https://rfb.ase.ro/Vol15-2023/dec2a.asp (abstract)
- Garg & Ramesh, *Relationship between futures price and open interest in Stock and Index futures in the Indian Stock Markets*. https://www.academia.edu/64185966/Relationship_between_futures_price_and_open_interest_in_Stock_and_Index_futures_in_the_Indian_Stock_Markets_Empirical_analysis (summary)
- NSE large-cap reversal backtest (GitHub, unreviewed). https://github.com/abhinav77071/nse-reversal-momentum; contrary result https://github.com/nalimmm/short-term-reversal
- Chari, Panda & Nair, single-stock derivative ban impact (NISM/EPW). https://www.nism.ac.in/wp-content/uploads/2022/05/EPW-May-arctile_Dir.pdf (summary)
- Live Dhan history probe, 2026-12-03 (read-only; script kept outside the repo; results in §10.1).

**This repository** (state on 2026-12-03, branch `dev`, commit `4c74b1a`): `docs/project/status.md`,
`docs/project/roadmap.md` (now `plan.md`), `docs/guides/strategy-plugins.md`, `docs/reference/dhan-integration.md`,
`src/algo_dashboard/backtest/costs.py`, `backtest/options_model.py`, `execution/feed.py`, `data/instruments.py`.
