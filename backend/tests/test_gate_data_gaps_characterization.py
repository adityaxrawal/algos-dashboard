"""Characterization of services/gate_batch.data_gaps (python-doctor refactor safety net): exact messages and order of
the checks, on a temporary data folder (empty files stand in for bars and coverage reports)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace as NS

import pytest

from algo_dashboard.data.layout import DataLayout
from algo_dashboard.data.store import BarStore
from algo_dashboard.services import gate_batch


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    members: dict = {"list": [], "error": None}

    class PIT:
        def members_over(self, a, b):
            return members["list"]

    def load(data_dir, universe):
        if members["error"]:
            raise members["error"]
        return PIT()

    monkeypatch.setattr("algo_dashboard.services.universes.load_point_in_time", load)
    return {"settings": NS(data_dir=tmp_path), "members": members, "store": BarStore(tmp_path)}


def _touch_bars(lab, sym, tf):
    p = lab["store"]._path(sym, tf)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"")


def _touch_report(lab, sym):
    d = DataLayout(lab["settings"].data_dir).reports()
    d.mkdir(parents=True, exist_ok=True)
    (d / f"fno-coverage-{sym}-2026-01-01.json").write_text("{}")


def _fno(options=True, signal="nifty"):
    fno = {"underlyings": [{"symbol": "NIFTY"}, {"symbol": "BANKNIFTY"}]}
    if options is not None:
        fno["options"] = options
    return NS(sleeve="fno", fno=fno, signal_symbol=signal, timeframe="5m")


def _eq():
    return NS(sleeve="equity", universe="u20", timeframe="daily", from_=date(2025, 1, 1), to=date(2025, 6, 30))


def test_fno_checks_in_order(lab):
    g = lambda spec: gate_batch.data_gaps(spec, lab["settings"])
    assert g(_fno()) == ("no option coverage report for NIFTY, BANKNIFTY "
                         "(run `algod fno-coverage --underlying NIFTY` after its back-fill)")
    _touch_report(lab, "NIFTY")
    assert g(_fno()).startswith("no option coverage report for BANKNIFTY (run `algod fno-coverage --underlying BANKNIFTY`")
    assert g(_fno(options=None)).startswith("no option coverage report for BANKNIFTY")   # options default to on
    assert g(_fno(options=False)) == "no 5m bars for NIFTY"                            # futures only: no report needed
    _touch_report(lab, "BANKNIFTY")
    assert g(_fno()) == "no 5m bars for NIFTY"
    assert g(_fno(signal="")) is None and g(_fno(signal=None)) is None                 # no signal symbol: not checked
    _touch_bars(lab, "NIFTY", "5m")
    assert g(_fno()) is None


def test_equity_checks(lab):
    g = lambda: gate_batch.data_gaps(_eq(), lab["settings"])
    lab["members"]["error"] = FileNotFoundError("no universe file u20.json")
    assert g() == "universe u20: no universe file u20.json"
    lab["members"]["error"] = None
    assert g() == "daily bars for 0 of 0 u20 members (need 90%)"
    lab["members"]["list"] = [f"S{i:02d}" for i in range(20)] + ["S01"]
    for i in range(17):
        _touch_bars(lab, f"S{i:02d}", "daily")
    assert g() == "daily bars for 17 of 20 u20 members (need 90%)"
    _touch_bars(lab, "S17", "daily")
    assert g() is None
