"""M33.1: the data command catalog (what the dashboard may run) is complete and matches the `algod` parser."""

from __future__ import annotations

import argparse

import pytest

from algo_dashboard.cli import build_parser
from algo_dashboard.cli.job import DATA_COMMANDS
from algo_dashboard.services import command_catalog as cc

# The check / backup / scheduling commands of docs/operations/data-commands.md §3.3–3.4 (not in DATA_COMMANDS).
CHECK_AND_BACKUP = {
    "data-status", "data-health", "data-reconcile", "data-verify", "data-runs", "data-report", "nse-report",
    "nse-holidays", "index-close-check", "fo-reference-check", "fno-expiry-check", "fno-coverage", "generate-launchd",
    "backup", "db-init", "preflight", "constituents-build", "constituents-check", "constituents-extract",
    "constituents-apply", "universe-lock",
}


def _subparsers() -> dict[str, argparse.ArgumentParser]:
    root = build_parser()
    sp = next(a for a in root._actions if isinstance(a, argparse._SubParsersAction))
    return dict(sp.choices)


def test_every_data_and_check_command_is_catalogued_or_excluded():
    names = set(cc.CATALOG) | set(cc.EXCLUDED)
    assert not (DATA_COMMANDS | CHECK_AND_BACKUP) - names


def test_every_algod_command_is_catalogued_or_excluded_with_a_reason():
    subs = _subparsers()
    assert set(subs) == set(cc.CATALOG) | set(cc.EXCLUDED)
    assert not set(cc.CATALOG) & set(cc.EXCLUDED)
    assert all(reason.strip() for reason in cc.EXCLUDED.values())


def test_db_init_is_excluded_because_the_server_migrates():
    assert "db-init" in cc.EXCLUDED and "migrat" in cc.EXCLUDED["db-init"]


def test_risky_set_is_exactly_the_planned_one():
    risky = {name for name, spec in cc.CATALOG.items() if spec.risk == "confirm" and not spec.risk_when}
    assert risky == {"data-freeze-legacy", "constituents-apply", "universe-lock", "generate-launchd"}
    layout = cc.CATALOG["nse-layout"]
    assert layout.risk == "confirm" and layout.risk_when == {"action": frozenset({"migrate", "finalize", "compact"})}
    assert not layout.is_risky({"action": "status"})
    assert all(layout.is_risky({"action": a}) for a in ("migrate", "finalize", "compact"))


@pytest.mark.parametrize("name", sorted(cc.CATALOG))
def test_schema_matches_the_parser(name):
    parser = _subparsers()[name]
    actions = [a for a in parser._actions if not isinstance(a, argparse._HelpAction)]
    spec = cc.CATALOG[name]
    assert [f.name for f in spec.args] == [a.dest for a in actions]
    for f, a in zip(spec.args, actions, strict=True):
        assert f.flag == (max(a.option_strings, key=len) if a.option_strings else None)
        assert f.required == bool(a.required)
        if a.choices:
            assert f.choices == [str(c) for c in a.choices]
        if a.nargs == 0:
            assert f.kind == "bool"
        elif a.type is int:
            assert f.kind == "int"
        elif a.type is float:
            assert f.kind == "float"
        assert f.multiple == (a.nargs in ("+", "*"))
    assert spec.dry_run == any(a.dest == "dry_run" for a in actions)


def test_metadata_is_filled_in():
    for spec in cc.CATALOG.values():
        assert spec.group in cc.GROUPS
        assert spec.source in ("Dhan", "NSE", "local")
        assert spec.duration and spec.help
        assert spec.lock in (None, "bulk", "nightly")


def test_date_fields_are_dates():
    assert cc.CATALOG["nse-fetch"].field("from_").kind == "date"
    assert cc.CATALOG["data-reconcile"].field("as_of").kind == "date"
    assert cc.CATALOG["nse-fetch"].field("datasets").multiple


def test_flags_that_matter_for_prechecks():
    assert cc.CATALOG["data-sync"].lock == "bulk" and cc.CATALOG["data-sync"].needs_token
    assert cc.CATALOG["bars-backfill"].lock == "bulk"
    assert cc.CATALOG["nightly"].lock == "nightly"
    assert cc.CATALOG["option-spreads"].market_hours and cc.CATALOG["margin-sample"].market_hours
    assert cc.CATALOG["dhan-probe"].market_hours_when == {"step": frozenset({"session"})}
    assert cc.CATALOG["data-status"].read_only and not cc.CATALOG["nse-fetch"].read_only
    assert cc.CATALOG["data-health"].automated.startswith("morning check")


def test_recipes_reference_catalogued_commands_with_valid_fields():
    assert set(cc.RECIPES) == {"data-update", "data-nse", "data-dhan", "data-releases", "data-check", "data-fno",
                               "data-universe", "data-everything"}
    assert [s.command for s in cc.RECIPES["data-update"].steps] == ["nightly"]
    for recipe in cc.RECIPES.values():
        for step in recipe.steps:
            spec = cc.CATALOG[step.command]
            assert set(step.fields) <= {f.name for f in spec.args}, (recipe.name, step.command)
    everything = [s.command for s in cc.RECIPES["data-everything"].steps]
    assert everything == [s.command for n in ("data-nse", "data-dhan", "data-releases", "data-check")
                          for s in cc.RECIPES[n].steps]


def test_public_dict_is_json_ready():
    import json

    d = cc.CATALOG["nse-fetch"].to_dict()
    json.dumps(d)
    assert d["name"] == "nse-fetch" and d["group"] and d["args"][0]["name"] == "datasets"
