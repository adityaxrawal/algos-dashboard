"""Characterization of services/backtest request handling and run inputs (python-doctor refactor safety net).

Pins, for `validate_request` and `normalise_fno`: the exact message, code, status and details of every rejection, which
check wins when several fields are bad, and the full normalised output of valid bodies. For `load_run_inputs` and
`resolve_symbols_from_db`: the data/instrument keys, warnings (text and order), settlement days and resolved symbols.

Machine-generated snapshot: its only claim is "behaviour did not change". After an INTENDED change, regenerate and
review the diff:

    UPDATE_SNAPSHOTS=1 .venv/bin/pytest backend/tests/test_backtest_request_characterization.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from test_fno_backtest import fno_env  # noqa: F401
from test_research_service import env  # noqa: F401

from algo_dashboard.clock import RealClock
from algo_dashboard.data.calendar import NSECalendar
from algo_dashboard.errors import AppError
from algo_dashboard.services import backtest as bt

SNAP = Path(__file__).parent / "fixtures" / "snapshots" / "backtest_request.json"
UPDATE = os.environ.get("UPDATE_SNAPSHOTS") == "1"

B = {"strategy_id": "x", "timeframe": "5m", "symbols": [{"symbol": "reliance"}], "from": "2025-01-01", "to": "2025-01-31"}
FNO = {"underlyings": [{"symbol": "TESTIDX", "security_id": "13", "kind": "index"}], "options": True, "futures": False,
       "expiry_kind": "weekly", "expiry_code": 1, "offsets": 1, "types": ["CE", "PE"], "interval": 5}
RATES = {"futures": {"TESTIDX": {"MARGIN": 0.1, "INTRADAY": 0.1}}, "short_option": {"TESTIDX": {"MARGIN": 0.1, "INTRADAY": 0.1}}}


def b(**over: Any) -> dict[str, Any]:
    return {**B, **over}


def without(*keys: str) -> dict[str, Any]:
    return {k: v for k, v in B.items() if k not in keys}


V, N = "validate_request", "normalise_fno"
CASES: list[tuple[str, str, Any, dict[str, Any]]] = [
    ("no_strategy", V, without("strategy_id"), {}),
    ("blank_strategy", V, b(strategy_id="  "), {}),
    ("bad_tf", V, b(timeframe="7m"), {}),
    ("no_tf", V, without("timeframe"), {}),
    ("symbols_str", V, b(symbols="RELIANCE"), {}),
    ("symbols_empty", V, b(symbols=[]), {}),
    ("symbols_none", V, without("symbols"), {}),
    ("symbols_201", V, b(symbols=[{"symbol": f"S{i}"} for i in range(201)]), {}),
    ("symbols_item_str", V, b(symbols=["RELIANCE"]), {}),
    ("symbols_all_blank", V, b(symbols=[{"symbol": ""}, {"symbol": " "}]), {}),
    ("from_bad", V, b(**{"from": "2025-13-01"}), {}),
    ("from_missing", V, without("from"), {}),
    ("to_bad", V, b(to="x"), {}),
    ("from_after_to", V, b(**{"from": "2025-02-01"}), {}),
    ("trade_start_bad", V, b(trade_start="x"), {}),
    ("trade_start_out", V, b(trade_start="2025-02-01"), {}),
    ("intraday_span", V, b(**{"from": "2020-01-01", "to": "2025-01-01"}), {}),
    ("daily_span", V, b(timeframe="daily", **{"from": "2010-01-01", "to": "2020-01-02"}), {}),
    ("cap_bad", V, b(initial_capital="abc"), {}),
    ("cap_zero", V, b(initial_capital="0"), {}),
    ("cap_neg", V, b(initial_capital=-5), {}),
    ("slip_bad", V, b(slippage_bps="x"), {}),
    ("slip_none", V, b(slippage_bps=None), {}),
    ("slip_neg", V, b(slippage_bps=-1), {}),
    ("slip_big", V, b(slippage_bps=1001), {}),
    ("params_list", V, b(params=[1]), {}),
    ("cost_list", V, b(cost_overrides=[1]), {}),
    ("cost_neg", V, b(cost_overrides={"stt": -1}), {}),
    ("cost_str", V, b(cost_overrides={"stt": "1"}), {}),
    ("oos_bad", V, b(oos_split_date="x"), {}),
    ("oos_eq_from", V, b(oos_split_date="2025-01-01"), {}),
    ("oos_after_to", V, b(oos_split_date="2025-02-01"), {}),
    ("risk_list", V, b(risk=[1]), {}),
    ("risk_unknown", V, b(risk={"zz": 1, "aa": 2}), {}),
    ("risk_bool", V, b(risk={"max_positions": True}), {}),
    ("risk_neg", V, b(risk={"max_positions": -1}), {}),
    ("risk_str", V, b(risk={"max_positions": "3"}), {}),
    ("sizing_bad", V, b(sizing={"mode": "nope"}), {}),
    ("sizing_str", V, b(sizing="x"), {}),
    ("fill_bad", V, b(fill_model={"latency_bars": -1}), {}),
    ("fill_str", V, b(fill_model="x"), {}),
    ("fno_both", V, b(symbols=[], fno={**FNO, "futures": True}), {}),
    ("fno_fut_intraday", V, b(symbols=[], fno={**FNO, "options": False, "futures": True}), {}),
    ("fno_opt_daily", V, b(symbols=[], timeframe="daily", fno=FNO), {}),
    ("fno_opt_finer", V, b(symbols=[], timeframe="1m", fno=FNO), {}),
    ("fno_opt_nonmultiple", V, b(symbols=[], timeframe="25m", fno={**FNO, "interval": 15}), {}),
    # which check wins
    ("prec_tf_symbols", V, b(timeframe="7m", symbols="x"), {}),
    ("prec_fno_before_symbols", V, b(symbols="x", fno="x"), {}),
    ("prec_universe_before_symbols", V, b(symbols="x", universe="x"), {}),
    ("prec_symbols_before_dates", V, b(symbols=["x"], to="x"), {}),
    ("prec_dates_before_cap", V, b(to="x", initial_capital="x"), {}),
    ("prec_cap_before_slip", V, b(initial_capital="x", slippage_bps="x"), {}),
    ("prec_slip_before_params", V, b(slippage_bps="x", params=[1]), {}),
    ("prec_params_before_cost", V, b(params=[1], cost_overrides=[1]), {}),
    ("prec_cost_before_oos", V, b(cost_overrides=[1], oos_split_date="x"), {}),
    ("prec_oos_before_risk", V, b(oos_split_date="x", risk=[1]), {}),
    ("prec_risk_before_sizing", V, b(risk=[1], sizing="x"), {}),
    ("prec_sizing_before_fill", V, b(sizing="x", fill_model="x"), {}),
    ("prec_fill_before_fno_tf", V, b(symbols=[], timeframe="daily", fno=FNO, fill_model="x"), {}),
    ("prec_span_before_cap", V, b(**{"from": "2020-01-01", "to": "2025-01-01"}, initial_capital="x"), {}),
    ("prec_trade_start_before_span", V, b(**{"from": "2020-01-01", "to": "2025-01-01"}, trade_start="2026-01-01"), {}),
    ("prec_symbol_cap_before_items", V, b(symbols=["x"] * 201), {}),
    # valid
    ("ok_min", V, B, {}),
    ("ok_nolimit_symbols", V, b(symbols=[{"symbol": f"S{i}"} for i in range(201)]), {"enforce_limits": False}),
    ("ok_nolimit_span", V, b(**{"from": "2020-01-01", "to": "2025-01-01"}), {"enforce_limits": False}),
    ("ok_full", V, b(symbols=[{"symbol": "reliance", "segment": "nse_eq", "instrument": "equity", "security_id": 2885},
                              {"symbol": "RELIANCE"}, {"symbol": ""}, {"symbol": "nifty", "segment": "idx_i"}],
                     initial_capital="250000.50", slippage_bps=7, params={"a": 1}, allow_overnight=1,
                     force_intraday_squareoff=1, order_ttl_bars=0, reject_zero_volume_fills=1, enforce_max_hold=1,
                     max_hold_trading_days=0, max_hold_calendar_days=9, benchmark="NIFTY", cost_overrides={"stt": 1},
                     risk={"max_positions": 3}, oos_split_date="2025-01-15", sizing=None, fill_model=None,
                     adjust_volume=0, include_provisional=1, trade_start="2025-01-10",
                     universe={"name": "nifty500-pit", "min_adv_inr": 1e7, "min_price": "5", "adv_window": 30}), {}),
    ("ok_fno", V, b(symbols=None, fno={**FNO, "short_option_margin_pct": "0.2", "expiry_exit_days": 2,
                                       "option_spread_ticks": 7, "futures_source": None, "types": ["PE", "CE", "PE"]}), {}),
    ("ok_fno_15m_on_5m", V, b(symbols=[], timeframe="15m", fno=FNO), {}),
    ("ok_fno_futures_daily", V, b(symbols=[], timeframe="daily", fno={**FNO, "options": False, "futures": True,
                                                                      "futures_source": "bhavcopy"}), {}),
    ("ok_universe_only", V, b(symbols=[], universe={"name": "u1"}), {}),
    ("ok_trade_start_edges", V, b(trade_start="2025-01-31", oos_split_date="2025-01-31"), {}),
    # normalise_fno
    ("n_none", N, None, {}),
    ("n_empty", N, {}, {}),
    ("n_str", N, "x", {}),
    ("n_unknown", N, {**FNO, "zz": 1, "bb": 2}, {}),
    ("n_ul_missing", N, {"options": True}, {}),
    ("n_ul_21", N, {**FNO, "underlyings": [{"symbol": "S", "security_id": "1"}] * 21}, {}),
    ("n_ul_str", N, {**FNO, "underlyings": ["NIFTY"]}, {}),
    ("n_ul_blank_id", N, {**FNO, "underlyings": [{"symbol": "X", "security_id": " "}]}, {}),
    ("n_ul_kind", N, {**FNO, "underlyings": [{"symbol": "X", "security_id": "1", "kind": "etf"}]}, {}),
    ("n_neither", N, {**FNO, "options": False}, {}),
    ("n_expiry_kind", N, {**FNO, "expiry_kind": "daily"}, {}),
    ("n_num", N, {**FNO, "offsets": "x"}, {}),
    ("n_margin_num", N, {**FNO, "futures_margin_pct": "x"}, {}),
    ("n_exit_num", N, {**FNO, "index_expiry_exit_days": "x"}, {}),
    ("n_spread_num", N, {**FNO, "option_spread_ticks": "x"}, {}),
    ("n_code", N, {**FNO, "expiry_code": 0}, {}),
    ("n_interval", N, {**FNO, "interval": 2}, {}),
    ("n_types_str", N, {**FNO, "types": "CE"}, {}),
    ("n_types_bad", N, {**FNO, "types": ["CE", "XX"]}, {}),
    ("n_margin_range", N, {**FNO, "short_option_margin_pct": 1.5}, {}),
    ("n_margin_zero", N, {**FNO, "futures_margin_pct": 0}, {}),
    ("n_exit_range", N, {**FNO, "expiry_exit_days": 11}, {}),
    ("n_spread_range", N, {**FNO, "option_spread_ticks": 101}, {}),
    ("n_fut_src", N, {**FNO, "futures_source": "nse"}, {}),
    ("n_rates_bad", N, {**FNO, "margin_rates": {"futures": {}}}, {}),
    ("n_rates_str", N, {**FNO, "margin_rates": "x"}, {}),
    ("n_rates_range", N, {**FNO, "margin_rates": {**RATES, "futures": {"TESTIDX": {"MARGIN": 2, "INTRADAY": 0.1}}}}, {}),
    ("n_rates_missing_ul", N, {**FNO, "margin_rates": {"futures": {"X": {"MARGIN": 0.1, "INTRADAY": 0.1}},
                                                       "short_option": {"X": {"MARGIN": 0.1, "INTRADAY": 0.1}}}}, {}),
    ("n_rates_ok", N, {**FNO, "margin_rates": {"source": {"testidx": "sample"}, "sample_date": "2026-12-10",
                                               "futures": {"testidx": {"MARGIN": "0.114", "INTRADAY": 0.114}},
                                               "short_option": {"TESTIDX": {"MARGIN": 0.117, "INTRADAY": 0.117}}}}, {}),
    ("n_stock_default", N, {**FNO, "underlyings": [{"symbol": " reliance ", "security_id": " 2885 "}], "allow_shorts": 0}, {}),
    ("n_prec_unknown_before_ul", N, {"zz": 1}, {}),
    ("n_prec_ul_before_kind", N, {**FNO, "expiry_kind": "daily", "underlyings": []}, {}),
    ("n_prec_kind_before_num", N, {**FNO, "expiry_kind": "daily", "offsets": "x"}, {}),
    ("n_prec_neither_before_kind", N, {**FNO, "options": False, "expiry_kind": "daily"}, {}),
    ("n_prec_num_before_range", N, {**FNO, "offsets": 99, "interval": "x"}, {}),
    ("n_prec_range_before_types", N, {**FNO, "offsets": 99, "types": "x"}, {}),
    ("n_prec_types_before_margin", N, {**FNO, "types": "x", "short_option_margin_pct": 5}, {}),
    ("n_prec_margin_before_spread", N, {**FNO, "short_option_margin_pct": 5, "option_spread_ticks": 500}, {}),
    ("n_prec_spread_before_src", N, {**FNO, "option_spread_ticks": 500, "futures_source": "x"}, {}),
    ("n_prec_src_before_rates", N, {**FNO, "futures_source": "x", "margin_rates": "x"}, {}),
]


def _outcome(fn, *args, **kwargs) -> list[Any]:
    try:
        return ["ok", fn(*args, **kwargs)]
    except AppError as e:
        return ["err", str(e), e.error_code, e.http_status, e.details]


def _canon(obj: Any) -> Any:
    return json.loads(json.dumps(obj, sort_keys=True, default=str))


def _check(name: str, got: Any) -> None:
    snaps = json.loads(SNAP.read_text()) if SNAP.exists() else {}
    got = _canon(got)
    if UPDATE:
        snaps[name] = got
        SNAP.parent.mkdir(parents=True, exist_ok=True)
        SNAP.write_text(json.dumps(snaps, indent=1, sort_keys=True) + "\n")
        return
    assert name in snaps, f"no snapshot for {name}; run with UPDATE_SNAPSHOTS=1"
    assert got == snaps[name]


@pytest.mark.parametrize(("label", "fn", "arg", "kwargs"), CASES, ids=[c[0] for c in CASES])
def test_request_outcome_is_unchanged(label, fn, arg, kwargs):
    _check(f"request/{label}", _outcome(getattr(bt, fn), arg, **kwargs))


def test_missing_to_is_the_last_official_session():
    got = bt.validate_request(without("to") | {"from": "2025-01-01", "timeframe": "daily"})
    assert got["to"] == NSECalendar().last_official_session(RealClock().now_utc()).isoformat()


def test_validate_request_does_not_mutate_the_body():
    body = b(symbols=[{"symbol": "reliance"}], fno=None, risk={"max_positions": 3})
    before = json.dumps(body, sort_keys=True)
    bt.validate_request(body)
    assert json.dumps(body, sort_keys=True) == before


# ---- run inputs ---------------------------------------------------------------------------------------------------


def _inputs_view(inputs: bt.RunInputs) -> dict[str, Any]:
    return {"data": sorted(inputs.data), "instruments": sorted(inputs.instruments), "warnings": inputs.warnings,
            "settlement": {k: sorted(str(d) for d in v) for k, v in inputs.settlement_closes.items()},
            "pins": inputs.pins, "rows": {k: len(v) for k, v in sorted(inputs.data.items())}}


def _fno_cfg(**fno_over: Any) -> dict[str, Any]:
    body = {"strategy_id": "chain-seller", "symbols": [], "timeframe": "5m" if fno_over.get("options", True) else "daily",
            "from": "2025-03-18", "to": "2025-03-19", "fno": {**FNO, **fno_over}}
    cfg = bt.validate_request(body)
    cfg["fno"] = bt.resolve_fno(cfg["fno"], {"short_option_margin_pct": 0.15, "futures_margin_pct": 0.12, "expiry_exit_days": 1,
                                             "index_expiry_exit_days": 0, "option_spread_ticks": 2})
    return cfg


@pytest.mark.parametrize(("label", "over", "fail_offsets", "fail_days"), [
    ("options", {}, (), ()),
    ("options_missing_offset", {}, (1,), ()),
    ("options_missing_day", {}, (), ("2025-03-18",)),
    ("futures_dhan", {"options": False, "futures": True}, (), ()),
    ("stock_options", {"underlyings": [{"symbol": "RELIANCE", "security_id": "2885", "kind": "stock"}]}, (), ()),
])
def test_load_run_inputs_fno(fno_env, label, over, fail_offsets, fail_days):  # noqa: F811
    fno_env["client"].fail_offsets, fno_env["client"].fail_days = set(fail_offsets), set(fail_days)
    if label == "stock_options":
        fno_env["ref"].set_expiry_rule("RELIANCE", "weekly", "2000-01-01", 3, verified=True)
        fno_env["ref"].set_lot_size("RELIANCE", "2000-01-01", 500, verified=True)
    _check(f"inputs/{label}", _outcome(lambda: _inputs_view(bt.load_run_inputs(_fno_cfg(**over), fno_env["settings"], fno_env["db"]))))


def test_load_run_inputs_fno_with_no_data_is_a_412(fno_env):  # noqa: F811
    fno_env["client"].fail_offsets = {-1, 0, 1}
    _check("inputs/no_data", _outcome(lambda: bt.load_run_inputs(_fno_cfg(), fno_env["settings"], fno_env["db"])))


def test_load_run_inputs_equity(env):  # noqa: F811
    from algo_dashboard.config import Settings
    from algo_dashboard.db import Database

    settings = Settings.load()
    db = Database(settings.data_dir / "algo.db")
    cfg = bt.validate_request({"strategy_id": "rs-mom", "symbols": [{"symbol": "GOLD"}], "timeframe": "daily",
                               "from": "2024-01-01", "to": "2025-08-01"})
    _check("inputs/equity", _outcome(lambda: _inputs_view(bt.load_run_inputs(cfg, settings, db))))
    _check("inputs/equity_intraday_margin", cfg.get("intraday_margin"))
    empty = bt.validate_request({"strategy_id": "rs-mom", "symbols": [{"symbol": "NOPE"}], "timeframe": "daily",
                                 "from": "2024-01-01", "to": "2025-08-01"})
    _check("inputs/equity_no_bars", _outcome(lambda: bt.load_run_inputs(empty, settings, db)))


def test_resolve_symbols_from_db(tmp_path):
    from algo_dashboard.db import Database

    db = Database(tmp_path / "algo.db")
    with db.transaction() as conn:
        for sym, seg, typ, sid in [("RELIANCE", "BSE_EQ", "EQUITY", "500325"), ("RELIANCE", "NSE_EQ", "EQUITY", "2885"),
                                   ("NIFTY", "IDX_I", "INDEX", "13"), ("ODD", "MCX_COMM", "FUTCOM", "")]:
            conn.execute("INSERT INTO instruments (symbol, segment, instrument_type, security_id) VALUES (?, ?, ?, ?)",
                         (sym, seg, typ, sid))
    req = {"symbols": [{"symbol": "RELIANCE", "segment": "NSE_EQ", "instrument": "EQUITY", "security_id": ""},
                       {"symbol": "RELIANCE", "segment": "BSE_EQ", "instrument": "EQUITY", "security_id": "keep"},
                       {"symbol": "NIFTY", "segment": "NSE_EQ", "instrument": "EQUITY", "security_id": ""},
                       {"symbol": "ODD", "segment": "", "instrument": "", "security_id": ""},
                       {"symbol": "UNKNOWN", "segment": "NSE_EQ", "instrument": "EQUITY", "security_id": ""}],
           "universe": {"name": None}, "from": "2025-01-01", "to": "2025-01-31"}
    bt.resolve_symbols_from_db(req, db, tmp_path)
    _check("resolve/segments", req["symbols"])
    none = {"symbols": [], "universe": {}, "from": "2025-01-01", "to": "2025-01-31"}
    bt.resolve_symbols_from_db(none, db, tmp_path)
    assert none["symbols"] == []
