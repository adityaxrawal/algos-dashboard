"""M19 — F&O engine correctness (QS-STR-06..09, QS-DATA-04/07).

Settlement: index F&O held into expiry settles at intrinsic value against NSE's official closing index value, with
exercise STT on long in-the-money options, never at the option's last traded price.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.backtest.engine import BacktestEngine
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import Instrument, OrderIntent, ProductType, Segment, Side

CAP = 5_000_000.0
EXP = date(2024, 6, 27)
# NSE official closes on 2024-06-27 (ind_close_all_27062024.csv): Nifty 50 24,044.50, Nifty Bank 52,811.30
NIFTY_CLOSE, BANKNIFTY_CLOSE = 24_044.50, 52_811.30


def _opt(strike: int, kind: str, underlying: str = "NIFTY", lot: int = 25, expiry: date = EXP) -> Instrument:
    sym = f"{underlying}-{expiry.strftime('%d%b%Y').upper()}-{strike}-{kind}"
    return Instrument("1", sym, Segment.NSE_FNO, "OPTIDX", lot_size=lot, margin_pct=1.0, underlying=underlying, expiry=expiry)


def _fut(underlying: str = "NIFTY", lot: int = 25, expiry: date = EXP) -> Instrument:
    sym = f"{underlying}-FUT-{expiry.strftime('%d%b%Y').upper()}"
    return Instrument("2", sym, Segment.NSE_FNO, "FUTIDX", lot_size=lot, margin_pct=0.12, underlying=underlying, expiry=expiry)


def _bars(price: float, spot: float, days=("2024-06-26", "2024-06-27"), n_per_day: int = 4) -> pd.DataFrame:
    """5-minute bars ending 15:25 IST on each day; constant price so only settlement moves PnL."""
    idx = pd.DatetimeIndex(
        [ts for d in days for ts in pd.date_range(f"{d} 15:10", periods=n_per_day, freq="5min", tz="Asia/Kolkata")]
    )
    return pd.DataFrame({"open": price, "high": price, "low": price, "close": price, "volume": 10_000.0, "spot": spot}, index=idx)


class Script(Strategy):
    """Emits fixed intents on the n-th bar: {n: [(symbol, side, qty)]}."""

    name = "m19-script"

    def __init__(self, plan):
        self.plan, self.n = plan, 0

    def on_bar(self, ctx):
        self.n += 1
        return [OrderIntent(s, side, q, product=ProductType.MARGIN, tag=f"t{self.n}-{s}", reason="script")
                for s, side, q in self.plan.get(self.n, [])]


def _engine(insts, closes=None, **kw):
    return BacktestEngine({i.symbol: i for i in insts}, CostModel(slippage_pct=0.0), starting_capital=CAP,
                          allow_short_options=True, allow_overnight=True, settlement_closes=closes, **kw)


def _settle_row(res, sym):
    t = res.trades[res.trades["symbol"] == sym]
    assert len(t) == 1, res.trades
    return t.iloc[0]


# ---- QS-STR-07 / QS-DATA-07: settlement at intrinsic against the official close -------------------------------------


def test_golden_long_itm_call_settles_at_intrinsic_with_exercise_stt():
    ce = _opt(24_000, "CE")
    data = {ce.symbol: _bars(price=60.0, spot=24_030.0)}  # last traded 60 — must NOT be the exit price
    res = _engine([ce], {"NIFTY": {EXP: NIFTY_CLOSE}}).run(Script({1: [(ce.symbol, Side.BUY, 25)]}), data)
    t = _settle_row(res, ce.symbol)
    assert t["reason"] == "expiry settlement"
    assert t["exit_price"] == pytest.approx(44.50)
    assert pd.Timestamp(t["exit_ts"]).date() == EXP
    settle_fill = res.fills.iloc[-1]
    # exercise STT 0.15 % of intrinsic (NSE/FATAX/73524): 44.50 x 25 x 0.0015 = 1.66875 -> 1.67; Dhan's ₹20 brokerage on
    # an exercised option + 18 % GST = 23.60; no exchange charge, SEBI fee or stamp duty (no exchange order)
    assert settle_fill["stt"] == pytest.approx(1.67)
    assert settle_fill["brokerage"] == pytest.approx(20.0) and settle_fill["gst"] == pytest.approx(3.60)
    assert settle_fill["costs"] == pytest.approx(25.27)
    assert settle_fill["transaction"] == 0.0 and settle_fill["stamp"] == 0.0
    assert res.skipped_trades.get("expiry_settled_official_close") == 1


def test_a_contract_whose_bars_stop_early_on_expiry_day_still_settles_at_the_sessions_end():
    """Real Dhan data (17 Nov 2026): series are relative to spot, so a hedge strike drifts out of the fetched window and its
    bars stop at 13:26. It must settle with the rest at the end of expiry day, not when its own bars run out, or the short
    it covers is left naked for the afternoon."""
    hedge, short = _opt(23_900, "PE"), _opt(24_000, "PE")
    full = _bars(price=20.0, spot=24_030.0)
    early = full[~((full.index.date == EXP) & (full.index.time > pd.Timestamp("15:10").time()))]  # stops at 15:10 on expiry day
    data = {hedge.symbol: early.assign(close=5.0, open=5.0, high=5.0, low=5.0), short.symbol: full}
    plan = {1: [(hedge.symbol, Side.BUY, 25)], 2: [(short.symbol, Side.SELL, 25)]}
    res = _engine([hedge, short], {"NIFTY": {EXP: NIFTY_CLOSE}}).run(Script(plan), data)
    exits = res.trades.set_index("symbol")["exit_ts"]
    assert pd.Timestamp(exits[hedge.symbol]) == pd.Timestamp(exits[short.symbol]) == full.index[-1]  # both at the session's last bar
    assert not res.skipped_trades.get("hedge_closed_before_short")


def test_otm_put_expires_worthless_paying_only_dhans_expiry_brokerage():
    pe = _opt(24_000, "PE")
    data = {pe.symbol: _bars(price=3.0, spot=24_030.0)}
    res = _engine([pe], {"NIFTY": {EXP: NIFTY_CLOSE}}).run(Script({1: [(pe.symbol, Side.BUY, 25)]}), data)
    t = _settle_row(res, pe.symbol)
    assert t["exit_price"] == 0.0
    assert res.fills.iloc[-1]["costs"] == pytest.approx(23.60)  # ₹20 on an expired option + GST, no STT


def test_short_itm_put_is_assigned_at_intrinsic_without_stt():
    pe = _opt(24_100, "PE")
    data = {pe.symbol: _bars(price=80.0, spot=24_030.0)}
    res = _engine([pe], {"NIFTY": {EXP: NIFTY_CLOSE}}).run(Script({1: [(pe.symbol, Side.SELL, 25)]}), data)
    t = _settle_row(res, pe.symbol)
    assert t["exit_price"] == pytest.approx(55.50)  # 24,100 - 24,044.50
    assert t["gross_pnl"] == pytest.approx((80.0 - 55.50) * 25)
    assert res.fills.iloc[-1]["stt"] == 0.0 and res.fills.iloc[-1]["costs"] == pytest.approx(23.60)  # assigned: brokerage + GST


def test_banknifty_uses_its_own_official_close():
    ce = _opt(52_500, "CE", underlying="BANKNIFTY", lot=15)
    data = {ce.symbol: _bars(price=400.0, spot=52_700.0)}
    res = _engine([ce], {"BANKNIFTY": {EXP: BANKNIFTY_CLOSE}}).run(Script({1: [(ce.symbol, Side.BUY, 15)]}), data)
    assert _settle_row(res, ce.symbol)["exit_price"] == pytest.approx(311.30)


def test_index_future_settles_at_the_official_close():
    fut = _fut()
    data = {fut.symbol: _bars(price=24_100.0, spot=24_030.0)}
    res = _engine([fut], {"NIFTY": {EXP: NIFTY_CLOSE}}).run(Script({1: [(fut.symbol, Side.BUY, 25)]}), data)
    t = _settle_row(res, fut.symbol)
    assert t["exit_price"] == pytest.approx(NIFTY_CLOSE)
    assert res.fills.iloc[-1]["stt"] == 0.0


def test_without_an_official_close_settlement_falls_back_to_spot_and_is_counted():
    ce = _opt(24_000, "CE")
    data = {ce.symbol: _bars(price=60.0, spot=24_030.0)}
    res = _engine([ce], {}).run(Script({1: [(ce.symbol, Side.BUY, 25)]}), data)
    assert _settle_row(res, ce.symbol)["exit_price"] == pytest.approx(30.0)  # spot 24,030 on the last bar
    assert res.skipped_trades.get("expiry_settled_on_spot") == 1


def test_missing_expiry_day_bars_still_settle_on_the_expiry_close_and_are_counted():
    """QS-DATA-04: the option has no bars on expiry day (data gap); settlement still uses the expiry date's close."""
    ce = _opt(24_000, "CE")
    other = _opt(24_500, "CE")  # keeps the clock running through expiry day and after
    data = {
        ce.symbol: _bars(price=60.0, spot=24_030.0, days=("2024-06-26",)),
        other.symbol: _bars(price=1.0, spot=24_030.0, days=("2024-06-26", "2024-06-27", "2024-06-28")),
    }
    res = _engine([ce, other], {"NIFTY": {EXP: NIFTY_CLOSE}}).run(Script({1: [(ce.symbol, Side.BUY, 25)]}), data)
    assert _settle_row(res, ce.symbol)["exit_price"] == pytest.approx(44.50)
    assert res.skipped_trades.get("expiry_day_bars_missing") == 1


def test_settlement_cost_breakdown_is_decimal_exact():
    cm = CostModel()
    long_itm = cm.settlement_cost_decimal(Decimal("44.50"), 25, is_long=True, instrument_type="OPTIDX")
    assert long_itm["stt"] == Decimal("1.67") and sum(long_itm.values()) == Decimal("25.27")
    assert sum(cm.settlement_cost_decimal(Decimal("44.50"), 25, is_long=False, instrument_type="OPTIDX").values()) == Decimal("23.60")
    assert sum(cm.settlement_cost_decimal(Decimal(0), 25, is_long=True, instrument_type="OPTIDX").values()) == Decimal("23.60")
    assert sum(cm.settlement_cost_decimal(Decimal("24044.50"), 25, is_long=True, instrument_type="FUTIDX").values()) == 0


def test_official_closes_follow_nse_index_renames_and_skip_unmapped_underlyings():
    from algo_dashboard.data.index_settlement import official_closes

    class _Archive:
        def load(self, dataset, start, end):
            assert dataset == "index_close"
            return pd.DataFrame({
                "trade_date": pd.to_datetime(["2013-01-31", "2015-11-26", "2024-06-27", "2024-06-27"]),
                "index_name": ["S&P CNX Nifty", "Nifty 50", "Nifty 50", "Nifty Bank"],
                "close": [6034.75, 7883.80, NIFTY_CLOSE, BANKNIFTY_CLOSE],
            })

    out = official_closes(_Archive(), ["NIFTY", "RELIANCE"], date(2013, 1, 1), date(2024, 12, 31))
    assert set(out) == {"NIFTY"}  # RELIANCE has no official index close; BANKNIFTY was not asked for
    assert out["NIFTY"] == {date(2013, 1, 31): 6034.75, date(2015, 11, 26): 7883.80, EXP: NIFTY_CLOSE}


def test_settlement_closes_enter_the_data_version_hash_only_when_present():
    from algo_dashboard.backtest.repro import compute_data_version_hash

    data = {"X": _bars(1.0, 1.0)}
    base = compute_data_version_hash(data)
    assert compute_data_version_hash(data, {}) == base
    assert compute_data_version_hash(data, {"NIFTY": {EXP: NIFTY_CLOSE}}) != base


# ---- QS-STR-08: option spread in ticks, not a % of premium ----------------------------------------------------------


def _first_fills(inst, price, side, spread_ticks, slippage_pct=0.005):
    eng = BacktestEngine({inst.symbol: inst}, CostModel(slippage_pct=slippage_pct), starting_capital=CAP,
                         allow_short_options=True, allow_overnight=True, option_spread_ticks=spread_ticks)
    res = eng.run(Script({1: [(inst.symbol, side, inst.lot_size)]}), {inst.symbol: _bars(price=price, spot=24_000.0)})
    return res.fills.iloc[0]


def _far_opt(strike=24_000, kind="CE"):
    return _opt(strike, kind, expiry=date(2024, 7, 25))


def test_option_fills_pay_half_the_spread_in_ticks_and_no_percentage_slippage():
    ce = _far_opt()
    buy = _first_fills(ce, 100.0, Side.BUY, 2)
    sell = _first_fills(ce, 100.0, Side.SELL, 2)
    assert buy["price"] == pytest.approx(100.05) and buy["ref_price"] == pytest.approx(100.0)  # not 100.5 (0.5 %)
    assert sell["price"] == pytest.approx(99.95)


def test_an_odd_spread_rounds_the_half_spread_adversely_to_whole_ticks():
    assert _first_fills(_far_opt(), 100.0, Side.BUY, 3)["price"] == pytest.approx(100.10)  # 1.5 ticks -> 2 ticks


def test_a_sell_never_fills_below_one_tick():
    assert _first_fills(_far_opt(24_500), 0.05, Side.SELL, 4)["price"] == pytest.approx(0.05)


def test_futures_keep_percentage_slippage_when_option_spread_is_set():
    fut = _fut(expiry=date(2024, 7, 25))
    f = _first_fills(fut, 24_000.0, Side.BUY, 2, slippage_pct=0.0005)
    assert f["price"] == pytest.approx(24_012.0)  # 5 bps, unaffected by option_spread_ticks


def test_without_option_spread_ticks_options_keep_the_old_percentage_slippage():
    assert _first_fills(_far_opt(), 10.0, Side.BUY, None)["price"] == pytest.approx(10.05)  # 0.5 % of 10 = 0.05
    assert _first_fills(_far_opt(), 100.0, Side.BUY, None)["price"] == pytest.approx(100.5)


def test_option_spread_ticks_is_a_request_field_defaulted_from_settings():
    from algo_dashboard.errors import AppError
    from algo_dashboard.services import backtest as bt

    block = {"underlyings": [{"symbol": "NIFTY", "security_id": "13", "kind": "index"}], "options": True}
    assert bt.normalise_fno(block)["option_spread_ticks"] is None
    resolved = bt.resolve_fno(bt.normalise_fno(block), {"option_spread_ticks": 2})
    assert bt._fno_engine_kwargs(resolved)["option_spread_ticks"] == 2.0
    assert bt.normalise_fno({**block, "option_spread_ticks": 4})["option_spread_ticks"] == 4
    with pytest.raises(AppError):
        bt.normalise_fno({**block, "option_spread_ticks": 101})


# ---- delta in ctx.contracts (QS-STR-05 support) --------------------------------------------------------------------


def _chain_book(iv=14.0, now="2025-03-18 15:25"):
    from algo_dashboard.backtest.contracts import ContractBook
    from algo_dashboard.data.fno_reference import format_option_symbol

    ts = pd.Timestamp(now, tz="Asia/Kolkata")
    insts, hist = {}, {}
    for k in range(24_500, 25_550, 50):
        for t in ("CE", "PE"):
            sym = format_option_symbol("NIFTY", date(2025, 3, 20), k, t)
            insts[sym] = Instrument("", sym, Segment.NSE_FNO, "OPTIDX", lot_size=75, underlying="NIFTY", expiry=date(2025, 3, 20))
            hist[sym] = pd.DataFrame({"open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0, "volume": 1.0, "oi": 1.0, "iv": iv,
                                      "spot": 25_000.0, "strike": float(k)}, index=pd.DatetimeIndex([ts]))
    return ContractBook(insts, hist, ts)


def test_chain_quotes_carry_black_scholes_delta_from_dhans_iv():
    from algo_dashboard.backtest.options_model import bs_greeks

    book = _chain_book()
    calls = {c.strike: c for c in book.chain("NIFTY", option_type="CE")}
    puts = {c.strike: c for c in book.chain("NIFTY", option_type="PE")}
    t_years = (pd.Timestamp("2025-03-20 15:30", tz="Asia/Kolkata") - pd.Timestamp("2025-03-18 15:25", tz="Asia/Kolkata")) / pd.Timedelta(days=365)
    want = bs_greeks(25_000.0, 25_200.0, t_years, 0.0, 0.14, "CE")["delta"]
    assert calls[25_200].delta == pytest.approx(want, rel=1e-9)
    assert 0.45 < calls[25_000].delta < 0.55 and -0.55 < puts[25_000].delta < -0.45
    deltas = [calls[k].delta for k in sorted(calls)]
    assert deltas == sorted(deltas, reverse=True)  # call delta falls as the strike rises
    assert calls[25_000].delta - puts[25_000].delta == pytest.approx(1.0)  # put-call parity at r = 0


def test_delta_is_none_without_iv_and_by_delta_picks_the_nearest_absolute_delta():
    assert all(c.delta is None for c in _chain_book(iv=float("nan")).chain("NIFTY"))
    assert _chain_book(iv=float("nan")).by_delta("NIFTY", "CE", 0.25) is None
    book = _chain_book()
    pick = book.by_delta("NIFTY", "PE", 0.25)
    best = min(book.chain("NIFTY", option_type="PE"), key=lambda c: abs(abs(c.delta) - 0.25))
    assert pick == best.symbol and best.strike < 25_000  # an OTM put
    assert book.by_delta("NIFTY", "PE", -0.25) == pick  # the sign of the target is ignored


# ---- QS-STR-09: margin for hedged spreads reflects the hedge --------------------------------------------------------

FAR = date(2024, 7, 25)


class Recorder(Script):
    """Script that also records ctx.cash and ctx.equity on every bar."""

    def __init__(self, plan):
        super().__init__(plan)
        self.cash, self.equity = [], []

    def on_bar(self, ctx):
        self.cash.append(ctx.cash)
        self.equity.append(ctx.equity)
        return super().on_bar(ctx)


def _spread_run(plan, capital=CAP, prices=None, spot=25_000.0):
    lo, hi = _opt(24_000, "PE", expiry=FAR), _opt(24_100, "PE", expiry=FAR)
    prices = prices or {lo.symbol: 40.0, hi.symbol: 60.0}
    data = {s: _bars(price=p, spot=spot, days=("2024-06-25", "2024-06-26", "2024-06-27")) for s, p in prices.items()}
    eng = BacktestEngine({lo.symbol: lo, hi.symbol: hi}, CostModel(slippage_pct=0.0), starting_capital=capital,
                         allow_short_options=True, allow_overnight=True, short_option_margin_pct=0.15)
    rec = Recorder({n: [(s, side, q) for s, side, q in legs] for n, legs in plan.items()})
    return eng, rec, eng.run(rec, data), lo.symbol, hi.symbol


def test_a_short_put_covered_by_a_long_put_ties_up_only_the_spread_width():
    lo, hi = _opt(24_000, "PE", expiry=FAR).symbol, _opt(24_100, "PE", expiry=FAR).symbol
    _, rec, res, *_ = _spread_run({1: [(lo, Side.BUY, 25)], 3: [(hi, Side.SELL, 25)]})
    long_fill, short_fill = res.fills.iloc[0], res.fills.iloc[1]
    # the short is sent on bar 3 and fills on bar 4 (rec index 3): cash fell by the spread margin (100 x 25) plus costs,
    # not by 15 % of 25,000 x 25
    drop = rec.cash[2] - rec.cash[3]
    assert drop == pytest.approx(100.0 * 25 + short_fill["costs"], rel=1e-9)
    assert res.skipped_trades.get("hedged_short_option_entries") == 1
    assert long_fill["side"] == "BUY"


def test_naked_or_short_first_gets_no_hedge_benefit():
    lo, hi = _opt(24_000, "PE", expiry=FAR).symbol, _opt(24_100, "PE", expiry=FAR).symbol
    # 20,000 capital: the 2,500 spread margin fits, the 93,750 naked margin does not
    _, _, hedged, *_ = _spread_run({1: [(lo, Side.BUY, 25)], 3: [(hi, Side.SELL, 25)]}, capital=20_000.0)
    assert hedged.fills[hedged.fills["symbol"] == hi]["side"].iloc[0] == "SELL"  # the short opened
    _, _, short_first, *_ = _spread_run({1: [(hi, Side.SELL, 25)], 3: [(lo, Side.BUY, 25)]}, capital=20_000.0)
    assert short_first.skipped_trades.get("rejected_margin", 0) >= 1
    assert hi not in set(short_first.fills["symbol"])  # the naked short never opened


def test_a_partly_hedged_short_blends_spread_and_naked_margin():
    lo, hi = _opt(24_000, "PE", expiry=FAR).symbol, _opt(24_100, "PE", expiry=FAR).symbol
    _, rec, res, *_ = _spread_run({1: [(lo, Side.BUY, 25)], 3: [(hi, Side.SELL, 50)]})
    drop = rec.cash[2] - rec.cash[3]
    assert drop == pytest.approx(25 * 100.0 + 25 * 0.15 * 25_000.0 + res.fills.iloc[1]["costs"], rel=1e-9)


def test_closing_the_hedge_first_moves_cash_into_the_shorts_margin_or_is_refused():
    lo, hi = _opt(24_000, "PE", expiry=FAR).symbol, _opt(24_100, "PE", expiry=FAR).symbol
    plan = {1: [(lo, Side.BUY, 25)], 3: [(hi, Side.SELL, 25)], 5: [(lo, Side.SELL, 25)]}
    _, rec, res, *_ = _spread_run(plan)
    # bar 6 (rec index 5): the long was sold (+premium) and 93,750 - 2,500 more margin was tied to the now-naked short;
    # equity only moves by the sale's costs
    sale = res.fills.iloc[2]
    assert rec.cash[4] - rec.cash[5] == pytest.approx((0.15 * 25_000.0 - 100.0) * 25 - (40.0 * 25 - sale["costs"]), rel=1e-9)
    assert rec.equity[5] == pytest.approx(rec.equity[4] - sale["costs"], rel=1e-9)
    _, _, tight, *_ = _spread_run(plan, capital=20_000.0)
    rejected = tight.orders[(tight.orders["status"] == "rejected") & (tight.orders["symbol"] == lo)]
    assert len(rejected) == 1 and "hedge" in rejected.iloc[0]["reason"]


# ---- QS-STR-06: atomic multi-leg orders ----------------------------------------------------------------------------


class Legs(Strategy):
    """Sends {n: [(symbol, side, qty), ...]} on bar n as ONE leg group (meta leg_group), in the order given."""

    name = "m19-legs"

    def __init__(self, plan):
        self.plan, self.n = plan, 0

    def on_bar(self, ctx):
        self.n += 1
        return [OrderIntent(s, side, q, product=ProductType.MARGIN, tag=f"g{self.n}-{s}", reason="legs", meta={"leg_group": f"g{self.n}"})
                for s, side, q in self.plan.get(self.n, [])]


def _legs_run(plan, capital=CAP, drop=None, allow_shorts=True):
    lo, hi, ce = _opt(24_000, "PE", expiry=FAR), _opt(24_100, "PE", expiry=FAR), _opt(25_000, "CE", expiry=FAR)
    days = ("2024-06-25", "2024-06-26", "2024-06-27")
    data = {lo.symbol: _bars(40.0, 25_000.0, days), hi.symbol: _bars(60.0, 25_000.0, days), ce.symbol: _bars(120.0, 25_000.0, days)}
    for sym, i in (drop or []):
        data[sym] = data[sym].drop(data[sym].index[i])
    eng = BacktestEngine({i.symbol: i for i in (lo, hi, ce)}, CostModel(slippage_pct=0.0), starting_capital=capital,
                         allow_short_options=allow_shorts, allow_overnight=True, short_option_margin_pct=0.15)
    return eng.run(Legs(plan), data), lo.symbol, hi.symbol, ce.symbol


LO, HI, CE = (_opt(24_000, "PE", expiry=FAR).symbol, _opt(24_100, "PE", expiry=FAR).symbol, _opt(25_000, "CE", expiry=FAR).symbol)


def test_a_leg_group_fills_together_with_the_hedge_leg_first():
    # sent short-first; the engine buys the hedge first, so the short gets spread margin and fits in 20,000
    res, *_ = _legs_run({1: [(HI, Side.SELL, 25), (LO, Side.BUY, 25)]}, capital=20_000.0)
    first = res.fills.iloc[:2]
    assert list(first["symbol"]) == [LO, HI] and list(first["side"]) == ["BUY", "SELL"]
    assert first["ts"].nunique() == 1
    assert res.skipped_trades.get("hedged_short_option_entries") == 1


def test_if_any_leg_is_refused_when_sent_no_leg_is_queued():
    res, *_ = _legs_run({1: [(LO, Side.BUY, 25), (HI, Side.SELL, 25)]}, allow_shorts=False)
    assert res.fills.empty
    assert res.skipped_trades.get("multileg_rejected") == 1
    lo_rows = res.orders[res.orders["symbol"] == LO]
    assert list(lo_rows["status"]) == ["queued", "cancelled"]  # queued, then withdrawn when the short was refused


def test_legs_wait_for_a_bar_on_which_every_leg_can_fill():
    res, *_ = _legs_run({1: [(LO, Side.BUY, 25), (HI, Side.SELL, 25)]}, drop=[(HI, 1)])  # HI has no bar 2
    first = res.fills.iloc[:2]
    bar3 = _bars(1.0, 1.0, ("2024-06-25",)).index[2]
    assert first["ts"].nunique() == 1 and first["ts"].iloc[0] == bar3  # neither leg filled on bar 2


def test_a_leg_that_fails_at_fill_time_unwinds_the_legs_already_filled():
    # the long put is affordable, the naked short call (93,750 margin) is not: the put is bought and sold back on the same bar
    res, *_ = _legs_run({1: [(LO, Side.BUY, 25), (CE, Side.SELL, 25)]}, capital=20_000.0)
    assert res.skipped_trades.get("multileg_unwound") == 1
    put = res.fills[res.fills["symbol"] == LO]
    assert list(put["side"]) == ["BUY", "SELL"] and put["ts"].nunique() == 1
    assert CE not in set(res.fills["symbol"])
    assert not any(p.is_open for p in res.final_positions.values())


def test_a_group_that_loses_a_leg_is_cancelled_whole():
    from algo_dashboard.backtest.engine import PendingOrder

    eng = BacktestEngine({i.symbol: i for i in (_opt(24_000, "PE", expiry=FAR), _opt(24_100, "PE", expiry=FAR))},
                         CostModel(slippage_pct=0.0), starting_capital=CAP, allow_short_options=True)
    g = {"leg_group": "g"}
    only = PendingOrder(intent=OrderIntent(LO, Side.BUY, 25, meta=g), emitted_at=pd.Timestamp("2024-06-25", tz="Asia/Kolkata"),
                        instrument=eng.instruments[LO], from_strategy=True, group_size=2)  # its sibling was dropped
    bars = _bars(40.0, 25_000.0, ("2024-06-25",))
    assert eng._resolve_group([only], bars.index[1], {LO: bars}, {LO: 1}) == []
    assert eng.fill_log == [] and eng._diagnostics.get("multileg_rejected") == 1
