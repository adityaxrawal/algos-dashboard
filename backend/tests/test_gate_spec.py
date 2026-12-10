"""M27.5 — the machine-readable prereg spec: one ```gate-spec JSON block per prereg, validated; the prereg hash covers the
spec and the prose."""

from __future__ import annotations

import json

import pytest

from algo_dashboard.research.gate_spec import (
    GateSpecError,
    load_prereg,
    parse_prereg,
    prereg_hash,
)

EQUITY = {
    "strategy": "toy-momentum", "version": "1.0.0", "sleeve": "equity", "universe": "nifty500-pit", "timeframe": "daily",
    "from": "2011-03-01", "to": "2025-11-30", "holdout_start": "2025-12-01", "fixed_params": {"rebalance": "monthly"},
    "grid": {"n_names": [8, 10, 12]}, "folds": 5, "train_ratio": 0.7, "purge_bars": 21, "min_bets": 200, "bet_days": 21,
    "capital_source": "sleeve",
}
FNO = {
    **{k: v for k, v in EQUITY.items() if k not in ("universe", "min_bets")}, "sleeve": "fno", "timeframe": "5m",
    "fno": {"underlyings": [{"symbol": "NIFTY", "security_id": "13"}], "expiry_kind": "weekly", "offsets": 10, "interval": 5},
    "signal_symbol": "NIFTY", "min_trades": 80, "from": "2021-12-01",
}


def _doc(spec: dict, prose: str = "## Hypothesis\n\nPrices trend.\n") -> str:
    return f"# toy\n\n{prose}\n```gate-spec\n{json.dumps(spec, indent=2)}\n```\n\n## Kill criteria\n\nNone.\n"


def test_equity_spec_parses():
    spec = parse_prereg(_doc(EQUITY))
    assert spec.strategy == "toy-momentum" and spec.universe == "nifty500-pit" and spec.fno is None
    assert spec.grid == {"n_names": [8, 10, 12]} and str(spec.from_) == "2011-03-01" and spec.min_bets == 200


def test_fno_spec_parses_and_normalises_the_fno_block():
    spec = parse_prereg(_doc(FNO))
    assert spec.sleeve == "fno" and spec.min_trades == 80 and spec.signal_symbol == "NIFTY"
    assert spec.fno["underlyings"][0]["kind"] == "index" and spec.fno["types"] == ["CE", "PE"]


@pytest.mark.parametrize(("change", "field"), [
    ({"sleeve": "crypto"}, "sleeve"),
    ({"to": "2025-12-01"}, "holdout_start"),           # research window reaches the hold-out
    ({"from": "2026-01-01"}, "from"),                  # from after to
    ({"grid": {}}, "grid"),
    ({"grid": {"n_names": []}}, "grid"),
    ({"grid": {"rebalance": ["weekly"]}}, "grid"),     # also fixed
    ({"folds": 1}, "folds"),
    ({"train_ratio": 1.2}, "train_ratio"),
    ({"universe": None}, "universe"),                  # equity needs a universe
    ({"min_bets": None}, "min_bets"),
    ({"surprise": 1}, "surprise"),                     # unknown field
    ({"capital_source": "cli"}, "capital_source"),
])
def test_invalid_equity_spec_names_the_field(change, field):
    with pytest.raises(GateSpecError) as e:
        parse_prereg(_doc({**EQUITY, **change}))
    assert field in str(e.value)


@pytest.mark.parametrize(("change", "field"), [
    ({"fno": None}, "fno"),
    ({"min_trades": None}, "min_trades"),
    ({"universe": "nifty500-pit"}, "universe"),        # an F&O run has no stock universe
    ({"fno": {"underlyings": [], "interval": 5}}, "fno"),
])
def test_invalid_fno_spec_names_the_field(change, field):
    with pytest.raises(GateSpecError) as e:
        parse_prereg(_doc({**FNO, **change}))
    assert field in str(e.value)


def test_no_block_or_two_blocks_or_bad_json():
    with pytest.raises(GateSpecError, match="no ```gate-spec block"):
        parse_prereg("# old prose-only prereg\n")
    with pytest.raises(GateSpecError, match="2 ```gate-spec blocks"):
        parse_prereg(_doc(EQUITY) + _doc(EQUITY))
    with pytest.raises(GateSpecError, match="JSON"):
        parse_prereg("```gate-spec\n{not json\n```\n")


def test_hash_is_stable_and_covers_spec_and_prose():
    a = _doc(EQUITY)
    assert prereg_hash(a) == prereg_hash(a)
    respaced = a.replace(json.dumps(EQUITY, indent=2), json.dumps(EQUITY))  # same spec, other JSON layout
    assert prereg_hash(respaced) == prereg_hash(a)
    assert prereg_hash(a.replace("\n", "\r\n")) == prereg_hash(a)          # line endings do not matter
    assert prereg_hash(_doc({**EQUITY, "folds": 6})) != prereg_hash(a)
    assert prereg_hash(_doc(EQUITY, prose="## Hypothesis\n\nPrices revert.\n")) != prereg_hash(a)


def test_load_prereg_reads_the_file(tmp_path):
    (tmp_path / "prereg").mkdir()
    (tmp_path / "prereg" / "toy.md").write_text(_doc(EQUITY), encoding="utf-8")
    spec, digest = load_prereg(tmp_path, "toy")
    assert spec.strategy == "toy-momentum" and digest == prereg_hash(_doc(EQUITY))
    with pytest.raises(GateSpecError, match="no pre-registration"):
        load_prereg(tmp_path, "missing")


TWO_UL = {
    **{k: v for k, v in FNO.items() if k != "signal_symbol"},
    "fno": {**FNO["fno"], "underlyings": [{"symbol": "NIFTY", "security_id": "13"}, {"symbol": "BANKNIFTY", "security_id": "25"}]},
    "fixed_params": {"skip_monthly_expiry_day": True},
    "per_underlying": {"NIFTY": {"fixed_params": {"skip_monthly_expiry_day": False}}, "BANKNIFTY": {"min_trades": 60}},
}


def test_two_underlyings_run_one_at_a_time_with_their_overrides():
    spec = parse_prereg(_doc(TWO_UL))
    with pytest.raises(GateSpecError, match="NIFTY, BANKNIFTY"):
        spec.for_underlying(None)
    n = spec.for_underlying("nifty")
    assert n.signal_symbol == "NIFTY" and [u["symbol"] for u in n.fno["underlyings"]] == ["NIFTY"]
    assert n.fixed_params == {"skip_monthly_expiry_day": False} and n.min_trades == 80 and n.underlying == "NIFTY"
    b = spec.for_underlying("BANKNIFTY")
    assert b.fixed_params == {"skip_monthly_expiry_day": True} and b.min_trades == 60 and b.signal_symbol == "BANKNIFTY"
    with pytest.raises(GateSpecError, match="FINNIFTY"):
        spec.for_underlying("FINNIFTY")


def test_single_underlying_needs_no_selection_and_equity_refuses_one():
    one = parse_prereg(_doc(FNO))
    assert one.for_underlying(None) == one and one.for_underlying("NIFTY").underlying == "NIFTY"
    assert parse_prereg(_doc({k: v for k, v in FNO.items() if k != "signal_symbol"})).signal_symbol == "NIFTY"
    with pytest.raises(GateSpecError, match="equity"):
        parse_prereg(_doc(EQUITY)).for_underlying("NIFTY")


@pytest.mark.parametrize(("change", "field"), [
    ({"per_underlying": {"FINNIFTY": {}}}, "per_underlying"),               # not one of the fno underlyings
    ({"per_underlying": {"NIFTY": {"grid": {"x": [1]}}}}, "per_underlying"),  # only fixed_params / min_trades
    ({"per_underlying": {"NIFTY": {"fixed_params": {"n": 1}}}, "grid": {"n": [1, 2]}}, "per_underlying"),  # grid key
    ({"signal_symbol": "NIFTY"}, "signal_symbol"),                          # two underlyings: each is its own signal
    ({"underlying": "NIFTY"}, "underlying"),                                # set by a run, never in the prereg
])
def test_invalid_per_underlying_names_the_field(change, field):
    with pytest.raises(GateSpecError, match=f"^gate-spec {field}"):
        parse_prereg(_doc({**TWO_UL, **change}))


# Characterization (python-doctor refactor of GateSpec._consistent): the exact message of every cross-field check, and
# which check wins when two fail at once.
_BASES = {"EQUITY": EQUITY, "FNO": FNO, "TWO_UL": TWO_UL}


@pytest.mark.parametrize(("base", "change", "message"), [
    ("EQUITY", {"underlying": "NIFTY", "from": "2026-01-01"},
     "gate-spec underlying: is chosen per run (algod strategy-test --underlying), not written in the prereg"),
    ("EQUITY", {"from": "2026-01-01"}, "gate-spec from: 2026-01-01 must be before to 2025-11-30"),
    ("EQUITY", {"to": "2025-12-01"},
     "gate-spec holdout_start: research window ends 2025-12-01, reaching the locked hold-out from 2025-12-01"),
    ("EQUITY", {"grid": {"rebalance": ["weekly"]}}, "gate-spec grid: 'rebalance' is also in fixed_params"),
    ("EQUITY", {"universe": None}, "gate-spec universe: an equity spec needs a point-in-time universe"),
    ("EQUITY", {"fno": FNO["fno"]}, "gate-spec fno: an equity spec has no fno block"),
    ("EQUITY", {"min_bets": None}, "gate-spec min_bets: an equity spec needs min_bets"),
    ("EQUITY", {"per_underlying": {"NIFTY": {}}}, "gate-spec per_underlying: only an fno spec has underlyings"),
    ("EQUITY", {"universe": None, "min_bets": None}, "gate-spec universe: an equity spec needs a point-in-time universe"),
    ("FNO", {"fno": None}, "gate-spec fno: an fno spec needs an fno block"),
    ("FNO", {"universe": "nifty500-pit"}, "gate-spec universe: an fno spec trades its fno underlyings, not a stock universe"),
    ("FNO", {"min_trades": None}, "gate-spec min_trades: an fno spec needs min_trades"),
    ("FNO", {"universe": "x", "min_trades": None},
     "gate-spec universe: an fno spec trades its fno underlyings, not a stock universe"),
    ("TWO_UL", {"signal_symbol": "NIFTY"},
     "gate-spec signal_symbol: with several underlyings each run's signal is its own underlying; leave it out"),
    ("TWO_UL", {"per_underlying": {"FINNIFTY": {}}},
     "gate-spec per_underlying: 'FINNIFTY' is not one of the fno underlyings NIFTY, BANKNIFTY"),
    ("TWO_UL", {"per_underlying": {"NIFTY": {"grid": {"x": [1]}, "min_trades": 3}}},
     "gate-spec per_underlying: NIFTY: only fixed_params and min_trades may differ, not 'grid'"),
    ("TWO_UL", {"per_underlying": {"NIFTY": {"fixed_params": {"n": 1}}}, "grid": {"n": [1, 2]}},
     "gate-spec per_underlying: NIFTY: 'n' is a grid parameter"),
    ("TWO_UL", {"per_underlying": {"nifty": {"min_trades": 5}}}, None),  # underlying names match case-insensitively
])
def test_cross_field_checks_exact_messages_and_precedence(base, change, message):
    doc = _doc({**_BASES[base], **change})
    if message is None:
        parse_prereg(doc)
        return
    with pytest.raises(GateSpecError) as e:
        parse_prereg(doc)
    assert str(e.value) == message
