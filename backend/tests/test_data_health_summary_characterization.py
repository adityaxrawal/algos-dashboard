"""Characterization of services/data_health.compute's summary (python-doctor refactor safety net): which datasets,
nightly states and token states turn the summary red / amber, with the dataset builders stubbed."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from algo_dashboard.services import data_health as dh

NOW = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)


def _ds(i, status, monitored=True):
    return {"id": i, "status": status, "monitored": monitored}


@pytest.fixture()
def stub(monkeypatch):
    st = {"dhan": [], "nse": [], "extra": [_ds("press", "green"), _ds("fno", "green"), _ds("margins", "green"),
                                          _ds("calendar", "green"), _ds("fno_margin_sample", "info", False),
                                          _ds("events", "green", False)], "nightly": {"state": "ok"}}
    monkeypatch.setattr(dh, "DHAN_SPECS", [("1m", None), ("5m", None)])
    monkeypatch.setattr(dh, "NSE_SPECS", ["a"])
    it = {"dhan": iter(()), "nse": iter(())}

    def dhan(root, tf, spec, cal, now):
        return next(it["dhan"])

    def nse(db, spec, cal, now):
        return next(it["nse"])

    monkeypatch.setattr(dh, "_dhan_dataset", dhan)
    monkeypatch.setattr(dh, "_nse_dataset", nse)
    for name, idx in (("_press_releases", 0), ("_fno_cache", 1)):
        monkeypatch.setattr(dh, name, lambda root, _i=idx: st["extra"][_i])
    monkeypatch.setattr(dh, "_margins", lambda root, cal, now: st["extra"][2])
    monkeypatch.setattr(dh, "_reconciliation", lambda root, cal, now: _ds("reconciliation", "info", False))  # P6-3
    monkeypatch.setattr(dh, "_data_backup", lambda home, now: _ds("data_backup", "info", False))  # P8-2
    monkeypatch.setattr(dh, "_calendar", lambda cal, now: st["extra"][3])
    monkeypatch.setattr(dh, "_fno_margin_sample", lambda root: st["extra"][4])
    monkeypatch.setattr(dh, "_events_calendar", lambda root, now: st["extra"][5])
    monkeypatch.setattr(dh, "_nightly", lambda root, now, home: st["nightly"])
    monkeypatch.setattr(dh, "_latest_report", lambda root: {"name": "r"})

    def run(dhan_list, nse_list, token=None):
        it["dhan"], it["nse"] = iter(dhan_list), iter(nse_list)
        return dh.compute("/tmp/x", None, None, NOW, home=None, token=token)

    st["run"] = run
    return st


def test_all_green(stub):
    out = stub["run"]([_ds("d1", "green"), _ds("d5", "green")], [_ds("n1", "missing")])
    assert out["summary"] == {"status": "green", "red": [], "amber": []}
    assert out["as_of"] == "2026-12-01T15:30:00+05:30" and out["token"] == {} and out["report"] == {"name": "r"}
    assert [d["id"] for d in out["datasets"]] == ["d1", "d5", "n1", "press", "fno", "margins", "reconciliation", "data_backup", "calendar", "fno_margin_sample", "events"]
    assert list(out) == ["as_of", "datasets", "nightly", "token", "report", "summary"]


def test_red_and_amber_in_dataset_order_unmonitored_ignored(stub):
    stub["extra"][2] = _ds("margins", "red")
    out = stub["run"]([_ds("d1", "amber"), _ds("d5", "red", monitored=False)], [_ds("n1", "red")])
    assert out["summary"] == {"status": "red", "red": ["n1", "margins"], "amber": ["d1"]}


def test_failed_nightly_is_red_last(stub):
    stub["nightly"] = {"state": "failed"}
    out = stub["run"]([_ds("d1", "red"), _ds("d5", "green")], [_ds("n1", "green")])
    assert out["summary"]["red"] == ["d1", "nightly"]
    stub["nightly"] = {"state": "running"}
    assert stub["run"]([_ds("d1", "green"), _ds("d5", "green")], [_ds("n1", "green")])["summary"]["status"] == "green"


@pytest.mark.parametrize(("token", "amber"), [
    ({"configured": True, "valid": True, "hours_left": 5.9}, True),
    ({"configured": True, "valid": True, "hours_left": 6}, False),
    ({"configured": True, "valid": None, "hours_left": None}, False),
    ({"configured": True, "hours_left": 0}, True),
    ({"configured": False, "valid": False, "hours_left": 1}, False),
    ({}, False),
    (None, False),
])
def test_token_turns_amber(stub, token, amber):
    out = stub["run"]([_ds("d1", "amber"), _ds("d5", "green")], [_ds("n1", "green")], token=token)
    assert out["summary"] == {"status": "amber", "red": [], "amber": ["d1", "token"] if amber else ["d1"]}
    assert out["token"] == (token or {})


def test_an_expired_or_rejected_token_is_red(stub):
    """Fix plan P2-7 (owner decision 2026-12-10): was amber; every Dhan step fails until it is renewed."""
    out = stub["run"]([_ds("d1", "amber"), _ds("d5", "green")], [_ds("n1", "green")],
                      token={"configured": True, "valid": False})
    assert out["summary"] == {"status": "red", "red": ["token"], "amber": ["d1"]}
