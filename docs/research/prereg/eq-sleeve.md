# eq-sleeve: a long-only book of the top-ranked NSE stocks by a fixed blend of accepted signals beats its benchmark net of costs

Date: 2026-12-05 · Sleeve: equity · Author: coding agent · Approved by the owner 2026-12-05

## Hypothesis and economic reason
Each accepted signal is a weak, independently motivated edge (see its prereg). Combining several weak signals with
fixed weights gives a steadier forecast than any one of them; holding the top names, sized by inverse volatility,
with gates against bear markets and illiquid names, turns that forecast into a book whose edge survives Indian
delivery costs.

## Evidence before testing
The signal preregs ([README](README.md)) and [quant-strategies-nse.md](../quant-strategies-nse.md) §4.1/§4.4/§6
(momentum + low-vol under a trend filter; 10–15 names at ₹5 L capital).

## Signals and decision gates
**Which signals:** exactly those of `eq-mom-12-1`, `eq-lowvol`, `eq-52wh`, `eq-rev-5d`, `eq-intraday-mom` that are in
the accepted-signal register when this strategy is first backtested. None other may be added without a new prereg.
They form up to three **variants**, one per horizon that has an accepted signal:

| Variant | Signals used | Rebalance (signal at the close, fill at the next open) | Product |
|---|---|---|---|
| M (monthly) | accepted 21-day signals | last trading day of each month | CNC |
| W (weekly) | accepted 5-day signals | last trading day of each week | CNC |
| I (intraday) | accepted 1-day intraday signals | every day; enter at the open, exit by 15:15 | MIS, long top *N* and short bottom *N* |

**Combination (QS-STR-01):** equal weights of the signals' scores (each −1..+1), clipped to −1..+1. Not
IC-weighted (fewer choices, nothing fitted).

**Gates (QS-STR-02, three, fixed now):**
1. *Regime* (M and W only): hold the book only while NIFTY's close is above its *L*-day simple average on the
   signal date; otherwise sell everything and stay in cash until it is above again (checked on rebalance dates).
2. *Liquidity*: a name is eligible only if its 60-day median traded value (close × volume) ≥ ₹5 crore.
3. *Cost hurdle as a rank buffer* (M and W): a held name is kept while its rank stays within the top *b × N*; a new
   name enters only into a free slot, from the top of the ranking.

**Portfolio construction (QS-STR-03):** top *N* eligible names, weights ∝ 1 / (60-day volatility of daily returns),
per-name cap 15 %, industry cap 30 % (NSE industry from the current constituent file; past members without one count
as their own industry — a known limit), no position below ₹25,000 (DP charge) — names that would fall below it are
dropped and the rest re-weighted. Sleeve capital ₹3,00,000 (requirements §5), fully invested when the regime gate is
open.

**Rebalance and no-trade band (QS-STR-04):** an existing holding is resized only when its value is more than 25 % off
its target; otherwise it is left alone.

## Parameters
| Parameter | Default | Searched | Why this range |
|---|---|---|---|
| *N* names (M, W) | 10 | 8, 10, 12 | ₹3 L at ≥ ₹25 k per name allows at most 12 |
| buffer *b* (M, W) | 1.5 | 1.0, 1.5, 2.0 | 1.0 = no buffer; 2.0 = the usual upper end |
| regime SMA *L* (M, W) | 200 | 150, 200, 250 | the common trend filters (Faber 10-month ≈ 200 days) |
| *N* per side (I) | 8 | 5, 8, 10 | ₹3 L gross split across 10–20 MIS positions |

Full grid: 27 configurations per CNC variant, 3 for I. Every configuration run counts as a trial in the ledger for
this prereg; the Deflated Sharpe uses that count **plus** the five signal-stage trials.

## Data
`nifty500-pit` daily bars; research window 2011-03-01 → 2025-11-30; hold-out **2025-12-01 →** locked (README).
Walk-forward: `research/walkforward.py`, 5 folds, purge and embargo = one rebalance period, parameters chosen on each
training fold from the grid above. Costs: `backtest/costs.py` delivery (M, W) or intraday (I) rates, fills at the
next open with the default slippage. Benchmarks (D8): NIFTY 50 price index (NIFTY 500 TRI is not stored — a known
limit) and the equal-weight universe.
**Variant I limit:** intraday bars exist only 2021-12 → and only for names still listed (survivorship), so its
backtest is shorter and optimistic; it is reported with that caveat.

## Pass/fail
Requirements §6.2, unchanged: walk-forward OOS net Sharpe ≥ 0.8; Deflated Sharpe probability ≥ 0.95; PBO ≤ 0.2;
profitable at 2× costs; ±20 % parameter moves change Sharpe < 30 %; positive in ≥ 2 of 3 sub-periods; max drawdown
≤ ⅔ of the 15 % sleeve stop, **i.e. ≤ 10 % of ₹3 L**; ≥ 200 position-periods; stress replay (QS-RISK-06, M21)
without breaching the sleeve stop. Then §6.3: one hold-out run, pass = Sharpe > 0 and drawdown within §6.2.

**If more than one variant passes §6.2,** the one with the highest OOS net Sharpe gets the single hold-out run. A
hold-out fail ends this prereg; the other variants do not get a second chance under it.

## What would make me drop this
- No signal accepted → nothing to build; recorded as "no edge found at signal stage".
- Any §6.2 fail. Note the drawdown bar: a long-only equity book with ≤ 10 % drawdown across 2011–2025 (including
  March 2020) is demanding; the regime gate is the only defence. A fail there is reported, not engineered around.
- Hold-out fail.
