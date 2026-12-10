"""Fix plan P5-4: the command reference is generated from the parser, and Makefile help lines name real targets."""

from __future__ import annotations

from pathlib import Path

from algo_dashboard.cli import build_parser
from algo_dashboard.cli.docgen import makefile_help_targets, render

ROOT = Path(__file__).resolve().parents[2]


def test_committed_reference_matches_the_parser():
    committed = (ROOT / "docs" / "operations" / "data-commands-reference.md").read_text()
    assert committed == render(), "run: .venv/bin/python backend/scripts/gen_command_docs.py"


def test_every_command_is_in_the_reference():
    text = render()
    for name in build_parser()._subparsers._group_actions[0].choices:
        assert f"## `algod {name}`" in text


def test_makefile_help_names_only_real_targets():
    mentioned, defined = makefile_help_targets(ROOT / "Makefile")
    assert mentioned and not (mentioned - defined), sorted(mentioned - defined)


def test_every_data_command_in_data_commands_md_exists():
    import re

    names = set(build_parser()._subparsers._group_actions[0].choices)
    doc = (ROOT / "docs" / "operations" / "data-commands.md").read_text()
    used = set(re.findall(r"\| `algod ([a-z][a-z0-9-]*)", doc))
    assert used and not (used - names), sorted(used - names)
