"""Fail if a registered strategy plugin is named anywhere outside `src/algo_dashboard/strategies/`.

STRATEGY_PLUGIN_CONTRACT: no strategy ids, class names or strategy-specific branches in platform code or the UI.
The plugin ids/classes/package names are discovered from the live registry, so new plugins are covered automatically.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from algo_dashboard.strategies import registry  # noqa: E402

registry.discover()
tokens: set[str] = set()
for sid in registry.ids():
    cls = registry.get(sid)
    tokens |= {sid, sid.replace("-", "_"), cls.__name__}
pattern = re.compile("|".join(re.escape(t) for t in sorted(tokens)))

SCAN = [ROOT / "src" / "algo_dashboard", ROOT / "dashboard" / "src"]
ALLOWED = [ROOT / "src" / "algo_dashboard" / "strategies"]
EXTS = {".py", ".ts", ".tsx", ".css", ".html"}
SKIP_NAMES = {"schema.gen.ts"}  # generated from OpenAPI; contains no strategy ids unless the API did

hits: list[str] = []
for base in SCAN:
    for path in base.rglob("*"):
        if path.suffix not in EXTS or path.name in SKIP_NAMES or "__pycache__" in path.parts:
            continue
        if any(a in path.parents for a in ALLOWED):
            continue
        for n, line in enumerate(path.read_text(errors="ignore").splitlines(), 1):
            if pattern.search(line):
                hits.append(f"{path.relative_to(ROOT)}:{n}: {line.strip()[:120]}")

if hits:
    print("Strategy names found outside strategies/ (platform code must stay strategy-agnostic):")
    print("\n".join(hits))
    sys.exit(1)
print(f"OK: no references to {sorted(tokens)} outside strategies/")
