"""Fix plan P5-4: the command reference, generated from the argparse tree so it cannot drift from the code.

`render()` is what `scripts/gen_command_docs.py` writes to `docs/operations/data-commands-reference.md`; a pytest fails
when the committed file differs. The hand-written purpose/duration tables stay in `data-commands.md`."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

_HEADER = """# Command reference (generated)

Generated from the `algod` argument parser by `backend/scripts/gen_command_docs.py`; do not edit by hand. A pytest fails
when this file differs from the parser. Purpose, duration and examples are in [data-commands.md](data-commands.md).
"""


def _flags(parser: argparse.ArgumentParser) -> list[tuple[str, str]]:
    rows = []
    for a in parser._actions:
        if isinstance(a, (argparse._HelpAction, argparse._SubParsersAction)):
            continue
        name = " ".join(a.option_strings) if a.option_strings else f"<{a.dest}>"
        if a.option_strings and a.nargs != 0:
            name += f" {a.metavar or a.dest.upper()}"
        if a.choices and not a.option_strings:
            name += " {" + ",".join(map(str, a.choices)) + "}"
        default = "" if a.default in (None, argparse.SUPPRESS, False) else f" (default {a.default})"
        rows.append((name, re.sub(r"\s+", " ", (a.help or "")).strip() + default))
    return rows


def _walk(parser: argparse.ArgumentParser, name: str, out: list[tuple[str, argparse.ArgumentParser, str]], help_: str):
    out.append((name, parser, help_))
    for a in parser._actions:
        if isinstance(a, argparse._SubParsersAction):
            helps = {c.dest: c.help for c in a._choices_actions}
            for child in sorted(a.choices):
                _walk(a.choices[child], f"{name} {child}", out, helps.get(child) or "")


def render() -> str:
    from . import build_parser

    root = build_parser()
    items: list[tuple[str, argparse.ArgumentParser, str]] = []
    for a in root._actions:
        if isinstance(a, argparse._SubParsersAction):
            helps = {c.dest: c.help for c in a._choices_actions}
            for name in sorted(a.choices):
                _walk(a.choices[name], f"algod {name}", items, helps.get(name) or "")
    lines = [_HEADER]
    for name, parser, help_ in items:
        lines.append(f"## `{name}`\n")
        if help_:
            lines.append(help_ + "\n")
        rows = _flags(parser)
        if rows:
            lines.append("| Argument | Meaning |\n|---|---|")
            lines += [f"| `{n}` | {h.replace('|', chr(92) + '|')} |" for n, h in rows]
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def makefile_help_targets(makefile: Path) -> tuple[set[str], set[str]]:
    """(targets named in the help echo lines, targets that exist). `make data-fno-backfill UL=...` -> data-fno-backfill."""
    text = makefile.read_text()
    mentioned = set(re.findall(r'@echo "\s*make ([a-z][a-z0-9-]*)', text))
    defined = set(re.findall(r"(?m)^([a-z][a-z0-9-]*):", text))
    return mentioned, defined
