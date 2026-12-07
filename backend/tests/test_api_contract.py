"""API contract tests (API_SPEC §4.6 testing strategy #4)."""

import json
import re

from algo_dashboard.api import app
from algo_dashboard.paths import FRONTEND_ROOT, REPO_ROOT


def test_committed_openapi_matches_app():
    """frontend/openapi.json (source of frontend/src/api/schema.gen.ts) must be regenerated with `pnpm run gen:api`."""
    committed = json.loads((FRONTEND_ROOT / "openapi.json").read_text())
    live = json.loads(json.dumps(app.openapi(), sort_keys=True))
    assert committed == live, "OpenAPI drifted: run `pnpm run gen:api` in frontend/ and commit"


def test_every_spec_endpoint_is_implemented():
    have = {(m.upper(), re.sub(r"\{[^}]+\}", "{}", p)) for p, ops in app.openapi()["paths"].items() for m in ops}
    spec = (REPO_ROOT / "docs" / "api" / "reference.md").read_text()
    missing = [
        f"{code} {m} {path}"
        for code, m, path in re.findall(r"^\| ([A-Z]{3}-\d{2}) \| (GET|POST|PUT|DELETE) `([^`]+)`", spec, re.MULTILINE)
        if (m, re.sub(r"\{[^}]+\}", "{}", path.split("?")[0])) not in have
    ]
    assert not missing, missing
