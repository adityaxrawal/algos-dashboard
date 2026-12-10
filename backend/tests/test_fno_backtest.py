"""M12e — F&O through the real backtest pipeline: request block, settings-driven margins, chain API, warnings."""

from __future__ import annotations

import json
from datetime import date

import pandas as pd
import pytest
from pydantic import BaseModel
from test_fno_data import FakeRolling
from test_research_service import BASE, env  # noqa: F401

from algo_dashboard.config import Settings
from algo_dashboard.data.fno_reference import FnoReference
from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.services import app_settings
from algo_dashboard.services import backtest as bt
from algo_dashboard.strategies import Strategy, registry
from algo_dashboard.types import OrderIntent, ProductType, Side


class _P(BaseModel):
    pass


class ChainSeller(Strategy):
    """Sells one lot of the ATM call as soon as it sees one, buys it back two bars later."""

    name = "chain-seller"
    version = "1.0.0"
    summary = "fixture: short the ATM call through ctx.contracts, cover after two bars"
    params_model = _P

    def __init__(self):
        self.sym, self.entered_at, self.done = None, 0, False

    def on_bar(self, ctx):
        if self.done or ctx.contracts is None:
            return []
        if self.sym is None:
            sym = ctx.contracts.atm("TESTIDX", "CE")
            if sym is None:
                return []
            self.sym, self.entered_at = sym, 0
            return [OrderIntent(sym, Side.SELL, ctx.instrument(sym).lot_size, product=ProductType.MARGIN, tag="s", reason="short atm call")]
        pos = ctx.position(self.sym)
        if pos.is_open:
            self.entered_at += 1
            if self.entered_at >= 2:
                self.done = True
                return [OrderIntent(self.sym, Side.BUY, pos.quantity * -1 if pos.quantity < 0 else pos.quantity, product=ProductType.MARGIN, tag="s", reason="cover")]
        return []


FNO = {"underlyings": [{"symbol": "TESTIDX", "security_id": "13", "kind": "index"}], "options": True, "futures": False,
       "expiry_kind": "weekly", "expiry_code": 1, "offsets": 1, "types": ["CE", "PE"], "interval": 5}


@pytest.fixture()
def fno_env(env, monkeypatch):  # noqa: F811
    settings = Settings.load()
    db = Database(settings.data_dir / "algo.db")
    ref = FnoReference(db)
    ref.set_expiry_rule("TESTIDX", "weekly", "2000-01-01", 3, verified=True)
    ref.set_lot_size("TESTIDX", "2000-01-01", 50, verified=True)
    client = FakeRolling()
    monkeypatch.setattr(bt, "make_dhan_client", lambda _settings: client)
    registry.unregister("chain-seller")
    registry.register("chain-seller", ChainSeller)
    yield {"client": client, "ref": ref, "db": db, "settings": settings}
    registry.unregister("chain-seller")


def _body(**over):
    body = {**BASE, "strategy_id": "chain-seller", "params": {}, "symbols": [], "timeframe": "5m", "from": "2025-03-18", "to": "2025-03-19",
            "allow_overnight": True, "fno": FNO}
    body.update(over)
    return body


# ---- request & settings ----------------------------------------------------------------------------------------------


def test_fno_block_is_normalised_and_symbols_may_be_empty_when_present():
    cfg = bt.validate_request(_body())
    assert cfg["symbols"] == [] and cfg["fno"]["options"] is True and cfg["fno"]["offsets"] == 1
    assert cfg["fno"]["allow_shorts"] is True  # the owner's decision: shorts allowed (margin-checked)
    assert cfg["fno"]["underlyings"][0] == {"symbol": "TESTIDX", "security_id": "13", "kind": "index"}
    kinds = bt.validate_request(_body(fno={**FNO, "underlyings": [{"symbol": "nifty", "security_id": "13"}, {"symbol": "RELIANCE", "security_id": "2885"}]}))["fno"]["underlyings"]
    assert [(u["symbol"], u["kind"]) for u in kinds] == [("NIFTY", "index"), ("RELIANCE", "stock")]  # unknown names default to the SAFER stock
    with pytest.raises(AppError):
        bt.validate_request({**_body(), "fno": None, "symbols": []})  # no symbols and no F&O: nothing to run


@pytest.mark.parametrize(
    "bad",
    [{"underlyings": []}, {**FNO, "options": False, "futures": False}, {**FNO, "offsets": 11}, {**FNO, "types": ["XX"]},
     {**FNO, "expiry_kind": "daily"}, {**FNO, "interval": 7}, {**FNO, "expiry_code": 4}, {**FNO, "nope": 1},
     {**FNO, "underlyings": [{"symbol": "", "security_id": "1"}]}, {**FNO, "underlyings": [{"symbol": "X"}]}, "x"],
)
def test_invalid_fno_blocks_are_rejected(bad):
    with pytest.raises(AppError) as e:
        bt.validate_request(_body(fno=bad))
    assert e.value.error_code == "INVALID_PARAMS"


def test_timeframe_must_match_the_fno_data_that_exists():
    assert bt.validate_request(_body(timeframe="15m"))["fno"]["interval"] == 5  # 15m signal, 5m contracts (M28)
    assert bt.validate_request(_body(timeframe="5m", fno={**FNO, "interval": 1}))["timeframe"] == "5m"
    ok_fut = bt.validate_request(_body(timeframe="daily", fno={**FNO, "options": False, "futures": True}))
    assert ok_fut["fno"]["futures"] is True and ok_fut["fno"]["options"] is False
    for kw, why in [
        ({"timeframe": "daily"}, "options need an intraday timeframe"),
        ({"timeframe": "1m"}, "timeframe finer than the option interval"),
        ({"timeframe": "25m", "fno": {**FNO, "interval": 15}}, "timeframe not a multiple of the option interval"),
        ({"timeframe": "5m", "fno": {**FNO, "options": False, "futures": True}}, "futures are daily only"),
        ({"timeframe": "daily", "fno": {**FNO, "futures": True}}, "options and futures cannot share a run"),
    ]:
        with pytest.raises(AppError) as e:
            bt.validate_request(_body(**kw))
        assert e.value.error_code == "INVALID_PARAMS", why


def test_settings_carry_editable_fno_margins(fno_env):
    d = app_settings.get_defaults(fno_env["db"])["fno"]
    assert d == {"short_option_margin_pct": 0.15, "futures_margin_pct": 0.12, "expiry_exit_days": 1, "index_expiry_exit_days": 0,
                 "option_spread_ticks": 2, "option_spread_ticks_by_underlying": {}}
    out = app_settings.put_settings(fno_env["db"], {"fno": {"short_option_margin_pct": 0.2}})
    assert out["defaults"]["fno"]["short_option_margin_pct"] == 0.2 and out["defaults"]["fno"]["futures_margin_pct"] == 0.12
    for bad in ({"short_option_margin_pct": 0}, {"short_option_margin_pct": 1.5}, {"expiry_exit_days": -1}, {"expiry_exit_days": 11}, {"nope": 1},
                {"option_spread_ticks": -1}, {"option_spread_ticks": 101}, {"option_spread_ticks": 1.5}):
        with pytest.raises(AppError):
            app_settings.put_settings(fno_env["db"], {"fno": bad})


def test_settings_carry_a_spread_per_underlying(fno_env):
    # OPS-2 (2026-12-10): NIFTY ~8 ticks, BANKNIFTY ~55 at ATM±2, so one global spread cannot fit both
    db = fno_env["db"]
    out = app_settings.put_settings(db, {"fno": {"option_spread_ticks_by_underlying": {"nifty": 8, "BANKNIFTY": 55}}})
    assert out["defaults"]["fno"]["option_spread_ticks_by_underlying"] == {"NIFTY": 8, "BANKNIFTY": 55}
    out = app_settings.put_settings(db, {"fno": {"option_spread_ticks_by_underlying": {"BANKNIFTY": None}}})
    assert out["defaults"]["fno"]["option_spread_ticks_by_underlying"] == {"NIFTY": 8}  # None removes one underlying
    for bad in ({"NIFTY": -1}, {"NIFTY": 101}, {"NIFTY": 1.5}, {"NIFTY": True}, {"": 3}, {"BAD SYMBOL": 3}, [8]):
        with pytest.raises(AppError):
            app_settings.put_settings(db, {"fno": {"option_spread_ticks_by_underlying": bad}})


def test_run_spread_resolves_per_underlying():
    defaults = {**app_settings.DEFAULTS["fno"], "option_spread_ticks": 2, "option_spread_ticks_by_underlying": {"NIFTY": 8, "BANKNIFTY": 55}}
    one = lambda *syms: {"underlyings": [{"symbol": s, "security_id": "1", "kind": "index"} for s in syms], "option_spread_ticks": None}
    assert bt.resolve_fno(one("NIFTY"), defaults)["option_spread_ticks"] == 8
    assert bt.resolve_fno(one("BANKNIFTY"), defaults)["option_spread_ticks"] == 55
    assert bt.resolve_fno(one("FINNIFTY"), defaults)["option_spread_ticks"] == 2  # no entry -> the global value
    assert bt.resolve_fno(one("NIFTY", "BANKNIFTY"), defaults)["option_spread_ticks"] == 55  # one value per run: the widest
    assert bt.resolve_fno({**one("NIFTY"), "option_spread_ticks": 3}, defaults)["option_spread_ticks"] == 3  # a run's own value wins
    assert "option_spread_ticks_by_underlying" not in bt.resolve_fno(one("NIFTY"), defaults)  # config hash keys unchanged


# ---- the run ------------------------------------------------------------------------------------------------------------


def test_a_short_call_round_trips_with_margin_on_the_underlying(fno_env):
    out = bt.run_backtest(lambda *_: None, _body(run_id="bt-f1"))
    s = fno_env["settings"]
    fills = pd.read_csv(bt._artifact(s.data_dir, out["run_id"], "-fills.csv"))
    assert list(fills["side"]) == ["SELL", "BUY"] and fills["symbol"].nunique() == 1
    assert fills["symbol"].iloc[0].startswith("TESTIDX-20MAR2025-") and fills["symbol"].iloc[0].endswith("-CE")
    assert int(fills["quantity"].iloc[0]) == 50  # one lot from the lot-size table
    manifest = bt.load_manifest(s.data_dir, out["run_id"])
    assert manifest["config"]["fno"]["short_option_margin_pct"] == 0.15  # the effective setting is part of the run's config
    assert manifest["skipped_trades"]["uncovered_short_option_entries"] == 1
    assert any("not hedged" in w for w in manifest["warnings"])


def test_unverified_lot_sizes_surface_as_a_warning(fno_env):
    fno_env["ref"].set_lot_size("TESTIDX", "2000-01-01", 50, verified=False)
    out = bt.run_backtest(lambda *_: None, _body(run_id="bt-f2"))
    warnings = bt.load_manifest(fno_env["settings"].data_dir, out["run_id"])["warnings"]
    assert any("Lot size" in w and "TESTIDX" in w for w in warnings)


def test_margin_setting_changes_the_config_hash_and_a_too_small_account_is_refused(fno_env):
    a = bt.run_backtest(lambda *_: None, _body(run_id="bt-f3"))
    app_settings.put_settings(fno_env["db"], {"fno": {"short_option_margin_pct": 0.3}})
    b = bt.run_backtest(lambda *_: None, _body(run_id="bt-f4"))
    assert a["config_hash"] != b["config_hash"]
    tiny = bt.run_backtest(lambda *_: None, _body(run_id="bt-f5", initial_capital="20000"))  # < margin for one lot
    try:
        fills = pd.read_csv(bt._artifact(fno_env["settings"].data_dir, tiny["run_id"], "-fills.csv"))
    except pd.errors.EmptyDataError:  # a run with no fills writes an empty file
        fills = pd.DataFrame()
    assert fills.empty
    assert bt.load_manifest(fno_env["settings"].data_dir, tiny["run_id"])["skipped_trades"]["rejected_margin"] >= 1


def test_the_second_run_uses_the_cache_not_the_api(fno_env):
    bt.run_backtest(lambda *_: None, _body(run_id="bt-f6"))
    calls = fno_env["client"].calls
    assert calls > 0
    bt.run_backtest(lambda *_: None, _body(run_id="bt-f7"))
    assert fno_env["client"].calls == calls


def test_no_rule_for_the_underlying_is_reported_not_crashed(fno_env):
    body = _body(fno={**FNO, "underlyings": [{"symbol": "NORULE", "security_id": "99"}]})
    with pytest.raises(AppError) as e:
        bt.run_backtest(lambda *_: None, {**body, "run_id": "bt-f8"})
    assert e.value.error_code == "PRECONDITION_FAILED" and "expiry" in str(e.value).lower()
    json.dumps(date(2025, 1, 1).isoformat())


def test_bhavcopy_futures_source_is_validated_and_loads_every_contract(fno_env, monkeypatch):
    fut = {**FNO, "options": False, "futures": True, "futures_source": "bhavcopy"}
    assert bt.validate_request(_body(timeframe="daily", fno=fut))["fno"]["futures_source"] == "bhavcopy"
    assert bt.validate_request(_body(timeframe="daily", fno={**fut, "futures_source": None}))["fno"]["futures_source"] == "dhan"
    with pytest.raises(AppError):
        bt.validate_request(_body(timeframe="daily", fno={**fut, "futures_source": "yahoo"}))

    from algo_dashboard.data import fo_reference_check

    rows = pd.DataFrame({  # served for every year asked: a contract spanning two years is stitched, not duplicated
        "trade_date": ["2025-03-24", "2025-03-24", "2025-03-25"], "symbol": "TESTIDX", "instrument": "FUTIDX",
        "expiry": ["2025-03-27", "2025-04-24", "2025-04-24"], "open": [100.0, 101.0, 102.0], "high": 103.0, "low": 99.0,
        "close": [101.0, 102.0, 103.0], "contracts": [10.0, 5.0, 7.0], "oi": 1.0, "settle": [101.0, 102.0, 103.0]})
    monkeypatch.setattr(fo_reference_check, "load_index_fo", lambda archive, s, e: rows)
    out = bt.bhavcopy_futures(fno_env["settings"], fno_env["db"], "TESTIDX", "FUTIDX", date(2024, 12, 1), date(2025, 3, 31))
    assert sorted(out.frames) == ["TESTIDX-FUT-24APR2025", "TESTIDX-FUT-27MAR2025"]
    assert len(out.frames["TESTIDX-FUT-24APR2025"].index.unique()) == 2  # the next month trades beside the near month


def test_m26_5_a_dhan_sample_overrides_settings_and_is_recorded_and_named(fno_env):
    """M26.5: latest Dhan sample > Settings for the run's underlying; the config records the rates (reproducible),
    the warning names the sample, and a resubmitted config keeps them."""
    from datetime import date

    from algo_dashboard.data.fno_margin_sample import write_sample

    s = fno_env["settings"]
    plain = bt.run_backtest(lambda *_: None, _body(run_id="bt-m1"))
    m = bt.load_manifest(s.data_dir, plain["run_id"])
    assert m["config"]["fno"]["margin_rates"]["source"] == {"TESTIDX": "settings"}
    assert any("TESTIDX: Settings" in w and "algod margin-sample" in w for w in m["warnings"])
    rates = {"futures": {"MARGIN": 0.11, "INTRADAY": 0.11}, "short_option": {"MARGIN": 0.9, "INTRADAY": 0.9}}
    write_sample(s.data_dir, date(2026, 12, 10), {"underlyings": {"TESTIDX": {"rates": rates}}})
    sampled = bt.run_backtest(lambda *_: None, _body(run_id="bt-m2"))
    m2 = bt.load_manifest(s.data_dir, sampled["run_id"])
    assert m2["config"]["fno"]["margin_rates"]["short_option"]["TESTIDX"]["MARGIN"] == 0.9
    assert any("TESTIDX: Dhan sample 2026-12-10" in w for w in m2["warnings"])
    assert sampled["config_hash"] != plain["config_hash"]
    # 90 % of the index per short is more than the account: the same short that filled before is refused
    assert m2["skipped_trades"].get("rejected_margin", 0) >= 1
    again = bt.validate_request({**_body(), "fno": m2["config"]["fno"]})
    assert again["fno"]["margin_rates"] == m2["config"]["fno"]["margin_rates"]
