# STRATEGY_PLUGIN_CONTRACT

Strategies live **only** under `backend/src/algo_dashboard/strategies/<plugin>/`. No strategy ids, class names or
strategy-specific branches anywhere else (`backend/scripts/check_no_strategy_names.py` fails CI otherwise).
Working example: `strategies/reference_sma/` (a contract exemplar, not a recommendation).

## Shape

```python
class MyParams(BaseModel):                       # single source of truth → JSON Schema → the UI form (STR-03)
    fast: int = Field(5, ge=2, le=200, description="Fast SMA length")

class MyStrategy(Strategy):
    name = "my-strategy"; version = "1.0.0"; summary = "one-line hypothesis"
    params_model = MyParams
    def __init__(self, **params): ...             # called with params_model.model_dump()
    def on_start(self, ctx): ...                  # optional
    def on_bar(self, ctx) -> list[OrderIntent]: ...   # required; completed bars only
    def on_end(self, ctx): ...                    # optional
    def dump_state(self) -> dict / load_state(d)  # optional JSON round-trip for restarts

# strategies/my_strategy/__init__.py
register("my-strategy", MyStrategy)               # discovered on app start (registry.discover())
```

`ctx` (read-only): `now`, `history[symbol]` (bars up to **and including** now), `daily_history`, `last_prices`,
`positions`, `instruments`, `cash`, `equity`, `has_pending(symbol)`, `position(symbol)`, `record_skip(reason)`.
An `OrderIntent` carries symbol, side, integer quantity, order type, optional limit/stop price, product
(`INTRADAY` | `CNC` | `MARGIN`), a `tag` (readable prefix) and `reason`.

## Rules

- Return intents only — never call a broker, read files/env/clock/network, persist state, or mutate `ctx`.
- Deterministic: same `(code hash, data hash, config)` ⇒ byte-identical results; no wall clock, no unseeded randomness.
- Ask the platform for quantity with `ctx.size(symbol, stop=None)` (UI-selected sizing mode; `risk_per_trade` needs the `stop`).
  `0` means "cannot size" — skip the entry. Hard-coded quantities still work but ignore the UI's sizing choice.
- Stops/targets/trailing are **strategy-managed**: use `strategies/toolkit.py` (`TrailingStop` — JSON round-trips through
  `dump_state`, `breakeven_stop`, `time_stop_due`, `stop_exit_intent`, `bracket_exits`). Orders live `order_ttl_bars`
  (default 1), so re-issue the stop each bar from its current level. Stops resolve before limits on the same bar and gap-aware.
- The engine owns sizing caps, risk (`RiskManager` gates every intent), execution, costs and session rules; a rejected
  intent shows up in the skip log with its reason.
- Declare capabilities as class attributes (`segments`, `timeframes`, `allows_overnight`, `warmup_bars`); the platform
  validates them generically. `warmup_bars` (bars of the strategy's timeframe, `None` = the loop's 90-day daily /
  10-day intraday window) is also what paper and live load before the first decision — from the local bar store,
  Dhan only for the latest days. Set it in `__init__` when a parameter decides it (fut-trend: `3 × ema_n + atr_n`).

## Quality bar (enforced by tests)

`backend/tests/test_plugin_contract.py` runs for **every** registered plugin automatically:

1. params model present, renders a JSON schema, `name/version/summary` set;
2. deterministic (run twice → identical trades and equity);
3. no lookahead (mutating future bars never changes earlier decisions or equity);
4. a committed golden fixture `backend/tests/fixtures/golden_<id>_expected.json` (hand-verifiable data and expected trades;
   the plugin's own test asserts it);
5. intents valid (positive int quantity, lot multiples, ticks, known symbols);
6. same plugin runs in paper (`TradingLoop`+`PaperBroker`) and live dry-run (`DhanBroker` → fake Dhan).

Going live additionally needs the promotion gate (20 paper sessions + approved review — see STATUS) and starts at
minimum size.

## Execution helpers (M14)

All in `strategies/toolkit.py`; each works the same in backtest, paper and live.

- **`target_position_intent(ctx, symbol, target_qty, product=…)`** — one MARKET order that takes the position to `target_qty` (signed; a flip is one order).
  Returns `None` and records why in the run diagnostics when it must not trade: `position_unknown` (the live loop could not read the broker's
  positions — `ctx.positions_reliable` is False — so a flat book is NOT assumed), an order is already working, or `target_not_lot_multiple`.
- **Bracket (Super Order)** — put `meta={"bracket": {"stop": …, "target": …, "trail": …}}` on an *entry* intent (`trail` optional, a price jump). Long needs
  `stop < price < target`, short the mirror; an incoherent bracket rejects the order. **Backtest/paper:** the platform emulates the exits (stop wins when both
  hit one bar, gaps fill at the open, trailing ratchets in whole `trail` steps, a manual exit cancels the bracket; paper levels survive a restart). **Live:** when
  the broker client supports it the entry goes to Dhan as ONE Super Order and the exits are the exchange's (the loop does not also emulate them);
  otherwise it falls back to emulation. *The live Super Order path is verified against the fake Dhan only* — confirm on a real account that the entry leg's
  fill is reported before relying on it.
- **`cancel_pending_intent(symbol)`** — drops this strategy's working order(s) for the symbol. A **partial fill keeps what filled and leaves the remainder
  working** until you cancel it (or it completes); the platform never stacks a second order on a working one.



## Scaffold generator and notebooks (M15)

`algod new-strategy <id> --kind blank|mean-reversion|momentum [--dry-run]` writes `strategies/<id>/{__init__,strategy}.py`,
`backend/tests/test_plugin_<id>.py` and a **draft** golden fixture. Nothing is overwritten (all-or-nothing). The generated strategy opens with a
HYPOTHESIS / EXPECTED FAILURE MODES block to fill in. The golden test **skips** until you hand-verify the trades and set
`hand_verified: true` — expected values are never generated from the code under test. `blank` fails the generic "produces intents"
contract test on purpose until you write the logic. Plain hand-written plugins remain fully supported.

`from algo_dashboard.research import notebook as nb` gives `bars`, `backtest` (same validation, costs and engine as F4; exploratory,
persists nothing), `research` (runs F12's job and saves its artifact) and `plot_equity`. Examples: `backend/notebooks/`.


## F&O in paper and live (M16)

A deployment with an `fno` block gives the strategy the **same** `ctx.contracts` as a backtest (`spot`, `chain`, `atm`, `by_delta`, `nearest_expiry`; quotes carry `delta`) and the
same contract symbols (`NIFTY-08DEC2026-25700-CE`), so a plugin needs no mode-specific code. Differences to know about:
- Contracts come from the cached **Dhan NSE_FNO instrument master** (sync it in F3): real expiries/strikes, Dhan's lot size, tick and freeze quantity.
  Only the nearest `expiry_code` expiries and `offsets` strikes either side of at-the-money are tracked; the window follows spot, and a contract you hold
  is never dropped before it expires.
- Contract bars carry `spot` always and `oi`/`iv` once Dhan's option-chain poll (1 request / 3 s, run by the feed) has the strike — treat `oi`/`iv` as optional,
  and `delta`/`by_delta` too (they need `iv`).
- **Spreads:** give every leg the same `meta={"leg_group": "<id>"}`. The group is all-or-none, hedge (BUY) legs first, in every mode. Backtest:
  filled on one bar, filled legs unwound if one is refused. Paper/live: every leg is checked first (working orders, short-option rules, risk, and the
  basket's capital — paper cash, live Dhan's multi-order margin with the hedge counted); then legs go one at a time, and a leg that is refused, errors
  or is not filled within the order wait is cancelled and the filled legs are closed at market, each step journalled and alerted. Buy the hedge
  first anyway: only a short entered after its long gets the spread margin.
- Opening a **short option** needs `allow_shorts`; paper reserves `short_option_margin_pct` of the underlying (the backtest's rule), live asks Dhan's margin
  calculator before each entry. Index options are closed `index_expiry_exit_days` trading days before expiry (0 = on expiry day at the square-off time);
  stock F&O is closed before expiry as always — nothing is ever left to settle.
- Holding past square-off needs the deployment's `allow_overnight`; without it everything flattens intraday.
