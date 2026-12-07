import { defineConfig } from "@playwright/test";

// Dedicated ports + never reuse a running server: a developer's own backend/Vite (real credentials,
// real DB) must never be driven by the suite.
const API_PORT = 18000;
const UI_PORT = 15173;

/** Real-browser e2e: seeded API (backend/scripts/e2e_server.py, simulated feed) + Vite dev server. */
export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: { baseURL: `http://127.0.0.1:${UI_PORT}`, trace: "retain-on-failure" },
  webServer: [
    {
      command: `../.venv/bin/python ../backend/scripts/e2e_server.py ${API_PORT}`,
      url: `http://127.0.0.1:${API_PORT}/api/v1/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: `npm run dev -- --host 127.0.0.1`,
      url: `http://127.0.0.1:${UI_PORT}`,
      reuseExistingServer: false,
      timeout: 60_000,
      env: { VITE_API_TARGET: `http://127.0.0.1:${API_PORT}`, VITE_DEV_PORT: String(UI_PORT) },
    },
  ],
});
