import { defineConfig } from "vitest/config";

// Unit tests live under src/; e2e/*.spec.ts belong to Playwright and must not be collected by Vitest.
export default defineConfig({ test: { include: ["src/**/*.test.{ts,tsx}"] } });
