import { defineConfig } from "vitest/config";

// Unit tests live under src/; e2e/*.spec.ts belong to Playwright and must not be collected by Vitest.
// `css.include` lets the contrast test read the real styles.css tokens (`?raw`); other CSS stays unprocessed.
export default defineConfig({ test: { include: ["src/**/*.test.{ts,tsx}"], css: { include: [/styles\.css/] } } });
