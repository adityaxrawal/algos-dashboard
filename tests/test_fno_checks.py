"""Frontend plan F3 — MIS-3: the F&O verification results (fo-reference-check, fno-expiry-check, option-spreads) on screen."""

from __future__ import annotations

import json
from datetime import date

import pytest
import requests
import test_backtest_api as _api
from test_backtest_api import _LocalUvicorn

import algo_dashboard.api as api_mod
from algo_dashboard.services import fno_checks as fc

env = _api.env
TODAY = date(2026, 12, 6)


def _write(d, name, obj):
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps(obj))


def _cmp(nse=10, rules=10, matched=10, nse_only=(), rules_only=()):
    return {
        "covered_from": "2021-12-01",
        "end": "2026-12-04",
        "nse": nse,
        "rules": rules,
        "matched": matched,
        "nse_only": list(nse_only),
        "rules_only": list(rules_only),
    }


def _ref(**under):
    return {
        "from": "2021-12-01",
        "to": "2026-12-04",
        "weekly_files": 3,
        "underlyings": under,
        "fetched": {},
    }


def test_nothing_on_disk_is_reported_as_not_run(tmp_path):
    out = fc.collect(tmp_path, TODAY)
    assert [c["status"] for c in out["checks"]] == ["none", "none"]
    assert out["option_spreads"]["found"] is False


def test_reference_check_passes_when_settled_sets_and_lots_agree(tmp_path):
    _write(
        tmp_path,
        "fo-reference-check-2026-12-05.json",
        _ref(
            NIFTY={
                "listed": _cmp(nse_only=["2023-03-30"]),
                "lot_sizes": [],
                "settled": _cmp(),
                "settled_lots": {"checked": 5, "mismatches": []},
            }
        ),
    )
    c = next(
        c for c in fc.collect(tmp_path, TODAY)["checks"] if c["id"] == "fo_reference"
    )
    assert c["status"] == "pass" and c["date"] == "2026-12-05" and c["problems"] == []
    assert any("NIFTY" in f and "10/10" in f for f in c["facts"])


def test_reference_check_fails_listing_what_differs_and_a_sample(tmp_path):
    only = [f"2022-01-{d:02d}" for d in range(1, 21)]
    _write(
        tmp_path,
        "fo-reference-check-2026-12-05.json",
        _ref(
            BANKNIFTY={
                "listed": _cmp(),
                "lot_sizes": [],
                "settled": _cmp(nse=30, rules=10, matched=10, nse_only=only),
                "settled_lots": {
                    "checked": 4,
                    "mismatches": [{"date": "2024-01-01", "nse": 15, "rules": 25}],
                },
            }
        ),
    )
    c = next(
        c for c in fc.collect(tmp_path, TODAY)["checks"] if c["id"] == "fo_reference"
    )
    assert c["status"] == "fail"
    by = {p["what"]: p for p in c["problems"]}
    nse_only = next(p for k, p in by.items() if "NSE lists" in k)
    assert (
        nse_only["scope"] == "BANKNIFTY"
        and nse_only["count"] == 20
        and len(nse_only["sample"]) == 5
    )
    assert any("lot size" in k and p["count"] == 1 for k, p in by.items())


def test_reference_check_without_expiry_days_is_partial_not_pass(tmp_path):
    _write(
        tmp_path,
        "fo-reference-check-2026-12-05.json",
        _ref(NIFTY={"listed": _cmp(), "lot_sizes": []}),
    )
    c = next(
        c for c in fc.collect(tmp_path, TODAY)["checks"] if c["id"] == "fo_reference"
    )
    assert c["status"] == "partial" and "--expiry-days" in c["note"]


def test_the_newest_report_wins(tmp_path):
    _write(
        tmp_path,
        "fo-reference-check-2026-11-01.json",
        _ref(
            NIFTY={
                "listed": _cmp(),
                "settled": _cmp(nse_only=["2026-01-01"], nse=11, matched=10),
            }
        ),
    )
    _write(
        tmp_path,
        "fo-reference-check-2026-12-05.json",
        _ref(
            NIFTY={
                "listed": _cmp(),
                "settled": _cmp(),
                "settled_lots": {"mismatches": []},
            }
        ),
    )
    c = next(
        c for c in fc.collect(tmp_path, TODAY)["checks"] if c["id"] == "fo_reference"
    )
    assert c["date"] == "2026-12-05" and c["status"] == "pass"


def _exp(**over):
    base = {
        "underlying": "NIFTY",
        "from": "2021-12-01",
        "to": "2026-12-04",
        "settled_expiries": 262,
        "settlement": {"checked": 262, "missing_official_close": [], "mismatches": []},
    }
    base.update(over)
    return base


def test_expiry_check_settlement_only_is_pass_with_a_note_that_dhan_bars_were_not_checked(
    tmp_path,
):
    _write(tmp_path, "fno-expiry-check-NIFTY-2026-12-05.json", _exp())
    c = next(
        c
        for c in fc.collect(tmp_path, TODAY)["checks"]
        if c["id"] == "fno_expiry:NIFTY"
    )
    assert c["status"] == "pass" and "Dhan" in c["note"]


def test_expiry_check_dhan_findings_fail_or_warn(tmp_path):
    dhan = {
        "expiries": 3,
        "with_missing_series": ["2024-01-04"],
        "with_thin_days": ["2026-11-09"],
        "with_early_last_bar": [],
        "with_contracts_of_another_expiry": [],
        "close_vs_intrinsic": {
            "n": 10,
            "median_abs_rupees": 0.05,
            "over_5_rupees": [1, 2],
        },
    }
    _write(tmp_path, "fno-expiry-check-NIFTY-2026-12-05.json", _exp(dhan=dhan))
    c = next(
        c
        for c in fc.collect(tmp_path, TODAY)["checks"]
        if c["id"] == "fno_expiry:NIFTY"
    )
    assert c["status"] == "fail" and any(
        "missing" in p["what"] and p["sample"] == ["2024-01-04"] for p in c["problems"]
    )
    dhan["with_missing_series"] = []
    _write(tmp_path, "fno-expiry-check-NIFTY-2026-12-05.json", _exp(dhan=dhan))
    c = next(
        c
        for c in fc.collect(tmp_path, TODAY)["checks"]
        if c["id"] == "fno_expiry:NIFTY"
    )
    assert c["status"] == "warn" and any("thin" in p["what"] for p in c["problems"])


def test_settlement_mismatch_fails(tmp_path):
    _write(
        tmp_path,
        "fno-expiry-check-BANKNIFTY-2026-12-05.json",
        _exp(
            underlying="BANKNIFTY",
            settlement={
                "checked": 5,
                "missing_official_close": ["2023-01-05"],
                "mismatches": [{"date": "2023-01-12"}],
            },
        ),
    )
    c = next(
        c
        for c in fc.collect(tmp_path, TODAY)["checks"]
        if c["id"] == "fno_expiry:BANKNIFTY"
    )
    assert c["status"] == "fail" and {p["count"] for p in c["problems"]} == {1}


def test_option_spreads_summarise_the_latest_raw_file_with_its_date(tmp_path):
    rows = [
        {"underlying": "NIFTY", "moneyness": m, "spread_ticks": t}
        for m, t in ((0, 1), (0, 3), (1, 2), (1, 2), (-1, 4))
    ]
    (tmp_path).mkdir(exist_ok=True)
    (tmp_path / "option-spreads-20261201.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows[:2])
    )
    (tmp_path / "option-spreads-20261204.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows)
    )
    s = fc.collect(tmp_path, TODAY)["option_spreads"]
    assert (
        s["found"]
        and s["date"] == "2026-12-04"
        and s["age_days"] == 2
        and s["quotes"] == 5
    )
    assert (
        s["underlyings"]["NIFTY"]["0"]["median_ticks"] == 2
        and s["underlyings"]["NIFTY"]["all"]["n"] == 5
    )


def test_malformed_report_is_reported_not_raised(tmp_path):
    (tmp_path / "fo-reference-check-2026-12-05.json").write_text("{not json")
    c = next(
        c for c in fc.collect(tmp_path, TODAY)["checks"] if c["id"] == "fo_reference"
    )
    assert c["status"] == "unreadable"


def test_cli_commands_save_their_json_reports(tmp_path, monkeypatch):
    from algo_dashboard import cli

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    from algo_dashboard.config import Settings

    path = cli._save_report(Settings.load(), "fno-expiry-check-NIFTY", {"a": 1})
    assert (
        path.parent == tmp_path / "reports"
        and path.name.startswith("fno-expiry-check-NIFTY-")
        and json.loads(path.read_text()) == {"a": 1}
    )


def test_http(env):
    _write(env / "data" / "reports", "fno-expiry-check-NIFTY-2026-12-05.json", _exp())
    with _LocalUvicorn(api_mod.app) as srv:
        j = requests.get(srv.base_url + "/api/v1/fno/checks", timeout=10).json()
        assert {c["id"] for c in j["checks"]} >= {
            "fo_reference",
            "fno_expiry:NIFTY",
        } and "option_spreads" in j


@pytest.mark.parametrize("name", ["fo-reference-check-2026-12-05.json"])
def test_file_name_dates_are_parsed_from_the_name(name):
    assert fc.name_date(name) == date(2026, 12, 5)
