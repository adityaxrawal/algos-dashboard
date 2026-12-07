"""Where the repository's folders are, found by marker files instead of counting parent folders.

``BACKEND_ROOT`` is the Python project (``pyproject.toml``, ``src/``, ``tests/``); ``REPO_ROOT`` is the whole
repository (``Makefile``, ``docs/``); ``FRONTEND_ROOT`` is the React app. Runtime state (``data/``, ``.env``)
is not resolved here: it stays relative to the working directory, see ``config.py``.
"""

from __future__ import annotations

from pathlib import Path

_HERE = Path(__file__).resolve().parent


def find_up(start: Path, *markers: str) -> Path | None:
    """The nearest directory at or above ``start`` that contains every one of ``markers``."""
    for d in (start, *start.parents):
        if all((d / m).exists() for m in markers):
            return d
    return None


# Outside a source checkout (an installed wheel) the markers are absent: fall back to the working directory.
BACKEND_ROOT: Path = find_up(_HERE, "pyproject.toml") or Path.cwd()
REPO_ROOT: Path = find_up(_HERE, "Makefile", "docs") or Path.cwd()
FRONTEND_ROOT: Path = REPO_ROOT / "dashboard"
