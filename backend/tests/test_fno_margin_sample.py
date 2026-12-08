"""M26.5: F&O margin rates sampled from Dhan's margin calculator, stored as dated snapshots.

Owner decisions 2026-12-09: a dated snapshot per underlying, latest wins; precedence request > sample > Settings;
futures AND short options by product (MIS for INTRADAY, NRML otherwise; the sample shows whether Dhan differs);
naked short = the higher of ATM CE / PE; hedged structures are report-only (Dhan vs the engine's strike-gap figure);
paper deployments resolve rates the same way as backtests.
"""

from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace

import pytest

from algo_dashboard.data import fno_margin_sample as fms

DAY = date(2026, 12, 10)
STRIKES = [25800.0 + 50 * i for i in range(9)]  # 25,800 .. 26,200, ATM 26,000


class StubDhan:
    """Margin calculator: futures 11.27 % NRML (plan's screenshot: 1,90,502.65 for 1 lot of 65 at 25,995) / 9 % MIS;
    naked short CE 15 % of spot, PE 16 % (NRML), MIS 80 % of those; a basket = 40 000 per short leg."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def option_chain_expiries(self, scrip, seg):
        self.calls.append(("expiries", scrip, seg))
        return ["2026-12-08", "2026-12-15", "2026-12-22"]

    def option_chain(self, scrip, seg, expiry):
        self.calls.append(("chain", scrip, seg, expiry))
        strikes = {}
        for i, k in enumerate(STRIKES):
            ce_delta = round(0.9 - 0.1 * i, 2)  # 25,800 -> 0.90 ... 26,200 -> 0.10
            strikes[k] = {"CE": {"security_id": f"C{int(k)}", "last_price": 100.0 + 10 * (8 - i), "delta": ce_delta},
                          "PE": {"security_id": f"P{int(k)}", "last_price": 100.0 + 10 * i, "delta": round(ce_delta - 1, 2)}}
        return {"spot": 25995.0, "strikes": strikes}

    def ltp_price(self, sid, seg):
        self.calls.append(("ltp", sid, seg))
        return 25995.0

    def margin_calculator(self, *, security_id, exchange_segment, transaction_type, quantity, product_type, price, trigger_price=0.0):
        self.calls.append(("margin", security_id, transaction_type, product_type))
        mis = 0.8 if product_type == "INTRADAY" else 1.0
        if security_id == "FUT1":
            total = 190502.65 if product_type == "MARGIN" else 0.09 * 25995 * quantity
        elif security_id.startswith("C"):
            total = 0.15 * 25995.0 * quantity * mis
        else:
            total = 0.16 * 25995.0 * quantity * mis
        return SimpleNamespace(totalMargin=total)

    def margin_calculator_multi(self, scrips, *, include_position=True):
        assert include_position is False  # the sample must not depend on the account's open positions
        self.calls.append(("multi", tuple(s["securityId"] for s in scrips), scrips[0]["productType"]))
        return 40000.0 * sum(1 for s in scrips if s["transactionType"] == "SELL")


def _sample(client=None, **kw):
    return fms.sample_underlying(client or StubDhan(), underlying="NIFTY", index_security_id="13", lot_size=65,
                                 future_security_id="FUT1", future_expiry=date(2026, 12, 29), today=DAY, **kw)


def test_futures_rate_is_margin_over_notional_per_product():
    s = _sample()
    assert s["rates"]["futures"]["MARGIN"] == pytest.approx(190502.65 / (25995 * 65))  # 11.27 %
    assert round(s["rates"]["futures"]["MARGIN"], 4) == 0.1127
    assert s["rates"]["futures"]["INTRADAY"] == pytest.approx(0.09)
    assert s["mis_equals_nrml"] == {"futures": False, "short_option": False}


def test_naked_short_rate_is_the_higher_of_atm_ce_and_pe_as_a_share_of_spot():
    s = _sample()
    assert s["atm_strike"] == 26000.0 and s["expiry"] == "2026-12-15"  # first expiry on/after the day
    assert s["naked"]["CE"]["MARGIN"] == pytest.approx(0.15) and s["naked"]["PE"]["MARGIN"] == pytest.approx(0.16)
    assert s["rates"]["short_option"] == {"MARGIN": pytest.approx(0.16), "INTRADAY": pytest.approx(0.128)}


def test_hedged_structures_compare_dhan_with_the_engines_strike_gap_figure():
    s = _sample(wings=(1, 2), deltas=(0.2,))
    by = {(h["structure"], h["wing_steps"], h.get("short_delta"), h["product"]): h for h in s["hedged"]}
    fly = by[("iron_fly", 2, None, "MARGIN")]
    # shorts 26,000 CE+PE, wings 26,100 CE / 25,900 PE; engine: each short covered at min(100, 16 % x spot) x 65
    assert [(leg["type"], leg["strike"], leg["side"]) for leg in fly["legs"]] == [
        ("CE", 26100.0, "BUY"), ("PE", 25900.0, "BUY"), ("CE", 26000.0, "SELL"), ("PE", 26000.0, "SELL")]  # BUY legs first
    assert fly["engine_margin"] == pytest.approx(2 * 100 * 65)
    assert fly["dhan_margin"] == 80000.0 and fly["ratio"] == pytest.approx(80000 / 13000)
    # |delta| 0.20: PE 25,850 (delta -0.2), CE 26,150 (delta 0.2); one strike step (50) out for the wing
    put = by[("put_spread", 1, 0.2, "MARGIN")]
    assert [(leg["type"], leg["strike"], leg["side"]) for leg in put["legs"]] == [("PE", 25800.0, "BUY"), ("PE", 25850.0, "SELL")]
    assert put["engine_margin"] == pytest.approx(50 * 65) and put["dhan_margin"] == 40000.0
    condor = by[("iron_condor", 1, 0.2, "INTRADAY")]
    assert [(leg["type"], leg["strike"], leg["side"]) for leg in condor["legs"]] == [
        ("CE", 26200.0, "BUY"), ("PE", 25800.0, "BUY"), ("CE", 26150.0, "SELL"), ("PE", 25850.0, "SELL")]
    assert condor["engine_margin"] == pytest.approx(2 * 50 * 65)
    assert by[("iron_condor", 2, 0.2, "MARGIN")]["skipped"]  # 26,250 CE wing is outside the chain


def test_a_wing_outside_the_chain_is_skipped_with_a_reason_not_guessed():
    s = _sample(wings=(8,), deltas=())
    fly = next(h for h in s["hedged"] if h["structure"] == "iron_fly")
    assert fly["skipped"] and "26400" in fly["skipped"] and fly.get("dhan_margin") is None


def test_snapshots_are_dated_and_the_latest_wins(tmp_path):
    a = {"underlyings": {"NIFTY": _sample()}}
    fms.write_sample(tmp_path, date(2026, 12, 8), a)
    b = json.loads(json.dumps(a))
    b["underlyings"]["NIFTY"]["rates"]["futures"]["MARGIN"] = 0.2
    fms.write_sample(tmp_path, date(2026, 12, 10), b)
    (tmp_path / "reference" / "margins" / "fno" / "notes.json").write_text("{}")  # not a dated file: ignored
    got = fms.latest_sample(tmp_path)
    assert got["date"] == "2026-12-10" and got["underlyings"]["NIFTY"]["rates"]["futures"]["MARGIN"] == 0.2
    assert fms.latest_sample(tmp_path / "empty") is None


SETTINGS = {"short_option_margin_pct": 0.15, "futures_margin_pct": 0.12}


def _fno(**kw):
    return {"underlyings": [{"symbol": "NIFTY", "security_id": "13", "kind": "index"},
                            {"symbol": "BANKNIFTY", "security_id": "25", "kind": "index"}],
            "short_option_margin_pct": None, "futures_margin_pct": None, **kw}


def test_precedence_request_then_sample_then_settings_per_underlying(tmp_path):
    fms.write_sample(tmp_path, DAY, {"underlyings": {"NIFTY": _sample()}})
    out = fms.resolve_margin_rates(_fno(), SETTINGS, tmp_path)
    r = fms.FnoMarginRates.from_fno(out)
    assert r.future("NIFTY", "MARGIN") == pytest.approx(0.1127, abs=1e-4) and r.future("NIFTY", "INTRADAY") == pytest.approx(0.09)
    assert r.short("NIFTY", "INTRADAY") == pytest.approx(0.128)
    assert r.future("BANKNIFTY", "INTRADAY") == 0.12 and r.short("BANKNIFTY", "MARGIN") == 0.15  # no sample -> Settings
    assert out["margin_rates"]["source"] == {"NIFTY": "dhan sample 2026-12-10", "BANKNIFTY": "settings"}
    req = fms.FnoMarginRates.from_fno(fms.resolve_margin_rates(_fno(futures_margin_pct=0.2), SETTINGS, tmp_path))
    assert req.future("NIFTY", "INTRADAY") == 0.2 and req.short("NIFTY", "MARGIN") == pytest.approx(0.16)  # request wins per field


def test_a_recorded_config_keeps_its_rates_and_the_warning_names_the_source(tmp_path):
    fms.write_sample(tmp_path, DAY, {"underlyings": {"NIFTY": _sample()}})
    out = fms.resolve_margin_rates(_fno(), SETTINGS, tmp_path)
    fms.write_sample(tmp_path, date(2026, 12, 11), {"underlyings": {}})
    assert fms.resolve_margin_rates(out, SETTINGS, tmp_path) == out  # a reproduction reuses the recorded rates
    w = fms.margin_rates_warning(out)
    assert "NIFTY: Dhan sample 2026-12-10" in w and "BANKNIFTY: Settings" in w and "algod margin-sample" in w


def test_product_names_map_mis_to_intraday_and_everything_else_to_nrml():
    from algo_dashboard.types import ProductType

    r = fms.FnoMarginRates(futures={"NIFTY": {"MARGIN": 0.11, "INTRADAY": 0.09}}, short_option={}, default_futures=0.12, default_short_option=0.15)
    assert r.future("NIFTY", ProductType.INTRADAY) == 0.09 and r.future("NIFTY", ProductType.MARGIN) == 0.11
    assert r.future("NIFTY", ProductType.CNC) == 0.11 and r.future("FINNIFTY", ProductType.INTRADAY) == 0.12


# ---- engine: rates by underlying and product ---------------------------------------------------------------------------

def _engine_run(inst, product, rates, capital, price=100.0):
    import pandas as pd

    from algo_dashboard.backtest.costs import CostModel
    from algo_dashboard.backtest.engine import BacktestEngine
    from algo_dashboard.strategies.base import Strategy
    from algo_dashboard.types import OrderIntent, Side

    idx = pd.bdate_range("2025-03-17", periods=6, tz="Asia/Kolkata")
    p = pd.Series(price, index=idx, dtype=float)
    data = {inst.symbol: pd.DataFrame({"open": p, "high": p, "low": p, "close": p, "volume": 1e4, "spot": 25_000.0}, index=idx)}

    class Open(Strategy):
        name = "open-once"

        def on_bar(self, ctx):
            n = len(next(iter(ctx.history.values())))
            side = Side.SELL if inst.instrument_type.startswith("OPT") else Side.BUY
            return [OrderIntent(inst.symbol, side, 50, product=product, tag="x", reason="t")] if n == 2 else []

    eng = BacktestEngine({inst.symbol: inst}, CostModel(slippage_pct=0.0), starting_capital=capital, allow_short_options=True,
                         allow_overnight=True, fno_margin=rates)
    return eng.run(Open(), data)


RATES = fms.FnoMarginRates(futures={"NIFTY": {"MARGIN": 0.12, "INTRADAY": 0.06}},
                           short_option={"NIFTY": {"MARGIN": 0.16, "INTRADAY": 0.08}}, default_futures=0.5, default_short_option=0.5)


def test_engine_short_option_margin_follows_the_product():
    from algo_dashboard.types import Instrument, ProductType, Segment

    opt = Instrument("1", "NIFTY-27MAR2025-25000-CE", Segment.NSE_FNO, "OPTIDX", lot_size=50, margin_pct=1.0, underlying="NIFTY",
                     expiry=date(2025, 3, 27))
    # 50 units x 25,000 spot: NRML 16 % = 2,00,000 > capital 1,50,000 (refused); MIS 8 % = 1,00,000 (fits)
    assert _engine_run(opt, ProductType.MARGIN, RATES, 150_000.0).skipped_trades.get("rejected_margin", 0) >= 1
    mis = _engine_run(opt, ProductType.INTRADAY, RATES, 150_000.0)
    assert mis.skipped_trades.get("rejected_margin", 0) == 0 and not mis.fills.empty


def test_engine_futures_margin_follows_the_product_and_unknown_underlyings_keep_the_instrument_rate():
    from algo_dashboard.types import Instrument, ProductType, Segment

    fut = Instrument("2", "NIFTY-27MAR2025-FUT", Segment.NSE_FNO, "FUTIDX", lot_size=50, margin_pct=0.5, underlying="NIFTY",
                     expiry=date(2025, 3, 27))
    # notional 50 x 25,000 = 12.5 L: NRML 12 % = 1.5 L > 1 L (refused); MIS 6 % = 75,000 (fits)
    assert _engine_run(fut, ProductType.MARGIN, RATES, 100_000.0, price=25_000.0).skipped_trades.get("rejected_margin", 0) >= 1
    assert _engine_run(fut, ProductType.INTRADAY, RATES, 100_000.0, price=25_000.0).skipped_trades.get("rejected_margin", 0) == 0
    other = Instrument("3", "BANKNIFTY-27MAR2025-FUT", Segment.NSE_FNO, "FUTIDX", lot_size=50, margin_pct=0.5, underlying="BANKNIFTY",
                       expiry=date(2025, 3, 27))
    # BANKNIFTY has no rate: the instrument's 50 % applies even intraday (6.25 L > 1 L)
    assert _engine_run(other, ProductType.INTRADAY, RATES, 100_000.0, price=25_000.0).skipped_trades.get("rejected_margin", 0) >= 1


def test_paper_deployments_resolve_rates_like_a_backtest(tmp_path):
    from algo_dashboard.execution.fno_live import LiveFnoConfig

    block = {"underlyings": [{"symbol": "NIFTY", "security_id": "13", "kind": "index"}]}
    assert LiveFnoConfig.from_dict(block, SETTINGS, data_dir=tmp_path).rates.short("NIFTY", "INTRADAY") == 0.15  # no sample yet
    fms.write_sample(tmp_path, DAY, {"underlyings": {"NIFTY": _sample()}})
    cfg = LiveFnoConfig.from_dict(block, SETTINGS, data_dir=tmp_path)
    assert cfg.rates.short("NIFTY", "INTRADAY") == pytest.approx(0.128) and cfg.rates.future("NIFTY", "MARGIN") == pytest.approx(0.1127, abs=1e-4)
    assert LiveFnoConfig.from_dict({**block, "short_option_margin_pct": 0.3}, SETTINGS, data_dir=tmp_path).rates.short("NIFTY", "INTRADAY") == 0.3


def test_run_margin_sample_picks_the_near_month_future_from_the_master_and_writes_the_day(tmp_path):
    import pandas as pd

    master = pd.DataFrame([
        {"underlying_symbol": "NIFTY", "instrument": "FUTIDX", "security_id": 999, "lot_size": 65, "expiry": date(2027, 1, 26)},
        {"underlying_symbol": "NIFTY", "instrument": "FUTIDX", "security_id": "FUT1", "lot_size": 65, "expiry": date(2026, 12, 29)},
        {"underlying_symbol": "NIFTY", "instrument": "FUTIDX", "security_id": 7, "lot_size": 75, "expiry": date(2026, 11, 24)},  # expired
    ])
    master["security_id"] = master["security_id"].astype(str).str.replace("FUT1", "1")
    stub = StubDhan()
    stub.margin_calculator = lambda **kw: SimpleNamespace(totalMargin=0.1127 * 25995 * kw["quantity"])  # every quote 11.27 % of 25,995
    path, body = fms.run_margin_sample(stub, master, tmp_path, DAY, ["nifty"], index_ids={"NIFTY": "13"},
                                       sampled_at="2026-12-10T11:00:00+05:30", in_session=True, wings=(2,), deltas=())
    assert path.name == "2026-12-10.json" and fms.latest_sample(tmp_path)["underlyings"]["NIFTY"]["future"]["security_id"] == "1"
    assert body["underlyings"]["NIFTY"]["future"]["expiry"] == "2026-12-29"
    assert body["underlyings"]["NIFTY"]["mis_equals_nrml"] == {"futures": True, "short_option": True}
    lines = fms.summary_lines(body)
    assert any("MIS = NRML" in x and "futures" in x for x in lines) and any("iron_fly wings 2" in x for x in lines)
    with pytest.raises(ValueError, match="BANKNIFTY"):
        fms.run_margin_sample(stub, master, tmp_path, DAY, ["BANKNIFTY"], index_ids={"BANKNIFTY": "25"}, sampled_at="x", in_session=True)


def test_settings_show_the_latest_sample_read_only(tmp_path):
    from algo_dashboard.services.app_settings import fno_margin_sample_summary

    assert fno_margin_sample_summary(tmp_path) is None
    fms.write_sample(tmp_path, DAY, {"sampled_at": "2026-12-10T11:00:00+05:30", "in_session": True, "underlyings": {"NIFTY": _sample()}})
    s = fno_margin_sample_summary(tmp_path)
    assert s["date"] == "2026-12-10" and s["in_session"] is True
    assert s["underlyings"]["NIFTY"]["rates"]["short_option"]["INTRADAY"] == pytest.approx(0.128)
    assert "hedged" not in s["underlyings"]["NIFTY"]  # the summary stays small; the file keeps the detail
