"""Characterization of services/holdout_run.data_gap (python-doctor refactor safety net): every return path for the
F&O and equity sleeves, with the disk readers stubbed (bars' last day per symbol, option files' last day)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace as NS

import pytest

from algo_dashboard.services import gate_batch, holdout_run

TODAY = date(2026, 3, 20)  # FRESH_DAYS = 7 -> oldest acceptable last bar 2026-03-13
OK, OLD = date(2026, 3, 19), date(2026, 3, 1)


def _fno(options=True, signal="nifty", underlyings=("NIFTY", "BANKNIFTY")):
    return NS(sleeve="fno", signal_symbol=signal, timeframe="5m", fno={"options": options} if options is not None else {},
              underlyings=lambda: list(underlyings))


def _eq():
    return NS(sleeve="equity", timeframe="daily", universe="u50", holdout_start=date(2026, 1, 1))


@pytest.fixture()
def stub(monkeypatch, tmp_path):
    state = {"gap": None, "bars": {}, "options": {}, "members": []}
    monkeypatch.setattr(gate_batch, "data_gaps", lambda spec, settings: state["gap"])
    monkeypatch.setattr(holdout_run, "_last_bar", lambda path: state["bars"].get(path.parent.name if path.stem in ("5m", "daily") else path.stem))
    monkeypatch.setattr(holdout_run, "_last_option_day", lambda data_dir, u: state["options"].get(u))

    class PIT:
        def members_over(self, a, b):
            return state["members"]

    monkeypatch.setattr("algo_dashboard.services.universes.load_point_in_time", lambda d, u: PIT())
    state["settings"] = NS(data_dir=tmp_path)
    return state


def _gap(stub, spec):
    return holdout_run.data_gap(spec, stub["settings"], TODAY)


def _key(stub, sym, tf):
    """The name the stubbed _last_bar sees for (symbol, timeframe)."""
    from algo_dashboard.data.store import BarStore

    p = BarStore(stub["settings"].data_dir)._path(sym, tf)
    return p.parent.name if p.stem in ("5m", "daily") else p.stem


def test_the_gate_data_check_comes_first(stub):
    stub["gap"] = "NIFTY: no coverage report"
    assert _gap(stub, _fno()) == "NIFTY: no coverage report"


def test_fno_paths(stub):
    k = _key(stub, "NIFTY", "5m")
    assert _gap(stub, _fno()) == "5m bars for NIFTY end on None: refresh them first (the run must reach 2026-03-20)"
    stub["bars"][k] = OLD
    assert _gap(stub, _fno()) == "5m bars for NIFTY end on 2026-03-01: refresh them first (the run must reach 2026-03-20)"
    stub["bars"][k] = OK
    assert _gap(stub, _fno()) is None                                   # no option files at all: not a gap here
    stub["options"] = {"NIFTY": OK, "BANKNIFTY": OLD}
    assert _gap(stub, _fno()) == "BANKNIFTY option bars end on 2026-03-01: run the F&O back-fill to the present first"
    stub["options"] = {"NIFTY": OLD, "BANKNIFTY": OLD}
    assert _gap(stub, _fno()).startswith("NIFTY option bars")           # first underlying wins
    assert _gap(stub, _fno(options=False)) is None                      # a futures-only spec has no option bars
    assert _gap(stub, _fno(options=None)).startswith("NIFTY option")    # options default to on
    stub["bars"][k] = date(2026, 3, 13)
    stub["options"] = {"NIFTY": date(2026, 3, 13), "BANKNIFTY": date(2026, 3, 13)}
    assert _gap(stub, _fno()) is None                                   # exactly FRESH_DAYS old is fresh


def test_fno_without_a_signal_symbol_is_refused_by_the_bar_store(stub):
    with pytest.raises(ValueError, match="invalid symbol: ''"):
        _gap(stub, _fno(signal=None))


def test_equity_paths(stub):
    assert _gap(stub, _eq()) == "daily bars reach 2026-03-13 for 0 of 0 u50 members (need 90%): refresh them first"
    stub["members"] = [f"S{i:02d}" for i in range(20)] + ["S00"]       # duplicates count once
    for i in range(17):
        stub["bars"][_key(stub, f"S{i:02d}", "daily")] = OK
    assert _gap(stub, _eq()) == "daily bars reach 2026-03-13 for 17 of 20 u50 members (need 90%): refresh them first"
    stub["bars"][_key(stub, "S17", "daily")] = OLD
    assert "17 of 20" in _gap(stub, _eq())
    stub["bars"][_key(stub, "S18", "daily")] = date(2026, 3, 13)        # exactly FRESH_DAYS old is fresh
    assert _gap(stub, _eq()) is None                                    # 18 of 20 = 90 %
