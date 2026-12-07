"""Fail if dashboard/openapi.json (source of the generated TS client) is stale. Fix: `npm run gen:api` in dashboard/."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))  # scripts/ sits beside src/
from algo_dashboard.api import app
from algo_dashboard.paths import FRONTEND_ROOT

committed = json.loads((FRONTEND_ROOT / "openapi.json").read_text())
live = json.loads(json.dumps(app.openapi(), sort_keys=True))
if committed != live:
    print("OpenAPI drifted: run `npm run gen:api` in dashboard/ and commit dashboard/openapi.json + src/api/schema.gen.ts")
    sys.exit(1)
print("OK: openapi.json matches the app")
