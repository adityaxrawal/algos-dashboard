"""M33.2: form fields -> `algod` argv. Only known fields, typed and range-checked; nothing a shell or argparse could
read as anything but one literal argument."""

from __future__ import annotations

import pytest

from algo_dashboard.errors import AppError
from algo_dashboard.services.command_catalog import CATALOG
from algo_dashboard.services.command_runner import build_argv


def argv(cmd: str, fields: dict) -> list[str]:
    return build_argv(CATALOG[cmd], fields)


@pytest.mark.parametrize(("cmd", "fields", "expected"), [
    ("data-status", {}, ["data-status"]),
    ("data-status", {"json": True, "section": ["bars", "nse"]}, ["data-status", "--section", "bars", "nse", "--json"]),
    ("data-status", {"json": False}, ["data-status"]),
    ("nse-fetch", {"datasets": ["bhavcopy", "fo_ban"], "since_last_ok": True},
     ["nse-fetch", "bhavcopy", "fo_ban", "--since-last-ok"]),
    ("nse-fetch", {"datasets": "bhavcopy", "from_": "2024-01-02", "to": "2024-02-01"},
     ["nse-fetch", "bhavcopy", "--from", "2024-01-02", "--to", "2024-02-01"]),
    ("data-sync", {"once": True, "workers": 2, "timeframes": "daily,5m"},
     ["data-sync", "--once", "--timeframes", "daily,5m", "--workers", "2"]),
    ("constituents-extract", {"index": "nifty500", "names": ["Nifty 500", "S&P CNX 500"]},
     ["constituents-extract", "nifty500", "--names", "Nifty 500", "S&P CNX 500"]),
    ("data-runs", {"name": "nse-fetch", "limit": "5"}, ["data-runs", "nse-fetch", "--limit", "5"]),
    ("option-spreads", {"interval": 30.5}, ["option-spreads", "--interval", "30.5"]),
    ("nse-layout", {"action": "status", "year": [2023, 2024]}, ["nse-layout", "status", "--year", "2023", "2024"]),
    ("data-status", {"section": [], "json": None}, ["data-status"]),
])
def test_fields_to_argv(cmd, fields, expected):
    assert argv(cmd, fields) == expected


@pytest.mark.parametrize(("cmd", "fields", "why"), [
    ("data-status", {"bogus": 1}, "unknown field"),
    ("data-status", {"func": "x"}, "unknown field"),  # argparse internals are not fields
    ("nse-fetch", {}, "required"),
    ("nse-fetch", {"datasets": ["bhavcopy"], "from_": "2024-1-2"}, "YYYY-MM-DD"),
    ("nse-fetch", {"datasets": ["bhavcopy"], "from_": "2024-02-30"}, "YYYY-MM-DD"),
    ("nse-fetch", {"datasets": ["nope"]}, "one of"),
    ("nse-fetch", {"datasets": ["bhavcopy; rm -rf /"]}, "one of"),
    ("data-sync", {"workers": 9}, "between"),
    ("data-sync", {"workers": 0}, "between"),
    ("data-sync", {"workers": "2; ls"}, "whole number"),
    ("data-sync", {"workers": True}, "whole number"),
    ("data-sync", {"once": "yes"}, "true or false"),
    ("option-spreads", {"interval": float("nan")}, "number"),
    ("option-spreads", {"interval": -1}, "between"),
    ("constituents-snapshot", {"index": "--foo"}, "-"),
    ("constituents-snapshot", {"index": "-x"}, "-"),
    ("dhan-ids", {"index": "nifty500\n--force"}, "character"),
    ("dhan-ids", {"index": "nifty500; rm -rf /"}, "character"),
    ("dhan-ids", {"index": "$(reboot)"}, "character"),
    ("dhan-ids", {"index": "`id`"}, "character"),
    ("constituents-check", {"index": "nifty500", "file": "../../etc/passwd"}, ".."),
    ("constituents-extract", {"index": "nifty500", "names": ["Nifty 500", "--force"]}, "-"),
    ("dhan-ids", {"index": "x" * 300}, "long"),
    ("dhan-ids", {"index": ["a", "b"]}, "one value"),
])
def test_bad_fields_are_refused(cmd, fields, why):
    with pytest.raises(AppError) as e:
        argv(cmd, fields)
    assert e.value.error_code == "INVALID_PARAMS" and e.value.http_status == 400
    assert why in e.value.message


def test_every_value_is_one_argv_element():
    out = argv("constituents-extract", {"index": "nifty500", "names": ["Nifty 500 & co"]})
    assert out[-1] == "Nifty 500 & co"
