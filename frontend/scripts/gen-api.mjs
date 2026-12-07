// Regenerates src/api/schema.gen.ts from the running app's OpenAPI document.
// usage: pnpm run gen:api   (needs the Python venv: ../.venv); commit openapi.json + src/api/schema.gen.ts — never hand-edit the latter
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";

const py = process.env.PYTHON ?? "../.venv/bin/python";
const json = execFileSync(py, ["-c", "import json;from algo_dashboard.api import app;print(json.dumps(app.openapi(),sort_keys=True))"], {
  encoding: "utf8",
});
writeFileSync("openapi.json", JSON.stringify(JSON.parse(json), null, 2) + "\n");
execFileSync("npx", ["openapi-typescript", "openapi.json", "-o", "src/api/schema.gen.ts"], { stdio: "inherit" });
