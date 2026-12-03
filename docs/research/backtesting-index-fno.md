# How to backtest index F&O strategies reliably (NIFTY futures and options)

Research note, written 2026-12-03. Write-up only, no code changed. Companion to
[`short-horizon-quant-strategies-india-dhan.md`](short-horizon-quant-strategies-india-dhan.md) (§10 there verifies
which Dhan history is available).

**Question.** How should index F&O strategies be backtested so that the result can be trusted? How does this
dashboard do it today, and where does it fall short?

**How to read it.** Each step gives **Source says** (primary documents or peer-reviewed work, §6), **In this
dashboard** (read from the code and docs on 2026-12-03), and **Gap / action**.

---

## 1. Summary

A trustworthy index-options backtest needs eight things. The dashboard already does five. Three need care or a
small fix:

| # | Requirement | Dashboard today |
|---|---|---|
| 1 | Every rule written down in advance: entry day and time, strike rule, price rule, exits | ✅ Plugin params plus hypothesis block. The discipline is yours |
| 2 | Real expired-option prices, not modelled ones | ✅ Dhan rolling options, 1-min, IV/OI, Dec 2021 → now. ⚠️ Only ATM±10 strikes near-week, ±3 otherwise |
| 3 | Settlement at the **official settlement price** | ⚠️ Engine settles at the option's last 1-min close. NSE settles at the index's official close |
| 4 | Fills that pay the spread, sized in **ticks/rupees**, not just % | ⚠️ Possible (`slippage_ticks`, `spread_bps`), but defaults are % only, which undercharges cheap OTM options |
| 5 | Exact Indian charges, by date | ✅ Repo cost model (Apr 2026 rates applied to all history, which is conservative) |
| 6 | Margin and margin calls | ⚠️ Approximation: no hedge benefit for spreads (overstates margin); no expiry-day extra margin; no margin calls |
| 7 | Correct contract history: lot sizes, expiry weekdays, holidays | ⚠️ Tables exist (F8) but history rows are **unverified** |
| 8 | Overfitting control and out-of-sample proof | ✅ Walk-forward, Deflated Sharpe, PBO, Monte Carlo (M9) |

**Bottom line.** With the three ⚠️ fixes (settlement, tick-based costs, verified lot/expiry history) and a few settings,
the dashboard can produce index-option backtests worth trusting. Before the fixes, treat results as optimistic for
cheap OTM options and slightly off at expiry.

---

## 2. Step by step

### Step 1 — Write the strategy as a fixed rulebook before testing

**Source says.** Cboe's published method for its PutWrite (PUT) benchmark is a model of how a rules-based
option strategy is specified, and backtested before launch:
- a fixed roll date (third Friday; the previous business day if a holiday);
- a strike rule tied to a timestamp ("closest to but not greater than the last value of the S&P 500 Index reported
  before 11:00 a.m. ET");
- an entry price taken as the VWAP of the option's trades over a 30-minute window (11:30–12:00), falling back to the
  last bid if nothing trades;
- settlement at the official settlement value, max(0, K − settlement);
- daily marks at the bid/ask midpoint;
- **full collateral** (T-bills), so the strategy carries no leverage.

Cboe also warns that back-tested values "may not produce performance commensurate with prospective application".

**For NIFTY, write down:**
- **Entry:** day relative to expiry (e.g. Tuesday expiry minus N trading days) and time (e.g. 15:15).
- **Strike rule:** by distance (ATM ± k strikes), by % of spot, by premium, or by delta (delta needs the IV the data
  carries).
- **Wings:** for defined risk, the long strikes.
- **Exits:** profit target, stop as a multiple of credit, time exit, hold to expiry.
- **Sizing:** by **maximum loss** (wing width − credit) × lot × lots ≤ risk budget, not by margin.
- **Skip rules:** no new entries on event days you choose (Budget day, election results, RBI policy), decided in advance.

**In this dashboard.** Plugin params (Pydantic) are the rulebook; the scaffold's HYPOTHESIS block records the why. ✅

### Step 2 — Get the right data

**Source says.** Use real traded option prices for the specific contracts. Modelled prices (Black-Scholes with an
assumed volatility) hide the skew and the bid/ask spread. The repo's earlier research found one public NIFTY VRP
project that had to fall back to modelled prices; its results are therefore not evidence.

**In this dashboard.** F4/F12 `fno` block → `data/fno_data.py` → Dhan `/charts/rollingoption`. Verified live
(2026-12-03):
- NIFTY weekly near expiry, 1-min OHLC + IV + OI + spot, ATM±10 strikes, Dec 2021 → Nov 2026;
- next-week ±3 strikes; monthly ±10;
- one gap: expiry day 2026-11-24 returned no bars.

The data is cached per day; expect about 20 minutes to fetch 5 years of a 4-leg strategy (5 requests/second).

**Gap / action.**
- **Window limit.** Every leg must be within ATM±10 strikes (±500 NIFTY points, about 2 %) *at entry*, and a
  two-week (next-expiry) structure only gets ±3. Weekly condors with short strikes within ±5 and wings within ±10 fit.
- **Stale prices.** The engine has no modelled fallback. A strike that drifts out of the window keeps its last
  price (stale) until it returns. In a crash the losing legs move *toward* ATM and stay in the window; the legs that
  leave are the ones going to zero. So the error is mostly on the low-value side. Still, read the run's "missing
  data" warnings every time.
- **Data quality.** Run the data-quality report and check expiry days specifically.
- **Futures.** Index futures history is **daily only** (expired intraday futures are not served). Intraday
  futures logic must be tested on the NIFTY index 1-min series, with the basis ignored or added as a cost.

### Step 3 — Settle expiries the way NSE does

**Source says.** NSE: the final settlement price of index options is the **"closing price of the relevant underlying
index in the Capital Market segment of NSE, on the last trading day of the options contract"** (NSE settlement-price
page). Contracts are European style (NSE). The NIFTY 50 page's overview text still says "physical settled", which
contradicts the settlement-price rule. Index options settle against the index close, so treat them as cash-settled,
as the engine already does. NIFTY weekly options expire every Tuesday;
monthlies on the last Tuesday; a holiday moves expiry to the previous trading day (NSE NIFTY 50 F&O page,
circular NSE/FAOP/68747). An exercised in-the-money option pays STT on intrinsic value (0.15 % from 1 Apr 2026,
per press and broker sources; Finance Act text not read).

**In this dashboard.** `backtest/engine.py::_enforce_expiry` closes index F&O at the **last 1-min bar close of the
option itself** and charges it as a normal trade (brokerage, sell-side STT on premium).

**Gap / action (small fix).** Settle at intrinsic value against the NIFTY official close (Dhan's daily index close,
already fetched): max(0, S − K) for calls, max(0, K − S) for puts. OTM legs settle at zero with no charges; ITM legs
pay exercise STT on intrinsic value. Today's method leaves small residual premiums on OTM legs (conservative for
sellers) and uses the wrong tax base. The error is small per trade but systematic, and largest on 0-DTE.

### Step 4 — Make fills pay the spread, in rupees

**Source says.** Santa-Clara & Saretto (2009, *Journal of Financial Markets*): short S&P 500 straddles and strangles
show Sharpe ratios around 2 before frictions. Once bid/ask costs and margin requirements are included, the Sharpe of
shorting near-maturity OTM strangles **falls from 1.83 to 0.16**. Margin calls "force investors out of trades
precisely when they are losing money". Cboe marks positions at the bid/ask midpoint and enters at a VWAP over a
window, not at a single print.

**In this dashboard.**
- Dhan history has **no bid/ask**, only trades. The fill model offers `spread_bps` (proportional), vol-scaled
  slippage, latency bars and a participation cap. The cost model also has `slippage_ticks`.
- **A proportional spread undercharges cheap options.** On a ₹5 option, 1 tick (₹0.05) is already 100 bps. NIFTY's
  tick is ₹0.05 (NSE).
- I found no primary NSE study of NIFTY option spreads; practitioner sources say ATM weekly spreads are ₹0.25–0.50
  and far OTM wider (unverified).

**Gap / action (settings, no code).**
- Set `slippage_ticks` ≥ 2 per side (₹0.10) as the baseline. Re-run at 5 and 10 ticks per side. **A strategy that
  only works at the lowest cost setting is rejected.**
- Use `latency_bars = 1`: a signal on bar t fills on bar t+1 (already the engine default).
- Prefer 5-min bars or an entry window over a single 1-min print, as Cboe does with its VWAP window.

### Step 5 — Charges

**In this dashboard.** `backtest/costs.py` applies Dhan brokerage, STT, exchange, SEBI, stamp and GST per fill;
F&O exchange charges are flagged unverified. One NIFTY option round trip on a ₹150 premium costs about ₹70 (72 bps
of premium); a futures lot about ₹1,003 (repo calculation, see companion note §4.3).

**Gap / action.** The model applies April 2026 rates to all history. That is conservative for 2021–2026 (STT was
lower before Oct 2024 and before Apr 2026), which is acceptable. Reconcile once against a real contract note
(status Open 3).

### Step 6 — Margin, leverage and margin calls

**Source says.**
- SEBI's 1 Oct 2024 framework raised index contract sizes to ₹15–20 lakh, made brokers collect option premium
  upfront and added extra margin for short options on expiry day.
- Santa-Clara & Saretto show margin calls are where sold-option strategies die.
- Cboe's PUT is fully collateralised (no leverage).

**In this dashboard.** Shorts reserve `short_option_margin_pct` × the underlying's value; **hedged spreads get no
margin benefit** (overstated); live entries check Dhan's margin calculator.

**Gap / action.**
- For defined-risk structures, **size by maximum loss**, and report return on maximum loss *and* on margin.
- Treat the overstated margin as a safety buffer, not a reason to add size.
- Add an expiry-day margin bump only if a strategy holds into expiry.
- Simulate a margin call as "forced exit when margin used exceeds X % of capital" in the stress test.

### Step 7 — Contract history: lot sizes, expiry weekdays, holidays

**Source says.**
- Weekly expiry moved from **Thursday to Tuesday from 1 Sep 2025** (NSE/FAOP/68747).
- SEBI's Oct 2024 framework allowed one weekly expiry per exchange (other NSE weeklies such as BANKNIFTY weekly were
  discontinued then).
- Lot sizes changed several times (the repo uses NIFTY 65 per NSE/FAOP/70616).

**In this dashboard.** F8 → F&O holds lot-size history and expiry-weekday rules, but historical rows are seeds marked
**unverified**; holiday shifting uses the 2024–2026 list only (FNO-01..08).

**Gap / action.**
- Before trusting a 2021–2026 run, fill and verify the NIFTY lot-size and expiry-weekday history from NSE circulars.
  Dhan's expired-options data already carries the real strike and expiry, which helps cross-check.
- Add 2021–2023 holidays.

### Step 8 — Prove it is not overfit

**Source says.**
- Bailey & López de Prado (2014, *Journal of Portfolio Management*): the Deflated Sharpe Ratio corrects for the
  number of trials.
- Bailey, Borwein, López de Prado & Zhu (2017, *Journal of Computational Finance*): the Probability of Backtest
  Overfitting (PBO).
- Harvey & Liu (2015, *Journal of Portfolio Management*): raise the bar for t-statistics as more strategies are tried.

**In this dashboard.** M9 has the optimiser, walk-forward (purge/embargo), Deflated Sharpe, PBO, plateau score,
hold-out and Monte Carlo. ✅

**Action (index-option specific).**
1. **Regime split:** report before 20 Nov 2024 (old contract size and weeklies), Nov 2024 – Aug 2025, and Thursday-
   versus Tuesday-expiry periods separately. A strategy must work in the latest regime.
2. **Stress days:** list the worst 10 days in the sample and the strategy's P&L on each (e.g. 4 Jun 2024 election
   results; the data was verified present).
3. **Monte Carlo** with block bootstrap: options P&L is clustered, so plain shuffles understate drawdowns.
4. **Sensitivity grid:** entry time ± 15 min, strike ± 1, costs at 2/5/10 ticks. Keep only results on a plateau.

---

## 3. A worked setup: weekly NIFTY iron condor in this dashboard

1. F3: sync instruments (done 2026-12-03). F8 → F&O: verify NIFTY lot sizes and expiry weekdays.
2. F4 backtest, `fno` block: `underlyings: [{symbol: NIFTY, security_id: "13", kind: index}]`, `options: true`,
   `expiry_kind: weekly`, `expiry_code: 1`, `offsets: 10`, `types: [CE, PE]`, `interval: 5`, `allow_shorts: true`.
3. Fill model: `latency_bars 1`; cost model `slippage_ticks 2` (then 5, 10).
4. Plugin rules (example, to be fixed before looking at results): enter 15:15 the day before expiry; short CE/PE at
   ATM±4 strikes, long wings at ATM±8; size by maximum loss ≤ ₹20,000; exit at 50 % of credit or hold to settlement.
5. Read the run warnings (missing strikes, unhedged shorts, unverified lots), then walk-forward, regime split,
   stress days and Monte Carlo as in step 8.

---

## 4. Fixes worth making before the first serious options backtest

| Fix | Size | Why |
|---|---|---|
| Settle index options at intrinsic value vs the official index close; exercise STT on intrinsic | Small (engine + a test) | Matches NSE; removes a systematic bias |
| Tick-based spread default for options (or document the `slippage_ticks` setting) | Settings / small | Avoids undercharging cheap options |
| Verify and fill NIFTY lot-size and expiry-weekday history; add 2021–2023 holidays | Data entry | Wrong lots or expiries silently corrupt P&L |
| Expose delta (from `bs_greeks` and data IV) in `ctx.contracts` | Small | Needed for delta-based strike rules |
| Report return on max loss for defined-risk trades | Small | The right denominator for condors |

---

## 5. What a backtest cannot tell you

- Fills in a fast market: no bid/ask history.
- Behaviour of the closing auction / settlement window beyond the official close value.
- Exchange-level regime changes after the sample ends.

That is why the platform requires 20 paper sessions on the live chain before going live (status, promotion gate).

---

## 6. Sources

- NSE, *Settlement Price* (equity derivatives). https://www.nseindia.com/static/products-services/equity-derivatives-settlement-price **[read: final settlement price text]**
- NSE, *NIFTY 50 F&O* contract specifications (Tuesday expiry, ₹0.05 price step, European style). https://www.nseindia.com/static/products-services/equity-derivatives-nifty50 **[read]**; circular NSE/FAOP/68747 (expiry day change; via the page)
- SEBI circular SEBI/HO/MRD/TPD-1/P/CIR/2024/132, 1 Oct 2024 (index derivatives measures) — via Zerodha summary https://zerodha.com/z-connect/?p=391917
- STT from 1 Apr 2026 (options 0.15 % on premium, exercise 0.15 % on intrinsic) — via Samco https://www.samco.in/help-support/article/securities-transaction-tax-hike-on-fo-trading-effective-april-1-2026/ and Moneylife https://www.moneylife.in/article/stt-hike-applies-only-to-options-and-futures-it-dept-clarifies/79539.html (Finance Act not read)
- Cboe Global Indices, *Cboe S&P 500 PutWrite Indices Methodology*, v3.1, rev. 21 Sep 2026. https://cdn.cboe.com/resources/indices/governance/Cboe_SP_500_PutWrite_Indices_Methodology.pdf **[read in full]**
- Santa-Clara, P. & Saretto, A. (2009), *Option strategies: Good deals and margin calls*, Journal of Financial Markets 12(3), 391–417. https://econpapers.repec.org/RePEc:eee:finmar:v:12:y:2009:i:3:p:391-417 (abstract and summaries; full text not read)
- Bailey, D. & López de Prado, M. (2014), *The Deflated Sharpe Ratio*, Journal of Portfolio Management 40(5). (standard reference; implemented in M9)
- Bailey, D., Borwein, J., López de Prado, M. & Zhu, Q. (2017), *The Probability of Backtest Overfitting*, Journal of Computational Finance 20(4). (standard reference; implemented in M9)
- Harvey, C. & Liu, Y. (2015), *Backtesting*, Journal of Portfolio Management 42(1). (standard reference)
- DhanHQ API docs export, `docs/reference/dhan-api-docs.md` (rolling options: 1-day per call, ATM±10 near-expiry index, ±3 otherwise; intraday history for active instruments only). **[read]**
- This repository, 2026-12-03: `backtest/engine.py` (`_enforce_expiry`), `backtest/fillmodel.py`, `backtest/costs.py`, `data/fno_data.py`, `docs/api/reference.md` (F&O block), `docs/guides/dashboard.md` (F&O backtesting).
