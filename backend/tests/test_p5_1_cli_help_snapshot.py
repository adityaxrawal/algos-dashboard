"""Fix plan P5-1: splitting `cli.py` into a package must not change `algod --help` or any `<cmd> --help`.

The golden file is generated from the single-file CLI; refresh it only on purpose:
`UPDATE_GOLDEN=1 pytest tests/test_p5_1_cli_help_snapshot.py`."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from algo_dashboard import cli

GOLDEN = Path(__file__).parent / "golden" / "cli_help.txt"


def _render() -> str:
    parser = cli.build_parser()
    parser.prog = "algod"
    chunks: list[str] = []

    def walk(p: argparse.ArgumentParser, name: str) -> None:
        p.prog = name
        chunks.append(f"### {name}\n" + p.format_help())
        for action in p._actions:
            if isinstance(action, argparse._SubParsersAction):
                for child in sorted(action.choices):
                    walk(action.choices[child], f"{name} {child}")

    walk(parser, "algod")
    return "\n".join(chunks)


def _leaves(p: argparse.ArgumentParser):
    subs = [a for a in p._actions if isinstance(a, argparse._SubParsersAction)]
    if not subs:
        yield p
    for a in subs:
        for child in a.choices.values():
            yield from _leaves(child)


def test_help_text_is_unchanged(monkeypatch):
    monkeypatch.setenv("COLUMNS", "100")
    text = _render()
    if os.environ.get("UPDATE_GOLDEN"):
        GOLDEN.write_text(text)
    assert text == GOLDEN.read_text()


def test_every_command_has_a_handler_reachable_from_the_package():
    for leaf in _leaves(cli.build_parser()):
        func = leaf.get_default("func")
        assert callable(func), leaf.prog
        assert getattr(cli, func.__name__) is func
