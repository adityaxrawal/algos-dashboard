# Systematic strategies for a retail NSE account: what the evidence supports

Research note, written 2026-12-02. This is a write-up only. No code was changed.

**Scope.** Which systematic strategy families do quant traders use? Which well-documented ones does the retail
Indian algo crowd under-use? Can they run on this platform (Dhan data, NSE costs, plugin contract) for this owner?

**The owner's constraints** (from the coordinator, 2026-12-02):

- Live capital ₹5 lakh; paper ₹10 lakh.
- Holding period open, or a mix.
- Instruments: equity cash delivery, index and stock futures, options buying, hedged option selling.
- Maximum tolerable drawdown 10–20 %.

**How to read it.** Every section separates **Evidence says** (cited) from **My assessment** (judgement).
Every India-specific number carries its source and date. Some numbers are **my own calculations** on the IIMA
factor data, flagged as such; they are gross of costs and not peer-reviewed. Sources I could not read are marked.

---

## 1. Summary

### Ranked shortlist, with fit for this owner

| Rank | Strategy | Edge type | India evidence (best source) | Main weakness | Instruments | Fit for this owner (₹5 L, 10–20 % max DD) |
|---|---|---|---|---|---|---|
| 1 | **Cross-sectional momentum in large/mid caps with a market-trend filter** (monthly to semi-annual) | Behavioural (under-reaction, herding) | IIMA WML factor 10.6 %/yr since 1994, 14.3 %/yr 2010–25 (my calc, IIMA 2025-12 data). NIFTY200 Momentum 30 returned 19.19 % vs 15.08 % for NIFTY 200, Apr 2005–Feb 2026 (NSE Indices, Apr 2026). | Crashes. Unfiltered max DD 68 % (NSE Indices, Apr 2026). Survivorship needs point-in-time constituents. | Cash delivery (CNC) | **Good once filtered.** 10–15 names at ₹33–50 k each fits the ₹50 k live per-order cap. The trend filter is what brings DD towards the owner's band, and only in the post-2010 data. |
| 2 | **Time-series trend / market timing on NIFTY** (10-month rule or 12-month TSMOM) | Behavioural plus risk-transfer | Global: 1880+ (Hurst, Ooi & Pedersen 2017). India: 10-month filter cut market max DD from 62 % to 31 %, 1995–2025 (my calc, IIMA data, monthly, gross). | Whipsaws. Lags in fast crashes. Post-2010 it lowered CAGR slightly. | NIFTY ETF in cash. One NIFTY futures lot is too large (see §6). | **Good as a risk overlay** for rank 1 or as a standalone defensive sleeve. Very low turnover: 48 switches in 31 years. |
| 3 | **Defined-risk, positional short volatility on NIFTY** (credit spreads / iron condors held overnight, not intraday) | Risk premium (variance risk premium) | Garg & Vipul 2015 (VRP in NIFTY options). Bhat, Pandey & Rao 2024: short NIFTY options earn the premium **overnight**; intraday returns are "largely negative and insignificant". | Negative skew. SEBI found "majorly options sellers" had the lowest loss incidence (44 %) but an average loss of ₹51.7 lakh per loss-maker, FY26 (SEBI, Aug 2026). | Hedged NIFTY options | **Feasible only small:** 1-lot spreads with max loss per trade ≤ 1–2 % of capital. Must hold overnight to collect what the evidence says is the premium. |
| 4 | **Low-volatility / low-beta equity sleeve** (quarterly) | Behavioural / leverage constraints (Frazzini–Pedersen) | Agarwalla, Jacob, Varma & Vasudevan 2014: BAB is significant in India. NIFTY Low Volatility 50 TR, 5 yr: 11.51 % vs NIFTY 50 10.29 % (NSE factsheet, 30 Nov 2026). | Lags in strong bull runs. Rate- and sector-concentrated. | Cash delivery | **Good fit for the DD limit**: lower beta. Pairs naturally with rank 1, since the two are often negatively correlated globally (Asness et al.). |

### Considered and not ranked for this owner

| Strategy | Why not |
|---|---|
| Intraday option selling, ORB, indicator crossovers (what retail mostly does) | No documented edge after costs. SEBI: 87.7 % of individual F&O traders lost money in FY26 and options were 92 % of losses (SEBI, Aug 2026). |
| Pairs / stat-arb | Retail cannot short cash overnight, so it needs stock futures (lots of several lakh each). India evidence is thin and mostly preprints. Global profits decayed (Do & Faff 2010). |
| Short-term (1-week/1-month) reversal | Cost-killed in delivery: about 0.3 % round trip (§4.4). The intraday variant needs minute history incl. delisted names, which Dhan does not give. |
| PEAD / earnings drift | Needs a point-in-time earnings-surprise feed (Dhan has none). India evidence is mixed. In the US it largely died after ~2006 for non-microcaps (Martineau 2022). |
| Calendar (turn-of-month) | Documented in India (Mangala & Sharma 2007; Satish & Bheemanagouda 2023) but small. Useful at most as a timing tweak for other sleeves. |
| Value (HML) | Real but slow. IIMA HML 6.5 %/yr since 1994 with a 50 % drawdown in 2018–20 (my calc). Needs fundamentals Dhan does not provide. |
| Quality | Needs point-in-time fundamentals. NIFTY200 Quality 30 lagged NIFTY 50 over 5 yrs, 8.73 % vs 10.29 % TR (NSE factsheet, 30 Nov 2026). |
| Market making / HFT / latency arbitrage | Infeasible: needs co-location and sub-ms latency. SEBI: 99 % of FPI and prop profits in FY26 came from "algo entities" (SEBI, Aug 2026). That is the competition. |

---

## 2. What the platform can actually run (context)

From `docs/project/status.md`, `docs/guides/strategy-plugins.md` and `docs/reference/dhan-api-docs.md`:

- **Bars.** Daily bars come from Dhan `/charts/historical` (long history). Intraday 1–60 min bars cover the **last 5 years** for **active instruments only**: the vendored Dhan docs say "for all active instruments", and the API serves 90 days per call. Expired options come via `/charts/rollingoption`: 5 years, ATM ±10 strikes, with IV and OI.
  - `docs/guides/trading-primer.md` and `docs/reference/dhan-integration.md` still say "last 5 trading days". That is stale against the vendored Dhan changelog.
- **Survivorship.** Dhan does not serve delisted or "inactive" instruments. Neither Dhan nor the repo has point-in-time index constituents. **Any cross-sectional equity backtest on Dhan data alone is survivorship-biased** unless constituents are sourced separately (e.g. NSE index-change notices).
- **No fundamentals and no earnings calendar.** That rules out honest quality, value and PEAD backtests without another data source.
- **Costs** (`backtest/costs.py`):
  - Equity: delivery STT 0.1 % buy and sell, stamp 0.015 % on buy, DP ₹12.50 + GST per sell; intraday STT 0.025 % on sell.
  - F&O STT 0.05 % futures-sell and 0.15 % options-premium-sell, from 1 Apr 2026 (Budget 2026, announced 1 Feb 2026; per press coverage).
  - F&O exchange charges are flagged UNVERIFIED in status.md.
- **Live safety caps** (`services/live.py`, `execution/risk.py`):
  - Phase-1 live is capped at **1 lot per derivative**.
  - Equity is capped at **₹50,000 notional per order** until the owner raises `max_position_value`.
  - The coordinator called this a "minimum". In code it is a **cap**: `est_notional > phase1_live_max_eq_notional` is rejected.
  - With ₹5 L that means at most ~10 full ₹50 k positions, or more smaller ones.
- **Validation tooling exists**: walk-forward, overfitting statistics and Monte Carlo (status.md).

---

## 3. Landscape: what systematic traders mainly run

| Family | Who runs it at scale | Edge type | Retail-feasible on NSE via Dhan? |
|---|---|---|---|
| Time-series momentum / trend following (CTAs) | Managed-futures funds | Behavioural; hedgers pay for liquidity | **Yes**, on index ETF/futures. Single-instrument and low-frequency. |
| Cross-sectional momentum | Quant equity funds, factor ETFs | Behavioural | **Yes**, long-only in delivery. Shorts are not possible overnight in cash. |
| Value, quality, low-vol / BAB | Factor funds, smart-beta ETFs | Risk premium and/or behavioural | Low-vol: yes (price-only). Value and quality need fundamentals. |
| Carry | Macro / FX / rates funds | Risk premium | Mostly **no**: retail can't access FX or rates carry practically. Futures basis in equity is small. |
| Volatility risk premium (option selling) | Vol funds, prop desks, insurers of tail risk | Risk premium | **Yes**, but only defined-risk, and margin and tail limits bite. |
| Short-term reversal / stat-arb / pairs | Market-neutral quant shops | Liquidity provision | Mostly **no**: costs, no cash shorting overnight, futures-lot granularity. |
| Event-driven (PEAD, index rebalances) | Event funds | Behavioural / structural flows | Partly. Data is the blocker. |
| Calendar / seasonality | Overlays inside other strategies | Structural flows (salary, institutional window-dressing) | Yes, but small effects. |
| Market making / HFT | Prop firms with co-location | Structural (spread capture, speed) | **No**: needs co-location and sub-millisecond latency. |

**Evidence that this matters in India.** SEBI's FY26 profitability study (Aug 2026, pp. 5–6) gives these gross
trading profits in equity derivatives:

| Category | FY26 gross trading profit / loss |
|---|---|
| Proprietary traders | ≈ ₹44,000 cr profit |
| FPIs | ≈ ₹14,000 cr profit |
| Individuals | ≈ ₹72,000 cr gross loss |

"99 % of profits for FPIs and Proprietary traders were made by 'Algo entities'". The top 10 prop entities took
about 75 % of prop gross profit. The short-horizon F&O game is an institutional speed-and-scale business.

---

## 4. Candidates in detail

### 4.1 Cross-sectional momentum (rank 1)

**Evidence says (global):**

- Buying 3–12-month winners and selling losers earned about 1 % per month in US stocks, 1965–89 (Jegadeesh & Titman 1993).
- It is found across asset classes and countries, and is negatively correlated with value (Asness, Moskowitz & Pedersen 2013).
- It **crashes** in rebounds after bear markets, when past losers rally (Daniel & Moskowitz 2016).
- Scaling exposure by its own recent volatility roughly doubled the Sharpe ratio and cut crash risk (Barroso & Santa-Clara 2015).
- Lou, Polk & Skouras (2019) find that momentum profits accrue **overnight**, while most other anomalies earn intraday.

**Evidence says (India):**

- **IIMA factor library** (Agarwalla, Jacob & Varma; release 2025-12, Oct 1993–Dec 2025). The page shows WML (winners-minus-losers) at **10.65 % annualised since 1 Jan 1994**.
- **My own calculation** on the same file (`…FourFactors…Monthly_SurvivorshipBiasAdjusted.csv`, long-short, gross of costs):

  | WML (long-short, gross) | Annualised | Volatility | Max drawdown (trough) |
  |---|---|---|---|
  | 1994–2009 | 7.1 % | 30.5 % | 53.5 % (Nov 2000) |
  | 2010–2025 | 14.3 % | 16.5 % | 33.3 % (May 2014) |
  | 2016–2025 | 11.5 % | 14.3 % | 25.7 % (Jan 2021) |

  In India the factor has **not** decayed after publication. If anything it improved after 2010.
- **NSE Indices whitepaper** "The Science of Momentum" (Apr 2026). NIFTY200 Momentum 30 TR returned **19.19 % vs 15.08 %** for NIFTY 200, Apr 2005–27 Feb 2026.
  - Its **maximum drawdown was 68 %**, vs 64 % for the parent. It underperformed in 2008 and 2018.
  - Quarterly rebalancing added 20–70 % extra annual churn without a long-run gain.
  - Caveat: the index launched 25 Aug 2020 (factsheet), so returns before that are a **back-calculation** by the index provider.
- **NSE factsheet, 30 Nov 2026** (TR): NIFTY200 Momentum 30 returned 10.09 % over 5 years vs NIFTY 50 at 10.29 %. Momentum has been flat to the market over the last five years.
- **Crowding**: 24 passive funds track NSE momentum indices, with AUM over ₹17,000 cr as of Feb 2026 (whitepaper). Rebalance dates (June/December) are public, so trading around them is crowded.

**Long-only with a trend filter: my calculation.** This is closer to what the owner can run. IIMA "Big Winners"
(WB) portfolio, from `…Size_Momentum_Portfolio_Returns_Monthly_SurvivorshipBiasAdjusted.csv`. Filter: hold when the
IIMA market index is above its 10-month average at the prior month-end, else earn the risk-free rate. Monthly data,
gross of costs.

| Series | 1995–2025 CAGR | Max DD | 2010–2025 CAGR | Max DD |
|---|---|---|---|---|
| Market | 11.5 % | 62.2 % | 12.4 % | 27.0 % |
| Market + 10-mo filter | 15.6 % | 31.3 % | 11.4 % | 19.3 % |
| Big Winners (long-only momentum) | 19.2 % | 61.0 % | 16.2 % | 26.5 % |
| Big Winners + 10-mo filter | 22.3 % | 36.0 % | 16.6 % | **15.8 %** |

Caveats on this table:

- Monthly data understates intramonth drawdowns.
- Missing months in the WB series were dropped.
- One standard rule, not tuned. The 10-month rule is from Faber (2007). It is still one look at one dataset.

**Costs under Indian rules:**

- Delivery round trip in `costs.py` ≈ 0.20 % STT + 0.015 % stamp + ~0.01 % exchange/SEBI/GST + 5 bp slippage per side, plus ₹14.75 DP per sell.
- That is roughly **0.3 % per round trip** on a ₹50 k position.
- Each 100 % of the portfolio replaced costs ~0.3 %. Semi-annual to monthly rebalancing of a 10–15-stock book is affordable. Weekly is not.

**Data:**

- Price-only, so Dhan daily bars suffice for the signal.
- **Point-in-time NIFTY 200 / NIFTY 500 constituents are required** for an honest backtest. Without them, today's survivors inflate results.

**Tax:** equity delivery is capital gains, not business income. Holdings sold within 12 months are STCG; see §7.

**My assessment.** Best-documented, India-validated, cost-tolerant edge that fits the platform's daily-bar,
cash-delivery path. It is "underrated" relative to what retail algo traders actually build, not relative to
mutual-fund flows. Unfiltered, it fails the owner's drawdown limit badly: 61–68 % historical. With the trend filter
it got close to the 10–20 % band only in the 2010–25 sample. Expect 25–35 % in a 2008-style regime. Either accept
that or add volatility targeting and position caps.

### 4.2 Time-series momentum / trend on the index (rank 2)

**Evidence says:**

- In 58 futures/forwards, an instrument's own past 12-month excess return predicts its next month. The strategy did well in extreme markets (Moskowitz, Ooi & Pedersen 2012).
- Trend following was profitable in every decade since 1880 in a 67-market study (Hurst, Ooi & Pedersen 2017).
- Simple 10-month moving-average timing cut drawdowns with similar returns (Faber 2007).
- India: §4.1 table, "Market + 10-mo filter" (my calc).
  - Over 1995–2025, max DD fell from 62 % to 31 % and CAGR rose.
  - Over 2010–2025, max DD fell from 27 % to 19 % but CAGR fell by 1 point.
  - 48 switches in ~31 years; invested 66 % of months.

**My assessment.**

- Mainly a **drawdown-control tool**, and the one most directly aimed at the owner's 10–20 % constraint.
- Implement it on a NIFTY ETF in delivery: continuous sizing, no lot lumpiness, LTCG treatment if held a year. Futures don't work at this capital (§6).
- Whipsaw years (e.g. 2010–2025 sideways stretches) cost a little each time.
- Also the natural overlay for rank 1 and rank 4.

### 4.3 Variance risk premium: defined-risk positional option selling (rank 3)

**Evidence says (global):**

- Index variance swaps show a strongly negative average return for the long side. Investors pay a large premium to hedge variance (Carr & Wu 2009).
- Put-writing on the S&P 500 (Cboe PUT) matched the index's compound return with lower volatility but **more negative skewness** (Bondarenko 2019).
  - I read only summaries of this paper, not the paper itself; treat its exact figures as unverified.

**Evidence says (India):**

- Garg & Vipul (2015, *J. Futures Markets*) document a volatility risk premium in NIFTY options. (Abstract only read.)
- Bhat, Pandey & Rao (2024, *J. Futures Markets* 44(8)) studied short NIFTY options, 2017–2020:
  - "overnight mean returns are positive, and highly significant", while daily and intraday means are "largely negative and insignificant".
  - The VRP is "mainly compensation for overnight index risk". (Abstract/summary read; magnitudes not seen.)
- SEBI "Trading Behaviour of Individual Traders in the EDS (FY25–FY26)", Aug 2026, p. 5:
  - "Majorly Options Sellers" (about 2 % of traders) had the **lowest** share of loss-makers, **44 %**, vs ~90 % for options buyers.
  - But their average loss per loss-making trader was **≈ ₹51.7 lakh** in FY26.
  - This is the textbook negative-skew profile: SEBI's numbers show small frequent wins and rare ruinous losses.
- Structure changes:
  - From 20 Nov 2024, weekly expiry is limited to one index per exchange, minimum contract value rose to ₹15–20 lakh, and ELM on short options rose by 2 points on expiry day.
  - Calendar-spread benefit on expiry day was withdrawn, and premium must be collected upfront (SEBI circular SEBI/HO/MRD/TPD-1/P/CIR/2024/132, 1 Oct 2024, as summarised in SEBI FY26 study p. 9 and p. 30).
  - 0DTE share of index-option turnover fell from 70 % (FY25) to 59 % (FY26) (SEBI, Aug 2026).

**Costs:**

- Option STT is 0.15 % of premium on sell (from 1 Apr 2026). Exchange charge is ~0.0355 % of premium (UNVERIFIED in repo). ₹20 per order per leg.
- A 4-leg iron condor costs ₹160 + GST in brokerage per round trip before STT. That is material against the premium of one lot.

**Data:**

- Dhan `/charts/rollingoption` gives 5 years of expired NIFTY options (ATM ±10 strikes) with IV and OI. That is enough to backtest monthly/weekly spreads near the money.
- It is not enough for far-OTM wings beyond ±10 strikes.

**My assessment.**

- The premium is real and documented in India. The *popular* way of harvesting it (intraday, naked, 0DTE) is exactly what the India evidence says does **not** collect it.
- The evidence-consistent version is **positional, defined-risk**: credit spreads or iron condors held overnight, sized so max loss per trade is ≤ 1–2 % of capital.
- Ranked 3rd, not higher:
  - The left tail is what the owner's drawdown limit exists to prevent.
  - The counterparty is increasingly prop algos.
  - Regulation has changed the expiry landscape twice in two years.
- It diversifies ranks 1, 2 and 4 because it earns money in flat markets.

### 4.4 Low volatility / betting-against-beta (rank 4)

**Evidence says (global):**

- Low-beta assets earn higher alpha. A BAB factor earns positive risk-adjusted returns across asset classes, explained by leverage-constrained investors bidding up high-beta assets (Frazzini & Pedersen 2014).
- High idiosyncratic volatility predicts low returns (Ang, Hodrick, Xing & Zhang 2006).
- Low-volatility stocks matched or beat high-volatility ones in returns with lower risk (Blitz & van Vliet 2007).

**Evidence says (India):**

- Agarwalla, Jacob, Varma & Vasudevan (2014, IIMA WP 2014-07-01): a BAB factor "earns significant positive returns" in India and dominates size, value and momentum. (Abstract read.)
- Joshipura & Joshipura (2016, *Applied Finance Letters*): low-volatility portfolios earned higher risk-adjusted returns in up and down markets, 2001–2015. (Abstract read.)
- NSE factsheets, 30 Nov 2026, TR:

  | Index | 5-year return | Since-inception return (inception date) |
  |---|---|---|
  | NIFTY Low Volatility 50 | 11.51 % | 16.87 % (base 31 Dec 2003) |
  | NIFTY 50 | 10.29 % | 12.57 % (base 3 Nov 1995) |

  Since-inception periods differ, so those two are not comparable. Rebalancing is quarterly.

**Costs, data and capital:**

- Quarterly rebalance means low turnover and low cost.
- Price-only, so Dhan daily bars suffice. Survivorship is the same issue as momentum.
- 15–30 names at ₹15–30 k each is feasible within ₹5 L.

**My assessment.**

- The most drawdown-friendly equity sleeve. On its own it is still long-only equity and only lower-beta, not market-neutral. The factsheet's beta column did not extract cleanly, so no figure is quoted. It does not guarantee a ≤ 20 % DD. I did not find a sourced India drawdown figure for it.
- Best combined 50/50 with momentum under the trend overlay.
- I did not find an India paper on post-publication decay of low-vol. NSE's live-index record (launch Nov 2012) is the out-of-sample check.

### 4.5 Short-term reversal, pairs and stat-arb (not ranked)

**Evidence says:**

- Weekly and monthly losers outperform winners next period (Jegadeesh 1990; Lehmann 1990).
- Profits are mostly a liquidity-provision premium and are wiped out by realistic costs for high-turnover anomalies (Novy-Marx & Velikov 2016).
- Pairs trading earned up to ~11 % annualised excess returns, 1962–2002 (Gatev, Goetzmann & Rouwenhorst 2006). Profitability declined over time (Do & Faff 2010).
- Avellaneda & Lee (2010) report PCA/ETF stat-arb Sharpe ratios that degraded after the early 2000s.
- India: mostly preprints and a dissertation (Sen 2022 arXiv; a PAU thesis reporting profitable stock-futures pairs). No peer-reviewed India evidence I could verify.

**My assessment.** Not for this account.

- In delivery, reversal must clear ~0.3 % per round trip on a weekly horizon.
- Pairs need overnight shorts, so stock futures. Phase-1 caps those at 1 lot, and each lot is several lakh notional. One pair would consume most of the margin.
- Intraday reversal needs minute history including delisted names, which Dhan does not have.

### 4.6 PEAD and other event strategies (not ranked)

**Evidence says:**

- Drift after earnings surprises (Bernard & Thomas 1989) largely disappeared in US non-microcap stocks after the mid-2000s (Martineau 2022). Others dispute this; see the overnight-drift and microcap replications noted in search results.
- India studies are mixed: drift mainly after bad news in some, a value/glamour split in others (NSE-IGIDR working papers; Gupta, *Trends*). None I could fully read.

**My assessment.** Not feasible without a point-in-time earnings and estimates feed. Dhan has none.

### 4.7 Calendar effects (not ranked)

**Evidence says:**

- Turn-of-month returns are documented in the US (Ariel 1987; Lakonishok & Smidt 1988; McConnell & Xu 2008).
- India studies (both abstract-level reads):
  - Mangala & Sharma (2007): significant turn-of-month effect in S&P CNX Nifty, 1994–2005.
  - Satish & Bheemanagouda (2023): effect persists 2007–2023, stronger in smaller indices; they link it to month-end DII trading.

**My assessment.** Too small to trade alone after costs, but free to use as entry timing for monthly rebalances.

### 4.8 Why the retail default fails

**Evidence says (SEBI):**

| Study | Finding |
|---|---|
| Sep 2024 (FY22–FY24) | 93 % of individual F&O traders lost money; aggregate losses above ₹1.8 lakh cr. |
| Jul 2025 (FY23–FY25) | Loss-makers 91.7 % (FY23), 91.1 % (FY24), 91.0 % (FY25). Net loss ₹1,05,603 cr in FY25. |
| Aug 2026 profitability (FY26) | 87.7 % loss-makers (options 87.7 %, futures 66.0 %). Net loss ₹91,685 cr. Options were 92 % of losses. Transaction costs ≈ ₹25,000 cr per year. STT share of costs rose from 13 % to 27 % over FY22–26. |
| Aug 2026 behaviour (FY26) | Loss incidence *rose* with experience, from ~91 % in year 1 to >95 % for 4+ years. Only 0.5 % were profitable in all five years FY22–26. Traders with more cash-market activity relative to F&O had lower loss rates. |
| Jul 2024 (FY23, cash intraday) | Over 70 % of individual intraday equity traders lost money (press coverage; I did not read the PDF). |

**My assessment.**

- High-turnover strategies on short-dated options are a negative-sum game after STT and brokerage.
- Their competition is co-located prop algos.
- Experience does not rescue them.
- Every ranked strategy above has lower turnover and a documented premium behind it.

---

## 5. Post-publication decay and data mining (applies to all)

- McLean & Pontiff (2016, *J. Finance*), 97 predictors: returns 26 % lower out-of-sample and **58 % lower after publication**.
- Hou, Xue & Zhang (2020, *RFS*): about 65 % of 452 anomalies fail a |t| ≥ 1.96 hurdle once microcaps are handled properly. Harvey, Liu & Zhu (2016) argue for t > 3.
- **Implication.** Discount all backtests, including mine above, by roughly half. Prefer factors with:
  - long out-of-sample Indian records (momentum, low-vol);
  - economic stories that survive publication (risk premia, constraints).
- Use the platform's walk-forward and overfitting statistics before paper trading.

---

## 6. Capital reality check at ₹5 lakh

| Item | Number | Source / basis | Consequence |
|---|---|---|---|
| NIFTY lot | 65 (from the Dec 2025 / Jan 2026 contracts) | Broker notices of NSE circular NSE/FAOP/70616, Oct 2025. NSE circular itself not read; check the Dhan master (F8 → FNO). | — |
| Min index contract value | ₹15–20 lakh | SEBI Oct 2024 measures (SEBI FY26 study p. 30) | At NIFTY ≈ 26,000 (illustrative), 1 lot ≈ ₹17 lakh notional, **≈ 3.4× leverage on ₹5 L**. |
| 20 % DD on ₹5 L | ₹1 lakh | arithmetic | ≈ 1,540 NIFTY points on 1 lot (₹1,00,000 ÷ 65), about a 6 % index move at 26,000. One bad fortnight can do that. **Index futures trend-following is too lumpy at this capital**; use the NIFTY ETF in delivery instead. |
| Equity live cap | ₹50,000 per order (a cap, not a minimum) | `services/live.py` `PHASE1_MAX_NOTIONAL`; `risk.py` | Momentum/low-vol books of 10–20 names at ₹25–50 k fit. More than ~10 full-size names needs the cap raised (audited). |
| Delivery DP charge | ₹14.75 per sell | `costs.py` | 0.03 % on ₹50 k, 0.15 % on ₹10 k. Keep positions ≥ ₹25 k. |
| Hedged option margin | not verified | Live path asks Dhan's margin calculator (strategy-plugins.md, M16) | Check real spread margin on Dhan before sizing. Size by **max loss** (wing width × 65), not margin. A 100-point-wide spread risks ≈ ₹6,500 minus credit per lot. |
| Stock futures | several lakh per lot | SEBI minimum contract size rules; check the master | One pair trade alone would breach sensible concentration at ₹5 L. |

**How each ranked strategy scales down:**

- **Momentum / low-vol:** fewer names (10–15) with equal weights instead of factor-tilt weights. This raises idiosyncratic risk; accept it, or use the 30-stock momentum ETF for the core and the algo only for the filter.
- **Trend:** ETF units are fine-grained, so it scales to any size.
- **Short vol:** 1 lot per trade, defined-risk only, at most 1–2 concurrent spreads.

**A plausible ₹5 L allocation** (my assessment, not a recommendation; paper-trade first):

- 40 % momentum and 30 % low-vol, both under the NIFTY 10-month trend filter;
- 20 % reserved for 1-lot NIFTY credit spreads, max loss ≤ ₹7,500 each;
- 10 % cash.

---

## 7. Open questions for the owner (answers would change the ranking)

1. **Tax status and turnover appetite.** Delivery gains are capital gains: STCG 20 % if held under 12 months; LTCG 12.5 % above ₹1.25 lakh/yr, for transfers on or after 23 Jul 2024 (Income Tax Dept. section 112A page; the 20 % STCG rate is confirmed only via Budget summaries). F&O is non-speculative business income at slab, and equity intraday is speculative. Section numbers may have moved under the Income-tax Act 2025 from 1 Apr 2026 (not verified). A high slab favours the delivery strategies (ranks 1, 2, 4) more.
2. **Is a 25–35 % drawdown in a 2008-style crash acceptable** if typical years stay under 20 %? If not, rank 2 (trend overlay) becomes primary and momentum shrinks.
3. **Will you buy point-in-time constituent and delisted data?** Without it, ranks 1 and 4 cannot be backtested honestly on this platform. Options: reconstruct from NSE index-change notices, or a paid vendor.
4. **Raise the ₹50 k per-order live cap**, or run 10 positions max?
5. **Option selling: weekly vs monthly expiry, overnight holding allowed?** The India evidence says the premium is earned overnight. An intraday-only rule would forfeit it.
6. **Time available.** Ranks 1, 2 and 4 need a monthly check. Rank 3 needs daily monitoring and event-risk judgement around budget day, elections and RBI.
7. **Benchmark.** Is the goal to beat NIFTY 50, or absolute returns with low DD? Momentum has matched NIFTY over the last 5 years (factsheet); its case rests on long-run evidence.
8. **SEBI retail-algo framework.** Self-built algos under the threshold (10 orders/s per NSE standards) need no exchange registration, but the broker framework applies. The latest effective date I found (1 Apr 2026) comes from secondary coverage; confirm with Dhan. Low-frequency strategies are far below the threshold.

---

## 8. Sources

**Primary, read** (full text or the relevant pages):

1. SEBI, Patankar & Rath. *Profitability of Individual Traders in the Equity Derivatives Segment (FY25–FY26)*. Aug 2026. https://www.sebi.gov.in/sebi_data/attachdocs/aug-2026/1787233506209.pdf
2. SEBI, Patankar & Rath. *Trading Behaviour of Individual Traders in the Equity Derivatives Segment (FY25–FY26)*. Aug 2026. https://www.sebi.gov.in/sebi_data/attachdocs/aug-2026/1787233601328.pdf
3. SEBI. Study on equity derivatives vs cash market after recent measures. Jul 2025. https://www.sebi.gov.in/sebi_data/attachdocs/jul-2025/1751900271726.pdf
4. NSE Indices. *The Science of Momentum: Capturing the upside of Market Movements* (whitepaper). Apr 2026. https://www.niftyindices.com/docs/default-source/indices/nifty200-momentum-30/momentum-strategy-whitepaper_2026.pdf
5. NSE Indices factsheets, dated 30 Nov 2026:
   - NIFTY200 Momentum 30: https://www.niftyindices.com/Factsheet/Factsheet_Nifty200_Momentum30.pdf
   - NIFTY200 Quality 30: https://www.niftyindices.com/Factsheet/Factsheet_NIFTY200_Quality30.pdf
   - NIFTY Low Volatility 50: https://www.niftyindices.com/Factsheet/Factsheet_Nifty_Low_Volatility50.pdf
   - NIFTY 50: https://www.niftyindices.com/Factsheet/ind_nifty50.pdf
6. Agarwalla, Jacob & Varma. *Indian Fama-French and Momentum Factors* data library, release 2025-12 (page and monthly CSVs). https://faculty.iima.ac.in/~iffm/Indian-Fama-French-Momentum/ Methodology: *Four factor model in Indian equities market*, IIMA WP 2013-09-05.
7. Repo: `docs/project/status.md`, `docs/guides/strategy-plugins.md`, `docs/reference/dhan-api-docs.md`, `src/algo_dashboard/backtest/costs.py`, `src/algo_dashboard/services/live.py`, `src/algo_dashboard/execution/risk.py`.

**Primary, abstract or summary only** (findings as stated in the abstract or publisher page):

8. Bhat, Pandey & Rao. "The asymmetry in day and night option returns: Evidence from an emerging market." *J. Futures Markets* 44(8), 2024, 1320–1337. https://doi.org/10.1002/fut.22512
9. Garg & Vipul. "Volatility Risk Premium in Indian Options Prices." *J. Futures Markets* 35(9), 2015, 795–812. https://ideas.repec.org/a/wly/jfutmk/v35y2015i9p795-812.html
10. Agarwalla, Jacob, Varma & Vasudevan. "Betting Against Beta in the Indian Market." IIMA WP 2014-07-01. https://www.iima.ac.in/publication/betting-against-beta-indian-market
11. Joshipura & Joshipura. "The Volatility Effect: Evidence from India." *Applied Finance Letters*, 2016. https://ojs.aut.ac.nz/applied-finance-letters/article/view/32
12. Mangala & Sharma. Turn-of-month effect in S&P CNX Nifty. *Paradigm* 11(2), 2007. https://ideas.repec.org/a/sae/padigm/v11y2007i2p9-15.html
13. Satish & Bheemanagouda. "Indian Stock Market Regularity: The Turn of the Month Effect." *Review of Finance & Banking* 15(2), 2023. https://rfb.ase.ro/Vol15-2023/dec2a.asp
14. McLean & Pontiff. "Does Academic Research Destroy Stock Return Predictability?" *J. Finance* 71(1), 2016. https://doi.org/10.1111/jofi.12365
15. Martineau. "Rest in Peace Post-Earnings Announcement Drift." *Critical Finance Review* 11(3–4), 2022. https://doi.org/10.1561/104.00000122
16. Bondarenko. "Historical Performance of Put-Writing Strategies." SSRN, 2019. https://www.cboe.com/insights/posts/white-paper-shows-volatility-risk-premium-facilitated-higher-risk-adjusted-returns-for-put-index (Cboe page; figures there are the index owner's, so treat as secondary.)
17. SEBI circular SEBI/HO/MRD/TPD-1/P/CIR/2024/132, 1 Oct 2024. https://www.sebi.gov.in/legal/circulars/oct-2024/measures-to-strengthen-equity-index-derivatives-framework-for-increased-investor-protection-and-market-stability_87208.html Page body not rendered; contents taken from the SEBI FY26 study's summary.
18. SEBI press release 37/2024, 23 Sep 2024 (93 % lost, FY22–24). https://www.sebi.gov.in/media-and-notifications/press-releases/sep-2024/updated-sebi-study-reveals-93-of-individual-traders-incurred-losses-in-equity-fando-between-fy22-and-fy24-aggregate-losses-exceed-1-8-lakh-crores-over-three-years_86906.html Headline only.
19. Income Tax Dept., section 112A page. https://www.incometaxindia.gov.in/w/section-112a-59

**Cited from established knowledge of the literature, not re-read in this session** (verify before quoting any number):

- Jegadeesh & Titman. *J. Finance* 1993. https://doi.org/10.1111/j.1540-6261.1993.tb04702.x
- Moskowitz, Ooi & Pedersen. "Time series momentum." *JFE* 2012. https://doi.org/10.1016/j.jfineco.2011.11.003
- Hurst, Ooi & Pedersen. "A Century of Evidence on Trend-Following Investing." *J. Portfolio Mgmt* 2017. https://www.aqr.com/Insights/Research/Journal-Article/A-Century-of-Evidence-on-Trend-Following-Investing
- Asness, Moskowitz & Pedersen. "Value and Momentum Everywhere." *J. Finance* 2013. https://doi.org/10.1111/jofi.12021
- Daniel & Moskowitz. "Momentum crashes." *JFE* 2016. https://doi.org/10.1016/j.jfineco.2015.12.002
- Barroso & Santa-Clara. "Momentum has its moments." *JFE* 2015. https://doi.org/10.1016/j.jfineco.2014.11.010
- Lou, Polk & Skouras. "A tug of war: Overnight versus intraday expected returns." *JFE* 2019. https://doi.org/10.1016/j.jfineco.2019.03.011
- Faber. "A Quantitative Approach to Tactical Asset Allocation." *J. Wealth Mgmt* 2007. https://papers.ssrn.com/sol3/papers.cfm?abstract_id=962461
- Frazzini & Pedersen. "Betting against beta." *JFE* 2014. https://doi.org/10.1016/j.jfineco.2013.10.005
- Ang, Hodrick, Xing & Zhang. *J. Finance* 2006. https://doi.org/10.1111/j.1540-6261.2006.00836.x
- Blitz & van Vliet. "The Volatility Effect." *J. Portfolio Mgmt* 2007. https://papers.ssrn.com/sol3/papers.cfm?abstract_id=980865
- Asness, Frazzini & Pedersen. "Quality minus junk." *Rev. Accounting Studies* 2019. https://doi.org/10.1007/s11142-018-9470-2
- Novy-Marx. "The other side of value." *JFE* 2013. https://doi.org/10.1016/j.jfineco.2013.01.003
- Carr & Wu. "Variance Risk Premiums." *RFS* 2009. https://doi.org/10.1093/rfs/hhn038
- Gatev, Goetzmann & Rouwenhorst. "Pairs Trading." *RFS* 2006. https://doi.org/10.1093/rfs/hhj020
- Do & Faff. "Does Simple Pairs Trading Still Work?" *FAJ* 2010. https://doi.org/10.2469/faj.v66.n4.1
- Avellaneda & Lee. "Statistical arbitrage in the US equities market." *Quant. Finance* 2010. https://doi.org/10.1080/14697680903124632
- Jegadeesh 1990, *J. Finance* (https://doi.org/10.1111/j.1540-6261.1990.tb05110.x); Lehmann 1990, *QJE* (https://doi.org/10.2307/2937816).
- Novy-Marx & Velikov. "A Taxonomy of Anomalies and Their Trading Costs." *RFS* 2016. https://doi.org/10.1093/rfs/hhv063
- Bernard & Thomas. *J. Accounting Research* 1989. https://doi.org/10.2307/2491062
- Hou, Xue & Zhang. "Replicating Anomalies." *RFS* 2020. https://doi.org/10.1093/rfs/hhy131
- Harvey, Liu & Zhu. "…and the Cross-Section of Expected Returns." *RFS* 2016. https://doi.org/10.1093/rfs/hhv059
- Ariel 1987 *JFE*; Lakonishok & Smidt 1988 *RFS*; McConnell & Xu 2008 *FAJ* (turn-of-month).

**Secondary, unverified** (used only where labelled):

- Press coverage of:
  - the Budget 2026 STT hike (Business Standard, 1 Feb 2026; Business Today, 26 Mar 2026);
  - the NIFTY lot revision to 65 (Zerodha / Kotak / Fyers bulletins, Oct 2025);
  - the SEBI Jul 2024 intraday-cash study (Business Standard, 24 Jul 2024);
  - the SEBI retail-algo framework timeline (Business Standard, Sep 2025).
- STCG 20 % under section 111A is confirmed only via Budget summaries and the freefincal ready-reckoner.

**Could not access:**

- NIFTY Alpha Low-Volatility 30 factsheet: URL returned HTML, not the PDF.
- Full text of the SEBI Oct 2024 circular.
- NSE lot-size circular NSE/FAOP/70616.
- NSE STT and exchange-charge circulars (also unread per status.md).
- Full text of Bondarenko 2019, Garg & Vipul 2015 and Bhat et al. 2024.
- SEBI Jul 2024 intraday cash study PDF.
- Any peer-reviewed India study decomposing NIFTY **equity** returns into overnight vs intraday. Only the options study (#8) was found.
