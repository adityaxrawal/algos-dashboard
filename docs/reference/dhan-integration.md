# Dhan API Integration Reference

What this codebase uses from Dhan's Trading + Data API (v2), and how it maps to
`backend/src/algo_dashboard/`. Base URL: `https://api.dhan.co/v2`. Auth: header
`access-token` + `client-id` (both from Dhan web → Profile → Trading & Data APIs;
a web-generated token is valid for 24 hours; `GET /v2/RenewToken` extends a still-valid one by 24 h — not used, see
the runbook's token renewal section).

Official SDK: [`dhanhq`](https://github.com/dhan-oss/DhanHQ-py) (`pip install dhanhq`).
This repo wraps it behind our own interfaces so tests run offline and a paper
broker can substitute cleanly.

---

## Endpoints used

### 1. Historical daily candles — `POST /charts/historical`

```json
{
  "securityId": "1333",
  "exchangeSegment": "NSE_EQ",
  "instrument": "EQUITY",
  "expiryCode": 0,
  "oi": false,
  "fromDate": "2023-01-01",
  "toDate": "2024-12-31"
}
```

- `instrument`: `EQUITY` | `FUTIDX` | `OPTIDX` | `FUTSTK` | `OPTSTK`
- `expiryCode`: 0=nearest, 1=next, 2=next-to-next, 3=far (derivatives)
- Response: `{status, data: {open[], high[], low[], close[], volume[], timestamp[], oi[]}}`
  (unix timestamps) — normalized to a pandas DataFrame by
  `data/dhan_client.py::historical_daily`.

### 2. Intraday minute candles — `POST /charts/intraday`

```json
{
  "securityId": "1333",
  "exchangeSegment": "NSE_EQ",
  "instrument": "EQUITY",
  "interval": 5,
  "oi": false,
  "fromDate": "2025-11-20",
  "toDate": "2025-11-26"
}
```

- `interval`: 1 | 5 | 15 | 25 | 60 minutes
- **Hard limitation: only the last 5 trading days.** Plan accordingly
  (see `backend/scripts/collect_bars.py` — persist bars daily to build your own history).

### 3. Expired option candles — `POST /charts/rollingoption`

For option backtests across expiries (`expiryFlag: "WEEK"|"MONTH"`,
`strike: "ATM"|"ATM+1"|...`, `drvOptionType: "CALL"|"PUT"`, `requiredData` list).

### 4. Live snapshots — `POST /marketfeed/ltp|ohlc|quote`

```json
{ "NSE_EQ": ["1333"], "NSE_FNO": ["49081"] }
```

- `ltp`: last price only (cheapest to poll)
- `ohlc`: open/high/low/close/ltp
- `quote`: full depth, OI, volume, circuit limits

For push streaming Dhan also offers a WebSocket feed
(`wss://api-feed.dhan.co`, binary protocol via `dhanhq.marketfeed`). This
codebase polls snapshots on an interval — simpler and sufficient for 1-min-bar
strategies; the WS path is the upgrade when you need sub-second data.

### 5. Orders — `POST /orders`

```json
{
  "transactionType": "BUY",
  "exchangeSegment": "NSE_FNO",
  "productType": "INTRADAY",
  "orderType": "MARKET",
  "validity": "DAY",
  "securityId": "49081",
  "quantity": 75,
  "disclosedQuantity": 0,
  "price": 0,
  "triggerPrice": 0,
  "afterMarketOrder": false,
  "correlationId": "s1-20251126-001"
}
```

Key enums (as defined by the `dhanhq` SDK):

| Field | Values |
|---|---|
| `exchangeSegment` | `NSE_EQ`, `BSE_EQ`, `NSE_FNO`, `BSE_FNO`, `MCX_COMM`, `IDX_I` |
| `transactionType` | `BUY`, `SELL` |
| `productType` | `CNC` (delivery), `INTRADAY` (MIS), `MARGIN` (NRML), `CO`, `BO`, `MTF` |
| `orderType` | `MARKET`, `LIMIT`, `STOP_LOSS` (SL-L), `STOP_LOSS_MARKET` (SL-M) |
| `validity` | `DAY`, `IOC` |

Use **`correlationId`** as your idempotency key (we use `strategy-date-seq`);
query it back via `GET /orders/external/{correlationId}` to reconcile without
guessing. Modify via `PUT /orders/{orderId}`, cancel via `DELETE /orders/{orderId}`.

> **Product type caution:** intraday positions (`INTRADAY`) get auto-squared-off
> by the broker before close (chargeable, ₹20/order + GST). Our strategies exit
> at 15:00 explicitly to avoid this. Swing positions in cash use `CNC`;
> F&O overnight positions use `MARGIN`.

### 6. Portfolio & funds

- `GET /positions`, `GET /holdings`, `GET /funds` — used by `execution/risk.py`
  for pre-trade margin checks and by the paper broker for state reconciliation.

### 7. Instrument master

Dhan publishes the full instrument list (CSV) per segment
(`GET /instrument/{exchange_segment}`). Contains `security_id`, trading symbol,
lot size, freeze qty, expiry, strike. `data/instruments.py` downloads and caches
this — **never hardcode security IDs or lot sizes.**

---

## Mapping to this codebase

| Concern | Module |
|---|---|
| REST calls, retries, error mapping | `data/dhan_client.py` (`DhanClient`) |
| Parquet OHLCV cache (daily + minute) | `data/store.py` (`BarStore`) |
| Instrument master + lot sizes | `data/instruments.py` |
| Paper fills at LTP ± slippage | `execution/paper.py` (`PaperBroker`) |
| Live orders via `dhanhq` | `execution/dhan_live.py` (`DhanBroker`) |
| Risk gates, kill switch, square-off | `execution/risk.py` (`RiskManager`) |

## Operational notes

- **Rate limits** are enforced by Dhan; our client retries with backoff and
  keeps poll intervals conservative (1 quote poll / 2–5 s max).
- **Shared budget (M32.2):** every process on one data directory that talks to `*.dhan.co` (the dashboard, every
  `algod` command) takes its data / market-feed / option-chain requests from `data/state/dhan_budget.db`: 4.5 data
  req/s in total (burst 1), background lanes (`sync`, CLI `bulk`) ≤ 3 req/s so the dashboard keeps ≥ 1.5 req/s, and
  per-IST-day allotments that survive restarts — sync 15,000, bulk 83,000 (the CLI `--max-requests` default), all
  together 100,000. A 429 in any process starts a 30 s cooldown every process waits out. Orders stay on the
  in-process limiter. A process started before this change (e.g. a long backfill) does not see the budget.
- **Access token expiry:** 24 h; regenerate each trading morning from the Dhan web console and save it in F9
  (written to `.env` as `DHAN_ACCESS_TOKEN`) — never commit it. Steps: runbook § Dhan token renewal (OPS-5).
- **Errors:** treat any non-`success` `status` in the response body as a failed
  call (`DhanAPIError`); order rejections carry exchange messages — log them
  verbatim in the trade journal.
- **Market hours:** 09:15–15:30 NSE. The risk manager enforces entry/exit
  windows and a 15:00 square-off timer for intraday strategies.

## Verified data facts (live Dhan, 2026-12-01)

Checked with read-only history calls against real corporate actions (Tata Steel 10:1 split, ex 2022-07-28; Wipro 1:1
bonus, ex 2024-12-03):

| Series | Basis |
|---|---|
| Daily prices (OHLC) | **back-adjusted** for splits and bonuses (Tata Steel ~₹93 the day before its split, continuous with ~₹100 after; the unadjusted price was ~₹930) |
| Intraday prices | adjusted on the same basis as daily |
| **Daily volume** | **raw** — pre-event days are in old shares (Tata Steel 5.3M the day before the split) |
| **Intraday volume** | **adjusted** to today's share count (the same day sums to 52.5M, exactly 10×) |
| Dividends | not tested (consistent with split/bonus-only adjustment; do not assume dividend-adjusted) |

Consequence: price-based logic needs no corporate-action handling, but anything reading **daily volume across an
event** (liquidity filters, participation caps, volume signals) is off by the split factor. The platform records splits and
bonuses (`MD-07..09`) and re-bases daily volume at load time (`adjust_volume`, default on); `MD-10` suggests events you
have not recorded by looking for persistent steps in raw daily volume.

## M32.0 probe — facts the data platform rests on (to be filled from a trading day)

`algod dhan-probe` (read-only, ≤ 300 REST requests a run, token never written) merges sections into
`data/reports/dhan-probe-<IST date>.json`. Run on one trading day:

| When (IST) | Command | Measures |
|---|---|---|
| any time 09:30–15:00 | `make algod ARGS="dhan-probe session"` (≈ 2 min of WebSocket + ≈ 20 REST) | V1 connect + subscribe 510 instruments in batches of 100 (805 / 429), V2 packet layout + `LTT` convention (`utc` vs `ist_as_utc`) + feed lag, V3 intraday API serving today's minutes and lag, V5 rolling options for the current week today, V6 1-min history depth, V7 every trade vs snapshots |
| 15:35, 16:00, 16:30, 18:00 | `make algod ARGS="dhan-probe eod"` (15 REST each) | V4: today's 1-min / 5-min / daily bars for 5 symbols, saved under `data/reports/dhan-probe/<date>/` and diffed against the earlier runs |
| next morning 08:30 | `make algod ARGS="dhan-probe eod"` | V4: the same session once more (an `eod` run before 09:15 snapshots the previous trading day) |

Defaults used until the results are in (owner, 2026-12-09): `LTT` read as **IST-as-UTC** (unverified), EOD-ready
**16:15 IST**, intraday-API gap fill **off**, auto-sync and live capture **off** until switched on.

| Fact | Result | Default chosen |
|---|---|---|
| V1 subscribe 510 / 805 / 429 | — | — |
| V2 `LTT` convention, feed lag | — | IST-as-UTC (unverified) |
| V3 today's minutes from the intraday API, lag | — | gap fill off |
| V4 bars final from | — | EOD-ready 16:15 |
| V5 current-week options same day | — | after expiry |
| V6 1-min depth | — | 5 years (Dhan docs) |
| V7 every trade or snapshots | — | — |
