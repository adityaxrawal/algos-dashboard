"""M33.9: every relative link in the project docs points at a file that exists (vendored Dhan pages excluded: their
links are paths on Dhan's site)."""

from __future__ import annotations

import re

from algo_dashboard.paths import REPO_ROOT

_LINK = re.compile(r"\]\(([^)\s]+)\)")
_FENCE = re.compile(r"```.*?```", re.DOTALL)


def test_relative_doc_links_resolve():
    broken = []
    for md in sorted((REPO_ROOT / "docs").rglob("*.md")):
        if md.is_relative_to(REPO_ROOT / "docs" / "reference") and md.name.startswith("dhan"):
            continue
        for target in _LINK.findall(_FENCE.sub("", md.read_text())):
            if re.match(r"^[a-z]+:", target) or target.startswith(("#", "/")):
                continue
            path = target.split("#")[0]
            if path and not (md.parent / path).exists():
                broken.append(f"{md.relative_to(REPO_ROOT)} -> {target}")
    assert not broken, broken


def test_m33_docs_cover_the_console():
    cmds = (REPO_ROOT / "docs" / "operations" / "data-commands.md").read_text()
    assert "## 9. From the dashboard (F6 → COMMANDS)" in cmds and "interrupted" in cmds
    assert "## F6 commands (M33, CMD-01..07)" in (REPO_ROOT / "docs" / "guides" / "dashboard.md").read_text()
    assert "## Data commands from the dashboard (M33)" in (REPO_ROOT / "docs" / "operations" / "runbook.md").read_text()
