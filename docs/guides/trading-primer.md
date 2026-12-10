# Getting Started: Algorithmic Trading for a Retail Trader (India)

A practical roadmap from zero to a deployed strategy on the Indian market via Dhan.
This is the companion document to Task 1 ("How do I start? How do I make an algo,
backtest it, and deploy it?").

---

## 0. The one-page version

```
 Idea (hypothesis)
   → Data (historical + live)
   → Backtest (with realistic costs, no lookahead)
   → Validate (walk-forward, out-of-sample, stress)
   → Paper trade (simulated fills on live data)
   → Deploy small (1 lot / minimum qty)
   → Monitor & iterate (the job never ends)
```

Every arrow is a place where money is lost if you skip it. The rest of this document
explains each stage for the Indian market specifically.

---

## 1. How retail algo trading actually works in India

### 1.1 The plumbing

You do **not** need to be an institution or register an "algo" with SEBI yourself to
trade programmatically as a retail client. The model is:

```
Your code  →  Broker's Trading API (Dhan)  →  Exchange (NSE/BSE/MCX)
```

- **Dhan (DhanHQ)** exposes free REST + WebSocket APIs: orders, positions, funds,
  historical candles, live quotes, option chain.
- Your algorithm is a program that reads market data, decides, and places orders
  through those APIs — the same orders you would place by hand, just faster and
  more consistently.
- Brokers are required by SEBI/exchanges to provide and monitor API access; use
  only the official API with your own account credentials and stay within rate
  limits. For self-use algos this is exactly what Dhan's API is for.

> **Regulatory note (verify at go-live):** SEBI and the exchanges periodically update
> the framework for algorithmic orders (order-per-second limits, broker obligations
> around algo registration/classification, approval of API empanelment). As a retail
> client trading through Dhan's official API you operate under Dhan's framework —
> but before going live, read Dhan's API terms and the current exchange circulars so
> you know the exact limits (e.g. order rate, RMS checks) that apply to you.

### 1.2 What "retail" realistically means

| Constraint | Practical consequence |
|---|---|
| Capital ₹1–5 lakh | 1 NIFTY lot at a time, or a small cash-equity basket. No fancy multi-leg books. |
| No co-location | You cannot compete on latency. Trade 1-min bars and above; never tick-level HFT. |
| Attention budget | Automate the boring parts (data capture, order entry, square-off), keep judgment manual. |
| Taxes | Intraday profits = speculative business income; F&O = non-speculative business income; both taxed at slab. Keep records from day one. |

### 1.3 Instrument map (NSE)

| Instrument | Segment code | Lot / size | Typical retail use |
|---|---|---|---|
| NIFTY / BANKNIFTY index options | `NSE_FNO` (OPTIDX) | NIFTY lot 75, BANKNIFTY lot 35* | Defined-risk intraday/swing |
| NIFTY / BANKNIFTY index futures | `NSE_FNO` (FUTIDX) | same lot | Leveraged directional |
| Stock options/futures | `NSE_FNO` (OPTSTK/FUTSTK) | per-stock lots | Event & trend plays |
| Cash equities | `NSE_EQ` | 1 share | Momentum/mean-reversion baskets |

\* Lot sizes change periodically — always read the live instrument master, never hardcode.
The `data/instruments.py` module in this repo pulls Dhan's instrument list for you.

---

## 2. The end-to-end pipeline (what to build, in order)

### Stage 1 — Idea

Start from a **hypothesis**, not an indicator. Format:

> "Because **X** (market mechanism / behavioural friction / structural constraint),
> **Y** should happen after **Z**, which is tradeable as **W** with edge **E**."

Example (generic template):

> Because <mechanism>, <observable> should <behaviour> after <trigger>,
> tradeable as <instrument/entry>, edge = <why it persists>.

If you cannot write the sentence, you do not have a strategy — you have a curve fit.

### Stage 2 — Data

You need three kinds of data:

1. **Historical daily** — Dhan `POST /charts/historical` gives long history for any
   security (equity, futures, options, index). Use it for swing strategies
   and for regime filters.
2. **Historical intraday (minute bars)** — Dhan `POST /charts/intraday` gives only
   the **last 5 trading days**. This is the single most important limitation to know.
   Options:
   - Keep the store current with `algod data-sync` (the nightly runs it), which persists minute
     bars to parquet every day. In ~3–6 months you own enough history to backtest
     properly.
   - Buy deep history from an Indian vendor (TrueData, Global Datafeeds, GDFL) and
     import via `data/store.py` CSV loader.
   - Backtest intraday logic on daily bars first (conservative proxy), then refine.
3. **Live data** — Dhan `POST /marketfeed/ltp|ohlc|quote` snapshots (poll every
   few seconds) or the WebSocket feed for push updates.

**Store everything locally** (parquet). Never depend on a broker's API for your own
backtest history — endpoints change, limits exist, and you want reproducibility.

### Stage 3 — Backtest

A backtest answers one question: *"If I had followed these exact rules on past data,
what would have happened?"* It is not a prediction. Build it so the answer is honest:

- **No lookahead.** Signal computed on bar `t` is filled at bar `t+1`'s open
  (or worse). Never fill at the close of the bar that produced the signal.
- **Realistic costs.** India's charges stack up: brokerage + STT + exchange txn +
  SEBI + stamp + GST. A strategy that makes 0.1% per trade gross is often net
  negative. This repo's `backtest/costs.py` encodes Dhan's published schedule —
  but verify against a real contract note before trusting numbers.
- **Slippage.** Assume you miss the ideal price: NIFTY futures 1–2 ticks,
  large-cap cash 0.05–0.15% per side, mid/small caps more. Configurable.
- **Survivorship bias.** If your universe is "NIFTY 200 *today*", you are looking
  at winners. For honest backtests, use point-in-time constituents or at least a
  fixed liquid universe with delisted names handled.
- **Walk-forward.** Tune on 2019–2022, validate on 2023–2024 untouched. If the
  strategy only works in-sample, you have a curve, not an edge.
- **Regimes.** Test separately in trending vs ranging, high-VIX vs low-VIX,
  pre/post-election years. NIFTY's character shifts.

**Metrics that matter** (see `backtest/metrics.py`):

- Net CAGR and **max drawdown** (₹, not just %) — can you stomach it?
- **Sharpe/Sortino** (daily returns, annualized) — >1.0 net of costs is decent for
  intraday retail; >1.5 is strong.
- Win rate × avg win/loss (expectancy), and **profit factor**.
- **Trade count.** A 90% win rate over 20 trades means nothing statistically.
  Aim for 100+ trades per strategy before believing anything.
- Time in market, exposure, and worst single day.

### Stage 4 — Paper trade (do not skip)

Backtests lie in subtle ways (fills, gaps, news days, your own discipline). Paper
trading runs your live code path against real-time data but fills orders
simulated at LTP ± slippage. This repo's `execution/paper.py` does exactly that.

Minimum bar: **20 trading days** and **20+ trades** paper, matching backtest
expectancy within reasonable error, before risking a rupee.

### Stage 5 — Deploy

1. Start with **minimum size** (1 option lot, 1 future lot, 10–20 shares).
2. Use the **same code path** as paper (`execution/dhan_live.py`), only the broker
   object changes. Differing code paths = differing behaviour = bugs.
3. Hard **risk limits** in code (`execution/risk.py`): max loss per day, max
   positions, max notional, kill switch, square-off timer (MIS auto-square-off
   hits at ~15:00–15:15; you want to exit *before* the broker does it for you).
4. Alerts: Telegram/email on every fill and every rejection. Silent failures are
   the classic retail-algo disaster.
5. Review daily for 2 weeks, then weekly. Keep a journal of every deviation.

---

## 3. Project layout in this repo

```
algo-dashboard/
├── docs/                          ← README.md is the index; project/status.md is the current state
├── backend/
│   ├── backend/src/algo_dashboard/
│   │   ├── api_v1/ services/      ← REST + WebSocket, use-cases
│   │   ├── data/                  ← Dhan client + rate limiter, parquet store, instrument master
│   │   ├── backtest/              ← engine, cost model, metrics
│   │   ├── strategies/            ← registry + plugins (the only place strategy code lives)
│   │   └── execution/             ← risk gate, trading loop, paper/live brokers, workers
│   ├── backend/scripts/                   ← e2e server, CI checks
│   └── backend/tests/                     ← offline tests
└── frontend/                      ← React UI (+ Vitest, Playwright)
```

---

## 4. Common failure modes (read twice)

1. **Overfitting.** 5 parameters tuned on 2 years of data will find "edges" that
   vanish live. Fewer parameters, longer validation, out-of-sample always.
2. **Ignoring costs.** Intraday NIFTY strategies pay ~₹40 round-turn in brokerage
   alone per lot plus STT/txn/stamp/GST. On 1 lot (75 qty) at 25,000 index level,
   notional ≈ ₹18.75 lakh → charges are a real % of PnL. Model them.
3. **Position sizing.** One 2% risk that becomes a 20% gap loss ends the game.
   Fixed-fractional sizing, max concurrent exposure, no averaging into losers.
4. **Intraday data gaps.** Dhan minute history is 5 days. If you "backtest" an
   intraday strategy on 5 days, you have noise, not evidence.
5. **Execution surprises.** Circuit limits, freeze quantities, gap openings,
   order rejections on margin shortfall, exchange outages. Your code must handle
   "order rejected" as a first-class event.
6. **Style drift.** The strategy that made money paper trading dies when you
   override it live. Either trust the rules or change the rules in code — never
   improvise.

---

## 5. Suggested learning sequence (first 30 days)

| Days | Action |
|---|---|
| 1–3 | Read this guide and `docs/03-dhan-integration.md`. Write your own strategy hypothesis sentence (template above). |
| 4–7 | Generate Dhan API credentials. Run `backend/scripts/fetch_history.py` for NIFTY + a few stocks. Load the nightly (`algod generate-launchd`) so `data-sync` keeps minute history current. |
| 8–14 | Follow `docs/project/plan.md`: the data layer and backtest engine land first — validate everything against hand-checkable fixtures. |
| 15–21 | Paper trade with the platform's paper mode once it ships. Compare against your hand calculations. |
| 22–30 | Only after the roadmap's live milestone (with kill switch + pre-flight) consider real capital, one strategy at minimum size. |

Then: deploy 1 strategy at minimum size (your stated plan), keep improving the
other 4 on the side. That is exactly how this repo is designed to be used.

---

## 6. Quick reference: Dhan API endpoints this project uses

| Purpose | Endpoint | Note |
|---|---|---|
| Daily candles | `POST /charts/historical` | long history, `expiryCode` for F&O |
| Minute candles | `POST /charts/intraday` | **last 5 trading days only** |
| Expired option candles | `POST /charts/rollingoption` | for options backtests |
| Live LTP / OHLC / quote | `POST /marketfeed/ltp|ohlc|quote` | poll snapshots |
| Place / modify / cancel order | `POST/PUT/DELETE /orders` | `correlationId` for idempotency |
| Order status | `GET /orders/{id}`, `GET /orders/external/{correlationId}` | |
| Funds & positions | `GET /funds`, `GET /positions` | pre-trade checks |
| Instrument master | instrument CSV per segment | security IDs, lot sizes |

Details and payloads: `docs/03-dhan-integration.md`.
