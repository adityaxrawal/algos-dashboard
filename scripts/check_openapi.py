"""Fail if dashboard/openapi.json (source of the generated TS client) is stale. Fix: `npm run gen:api` in dashboard/."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from algo_dashboard.api import app  # noqa: E402

committed = json.loads((ROOT / "dashboard" / "openapi.json").read_text())
live = json.loads(json.dumps(app.openapi(), sort_keys=True))
if committed != live:
    print("OpenAPI drifted: run `npm run gen:api` in dashboard/ and commit dashboard/openapi.json + src/api/schema.gen.ts")
    sys.exit(1)
print("OK: openapi.json matches the app")
