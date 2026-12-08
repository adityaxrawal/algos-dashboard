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
    ({"signal_symbol": None}, "signal_symbol"),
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
